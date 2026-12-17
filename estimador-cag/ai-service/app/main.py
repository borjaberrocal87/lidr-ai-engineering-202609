import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from slowapi.errors import RateLimitExceeded
from starlette.responses import Response

from app.api import (
    agent_estimation,
    corpus_index,
    estimate_tasks,
    estimations,
    graph_estimation,
    ingestion,
    rag_estimation,
    retrieval,
    retrieval_multi_source,
    search,
    sessions,
    supervisor_estimation,
)
from app.api import config as config_router
from app.api.embeddings import router as embeddings_router
from app.api.health import router as health_router
from app.api.rate_limiting import limiter, rate_limit_handler
from app.api.security import verify_service_token
from app.config import APP_NAME, reveal_secret, settings
from app.foundation.observability.logging import configure_logging
from app.foundation.observability.metrics import begin_request, end_request

configure_logging()

log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Arranque/parada. Prevalida el catálogo de ingesta (fail-fast).

    Un catálogo mal formado es un problema de despliegue, no de request: mejor
    detectarlo al arrancar que en la primera llamada a `/ingestion/runs`.
    """
    log = structlog.get_logger()
    _app.state.graph = None
    _app.state.graph_activity = None
    _app.state.supervisor_graph = None

    # Sesión 15 — sin token de servicio el middleware queda desactivado: cómodo
    # en local y tests, pero un despliegue sin él debe ser ruidoso.
    if not reveal_secret(settings.ai_service_token):
        log.warning("service_token.disabled", hint="set AI_SERVICE_TOKEN in production")

    try:
        from app.dependencies import get_catalog

        catalog = get_catalog()
        log.info(
            "catalog_loaded",
            version=catalog.version,
            sources_total=len(catalog.sources),
            sources_included=len(catalog.included_sources()),
        )
    except Exception as exc:
        log.error("catalog_load_failed", error=str(exc)[:400])

    # Sesión 13 — compila una vez el grafo multi-agente, con el checkpointer
    # sobre el Postgres del proyecto. Si algo falla (p. ej. Postgres caído) el
    # servicio sigue sirviendo el resto y el endpoint del grafo responde 503.
    async with AsyncExitStack() as stack:
        try:
            from app.dependencies import (
                get_async_openai_client,
                get_graph_activity,
                get_llm_wrapper,
                make_budget_search_backend,
                make_task_hours_estimator,
            )
            from app.generation.agentic.estimation_graph.build import build_graph
            from app.generation.agentic.estimation_graph.checkpointer import open_checkpointer
            from app.generation.rag.task_hours import distance_weighted_consensus

            _app.state.graph_activity = get_graph_activity()
            checkpointer = await stack.enter_async_context(open_checkpointer())
            task_hours_estimator = make_task_hours_estimator()
            recovery_backend = make_budget_search_backend(
                top_k=settings.agent_search_top_k,
                distance_threshold=settings.agent_search_distance_threshold,
            )
            if task_hours_estimator is None or recovery_backend is None:
                log.warning("graph.disabled", reason="no_embeddings_configured")
            else:
                _app.state.graph = build_graph(
                    llm_wrapper=get_llm_wrapper(),
                    task_hours_estimator=task_hours_estimator,
                    recovery_backend=recovery_backend,
                    consensus_fn=distance_weighted_consensus,
                    openai_client=get_async_openai_client(),
                    checkpointer=checkpointer,
                )
                log.info("graph_ready")

            # Sesión 14 — el flujo supervisor comparte el MISMO checkpointer (y
            # sus tablas) que el grafo de S13, con un namespace de thread propio.
            # Un fallo aquí no tumba el grafo de S13: se degrada a 503 solo el
            # endpoint /supervisor.
            try:
                from app.dependencies import build_supervisor_estimation_graph

                _app.state.supervisor_graph = build_supervisor_estimation_graph(checkpointer)
                if _app.state.supervisor_graph is not None:
                    log.info("supervisor_graph_ready")
                else:
                    log.warning(
                        "supervisor_graph.disabled",
                        reason="no_embeddings_configured",
                    )
            except Exception as exc:
                log.error(
                    "supervisor_graph.startup_failed",
                    error_type=type(exc).__name__,
                    error=str(exc)[:300],
                )
                _app.state.supervisor_graph = None
        except Exception as exc:
            log.error(
                "graph.startup_failed",
                error_type=type(exc).__name__,
                error=str(exc)[:300],
            )
            _app.state.graph = None

        yield

    log.info("application_shutdown")


app = FastAPI(
    title=APP_NAME,
    description=(
        "API que recibe la transcripción de una reunión y devuelve una "
        "estimación de software generada por un LLM mediante arquitectura CAG "
        "(contexto estático inyectado en el prompt)."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# Observabilidad (Logfire). Debe ir aquí y no en el lifespan: `instrument_fastapi`
# parchea la pila de middlewares, que Starlette construye con el primer evento
# ASGI (el propio lifespan). Instrumentar después deja las peticiones sin span raíz.
try:
    from app.generation.agentic.estimation_graph.observability import configure_logfire

    configure_logfire(app)
except Exception as exc:
    structlog.get_logger().warning("logfire.setup_failed", error=str(exc)[:200])


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Propaga un `request_id` correlacionable y emite las métricas de la petición."""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    # `state` permite que cualquier capa (p. ej. el orquestador RAG) lea el id
    # sin depender del contextvars de structlog.
    request.state.request_id = request_id
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    metrics_token = begin_request()
    try:
        response = await call_next(request)
    finally:
        metrics = end_request(metrics_token)
        structlog.contextvars.clear_contextvars()
    response.headers["X-Request-ID"] = request_id
    # Sesión 16 — métricas por petición para el dashboard de producción. Las
    # sondas (/health, /health/ready) se excluyen: se llaman cada 30 s y
    # contaminarían todos los percentiles de latencia; /docs tampoco es tráfico.
    if request.url.path not in _METRICS_EXEMPT_PATHS:
        log.info(
            "request_completed",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            **metrics.as_dict(),
        )
    return response


# Sesión 16 — paths cuyas peticiones nunca emiten `request_completed` (ver el
# middleware de arriba). No añadas aquí un endpoint de negocio: si no emite
# métricas, el dashboard lo pierde.
_METRICS_EXEMPT_PATHS = frozenset({"/health", "/health/ready", "/docs", "/redoc", "/openapi.json"})


# Sesión 15 — token de servicio (capa 1). Se registra DESPUÉS del
# request_context para que los 401 también lleguen con X-Request-ID y dentro
# de la pila que Logfire instrumenta (el comentario de `configure_logfire`
# arriba explica por qué el orden de los middlewares importa).
app.middleware("http")(verify_service_token)

app.include_router(estimations.router, prefix="/api/v1", tags=["estimations"])
app.include_router(sessions.router, prefix="/api/v1")
app.include_router(ingestion.router, prefix="/api/v1")
app.include_router(embeddings_router, prefix="/api/v1")
app.include_router(search.router, prefix="/api/v1")
app.include_router(config_router.router, prefix="/api/v1")
# Sesión 9 — RAG end-to-end.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_handler)
app.include_router(retrieval.router, prefix="/api/v1")
app.include_router(retrieval_multi_source.router, prefix="/api/v1")
app.include_router(rag_estimation.router, prefix="/api/v1")
app.include_router(estimate_tasks.router, prefix="/api/v1")
# Sesión 11 (directo) — expansión incremental del corpus.
app.include_router(corpus_index.router, prefix="/api/v1")
# Sesión 12 — capa agéntica de estimación.
app.include_router(agent_estimation.router, prefix="/api/v1")
# Sesión 13 — el flujo de estimación como grafo LangGraph.
app.include_router(graph_estimation.router, prefix="/api/v1")
app.include_router(supervisor_estimation.router, prefix="/api/v1")
# Sesión 15 — sondas de salud: liveness (aquí) y readiness (health_router).
app.include_router(health_router)


@app.get("/health", tags=["health"], summary="Liveness: ¿está vivo el proceso?")
def health() -> dict[str, str]:
    # Liveness puro: no toca DB, Redis ni LLM (el healthcheck corre cada 30 s,
    # 2.880 veces al día). La antigua fuga de información (provider/model) se
    # elimina: un probe no debe revelar la configuración del despliegue.
    return {
        "status": "ok",
        "service": APP_NAME,
        "env": settings.app_env,
    }
