"""Autenticación por API key de los endpoints de la Sesión 9.

Dos secretos independientes para separar superficies: una clave para retrieval
(barato, alta frecuencia) y otra para estimación (caro, baja frecuencia). Si la
clave esperada no está configurada, el endpoint responde 401: no hay modo
"abierto" accidental en producción.
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Header, HTTPException, Request, status
from pydantic import SecretStr
from starlette.responses import JSONResponse, Response

from app.config import reveal_secret, settings


def _check_key(provided: str | None, configured: SecretStr | None, surface: str) -> None:
    expected = reveal_secret(configured)
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"La API key de {surface} no está configurada.",
        )
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"API key de {surface} inválida o ausente.",
        )


async def require_retrieval_key(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    """Exige una API key válida para los endpoints de retrieval."""
    _check_key(x_api_key, settings.retrieval_api_key, "retrieval")


async def require_estimate_key(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    """Exige una API key válida para los endpoints de estimación."""
    _check_key(x_api_key, settings.estimate_api_key, "estimate")


# --- Sesión 15 — token de servicio (capa 1) ----------------------------------
# El backend de negocio se autentica contra el servicio IA con una cabecera
# compartida. Estar en la red interna de compose NO es credencial: si un
# tercer contenedor entra en la red, sin token no llega a ningún endpoint
# (salvo /health y /docs, exentos para que el healthcheck y la documentación
# funcionen). Las API keys de S9 siguen siendo la capa 2 (qué puede hacer).
_SERVICE_TOKEN_EXEMPT_PATHS = frozenset(
    {"/health", "/health/ready", "/docs", "/redoc", "/openapi.json"}
)


async def verify_service_token(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Middleware: exige X-Service-Token en toda la superficie salvo exentos.

    Si AI_SERVICE_TOKEN está vacío el middleware queda desactivado (local y
    tests) — el arranque registra un warning para que no pase inadvertido.
    """
    expected = reveal_secret(settings.ai_service_token)
    if not expected:
        return await call_next(request)
    if request.url.path in _SERVICE_TOKEN_EXEMPT_PATHS:
        return await call_next(request)
    provided = request.headers.get("X-Service-Token")
    if not provided or not secrets.compare_digest(provided, expected):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Token de servicio inválido o ausente."},
        )
    return await call_next(request)
