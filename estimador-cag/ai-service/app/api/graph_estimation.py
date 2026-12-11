"""Capa HTTP del grafo de estimación (Sesión 13).

``POST /api/v1/graph/estimate/from-transcript`` — ARRANCA el flujo multi-agente.
Corre hasta el primer gate humano y devuelve un ``GraphRunState``
(``state="paused"`` y ``pending_gate`` con la estructura a revisar).

El mismo ``thread_id`` (``= estimation_id``) vertebra tres verbos más:

* ``POST …/{estimation_id}/resume`` — REANUDA con la decisión humana vía
  ``Command(resume=...)``; 409 si no hay nada pendiente.
* ``GET …/{estimation_id}/state`` — lee el snapshot actual.
* ``POST …/stream`` y ``…/{estimation_id}/resume-stream`` — variante en segundo
  plano con ``astream(stream_mode="updates")``; ``GET …/progress`` devuelve el
  estado más el feed de actividad (panel "ver a los agentes trabajar").
* ``POST …/{estimation_id}/proposal`` — redacta la propuesta comercial bajo
  demanda sobre la estimación ya validada, sin re-ejecutar el grafo.

Transporte fino, misma postura que los routers hermanos: validación en el request
(422), rate limit en el decorador (429), grafo no disponible → 503 y fallo de un
nodo/LLM → 502.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import structlog
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status
from langgraph.types import Command

from app.api.rate_limiting import limiter
from app.config import get_settings
from app.dependencies import get_llm_wrapper
from app.generation.agentic.estimation_graph.activity import (
    GraphActivityLog,
    describe_node,
)
from app.generation.agentic.estimation_graph.agents.personas import persona_for
from app.generation.agentic.estimation_graph.agents.proposal import build_proposal
from app.generation.agentic.estimation_graph.schemas import (
    ActivityEntry,
    GraphEstimateRequest,
    GraphProgress,
    GraphProposalResponse,
    GraphResumeRequest,
    GraphRunState,
    PendingGate,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/graph", tags=["graph"])

# Fallback cuando la app no expuso su feed (p. ej. tests que montan el router suelto).
_DEFAULT_ACTIVITY = GraphActivityLog()


def _require_graph(request: Request) -> Any:
    graph = getattr(request.app.state, "graph", None)
    if graph is None:
        log.error("graph.unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El grafo de estimación no está disponible en este despliegue.",
        )
    return graph


def _activity(request: Request) -> GraphActivityLog:
    return getattr(request.app.state, "graph_activity", None) or _DEFAULT_ACTIVITY


def _run_config(estimation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": estimation_id}}


def _pending_interrupts(snapshot: Any) -> tuple[Any, ...]:
    return tuple(getattr(snapshot, "interrupts", ()) or ())


def _has_pending_gate(snapshot: Any) -> bool:
    """True solo si hay un ``interrupt`` real esperando decisión humana.

    ``next`` NO sirve para esto: mientras un nodo se ejecuta (p. ej. una llamada
    larga a gpt-5), LangGraph deja ``next`` apuntando al nodo en curso y el
    snapshot parece "pausado" aunque no haya ningún gate. Distinguimos por los
    ``interrupts``.
    """
    return bool(_pending_interrupts(snapshot))


def _snapshot_state(snapshot: Any) -> str:
    """``paused`` (gate esperando) · ``running`` (en vuelo) · ``completed``."""
    if _has_pending_gate(snapshot):
        return "paused"
    return "running" if (getattr(snapshot, "next", ()) or ()) else "completed"


def _snapshot_to_state(estimation_id: str, snapshot: Any) -> GraphRunState:
    """Convierte un ``StateSnapshot`` de LangGraph en el ``GraphRunState`` público."""
    values = getattr(snapshot, "values", {}) or {}
    interrupts = _pending_interrupts(snapshot)
    pending_gate = None
    if interrupts:
        gate_value = getattr(interrupts[0], "value", None) or {}
        pending_gate = PendingGate(
            gate=gate_value.get("gate", "unknown"),
            estimation_id=estimation_id,
            payload={
                key: value
                for key, value in gate_value.items()
                if key not in ("gate", "estimation_id")
            },
        )
    return GraphRunState(
        estimation_id=estimation_id,
        state=_snapshot_state(snapshot),
        pending_gate=pending_gate,
        complexity=values.get("complexity"),
        structure=values.get("structure"),
        task_hours=values.get("task_hours") or [],
        estimate=values.get("estimate"),
        analysis_report=values.get("analysis_report"),
        proposal=values.get("proposal"),
        status=values.get("status"),
        errors=values.get("errors") or [],
    )


def _progress_state(state: GraphRunState) -> str:
    """El estado ya viene derivado del snapshot: running / paused / completed."""
    return state.state


async def _stream_graph(
    graph: Any,
    activity: GraphActivityLog,
    graph_input: Any,
    config: dict[str, Any],
    estimation_id: str,
) -> None:
    """Cuerpo del BackgroundTask: conduce el grafo con ``astream`` y registra cada nodo.

    ``stream_mode="updates"`` rinde ``{node_name: update}`` al terminar cada nodo
    (el fan-out rinde una entrada por tarea en paralelo). El stream termina en el
    siguiente gate o al completar.
    """
    try:
        async for chunk in graph.astream(graph_input, config, stream_mode="updates"):
            if not isinstance(chunk, dict):
                continue
            for node_name, update in chunk.items():
                activity.append(estimation_id, describe_node(node_name, update))
    except Exception as exc:
        log.error(
            "graph.stream_failed",
            estimation_id=estimation_id,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        activity.append(
            estimation_id,
            [
                {
                    "node": "error",
                    "label": "Error",
                    "message": f"La ejecución falló: {str(exc)[:200]}",
                }
            ],
        )
    finally:
        activity.touch(estimation_id)


@router.post(
    "/estimate/from-transcript",
    response_model=GraphRunState,
    summary="Arranca el flujo multi-agente y pausa en el primer gate",
)
@limiter.limit("10/minute")
async def estimate_with_graph(
    request: Request,
    payload: GraphEstimateRequest,
) -> GraphRunState:
    """Ejecuta el grafo hasta el gate 1 y devuelve el estado pausado."""
    graph = _require_graph(request)
    estimation_id = payload.estimation_id or str(uuid4())
    config = _run_config(estimation_id)
    _activity(request).reset(estimation_id)
    try:
        await graph.ainvoke(
            {"transcript": payload.transcript, "estimation_id": estimation_id}, config
        )
        snapshot = await graph.aget_state(config)
    except HTTPException:
        raise
    except Exception as exc:
        log.error(
            "graph.start_failed",
            estimation_id=estimation_id,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="El grafo de estimación falló al ejecutarse.",
        ) from exc
    return _snapshot_to_state(estimation_id, snapshot)


@router.post(
    "/estimate/{estimation_id}/resume",
    response_model=GraphRunState,
    summary="Reanuda el flujo con la decisión de un gate humano",
)
@limiter.limit("10/minute")
async def resume_graph(
    request: Request,
    estimation_id: str,
    payload: GraphResumeRequest,
) -> GraphRunState:
    """Reanuda con ``Command(resume=...)``; 409 si no hay un gate pendiente."""
    graph = _require_graph(request)
    config = _run_config(estimation_id)
    try:
        snapshot = await graph.aget_state(config)
        if not _has_pending_gate(snapshot):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La ejecución no tiene ningún gate humano pendiente.",
            )
        await graph.ainvoke(Command(resume=payload.decision), config)
        snapshot = await graph.aget_state(config)
    except HTTPException:
        raise
    except Exception as exc:
        log.error(
            "graph.resume_failed",
            estimation_id=estimation_id,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="El grafo de estimación falló al reanudarse.",
        ) from exc
    return _snapshot_to_state(estimation_id, snapshot)


@router.get(
    "/estimate/{estimation_id}/state",
    response_model=GraphRunState,
    summary="Snapshot actual de una ejecución",
)
async def graph_state(request: Request, estimation_id: str) -> GraphRunState:
    """Lee el snapshot actual (gate pendiente + artefactos)."""
    graph = _require_graph(request)
    try:
        snapshot = await graph.aget_state(_run_config(estimation_id))
    except Exception as exc:
        log.error("graph.state_failed", estimation_id=estimation_id, error=str(exc)[:300])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo leer el estado del grafo.",
        ) from exc
    return _snapshot_to_state(estimation_id, snapshot)


@router.post(
    "/estimate/stream",
    response_model=GraphRunState,
    summary="Arranca el flujo en segundo plano (streaming de actividad)",
)
@limiter.limit("10/minute")
async def estimate_graph_stream(
    request: Request,
    payload: GraphEstimateRequest,
    background_tasks: BackgroundTasks,
) -> GraphRunState:
    """Lanza el grafo como BackgroundTask y devuelve el estado "running"."""
    graph = _require_graph(request)
    estimation_id = payload.estimation_id or str(uuid4())
    config = _run_config(estimation_id)
    activity = _activity(request)
    activity.reset(estimation_id)
    graph_input = {"transcript": payload.transcript, "estimation_id": estimation_id}
    background_tasks.add_task(_stream_graph, graph, activity, graph_input, config, estimation_id)
    log.info("graph.stream_started", estimation_id=estimation_id)
    return GraphRunState(estimation_id=estimation_id, state="running")


@router.post(
    "/estimate/{estimation_id}/resume-stream",
    response_model=GraphRunState,
    summary="Reanuda en segundo plano (streaming de actividad)",
)
@limiter.limit("10/minute")
async def resume_graph_stream(
    request: Request,
    estimation_id: str,
    payload: GraphResumeRequest,
    background_tasks: BackgroundTasks,
) -> GraphRunState:
    """Reanuda con ``Command(resume=...)`` como BackgroundTask."""
    graph = _require_graph(request)
    config = _run_config(estimation_id)
    try:
        snapshot = await graph.aget_state(config)
    except Exception as exc:
        log.error("graph.state_failed", estimation_id=estimation_id, error=str(exc)[:300])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo leer el estado del grafo.",
        ) from exc
    if not _has_pending_gate(snapshot):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La ejecución no tiene ningún gate humano pendiente.",
        )
    activity = _activity(request)
    activity.reset(estimation_id)
    background_tasks.add_task(
        _stream_graph, graph, activity, Command(resume=payload.decision), config, estimation_id
    )
    log.info("graph.resume_stream_started", estimation_id=estimation_id)
    return GraphRunState(estimation_id=estimation_id, state="running")


@router.get(
    "/estimate/{estimation_id}/progress",
    response_model=GraphProgress,
    summary="Estado + feed de actividad de una ejecución en curso",
)
async def graph_progress(request: Request, estimation_id: str) -> GraphProgress:
    """Devuelve el estado actual y las líneas de actividad acumuladas."""
    graph = _require_graph(request)
    try:
        snapshot = await graph.aget_state(_run_config(estimation_id))
    except Exception as exc:
        log.error("graph.progress_failed", estimation_id=estimation_id, error=str(exc)[:300])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo leer el progreso del grafo.",
        ) from exc
    state = _snapshot_to_state(estimation_id, snapshot)
    activity = _activity(request).read(estimation_id)
    return GraphProgress(
        **state.model_dump(exclude={"state"}),
        state=_progress_state(state),  # type: ignore[arg-type]
        activity=[ActivityEntry(**entry) for entry in activity],
    )


@router.post(
    "/estimate/{estimation_id}/proposal",
    response_model=GraphProposalResponse,
    summary="Redacta la propuesta comercial sobre la estimación validada",
)
@limiter.limit("10/minute")
async def graph_proposal(request: Request, estimation_id: str) -> GraphProposalResponse:
    """Genera la propuesta bajo demanda, sin re-ejecutar el grafo."""
    graph = _require_graph(request)
    try:
        snapshot = await graph.aget_state(_run_config(estimation_id))
    except Exception as exc:
        log.error("graph.state_failed", estimation_id=estimation_id, error=str(exc)[:300])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo leer el estado del grafo.",
        ) from exc
    values = getattr(snapshot, "values", {}) or {}
    estimate = values.get("estimate")
    if not estimate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La ejecución no tiene una estimación validada todavía.",
        )
    settings = get_settings()
    persona = persona_for("proposal_agent", enabled=settings.graph_personas_enabled)
    try:
        proposal = await build_proposal(
            get_llm_wrapper(),
            estimate,
            values.get("analysis_report") or {},
            model=settings.graph_proposal_model,
            temperature=settings.temperature,
            max_tokens=settings.graph_proposal_max_tokens,
            persona=persona,
        )
    except Exception as exc:
        log.error(
            "graph.proposal_failed",
            estimation_id=estimation_id,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo redactar la propuesta.",
        ) from exc
    return GraphProposalResponse(estimation_id=estimation_id, **proposal.model_dump())
