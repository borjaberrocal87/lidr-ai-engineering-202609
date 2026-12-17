"""Tests de la sonda de readiness ``GET /health/ready`` (Sesión 15).

Las comprobaciones de dependencias se monkeypatchean a nivel de módulo
(``app.api.health._check_vector_db`` / ``_check_redis``) para no necesitar ni
Postgres ni Redis reales en la suite.
"""

from __future__ import annotations

from starlette.testclient import TestClient

import app.api.health as health


def _patch_checks(monkeypatch, *, vector_db: tuple[bool, str], redis: tuple[bool, str]) -> None:
    async def _vector_db() -> tuple[bool, str]:
        return vector_db

    async def _redis() -> tuple[bool, str]:
        return redis

    monkeypatch.setattr(health, "_check_vector_db", _vector_db)
    monkeypatch.setattr(health, "_check_redis", _redis)


def test_ready_when_all_dependencies_are_up(client: TestClient, monkeypatch) -> None:
    _patch_checks(monkeypatch, vector_db=(True, "ok"), redis=(True, "ok"))

    response = client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"vector_db": "ok", "redis": "ok"}


def test_503_when_vector_db_is_down(client: TestClient, monkeypatch) -> None:
    _patch_checks(monkeypatch, vector_db=(False, "ConnectionError"), redis=(True, "ok"))

    response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["vector_db"].startswith("down:")


def test_503_when_redis_is_down(client: TestClient, monkeypatch) -> None:
    _patch_checks(monkeypatch, vector_db=(True, "ok"), redis=(False, "ConnectionError"))

    response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["redis"].startswith("down:")


def test_readiness_does_not_touch_the_llm(client: TestClient, monkeypatch) -> None:
    """La sonda de readiness no debe llamar al LLM: costaría dinero y segundos."""
    _patch_checks(monkeypatch, vector_db=(True, "ok"), redis=(True, "ok"))
    # _forbid_real_llm (conftest) ya bloquea cualquier llamada real: si este
    # test llega a 200 sin disparar el bloqueo, la sonda no ha invocado el LLM.
    response = client.get("/health/ready")

    assert response.status_code == 200
