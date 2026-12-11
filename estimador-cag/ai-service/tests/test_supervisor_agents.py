"""The four specialised agents: pure updates, injected deps, guarded tools."""

from __future__ import annotations

from typing import Any

from app.generation.agentic.estimation_agent.schemas import SearchBudgetsArgs
from app.generation.agentic.estimation_agent.tools import CONTINGENCY_FACTOR
from app.generation.agentic.estimation_graph.schemas import (
    ComponentClassification,
    ComponentOut,
    RequirementsExtraction,
)
from app.generation.agentic.estimation_supervisor.agents import (
    make_budget_searcher,
    make_coherence_validator,
    make_estimate_generator,
    make_requirements_extractor,
)


class FakeWrapper:
    def complete_structured(self, *, response_model: Any, **_kwargs: Any) -> tuple[Any, dict]:
        if response_model is RequirementsExtraction:
            return RequirementsExtraction(requirements=["orders backend", "audit log"]), {}
        if response_model is ComponentClassification:
            return (
                ComponentClassification(
                    components=[ComponentOut(name="Orders backend", category="backend")]
                ),
                {},
            )
        raise AssertionError(f"unexpected response_model {response_model}")


class FakeBackend:
    def __init__(self, items: list[dict[str, Any]], *, fail: bool = False) -> None:
        self.items = items
        self.fail = fail
        self.queries: list[str] = []

    async def __call__(self, args: SearchBudgetsArgs) -> list[dict[str, Any]]:
        self.queries.append(args.query)
        if self.fail:
            raise RuntimeError("backend down")
        return self.items


async def test_requirements_extractor_makes_two_calls_and_no_tools() -> None:
    node = make_requirements_extractor(FakeWrapper(), model="m", max_tokens=10, temperature=0.0)
    update = await node({"transcript": "a transcript", "estimation_id": "e", "supervisor_steps": 1})

    assert update["requirements"] == ["orders backend", "audit log"]
    assert update["components"] == [{"name": "Orders backend", "category": "backend"}]
    assert len(update["agent_contributions"]) == 2
    assert all(row["tool"] is None for row in update["agent_contributions"])
    assert update["node_runs"][0]["name"] == "requirements_extractor"


async def test_budget_searcher_calls_the_tool_once_per_component() -> None:
    backend = FakeBackend([{"estimated_hours": 120.0, "budget_id": "B1", "distance": 0.2}])
    node = make_budget_searcher(backend)
    update = await node(
        {
            "components": [
                {"name": "Orders", "category": "backend"},
                {"name": "Audit", "category": "backend"},
            ],
            "supervisor_steps": 2,
            "estimation_id": "e",
        }
    )

    assert backend.queries == ["Orders (backend)", "Audit (backend)"]
    assert len(update["budget_matches"]) == 2
    assert {row["outcome"] for row in update["agent_contributions"]} == {"ok"}


async def test_budget_searcher_soft_failure_goes_to_errors() -> None:
    backend = FakeBackend([], fail=True)
    node = make_budget_searcher(backend)
    update = await node(
        {
            "components": [{"name": "Orders", "category": "backend"}],
            "supervisor_steps": 2,
        }
    )

    assert update["budget_matches"] == []
    assert update["errors"] and "backend down" in update["errors"][0]


async def test_estimate_generator_is_deterministic() -> None:
    node = make_estimate_generator()
    state = {
        "components": [{"name": "Orders", "category": "backend"}],
        "budget_matches": [
            {"component": "Orders", "reference_budget_id": "B1", "amount": 100.0, "distance": 0.1},
            {"component": "Orders", "reference_budget_id": "B2", "amount": 200.0, "distance": 0.2},
        ],
        "supervisor_steps": 3,
    }
    first = await node(state)
    second = await node(state)

    assert first["estimate"] == second["estimate"]
    expected = round(150.0 * (1 + CONTINGENCY_FACTOR), 1)
    assert first["estimate"]["total_hours"] == expected
    assert first["estimate"]["components"][0]["unbudgeted"] is False


async def test_estimate_generator_marks_unbudgeted_at_zero_hours() -> None:
    node = make_estimate_generator()
    update = await node(
        {
            "components": [{"name": "Orders", "category": "backend"}],
            "budget_matches": [],
            "supervisor_steps": 3,
        }
    )

    component = update["estimate"]["components"][0]
    assert component["unbudgeted"] is True
    assert component["estimated_hours"] == 0.0
    assert update["estimate"]["total_hours"] == 0.0


async def test_coherence_validator_writes_facts_not_verdict() -> None:
    node = make_coherence_validator()
    update = await node(
        {
            "estimate": {
                "components": [
                    {
                        "name": "Orders",
                        "estimated_hours": 120.0,
                        "unbudgeted": False,
                    },
                    {
                        "name": "Actuarial",
                        "estimated_hours": 0.0,
                        "unbudgeted": True,
                    },
                ],
                "total_hours": 120.0,
            },
            "budget_matches": [
                {
                    "component": "Orders",
                    "reference_budget_id": "B1",
                    "amount": 100.0,
                    "distance": 0.1,
                }
            ],
            "components": [{"name": "Orders"}, {"name": "Actuarial"}],
            "supervisor_steps": 4,
        }
    )

    assert update["grounded_components"] == 1
    assert update["out_of_range"] is False
    assert update["confidence"] == 0.4  # 1/2 grounded minus one issue penalty
    assert "status" not in update  # the gate owns the verdict


async def test_coherence_validator_flags_out_of_range() -> None:
    node = make_coherence_validator()
    update = await node(
        {
            "estimate": {
                "components": [{"name": "Orders", "estimated_hours": 1000.0, "unbudgeted": False}],
                "total_hours": 1000.0,
            },
            "budget_matches": [
                {
                    "component": "Orders",
                    "reference_budget_id": "B1",
                    "amount": 100.0,
                    "distance": 0.1,
                }
            ],
            "components": [{"name": "Orders"}],
            "supervisor_steps": 4,
        }
    )

    assert update["out_of_range"] is True
