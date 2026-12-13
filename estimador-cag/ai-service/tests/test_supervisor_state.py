"""Supervisor state: inherited reducers + keyed, idempotent accumulators."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from app.generation.agentic.estimation_supervisor.state import (
    SupervisorState,
    merge_agent_contributions,
    merge_routing_history,
)


def test_merge_routing_history_is_keyed_by_step() -> None:
    existing = [{"step": 1, "next_agent": "requirements_extractor", "source": "llm"}]
    new = [
        {"step": 1, "next_agent": "requirements_extractor", "source": "fallback"},
        {"step": 2, "next_agent": "budget_searcher", "source": "llm"},
    ]
    merged = merge_routing_history(existing, new)
    assert len(merged) == 2
    assert merged[0]["source"] == "fallback"  # same step merged in place
    assert [row["step"] for row in merged] == [1, 2]


def test_merge_agent_contributions_keys_on_args_digest() -> None:
    existing = [
        {"step": 1, "agent": "budget_searcher", "action": "search_budgets", "args_digest": "a"},
    ]
    new = [
        {"step": 1, "agent": "budget_searcher", "action": "search_budgets", "args_digest": "a"},
        {"step": 1, "agent": "budget_searcher", "action": "search_budgets", "args_digest": "b"},
    ]
    merged = merge_agent_contributions(existing, new)
    # Same digest re-executed on resume → one row; different args → a second row.
    assert [row["args_digest"] for row in merged] == ["a", "b"]


async def _first(_state: SupervisorState) -> dict[str, Any]:
    return {
        "requirements": ["r1"],
        "budget_matches": [
            {"component": "A", "reference_budget_id": "b1", "amount": 10.0, "distance": 0.1}
        ],
        "routing_history": [{"step": 1, "next_agent": "requirements_extractor", "source": "llm"}],
        "agent_contributions": [{"step": 1, "agent": "requirements_extractor", "action": "x"}],
        "errors": ["first error"],
    }


async def _second(_state: SupervisorState) -> dict[str, Any]:
    return {
        "budget_matches": [
            {"component": "B", "reference_budget_id": "b2", "amount": 20.0, "distance": 0.2}
        ],
        "routing_history": [{"step": 2, "next_agent": "budget_searcher", "source": "llm"}],
        "agent_contributions": [{"step": 2, "agent": "budget_searcher", "action": "y"}],
        "errors": ["second error"],
    }


async def test_inherited_reducers_and_new_accumulators_both_work() -> None:
    builder = StateGraph(SupervisorState)
    builder.add_node("first", _first)
    builder.add_node("second", _second)
    builder.add_edge(START, "first")
    builder.add_edge("first", "second")
    builder.add_edge("second", END)
    state = await builder.compile().ainvoke({"transcript": "x"})

    # Inherited operator.add reducer.
    assert [match["component"] for match in state["budget_matches"]] == ["A", "B"]
    assert state["errors"] == ["first error", "second error"]
    # New keyed accumulators.
    assert [row["step"] for row in state["routing_history"]] == [1, 2]
    assert len(state["agent_contributions"]) == 2
    assert state["requirements"] == ["r1"]
