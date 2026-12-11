"""Human-in-the-loop: pause when the estimate is not trustworthy enough to ship.

Session 13's gates pause UNCONDITIONALLY at fixed points. This one pauses on a
SIGNAL: the graph runs unattended when the numbers are well grounded, and stops
for a person exactly when they are not. A human gate that always fires is a form,
not a control.

The three trigger conditions are the ones the exercise names:

1. confidence below the configured threshold,
2. the estimate falls outside the range its historical references imply,
3. the transcript has essentially no precedent in the budget corpus.

The split of responsibility is deliberate: ``coherence_validator`` writes FACTS
(``confidence``, ``out_of_range``, ``grounded_components``); this module owns the
VERDICT. That is what lets the threshold move via configuration — or a second
trigger be added — without touching the validator.

``review_reasons`` is a PURE function of state: no I/O, no clock, no random draw.
``interrupt()`` re-executes this node on resume, so the pause/no-pause branch MUST
be taken the same way the second time. And as everywhere in this repo,
``interrupt()`` is called FIRST — before any state write — so nothing runs twice
on a resume; the keyed reducer is a safety net, not the mechanism.
"""

from __future__ import annotations

import time
from typing import Any

import structlog
from langgraph.types import interrupt

from app.config import Settings, get_settings
from app.generation.agentic.estimation_graph.observability import span
from app.generation.agentic.estimation_supervisor.state import SupervisorState

log = structlog.get_logger(__name__)


def review_reasons(state: SupervisorState, settings: Settings | None = None) -> list[str]:
    """The trigger conditions that currently hold. Empty list == ship it."""

    settings = settings or get_settings()
    reasons: list[str] = []

    confidence = state.get("confidence")
    if confidence is not None and confidence < settings.supervisor_confidence_threshold:
        reasons.append(
            f"confidence {confidence:.2f} is below the "
            f"{settings.supervisor_confidence_threshold:.2f} threshold"
        )

    if state.get("out_of_range"):
        reasons.append(
            "at least one component falls outside the plausible range implied by "
            "its historical references"
        )

    total = len(state.get("components") or [])
    grounded = state.get("grounded_components") or 0
    if total and (grounded / total) < settings.supervisor_min_grounded_ratio:
        reasons.append(
            f"only {grounded}/{total} components have any precedent in the historical budgets"
        )

    # Trigger 4 (S14 live sandboxing): an irreversible write is queued. Routing it
    # here is deliberate — the same pause that reviews the estimate authorises the
    # no-undo save.
    if state.get("persist_requested"):
        reasons.append(
            "an irreversible save_estimate is queued; the human pause authorises the write"
        )

    return reasons


def needs_human_review(state: SupervisorState, settings: Settings | None = None) -> bool:
    """Whether this estimate must stop for a person."""

    return bool(review_reasons(state, settings))


def _apply_decision(state: SupervisorState, decision: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Fold the human's answer into the estimate. Returns ``(estimate, status)``."""

    estimate = dict(state.get("estimate") or {})
    action = (decision or {}).get("decision") or (decision or {}).get("action") or "approve"

    if action == "reject":
        # The estimate is kept verbatim: a rejected estimate is evidence, and
        # overwriting it would destroy what the reviewer was looking at.
        return estimate, "rejected"

    if action == "adjust":
        overrides = (decision or {}).get("estimate_overrides") or {}
        estimate = {**estimate, **overrides}
        # The merge is shallow, so if the reviewer edited per-component hours the
        # headline total would otherwise contradict them. Rederive it.
        components = estimate.get("components") or []
        if components:
            estimate["total_hours"] = round(
                sum(float(component.get("estimated_hours") or 0) for component in components),
                1,
            )

    return estimate, "validated"


async def human_review_gate(state: SupervisorState) -> dict[str, Any]:
    """Pause for a person when the estimate trips a trigger; otherwise fall through.

    Resume payload::

        {"decision": "approve" | "adjust" | "reject",
         "estimate_overrides": {...},   # only meaningful for "adjust"
         "note": "..."}
    """

    reasons = review_reasons(state)  # pure read — safe above the interrupt

    if not reasons:
        started = time.perf_counter()
        with span("gate: human_review (auto-approved)"):
            validation = state.get("validation") or {}
            status = "validated" if validation.get("ok") else "needs_review"
            log.info("human_review_gate_auto_approved", status=status)
            return {
                "status": status,
                "human_decision": None,
                "node_runs": [
                    {
                        "name": "human_review_gate",
                        "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                    }
                ],
            }

    settings = get_settings()
    payload = {
        "gate": "low_confidence_review",
        "estimation_id": state.get("estimation_id"),
        "reasons": reasons,
        "confidence": state.get("confidence"),
        "threshold": settings.supervisor_confidence_threshold,
        "estimate": state.get("estimate"),
        "validation": state.get("validation"),
    }
    # interrupt() FIRST: on resume this node re-executes from the top, so any
    # write above the interrupt would happen twice.
    decision = interrupt(payload) or {}

    started = time.perf_counter()
    with span("gate: human_review"):
        estimate, status = _apply_decision(state, decision)
        decision_name = decision.get("decision") or decision.get("action") or "approve"
        contribution = {
            "step": int(state.get("supervisor_steps") or 0),
            "agent": "human_reviewer",
            "action": "decide",
            "tool": None,
            "outcome": "ok",
            "summary": f"decision={decision_name}",
            "args_digest": None,
            "duration_ms": None,
        }
        log.info(
            "human_review_gate_resumed",
            decision=decision.get("decision") or decision.get("action"),
            reasons=len(reasons),
        )
        return {
            "estimate": estimate,
            "human_decision": decision,
            "status": status,
            "agent_contributions": [contribution],
            "node_runs": [
                {
                    "name": "human_review_gate",
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            ],
        }


__all__ = [
    "human_review_gate",
    "needs_human_review",
    "review_reasons",
]
