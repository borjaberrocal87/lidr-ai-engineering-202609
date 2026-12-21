"""Tests de la instrumentación por petición (Sesión 16): acumulador y evento.

Todo determinista — sin LLM. ``record_llm_call`` es no-op fuera de una petición
por diseño, así que la suite no depende de credenciales ni de la red.
"""

from __future__ import annotations

import asyncio

import pytest
from starlette.testclient import TestClient
from structlog.testing import capture_logs

from app.foundation.observability.metrics import (
    RequestMetrics,
    begin_request,
    end_request,
    record_llm_call,
)


def test_accumulator_sums_tokens_and_rounds_cost() -> None:
    metrics = RequestMetrics()
    metrics.add(tokens_in=10, tokens_out=20, cost_usd=0.0001234567)
    metrics.add(tokens_in=5, tokens_out=5, cost_usd=0.001)

    assert metrics.llm_calls == 2
    assert metrics.prompt_tokens == 15
    assert metrics.completion_tokens == 25
    as_dict = metrics.as_dict()
    assert as_dict["total_tokens"] == 40
    assert as_dict["cost_usd"] == pytest.approx(0.001123, abs=1e-9)


def test_record_llm_call_is_noop_outside_request() -> None:
    # Fuera de un begin_request() no debe lanzar ni acumular nada.
    record_llm_call(tokens_in=10, tokens_out=20, cost_usd=0.001)

    assert end_request(begin_request()).llm_calls == 0


def test_to_thread_mutation_is_visible() -> None:
    # `asyncio.to_thread` copia el contexto: rebinding un ContextVar dentro del
    # hilo sería invisible, pero mutar el objeto al que apunta sí se ve. Este
    # test fija la razón de ser del objeto mutable.
    token = begin_request()
    asyncio.run(asyncio.to_thread(record_llm_call, tokens_in=10, tokens_out=20, cost_usd=0.001))

    metrics = end_request(token)
    assert metrics.llm_calls == 1
    assert metrics.prompt_tokens == 10
    assert metrics.completion_tokens == 20


def test_request_completed_is_emitted_for_api(client: TestClient) -> None:
    with capture_logs() as logs:
        response = client.get("/api/v1/context")

    events = [e for e in logs if e.get("event") == "request_completed"]
    assert len(events) == 1
    event = events[0]
    assert event["status"] == 200
    assert event["method"] == "GET"
    assert event["path"] == "/api/v1/context"
    assert event["latency_ms"] >= 0
    assert event["request_id"] == response.headers["x-request-id"]
    # /api/v1/context no llama al LLM: el acumulador debe estar vacío.
    assert event["llm_calls"] == 0
    assert event["cost_usd"] == 0


def test_health_is_not_emitted(client: TestClient) -> None:
    with capture_logs() as logs:
        client.get("/health")

    assert not any(e.get("event") == "request_completed" for e in logs)


def test_health_ready_is_not_emitted(client: TestClient) -> None:
    with capture_logs() as logs:
        client.get("/health/ready")

    assert not any(e.get("event") == "request_completed" for e in logs)
