"""The supervisor flow's shared state — Session 13's state, EXTENDED.

``SupervisorState`` SUBCLASSES ``EstimationState`` rather than redeclaring it.
TypedDict inheritance folds the parent's reducers into the child's channel set,
so ``budget_matches`` / ``errors`` / ``node_runs`` (``operator.add``) and
``task_hours`` (``merge_task_hours``) arrive already correct, along with the
``Component`` / ``BudgetMatch`` shapes and the field vocabulary this flow
reorganises.

Two NEW accumulators carry what this session is about:

* ``routing_history`` — one row per supervisor decision, with the model's reason
  and who actually decided (``llm`` | ``fallback`` | ``limit``). Routing that is
  not in the state is routing nobody can audit.
* ``agent_contributions`` — one row per auditable action: a model call, a tool
  call, or a DENIED tool call (Level 3).

Both use a KEYED reducer rather than ``operator.add``: ``interrupt()``
RE-EXECUTES the interrupted node on resume, so a plain concat trail would grow a
duplicate row on every human pause. Keying by identity makes a re-emitted row
replace rather than append. ``agent_contributions`` also keys on the arguments'
digest because one agent legitimately calls its tool once per component within a
single step.

The keyed reducer is a SAFETY NET, not a licence: the gate still calls
``interrupt()`` before it writes anything (see ``gate.py``). Relying on the
reducer to repair a bad write order would hide the bug instead of fixing it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from typing_extensions import TypedDict

from app.generation.agentic.estimation_graph.state import EstimationState


class AgentContribution(TypedDict, total=False):
    """One auditable action: which agent, which tool, what happened.

    ``outcome`` is ``"ok"`` | ``"denied"`` | ``"error"``. ``tool`` is ``None`` for
    model-only work (the requirements extractor, the supervisor) and for the
    human's decision, so the trail has no holes.
    """

    step: int
    agent: str
    action: str
    tool: str | None
    outcome: str
    summary: str
    args_digest: str | None
    duration_ms: int | None


class RoutingRecord(TypedDict, total=False):
    """One supervisor decision.

    ``source`` records WHO actually decided: ``"llm"`` when the model's choice
    stood, ``"fallback"`` when the legality guard overrode it, ``"limit"`` when
    the step budget forced a finish.
    """

    step: int
    next_agent: str
    reason: str
    source: str


def _keyed_append(
    existing: list[dict[str, Any]] | None,
    new: list[dict[str, Any]] | None,
    *,
    key: Callable[[dict[str, Any]], tuple[Any, ...]],
) -> list[dict[str, Any]]:
    """Append-only accumulator that is IDEMPOTENT under node re-execution.

    Rows keep first-seen insertion order (an audit trail reads chronologically);
    a repeated key merges into the existing row in place instead of appending a
    second one. Same argument as ``merge_task_hours`` in Session 13's live graph.
    """

    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in list(existing or []) + list(new or []):
        item_key = key(item)
        merged[item_key] = {**merged.get(item_key, {}), **item}
    return list(merged.values())


def _contribution_key(contribution: dict[str, Any]) -> tuple[Any, ...]:
    """Identity of an action: step, agent, action AND its arguments' digest."""

    return (
        contribution.get("step"),
        contribution.get("agent"),
        contribution.get("action"),
        contribution.get("args_digest"),
    )


def _routing_key(record: dict[str, Any]) -> tuple[Any, ...]:
    return (record.get("step"),)


def merge_routing_history(
    existing: list[dict[str, Any]] | None,
    new: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Keyed reducer for ``routing_history`` (one row per supervisor step)."""

    return _keyed_append(existing, new, key=_routing_key)


def merge_agent_contributions(
    existing: list[dict[str, Any]] | None,
    new: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Keyed reducer for ``agent_contributions`` (idempotent under resume)."""

    return _keyed_append(existing, new, key=_contribution_key)


class SupervisorState(EstimationState, total=False):
    """Session 14's shared state: Session 13's, extended with routing + audit."""

    supervisor_steps: int

    # Facts written by coherence_validator; the verdict lives in gate.py.
    validation: dict[str, Any] | None
    confidence: float | None
    out_of_range: bool
    grounded_components: int

    routing_history: Annotated[list[RoutingRecord], merge_routing_history]
    agent_contributions: Annotated[list[AgentContribution], merge_agent_contributions]

    human_decision: dict[str, Any] | None

    # Session 14 (LIVE): competition — the two competing proposals, their arithmetic
    # divergence and the synthesized range. All written once by the competitive
    # estimate node (plain last-write-wins); ``divergence`` is a FACT the coherence
    # validator folds into the confidence signal.
    proposals: list[dict[str, Any]]
    divergence: dict[str, Any] | None
    synthesis: dict[str, Any] | None

    # Session 14 (LIVE): sandboxing — ``persist_requested`` is set by the validator
    # when persistence is enabled; it is a gate trigger (an irreversible write must be
    # authorised by a person). ``saved`` is the guarded write's outcome envelope.
    persist_requested: bool
    saved: dict[str, Any] | None


__all__ = [
    "AgentContribution",
    "RoutingRecord",
    "SupervisorState",
    "merge_agent_contributions",
    "merge_routing_history",
]
