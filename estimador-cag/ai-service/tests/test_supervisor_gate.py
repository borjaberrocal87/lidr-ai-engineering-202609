"""Human review gate: the three triggers, the pure verdict, the decision fold."""

from __future__ import annotations

from types import SimpleNamespace

from app.generation.agentic.estimation_supervisor.gate import (
    _apply_decision,
    human_review_gate,
    needs_human_review,
    review_reasons,
)

SETTINGS = SimpleNamespace(
    supervisor_confidence_threshold=0.6,
    supervisor_min_grounded_ratio=0.5,
)


def test_confidence_below_threshold_triggers_review() -> None:
    reasons = review_reasons(
        {"confidence": 0.2, "components": [{"name": "A"}], "grounded_components": 1},
        SETTINGS,
    )
    assert any("confidence" in reason for reason in reasons)


def test_out_of_range_triggers_review() -> None:
    reasons = review_reasons(
        {
            "confidence": 0.9,
            "out_of_range": True,
            "components": [{"name": "A"}],
            "grounded_components": 1,
        },
        SETTINGS,
    )
    assert any("plausible range" in reason for reason in reasons)


def test_low_grounded_ratio_triggers_review() -> None:
    reasons = review_reasons(
        {
            "confidence": 0.9,
            "components": [{"name": "A"}, {"name": "B"}],
            "grounded_components": 0,
        },
        SETTINGS,
    )
    assert any("precedent" in reason for reason in reasons)


def test_a_well_grounded_estimate_has_no_reasons() -> None:
    state = {
        "confidence": 0.95,
        "out_of_range": False,
        "components": [{"name": "A"}, {"name": "B"}],
        "grounded_components": 2,
    }
    assert review_reasons(state, SETTINGS) == []
    assert needs_human_review(state, SETTINGS) is False


def test_apply_approve_keeps_the_estimate() -> None:
    state = {"estimate": {"components": [], "total_hours": 10.0}}
    estimate, status = _apply_decision(state, {"decision": "approve"})
    assert status == "validated"
    assert estimate["total_hours"] == 10.0


def test_apply_adjust_rederives_the_total() -> None:
    state = {
        "estimate": {
            "components": [
                {"name": "A", "estimated_hours": 10.0},
                {"name": "B", "estimated_hours": 20.0},
            ],
            "total_hours": 30.0,
        }
    }
    overrides = {
        "components": [
            {"name": "A", "estimated_hours": 12.0},
            {"name": "B", "estimated_hours": 28.0},
        ]
    }
    estimate, status = _apply_decision(
        state, {"decision": "adjust", "estimate_overrides": overrides}
    )
    assert status == "validated"
    assert estimate["total_hours"] == 40.0


def test_apply_reject_keeps_the_estimate_verbatim() -> None:
    estimate_in = {"components": [{"name": "A", "estimated_hours": 10.0}], "total_hours": 10.0}
    estimate, status = _apply_decision({"estimate": estimate_in}, {"decision": "reject"})
    assert status == "rejected"
    assert estimate == estimate_in


async def test_gate_auto_approves_when_no_trigger_holds() -> None:
    update = await human_review_gate(
        {
            "confidence": 0.95,
            "out_of_range": False,
            "components": [{"name": "A"}],
            "grounded_components": 1,
            "validation": {"ok": True, "issues": []},
        }
    )
    assert update["status"] == "validated"
    assert update["human_decision"] is None
    assert update["node_runs"][0]["name"] == "human_review_gate"


async def test_gate_marks_needs_review_when_validation_failed_but_not_paused() -> None:
    update = await human_review_gate(
        {
            "confidence": 0.95,
            "out_of_range": False,
            "components": [{"name": "A"}],
            "grounded_components": 1,
            "validation": {"ok": False, "issues": ["soft"]},
        }
    )
    assert update["status"] == "needs_review"
