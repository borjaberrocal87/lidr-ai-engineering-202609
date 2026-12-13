"""Graph wiring: componente (before) y flujo multi-agente con gates."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.generation.agentic.estimation_agent.schemas import (
    AgentModule,
    AgentStructure,
    AgentTask,
    SearchBudgetsArgs,
)
from app.generation.agentic.estimation_graph.build import (
    build_component_graph,
    build_graph,
    fan_out_hours,
    route_after_gate2,
    route_on_status,
)
from app.generation.agentic.estimation_graph.schemas import (
    CommercialProposal,
    ComplexityClassification,
    ComponentClassification,
    ComponentOut,
    ReliabilityReport,
    RequirementsExtraction,
)
from app.generation.rag.schemas import TaskHoursEstimate

REQUIREMENTS = ["orders backend", "mobile app"]


class FakeWrapper:
    def complete_structured(self, *, response_model: Any, **_kwargs: Any) -> tuple[Any, dict]:
        if response_model is RequirementsExtraction:
            return RequirementsExtraction(requirements=list(REQUIREMENTS)), {}
        if response_model is ComplexityClassification:
            return (
                ComplexityClassification(
                    complexity="medium",
                    reformulated_transcript="Clean brief of the project.",
                    reason="A few components.",
                ),
                {},
            )
        if response_model is ReliabilityReport:
            return (
                ReliabilityReport(
                    overall_confidence="high",
                    grounded_task_ratio=0.0,
                    weak_points=["API is grounded only by one analog."],
                    summary="Solid enough to review.",
                ),
                {},
            )
        if response_model is CommercialProposal:
            return (
                CommercialProposal(
                    title="Propuesta",
                    executive_summary="Resumen ejecutivo.",
                    scope=["Backend"],
                    total_engineer_days=3,
                    body_markdown="# Propuesta\n\nContenido.",
                ),
                {},
            )
        return (
            ComponentClassification(
                components=[
                    ComponentOut(name="Orders backend", category="backend"),
                    ComponentOut(name="Mobile app", category="mobile"),
                ]
            ),
            {},
        )


class FakeResponses:
    async def parse(self, **_kwargs: Any) -> Any:
        structure = AgentStructure(
            modules=[
                AgentModule(
                    name="Backend",
                    tasks=[AgentTask(name="API"), AgentTask(name="Database")],
                ),
                AgentModule(name="Mobile", tasks=[AgentTask(name="App")]),
            ],
            confidence="high",
        )
        return SimpleNamespace(output_parsed=structure)


class FakeOpenAI:
    responses = FakeResponses()


async def _backend(args: SearchBudgetsArgs) -> list[dict[str, Any]]:
    if "orders" in args.query.lower():
        return [
            {"budget_id": "B1", "estimated_hours": 100.0, "distance": 0.1},
            {"budget_id": "B2", "estimated_hours": 120.0, "distance": 0.2},
        ]
    return [{"budget_id": "B3", "estimated_hours": 190.0, "distance": 0.3}]


async def _task_hours_estimator(module: str, task: str, _description: str | None) -> Any:
    return TaskHoursEstimate(
        module=module,
        task=task,
        estimated_hours=12,
        reliability=0.9,
        has_match=True,
        grounded=True,
    )


async def _consensus(_neighbors: list[tuple[int, float]]) -> Any:
    raise AssertionError("recovery must not run when every task has a match")


def _component_graph() -> Any:
    return build_component_graph(
        llm_wrapper=FakeWrapper(),
        backend=_backend,
        checkpointer=MemorySaver(),
    )


def _live_graph() -> Any:
    return build_graph(
        llm_wrapper=FakeWrapper(),
        task_hours_estimator=_task_hours_estimator,
        recovery_backend=_backend,
        consensus_fn=_consensus,
        openai_client=FakeOpenAI(),
        checkpointer=MemorySaver(),
        personas_enabled=False,
    )


async def test_component_graph_runs_the_five_nodes_in_order() -> None:
    state = await _component_graph().ainvoke(
        {"transcript": "x" * 120, "estimation_id": "run-1"},
        {"configurable": {"thread_id": "run-1"}},
    )

    assert [run["name"] for run in state["node_runs"]] == [
        "extract_requirements",
        "classify_components",
        "search_budgets",
        "generate_estimate",
        "validate_and_consolidate",
    ]
    assert state["requirements"] == REQUIREMENTS
    assert len(state["budget_matches"]) == 3
    assert state["status"] == "validated"
    assert state["estimate"]["total_hours"] > 0


async def test_component_thread_ids_do_not_share_state() -> None:
    graph = _component_graph()
    first = await graph.ainvoke(
        {"transcript": "x" * 120, "estimation_id": "thread-a"},
        {"configurable": {"thread_id": "thread-a"}},
    )
    second = await graph.ainvoke(
        {"transcript": "y" * 120, "estimation_id": "thread-b"},
        {"configurable": {"thread_id": "thread-b"}},
    )

    assert first["estimation_id"] == "thread-a"
    assert second["estimation_id"] == "thread-b"
    assert len(first["budget_matches"]) == 3
    assert len(second["budget_matches"]) == 3


async def test_live_graph_pauses_at_both_gates_and_completes() -> None:
    graph = _live_graph()
    config = {"configurable": {"thread_id": "run-live"}}

    await graph.ainvoke({"transcript": "x" * 120, "estimation_id": "run-live"}, config)
    snapshot = await graph.aget_state(config)
    assert snapshot.next
    assert snapshot.interrupts
    assert snapshot.interrupts[0].value["gate"] == "structure_review"
    assert snapshot.values["structure"]["modules"][0]["name"] == "Backend"

    await graph.ainvoke(Command(resume={"approved": True}), config)
    snapshot = await graph.aget_state(config)
    assert snapshot.interrupts[0].value["gate"] == "final_review"
    estimate = snapshot.values["estimate"]
    assert estimate["total_engineer_hours"] == 36.0
    assert estimate["total_engineer_days"] == 4
    assert estimate["confidence"] == "high"
    assert len(snapshot.values["task_hours"]) == 3
    assert snapshot.values["analysis_report"]["overall_confidence"] == "high"

    await graph.ainvoke(Command(resume={"validated": True}), config)
    snapshot = await graph.aget_state(config)
    assert not snapshot.next
    assert snapshot.values["status"] == "validated"
    assert snapshot.values.get("proposal") is None
    names = [run["name"] for run in snapshot.values["node_runs"]]
    assert names[0] == "classifier_agent"
    assert names[-1] == "human_gate_analysis"


async def test_live_graph_can_draft_a_proposal_at_gate_two() -> None:
    graph = _live_graph()
    config = {"configurable": {"thread_id": "run-proposal"}}

    await graph.ainvoke({"transcript": "x" * 120, "estimation_id": "run-proposal"}, config)
    await graph.ainvoke(Command(resume={"approved": True}), config)
    await graph.ainvoke(Command(resume={"validated": True, "want_proposal": True}), config)

    snapshot = await graph.aget_state(config)
    assert snapshot.values["proposal"] == "# Propuesta\n\nContenido."
    assert snapshot.values["node_runs"][-1]["name"] == "proposal_agent"


def test_fan_out_hours_sends_one_branch_per_task() -> None:
    sends = fan_out_hours(
        {
            "approved_modules": [
                {"name": "Backend", "tasks": [{"name": "API"}, {"name": "DB"}]},
                {"name": "Mobile", "tasks": [{"name": "App"}]},
            ]
        }
    )
    assert isinstance(sends, list)
    assert [send.arg["task"] for send in sends] == ["API", "DB", "App"]


def test_fan_out_hours_falls_back_to_the_join_without_tasks() -> None:
    assert fan_out_hours({"approved_modules": []}) == "recover_and_handover"


def test_route_after_gate2_only_drafts_a_proposal_when_asked() -> None:
    assert route_after_gate2({"gate2_decision": {"want_proposal": True}}) == "proposal"
    assert route_after_gate2({"gate2_decision": {"want_proposal": False}}) == "end"
    assert route_after_gate2({}) == "end"


def test_route_on_status_branches_on_the_validation_result() -> None:
    assert route_on_status({"status": "needs_review"}) == "needs_review"
    assert route_on_status({"status": "validated"}) == "validated"
    assert route_on_status({}) == "validated"


@pytest.mark.parametrize("setting_value", [True, False])
def test_route_after_gate2_respects_the_proposal_toggle(
    monkeypatch: pytest.MonkeyPatch, setting_value: bool
) -> None:
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "graph_proposal_enabled", setting_value, raising=False)
    expected = "proposal" if setting_value else "end"
    assert route_after_gate2({"gate2_decision": {"want_proposal": True}}) == expected
