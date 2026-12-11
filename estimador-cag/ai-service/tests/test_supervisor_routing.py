"""Supervisor routing: model choice vs the three deterministic brakes."""

from __future__ import annotations

from typing import Any

from app.generation.agentic.estimation_supervisor.schemas import SupervisorDecision
from app.generation.agentic.estimation_supervisor.supervisor import make_supervisor


class RouterWrapper:
    def __init__(self, next_agent: str = "finish", *, fail: bool = False) -> None:
        self.next_agent = next_agent
        self.fail = fail
        self.calls = 0

    def complete_structured(self, *, response_model: Any, **_kwargs: Any) -> tuple[Any, dict]:
        assert response_model is SupervisorDecision
        self.calls += 1
        if self.fail:
            raise RuntimeError("router exploded")
        return SupervisorDecision(next_agent=self.next_agent, reason="scripted"), {}


def _supervisor(next_agent: str = "finish", *, fail: bool = False, max_steps: int = 12):
    wrapper = RouterWrapper(next_agent, fail=fail)
    node = make_supervisor(wrapper, model="m", max_tokens=8, temperature=0.0, max_steps=max_steps)
    return node, wrapper


def _recorded(cmd: Any) -> dict[str, Any]:
    return cmd.update["routing_history"][0]


async def test_legal_model_choice_stands() -> None:
    node, _ = _supervisor("budget_searcher")
    cmd = await node(
        {
            "transcript": "t",
            "components": [{"name": "A", "category": "backend"}],
            "routing_history": [
                {"step": 1, "next_agent": "requirements_extractor", "source": "llm"}
            ],
            "supervisor_steps": 1,
        }
    )

    assert cmd.goto == "budget_searcher"
    assert _recorded(cmd)["source"] == "llm"


async def test_illegal_choice_falls_back_to_the_canonical_ladder() -> None:
    node, _ = _supervisor("coherence_validator")
    cmd = await node({"transcript": "t", "supervisor_steps": 0})

    # Nothing extracted yet → requirements is the only legal progress.
    assert cmd.goto == "requirements_extractor"
    assert _recorded(cmd)["source"] == "fallback"


async def test_re_dispatch_is_illegal_and_falls_back() -> None:
    node, _ = _supervisor("budget_searcher")
    cmd = await node(
        {
            "transcript": "t",
            "components": [{"name": "A", "category": "backend"}],
            "routing_history": [
                {"step": 1, "next_agent": "requirements_extractor", "source": "llm"},
                {"step": 2, "next_agent": "budget_searcher", "source": "llm"},
            ],
            "supervisor_steps": 2,
        }
    )

    assert cmd.goto == "estimate_generator"
    assert _recorded(cmd)["source"] == "fallback"


async def test_finish_is_legal_once_estimate_and_validation_exist() -> None:
    node, _ = _supervisor("finish")
    cmd = await node(
        {
            "transcript": "t",
            "components": [{"name": "A", "category": "backend"}],
            "estimate": {"total_hours": 10.0},
            "validation": {"ok": True},
            "routing_history": [
                {"step": 1, "next_agent": "requirements_extractor"},
                {"step": 2, "next_agent": "budget_searcher"},
                {"step": 3, "next_agent": "estimate_generator"},
                {"step": 4, "next_agent": "coherence_validator"},
            ],
            "supervisor_steps": 4,
        }
    )

    assert cmd.goto == "human_review_gate"
    assert _recorded(cmd)["source"] == "llm"


async def test_a_broken_router_falls_back_and_never_raises() -> None:
    node, _ = _supervisor("finish", fail=True)
    cmd = await node({"transcript": "t", "supervisor_steps": 0})

    assert cmd.goto == "requirements_extractor"
    assert _recorded(cmd)["source"] == "fallback"


async def test_step_budget_forces_the_gate_without_calling_the_model() -> None:
    node, wrapper = _supervisor("requirements_extractor", max_steps=3)
    cmd = await node({"transcript": "t", "supervisor_steps": 3})

    assert cmd.goto == "human_review_gate"
    assert _recorded(cmd)["source"] == "limit"
    assert wrapper.calls == 0
