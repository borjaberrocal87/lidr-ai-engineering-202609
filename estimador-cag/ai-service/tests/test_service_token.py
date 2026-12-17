"""Tests del middleware de token de servicio (Sesión 15).

El middleware lee ``settings.ai_service_token`` en cada petición, así que se
configura por monkeypatch sin tocar el ``.env`` local. La postura es la inversa
de las API keys de S9: token vacío => middleware desactivado.
"""

from __future__ import annotations

from starlette.testclient import TestClient

from app.config import settings

TOKEN = "test-service-token"


def _enable_token(monkeypatch, value: str | None) -> None:
    monkeypatch.setattr(settings, "ai_service_token", value)


def test_health_is_exempt_when_token_set(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, TOKEN)

    response = client.get("/health")

    assert response.status_code == 200


def test_health_ready_is_exempt_when_token_set(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, TOKEN)

    # 503 es aceptable: la sonda está exenta del token; lo que importa es que el
    # middleware no devuelva su 401. Sin dependencias reales la sonda responde
    # 503 "unavailable" en lugar de pedir el token.
    response = client.get("/health/ready")

    assert response.status_code != 401


def test_openapi_is_exempt_when_token_set(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, TOKEN)

    response = client.get("/openapi.json")

    assert response.status_code == 200


def test_missing_token_returns_401(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, TOKEN)

    response = client.get("/api/v1/context")

    assert response.status_code == 401
    assert response.json()["detail"] == "Token de servicio inválido o ausente."


def test_wrong_token_returns_401(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, TOKEN)

    response = client.get("/api/v1/context", headers={"X-Service-Token": "wrong"})

    assert response.status_code == 401


def test_valid_token_passes(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, TOKEN)

    response = client.get("/api/v1/context", headers={"X-Service-Token": TOKEN})

    # /api/v1/context no tiene capa 2 (X-API-Key): un 200 demuestra que el
    # middleware dejó pasar la petición con el token correcto.
    assert response.status_code == 200


def test_empty_token_disables_middleware(client: TestClient, monkeypatch) -> None:
    _enable_token(monkeypatch, None)

    response = client.get("/api/v1/context")

    assert response.status_code == 200
