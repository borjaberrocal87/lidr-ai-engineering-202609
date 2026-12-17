"""Readiness del servicio IA (Sesión 15).

Dos sondas que responden a dos preguntas distintas, y la diferencia es la clave:

- ``GET /health`` (en ``app/main.py``) — **liveness**. "¿El proceso está vivo?"
  No toca nada: ni base de datos, ni Redis, ni mucho menos el LLM. Es lo que el
  healthcheck de Docker y el ``depends_on: service_healthy`` llaman cada 30 s,
  así que cualquier cosa que hiciera se facturaría 2.880 veces al día.

- ``GET /health/ready`` (aquí) — **readiness**. "¿Puede este proceso atender una
  petición?" Comprueba las dependencias sin las que el servicio no funciona — la
  base vectorial y Redis — y responde **503** cuando una está caída, para que un
  orquestador saque la instancia de rotación en vez de enrutar tráfico hacia un
  fallo garantizado.

Ninguna de las dos llama al LLM: una llamada al modelo cuesta dinero y tarda
segundos; una sonda que lo hiciera convertiría un proveedor con rate-limit en un
apagón autoinfligido. La accesibilidad del proveedor es cosa de los endpoints de
estimación, que ya la exponen como su propio 503.

Ambas rutas están exentas del middleware ``X-Service-Token`` (ver
``app/api/security.py``): un healthcheck de contenedor o una sonda de plataforma
no pueden portar un secreto.
"""

from __future__ import annotations

import asyncio

import redis
import structlog
from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.config import settings

log = structlog.get_logger()

router = APIRouter(tags=["health"])

# Una sonda debe fallar rápido. Si una dependencia no responde en este tiempo
# está caída *a efectos prácticos*, haga lo que haga por dentro.
PROBE_TIMEOUT_SECONDS = 2.0


async def _check_vector_db() -> tuple[bool, str]:
    """``SELECT 1`` contra la base vectorial: el viaje de ida y vuelta más barato
    que sigue demostrando que el pool puede entregar una conexión que funciona."""
    try:
        from app.foundation.persistence.database import get_async_session_factory

        factory = get_async_session_factory()
        async with factory() as session:
            await asyncio.wait_for(
                session.execute(text("SELECT 1")), timeout=PROBE_TIMEOUT_SECONDS
            )
        return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


async def _check_redis() -> tuple[bool, str]:
    """``PING`` contra Redis. Degrada de forma elegante en el resto del servicio,
    pero un despliegue sin él pierde cachés, overrides de runtime y actividad de
    grafo: no está "listo" aunque responda."""
    try:
        client = redis.from_url(
            settings.redis_url,
            socket_connect_timeout=PROBE_TIMEOUT_SECONDS,
            socket_timeout=PROBE_TIMEOUT_SECONDS,
        )
        await asyncio.wait_for(
            asyncio.to_thread(client.ping), timeout=PROBE_TIMEOUT_SECONDS
        )
        return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


@router.get("/health/ready")
async def readiness(response: Response) -> dict[str, object]:
    """Comprueba vector-db y Redis; 503 si alguna dependencia está caída.

    No llama al LLM y no filtra el token de servicio: el nombre de la dependencia
    es todo lo que expone.
    """
    vector_db_ok, vector_db_reason = await _check_vector_db()
    redis_ok, redis_reason = await _check_redis()

    checks = {
        "vector_db": vector_db_reason if vector_db_ok else f"down: {vector_db_reason}",
        "redis": redis_reason if redis_ok else f"down: {redis_reason}",
    }

    if not vector_db_ok or not redis_ok:
        log.warning("readiness.unavailable", **checks)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", "checks": checks}

    return {"status": "ready", "checks": checks}
