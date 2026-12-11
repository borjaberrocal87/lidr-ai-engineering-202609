"""The supervisor graph end to end: happy path, pause + resume, isolation."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.generation.agentic.estimation_agent.schemas import SearchBudgetsArgs
from app.generation.agentic.estimation_agent.tools import CONTINGENCY_FACTOR
from app.generation.agentic.estimation_graph.schemas import (
    ComponentClassification,
    ComponentOut,
    RequirementsExtraction,
)
from app.generation.agentic.estimation_supervisor.build import build_supervisor_graph
from app.generation.agentic.estimation_supervisor.schemas import SupervisorDecision


class FakeWrapper:
    def __init__(self, *, broken_router: bool = False) -> None:
        self.broken_router = broken_router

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
            if self.broken_router:
                raise RuntimeError("router exploded")
            # Always ask to finish; the legality guard drives the canonical ladder
            # until the estimate and validation actually exist.
            return SupervisorDecision(next_agent="finish", reason="scripted"), {}
        raise AssertionError(f"unexpected response_model {response_model}")


class FakeBackend:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items

    async def __call__(self, _args: SearchBudgetsArgs) -> list[dict[str, Any]]:
        return self.items


def _graph(items: list[dict[str, Any]], *, broken_router: bool = False) -> Any:
    return build_supervisor_graph(
        llm_wrapper=FakeWrapper(broken_router=broken_router),
        backend=FakeBackend(items),
        checkpointer=MemorySaver(),
        max_steps=12,
    )


def _config(estimation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"s14:{estimation_id}"}}


async def test_happy_path_runs_to_end_without_pausing() -> None:
    graph = _graph([{"estimated_hours": 100.0, "budget_id": "B1", "distance": 0.1}])
    config = _config("happy")
    await graph.ainvoke({"transcript": "auth backend project", "estimation_id": "happy"}, config)
    snapshot = await graph.aget_state(config)

    assert not (getattr(snapshot, "interrupts", ()) or ())
    values = snapshot.values
    assert values["status"] == "validated"
    assert values["confidence"] == 1.0
    assert values["estimate"]["total_hours"] == round(100.0 * (1 + CONTINGENCY_FACTOR), 1)
    # routing_history ends at the gate and the audit trail spans every agent.
    assert values["routing_history"][-1]["next_agent"] == "human_review_gate"
    agents = {row["agent"] for row in values["agent_contributions"]}
    assert {
        "requirements_extractor",
        "budget_searcher",
        "estimate_generator",
        "coherence_validator",
    } <= agents


async def test_edge_case_pauses_and_resumes_with_the_decision() -> None:
    graph = _graph([])  # no precedent → unbudgeted → low confidence
    config = _config("edge")
    await graph.ainvoke({"transcript": "actuarial engine project", "estimation_id": "edge"}, config)
    paused = await graph.aget_state(config)

    assert paused.interrupts
    assert paused.values["confidence"] == 0.0

    await graph.ainvoke(Command(resume={"decision": "approve"}), config)
    finished = await graph.aget_state(config)

    assert not (getattr(finished, "interrupts", ()) or ())
    assert finished.values["status"] == "validated"
    assert finished.values["human_decision"]["decision"] == "approve"


async def test_threads_are_isolated() -> None:
    graph = _graph([{"estimated_hours": 50.0, "budget_id": "B1", "distance": 0.1}])
    for estimation_id in ("a", "b"):
        await graph.ainvoke(
            {"transcript": "auth backend", "estimation_id": estimation_id},
            _config(estimation_id),
        )

    a = await graph.aget_state(_config("a"))
    b = await graph.aget_state(_config("b"))
    assert a.values["estimation_id"] == "a"
    assert b.values["estimation_id"] == "b"
    assert len(a.values["routing_history"]) == len(b.values["routing_history"])


async def test_a_broken_router_still_reaches_the_end() -> None:
    graph = _graph(
        [{"estimated_hours": 80.0, "budget_id": "B1", "distance": 0.1}],
        broken_router=True,
    )
    config = _config("broken")
    await graph.ainvoke({"transcript": "auth backend", "estimation_id": "broken"}, config)
    snapshot = await graph.aget_state(config)

    assert snapshot.values["status"] == "validated"
    assert all(row["source"] == "fallback" for row in snapshot.values["routing_history"])
