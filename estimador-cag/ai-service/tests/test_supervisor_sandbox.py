"""Session 14 (live) — agent-level sandboxing (the three containment layers).

Covers: startup grant verification, ``guard_action`` (privilege + tenancy + irreversible),
``execute_guarded`` auditing DENIED and deferred writes, and the end-to-end persistence
leg where the human pause authorises the one irreversible write.
"""

from __future__ import annotations

from typing import Any

import pytest
import structlog
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.config import get_settings
from app.generation.agentic.estimation_agent.schemas import SearchBudgetsArgs
from app.generation.agentic.estimation_graph.schemas import (
    ComponentClassification,
    ComponentOut,
    RequirementsExtraction,
)
from app.generation.agentic.estimation_supervisor import sandbox
from app.generation.agentic.estimation_supervisor.build import build_supervisor_graph
from app.generation.agentic.estimation_supervisor.sandbox import (
    ActionRequest,
    GrantVerificationError,
    ToolRisk,
    execute_guarded,
    guard_action,
    verify_tool_grants,
)
from app.generation.agentic.estimation_supervisor.schemas import SupervisorDecision


class FakeWrapper:
    """Doble del LLMWrapper con un router scripteado que fuerza el camino completo."""

    def complete_structured(self, *, response_model: Any, **_kwargs: Any) -> tuple[Any, dict]:
        if response_model is RequirementsExtraction:
            return RequirementsExtraction(requirements=["authentication backend"]), {}
        if response_model is ComponentClassification:
            return (
                ComponentClassification(
                    components=[ComponentOut(name="Authentication", category="backend")]
                ),
                {},
            )
        if response_model is SupervisorDecision:
            return SupervisorDecision(next_agent="finish", reason="scripted"), {}
        raise AssertionError(f"unexpected response_model {response_model}")


class FakeBackend:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items

    async def __call__(self, _args: SearchBudgetsArgs) -> list[dict[str, Any]]:
        return self.items


# --------------------------------------------------------------------------- #
# Layer 1 — grant verification fails the startup                              #
# --------------------------------------------------------------------------- #
def test_verify_tool_grants_accepts_the_real_table() -> None:
    verify_tool_grants()  # must not raise


def test_verify_tool_grants_rejects_a_tool_with_no_declared_risk(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        sandbox,
        "AGENT_TOOL_GRANTS",
        {"rogue_agent": frozenset({"delete_everything"})},
    )
    with pytest.raises(GrantVerificationError):
        verify_tool_grants()


def test_verify_tool_grants_rejects_an_unknown_tool() -> None:
    with pytest.raises(GrantVerificationError):
        verify_tool_grants(known_tools={"search_budgets"})


# --------------------------------------------------------------------------- #
# Layer 2 — guard_action (privilege + tenancy + irreversibility)              #
# --------------------------------------------------------------------------- #
def _req(
    tool: str = "save_estimate",
    *,
    agent: str = "persistence_agent",
    estimation_id: str = "run-1",
    args: dict[str, Any] | None = None,
) -> ActionRequest:
    return ActionRequest(
        agent=agent,
        tool=tool,
        args=args if args is not None else {"estimation_id": estimation_id, "estimate": {"x": 1}},
        estimation_id=estimation_id,
        step=1,
    )


def test_ungranted_tool_is_denied() -> None:
    decision = guard_action(
        _req(tool="save_estimate", agent="budget_searcher"), {"estimation_id": "run-1"}
    )
    assert decision.allowed is False
    assert "not granted" in decision.reason


def test_estimation_id_mismatch_is_denied() -> None:
    decision = guard_action(_req(estimation_id="run-1"), {"estimation_id": "run-2"})
    assert decision.allowed is False
    assert "does not match" in decision.reason


def test_argument_estimation_id_must_match_too() -> None:
    req = _req(args={"estimation_id": "OTHER", "estimate": {"x": 1}})
    decision = guard_action(req, {"estimation_id": "run-1"})
    assert decision.allowed is False


def test_irreversible_without_human_approval_requires_it() -> None:
    decision = guard_action(_req(), {"estimation_id": "run-1"})
    assert decision.allowed is True
    assert decision.requires_human_approval is True
    assert decision.risk == ToolRisk.IRREVERSIBLE


def test_irreversible_with_human_approval_is_cleared() -> None:
    state = {"estimation_id": "run-1", "human_decision": {"decision": "approve"}}
    decision = guard_action(_req(), state)
    assert decision.allowed is True
    assert decision.requires_human_approval is False


# --------------------------------------------------------------------------- #
# Layer 3 — execute_guarded audits everything, including denials              #
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_execute_guarded_audits_a_denied_write() -> None:
    with structlog.testing.capture_logs() as logs:
        result, contribution = await execute_guarded(
            _req(tool="save_estimate", agent="budget_searcher"), {"estimation_id": "run-1"}
        )
    assert result["ok"] is False
    assert contribution["outcome"] == "denied"
    assert any(entry["event"] == "agent_privilege_denied" for entry in logs)


@pytest.mark.asyncio
async def test_execute_guarded_defers_an_unauthorised_irreversible_write() -> None:
    result, contribution = await execute_guarded(_req(), {"estimation_id": "run-1"})
    assert result["error"] == "awaiting_human_approval"
    assert contribution["outcome"] == "deferred"


@pytest.mark.asyncio
async def test_execute_guarded_writes_through_an_injected_sink_when_authorised() -> None:
    seen: dict[str, Any] = {}

    def sink(estimation_id: str | None, estimate: dict[str, Any]) -> dict[str, Any]:
        seen["id"] = estimation_id
        return {"ok": True}

    state = {"estimation_id": "run-1", "human_decision": {"decision": "approve"}}
    result, contribution = await execute_guarded(_req(), state, sink=sink)
    assert result["ok"] is True
    assert contribution["outcome"] == "ok"
    assert seen["id"] == "run-1"


# --------------------------------------------------------------------------- #
# End-to-end — the sandboxed graph routes the write through the human gate     #
# --------------------------------------------------------------------------- #
@pytest.fixture
def persistence_enabled(monkeypatch: Any):
    monkeypatch.setenv("SUPERVISOR_PERSISTENCE_ENABLED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _sandboxed_graph() -> Any:
    return build_supervisor_graph(
        llm_wrapper=FakeWrapper(),
        backend=FakeBackend([{"estimated_hours": 100.0, "budget_id": "B1", "distance": 0.1}]),
        checkpointer=MemorySaver(),
        max_steps=12,
        sandboxed=True,
    )


@pytest.mark.asyncio
async def test_queued_write_forces_the_gate_and_approval_persists(
    persistence_enabled: None,
) -> None:
    graph = _sandboxed_graph()
    config = {"configurable": {"thread_id": "s14:persist"}}

    await graph.ainvoke({"transcript": "auth backend", "estimation_id": "persist"}, config)
    snapshot = await graph.aget_state(config)

    # A well-grounded estimate would not pause on confidence; the queued irreversible
    # write is what forces the gate.
    assert snapshot.next == ("human_review_gate",)
    reasons = snapshot.interrupts[0].value["reasons"]
    assert any("irreversible save_estimate is queued" in r for r in reasons)

    await graph.ainvoke(Command(resume={"decision": "approve"}), config)
    final = await graph.aget_state(config)
    assert final.next == ()
    assert final.values["saved"]["ok"] is True


@pytest.mark.asyncio
async def test_rejected_estimate_is_never_persisted(persistence_enabled: None) -> None:
    graph = _sandboxed_graph()
    config = {"configurable": {"thread_id": "s14:reject"}}

    await graph.ainvoke({"transcript": "auth backend", "estimation_id": "reject"}, config)
    await graph.ainvoke(Command(resume={"decision": "reject"}), config)

    final = await graph.aget_state(config)
    # The write was DEFERRED (no human approval), so nothing was persisted.
    assert final.values["saved"]["ok"] is False
    assert final.values["saved"]["error"] == "awaiting_human_approval"
