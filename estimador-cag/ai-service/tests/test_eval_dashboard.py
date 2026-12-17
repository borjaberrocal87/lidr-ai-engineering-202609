"""Tests del dashboard de producción (Sesión 16): parsing y agregación.

Deterministas — operan sobre registros JSON de `request_completed`, no sobre el
servicio en vivo. El parser tolerante es justo lo que se fija aquí: un log real
es un cajón de sastre y el dashboard no puede morir por una línea rota.
"""

from __future__ import annotations

import pytest

from eval.dashboard import _row, aggregate, parse_events, percentile


def _event(**overrides) -> dict:
    base = {
        "event": "request_completed",
        "request_id": "abc123",
        "method": "POST",
        "path": "/api/v1/estimate/from-transcript",
        "status": 200,
        "latency_ms": 1200.0,
        "llm_calls": 1,
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "cost_usd": 0.000123,
    }
    base.update(overrides)
    return base


def test_percentile_nearest_rank_single_sample() -> None:
    assert percentile([42.0], 95) == 42.0


def test_percentile_nearest_rank() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]

    assert percentile(values, 95) == 10.0
    assert percentile([1.0, 2.0, 3.0], 50) == 2.0  # mediana


def test_percentile_empty() -> None:
    assert percentile([], 95) is None


def test_row_error_rate_counts_5xx_and_missing_status() -> None:
    events = [
        _event(status=200),
        _event(status=200),
        _event(status=502),
        _event(status=0),
    ]

    row = _row(events)

    assert row["requests"] == 4
    assert row["errors"] == 2
    assert row["error_rate"] == 0.5


def test_row_aggregates_latency_and_cost() -> None:
    events = [
        _event(latency_ms=100.0, cost_usd=0.0001, total_tokens=10),
        _event(latency_ms=300.0, cost_usd=0.0003, total_tokens=30),
    ]

    row = _row(events)

    assert row["latency_mean_ms"] == 200.0
    assert row["cost_total_usd"] == pytest.approx(0.0004)
    assert row["tokens_total"] == 40
    assert row["llm_calls"] == 2


def test_parse_events_is_tolerant_to_mixed_log() -> None:
    lines = [
        'INFO:     172.0.0.1:50000 - "GET /health HTTP/1.1" 200 OK',
        "ai-service  | " + '{"event": "request_completed", "method": "POST", '
        '"path": "/api/v1/estimate/from-transcript", "status": 200, "latency_ms": 1.0, '
        '"cost_usd": 0.0, "llm_calls": 0, "total_tokens": 0}',
        "this is not json at all",
        '{"event": "something_else", "status": 200}',
        '{"event": "request_completed", "method": "GET", "path": "/api/v1/context", '
        '"status": 200, "latency_ms": 2.0, "cost_usd": 0.0, "llm_calls": 0, "total_tokens": 0}',
        "",
        "Traceback (most recent call last):",
        '{"broken json',
    ]

    events = parse_events(lines)

    assert len(events) == 2
    assert {e["method"] for e in events} == {"POST", "GET"}


def test_aggregate_groups_by_endpoint() -> None:
    events = [
        _event(path="/a"),
        _event(path="/a"),
        _event(path="/b", latency_ms=500.0, status=500),
    ]

    summary = aggregate(events)

    assert summary["events"] == 3
    assert summary["global"]["requests"] == 3
    assert summary["global"]["errors"] == 1
    assert set(summary["endpoints"]) == {"POST /a", "POST /b"}
    assert summary["endpoints"]["POST /a"]["requests"] == 2
    assert summary["endpoints"]["POST /b"]["errors"] == 1
