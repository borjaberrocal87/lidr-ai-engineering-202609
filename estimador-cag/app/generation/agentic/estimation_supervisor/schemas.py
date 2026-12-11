"""Typed contracts of the supervisor flow (Session 14).

* **Structured LLM output** — ``SupervisorDecision`` is what the supervisor's
  routing call validates with Instructor. ``next_agent`` is a ``Literal`` so the
  model cannot invent a fifth specialist.
* **HTTP contract** — ``SupervisorEstimateRequest`` / ``SupervisorResumeRequest``
  in, ``SupervisorRunState`` out. The business-backend shape is unchanged
  (transcript in, structured estimate + ``status`` out); the only new thing a
  client must understand is that a run may pause at ``awaiting_human_review``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.generation.agentic.estimation_graph.schemas import (
    BudgetMatchView,
    ComponentOut,
    NodeRunRecord,
)

RoutingAgent = Literal[
    "requirements_extractor",
    "budget_searcher",
    "estimate_generator",
    "coherence_validator",
    "finish",
]


# --------------------------------------------------------------------------- #
# Structured LLM output                                                        #
# --------------------------------------------------------------------------- #
class SupervisorDecision(BaseModel):
    """The supervisor's routing choice for the next step."""

    next_agent: RoutingAgent = Field(
        description=(
            "The ONE specialist that can make progress right now, or 'finish' "
            "once the estimate has been produced and validated."
        )
    )
    reason: str = Field(
        default="",
        description="One line: what the state has, what is missing, why this choice.",
    )


# --------------------------------------------------------------------------- #
# Competition pattern (Session 14 LIVE)                                        #
# --------------------------------------------------------------------------- #
CompetitionStance = Literal["conservative", "aggressive"]
SynthesisConfidence = Literal["low", "medium", "high"]


class CompetitionProposal(BaseModel):
    """One estimator's independent total in engineer-hours, plus its reasoning."""

    stance: CompetitionStance = Field(
        description="Which prior this estimator applied: 'conservative' or 'aggressive'."
    )
    total_hours: float = Field(ge=0, description="A single total in engineer-hours.")
    assumptions: list[str] = Field(
        default_factory=list, description="The assumptions the total rests on."
    )
    risks: list[str] = Field(
        default_factory=list,
        description="The risks being priced in (conservative) or accepted (aggressive).",
    )
    reasoning: str = Field(default="", description="One paragraph explaining the total.")


class CompetitionSynthesis(BaseModel):
    """The synthesizer's reconciled range — explicitly NOT an average."""

    low: float = Field(ge=0, description="Low end of the honest uncertainty bracket.")
    high: float = Field(ge=0, description="High end of the honest uncertainty bracket.")
    assumptions: list[str] = Field(
        default_factory=list, description="The few beliefs that most move the number."
    )
    open_questions: list[str] = Field(
        default_factory=list,
        description="Questions whose answers would collapse the range into a point estimate.",
    )
    confidence: SynthesisConfidence = Field(
        description="Confidence in a single number, reflecting the spread."
    )
    reasoning: str = Field(default="", description="One paragraph explaining the bracket.")


# --------------------------------------------------------------------------- #
# HTTP contract                                                                #
# --------------------------------------------------------------------------- #
class SupervisorEstimateRequest(BaseModel):
    """Payload of ``POST /api/v1/supervisor/estimate/from-transcript``."""

    model_config = ConfigDict(extra="forbid")

    transcript: str = Field(min_length=100, max_length=50_000)
    estimation_id: str | None = Field(
        default=None,
        description="Thread id for the checkpointer; a fresh uuid4 is used when omitted.",
    )


class SupervisorResumeRequest(BaseModel):
    """Payload of ``POST .../estimations/{estimation_id}/resume``."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "adjust", "reject"] = Field(
        description="The reviewer's verdict on the paused estimate."
    )
    estimate_overrides: dict[str, Any] | None = Field(
        default=None,
        description="Only meaningful for 'adjust': fields merged onto the estimate.",
    )
    note: str | None = Field(default=None, description="Optional reviewer note.")


class PendingHumanReview(BaseModel):
    """The paused gate's payload, surfaced to the reviewer."""

    gate: str = "low_confidence_review"
    estimation_id: str
    reasons: list[str] = Field(default_factory=list)
    confidence: float | None = None
    threshold: float | None = None
    estimate: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None


class SupervisorRunState(BaseModel):
    """Snapshot of a supervisor run: running, paused for a human, or completed."""

    estimation_id: str
    state: Literal["running", "paused", "completed"]
    status: str | None = None
    pending_review: PendingHumanReview | None = None
    estimate: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    confidence: float | None = None
    requirements: list[str] = Field(default_factory=list)
    components: list[ComponentOut] = Field(default_factory=list)
    budget_matches: list[BudgetMatchView] = Field(default_factory=list)
    routing_history: list[dict[str, Any]] = Field(default_factory=list)
    agent_contributions: list[dict[str, Any]] = Field(default_factory=list)
    human_decision: dict[str, Any] | None = None
    node_runs: list[NodeRunRecord] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    run_text: str = Field(description="Rendered run summary, ready to download.")


__all__ = [
    "CompetitionProposal",
    "CompetitionSynthesis",
    "PendingHumanReview",
    "SupervisorDecision",
    "SupervisorEstimateRequest",
    "SupervisorResumeRequest",
    "SupervisorRunState",
]
