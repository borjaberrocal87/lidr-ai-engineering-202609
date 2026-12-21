"""Tests del golden set de la S16: contrato del loader y lógica de puntuación.

Todo determinista — sin LLM. El harness (`eval/run_eval.py`) llama al modelo de
verdad solo cuando se ejecuta contra el servicio desplegado; aquí se prueba la
vara de medir, no el modelo.
"""

from __future__ import annotations

import pytest

from eval.run_eval import evaluate_case, load_golden_set, summarise


def _estimation_body(**overrides) -> dict:
    base = {
        "total_engineer_days": 50,
        "confidence": "high",
        "modules": [
            {"tasks": [{"grounded": True, "sources": [{"source_id": 1}]}]},
        ],
    }
    base.update(overrides)
    return base


def _case(**overrides) -> dict:
    base = {
        "id": "case-test",
        "difficulty": "easy",
        "transcript": "T" * 100,
        "expected_engineer_days": 50,
        "acceptable_range": [30, 80],
        "expect_abstention": False,
    }
    base.update(overrides)
    return base


def test_golden_set_loads_and_is_valid() -> None:
    cases = load_golden_set()

    assert len(cases) >= 5
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    assert any(c.get("expect_abstention") for c in cases)
    for case in cases:
        assert len(case["transcript"]) >= 100
        if not case.get("expect_abstention"):
            low, high = case["acceptable_range"]
            assert low <= high


def test_loader_rejects_missing_abstention_case(tmp_path) -> None:
    import json

    cases = load_golden_set()
    no_abstention = [c for c in cases if not c.get("expect_abstention")]
    path = tmp_path / "golden_set.json"
    path.write_text(json.dumps(no_abstention))

    with pytest.raises(ValueError, match="abstention"):
        load_golden_set(path)


def test_estimation_within_range_passes() -> None:
    evaluation = evaluate_case(
        _case(), {"status": 200, "body": _estimation_body(), "latency_ms": 1}
    )

    assert evaluation["type"] == "estimation"
    assert evaluation["passed"] is True
    assert evaluation["abs_error"] == 0


def test_estimation_outside_range_fails() -> None:
    evaluation = evaluate_case(
        _case(), {"status": 200, "body": _estimation_body(total_engineer_days=200), "latency_ms": 1}
    )

    assert evaluation["passed"] is False
    assert evaluation["abs_error"] == 150


def test_estimation_without_number_fails() -> None:
    body = _estimation_body(total_engineer_days=None, confidence="insufficient")
    evaluation = evaluate_case(_case(), {"status": 200, "body": body, "latency_ms": 1})

    assert evaluation["passed"] is False
    assert evaluation["abs_error"] is None


def test_abstention_passes_when_system_refuses() -> None:
    case = _case(expect_abstention=True, expected_engineer_days=None, acceptable_range=None)
    body = _estimation_body(total_engineer_days=None, confidence="insufficient")

    evaluation = evaluate_case(case, {"status": 200, "body": body, "latency_ms": 1})

    assert evaluation["type"] == "abstention"
    assert evaluation["passed"] is True


def test_abstention_fails_when_system_invents_a_number() -> None:
    case = _case(expect_abstention=True, expected_engineer_days=None, acceptable_range=None)
    body = _estimation_body(total_engineer_days=40, confidence="medium")

    evaluation = evaluate_case(case, {"status": 200, "body": body, "latency_ms": 1})

    assert evaluation["passed"] is False
    assert evaluation["predicted"] == 40


def test_error_status_is_flagged_not_crashed() -> None:
    evaluation = evaluate_case(
        _case(), {"status": 502, "body": {"detail": "boom"}, "latency_ms": 1}
    )

    assert evaluation["type"] == "error"
    assert evaluation["passed"] is False


def test_citation_validity_detects_ungrounded_line_with_source() -> None:
    body = _estimation_body()
    body["modules"][0]["tasks"].append({"grounded": False, "sources": [{"source_id": 2}]})

    evaluation = evaluate_case(_case(), {"status": 200, "body": body, "latency_ms": 1})

    assert evaluation["citation_validity"] is False


def test_summarise_aggregates_the_four_metrics() -> None:
    evaluations = [
        evaluate_case(_case(), {"status": 200, "body": _estimation_body(), "latency_ms": 10}),
        evaluate_case(
            _case(),
            {"status": 200, "body": _estimation_body(total_engineer_days=70), "latency_ms": 20},
        ),
        evaluate_case(
            _case(expect_abstention=True, expected_engineer_days=None, acceptable_range=None),
            {
                "status": 200,
                "body": _estimation_body(total_engineer_days=None, confidence="insufficient"),
                "latency_ms": 30,
            },
        ),
    ]

    summary = summarise(evaluations)

    assert summary["within_range_rate"] == 1.0
    assert summary["mean_absolute_error"] == pytest.approx(10.0)
    assert summary["abstention_correct"] is True
    assert summary["mean_latency_ms"] == pytest.approx(20.0)
    assert summary["cases_total"] == 3
    assert summary["cases_passed"] == 3
