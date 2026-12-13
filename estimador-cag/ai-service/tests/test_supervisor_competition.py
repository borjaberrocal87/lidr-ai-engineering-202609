"""Session 14 (live) — the competition pattern.

Covers: the pure divergence arithmetic, the parallel fan-out / fan-in, the synthesizer
producing a RANGE (not an average), and the wiring that folds divergence into the
confidence the human gate reads.
"""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.config import get_settings
from app.generation.agentic.estimation_agent.schemas import SearchBudgetsArgs
from app.generation.agentic.estimation_graph.schemas import (
    ComponentClassification,
    ComponentOut,
    RequirementsExtraction,
)
from app.generation.agentic.estimation_supervisor.agents import _apply_divergence_penalty
from app.generation.agentic.estimation_supervisor.build import build_supervisor_graph
from app.generation.agentic.estimation_supervisor.competition import (
    build_competition_subgraph,
    compute_divergence,
)
from app.generation.agentic.estimation_supervisor.schemas import (
    CompetitionProposal,
    CompetitionSynthesis,
    SupervisorDecision,
)


class CompetitionFakeWrapper:
    """Doble del LLMWrapper que responde al extractor, al router y a la competición."""

    def __init__(self, *, conservative_total: float = 400.0, aggressive_total: float = 100.0):
        self.conservative_total = conservative_total
        self.aggressive_total = aggressive_total

    def complete_structured(self, *, response_model: Any, system_prompt: str = "", **_: Any):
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
        if response_model is CompetitionProposal:
            stance = "conservative" if "RISK-FIRST" in system_prompt else "aggressive"
            total = self.conservative_total if stance == "conservative" else self.aggressive_total
            return (
                CompetitionProposal(
                    stance=stance, total_hours=total, assumptions=[], risks=[], reasoning=""
                ),
                {},
            )
        if response_model is CompetitionSynthesis:
            return (
                CompetitionSynthesis(
                    low=min(self.aggressive_total, self.conservative_total),
                    high=max(self.aggressive_total, self.conservative_total),
                    assumptions=[],
                    open_questions=[],
                    confidence="low",
                    reasoning="",
                ),
                {},
            )
        raise AssertionError(f"unexpected response_model {response_model}")


class FakeBackend:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items

    async def __call__(self, _args: SearchBudgetsArgs) -> list[dict[str, Any]]:
        return self.items


# --------------------------------------------------------------------------- #
# compute_divergence — pure arithmetic, no model                              #
# --------------------------------------------------------------------------- #
def test_divergence_is_pure_arithmetic() -> None:
    proposals = [
        {"stance": "aggressive", "total_hours": 100},
        {"stance": "conservative", "total_hours": 300},
    ]
    d = compute_divergence(proposals)
    assert d["low"] == 100 and d["high"] == 300
    assert d["spread"] == 200
    assert d["ratio"] == pytest.approx(200 / 200)  # spread / midpoint (200)
    assert d["level"] == "high"


def test_divergence_levels_are_thresholded() -> None:
    close = compute_divergence([{"total_hours": 100}, {"total_hours": 110}])
    assert close["level"] == "low"
    mid = compute_divergence([{"total_hours": 100}, {"total_hours": 140}])
    assert mid["level"] == "medium"


def test_divergence_degrades_gracefully_with_fewer_than_two() -> None:
    assert compute_divergence([])["ratio"] == 0.0
    single = compute_divergence([{"total_hours": 80}])
    assert single["low"] == single["high"] == 80
    assert single["ratio"] == 0.0


# --------------------------------------------------------------------------- #
# the subgraph — parallel fan-out, reducer fan-in, synthesizer                 #
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_both_estimators_run_and_accumulate_proposals() -> None:
    graph = build_competition_subgraph(
        CompetitionFakeWrapper(), model="m", temperature=0.0, max_tokens=100
    )

    result = await graph.ainvoke({"brief": "components + references"})

    stances = sorted(p["stance"] for p in result["proposals"])
    assert stances == ["aggressive", "conservative"]  # fan-in kept both


@pytest.mark.asyncio
async def test_synthesizer_returns_a_range_not_an_average() -> None:
    graph = build_competition_subgraph(
        CompetitionFakeWrapper(conservative_total=300, aggressive_total=100),
        model="m",
        temperature=0.0,
        max_tokens=100,
    )

    result = await graph.ainvoke({"brief": "components + references"})

    synthesis = result["synthesis"]
    midpoint = (100 + 300) / 2
    assert synthesis["low"] == 100 and synthesis["high"] == 300
    assert synthesis["low"] != midpoint and synthesis["high"] != midpoint
    assert result["divergence"]["level"] == "high"


def test_subgraph_compiles_with_the_parallel_topology() -> None:
    graph = build_competition_subgraph(
        CompetitionFakeWrapper(), model="m", temperature=0.0, max_tokens=100
    )
    nodes = set(graph.get_graph().nodes)
    assert {"conservative_estimator", "aggressive_estimator", "synthesizer"} <= nodes


# --------------------------------------------------------------------------- #
# divergence -> confidence -> gate                                            #
# --------------------------------------------------------------------------- #
def test_high_divergence_pulls_confidence_down() -> None:
    settings = get_settings()
    base = 0.9
    low_div = _apply_divergence_penalty(base, {"ratio": 0.0})
    high_div = _apply_divergence_penalty(base, {"ratio": 1.0})
    assert low_div == base  # competition off -> untouched
    assert high_div == pytest.approx(base - settings.supervisor_divergence_penalty)
    assert high_div < base


@pytest.mark.asyncio
async def test_competitive_graph_trips_the_gate_on_divergence(monkeypatch: Any) -> None:
    # A divergence penalty of 0.5 turns a fully grounded confidence of 1.0 into 0.5,
    # below the 0.6 threshold — so the pause here is the divergence doing its job.
    monkeypatch.setenv("SUPERVISOR_DIVERGENCE_PENALTY", "0.5")
    get_settings.cache_clear()

    wrapper = CompetitionFakeWrapper(conservative_total=400, aggressive_total=100)
    graph = build_supervisor_graph(
        llm_wrapper=wrapper,
        backend=FakeBackend([{"estimated_hours": 100.0, "budget_id": "B1", "distance": 0.1}]),
        checkpointer=MemorySaver(),
        max_steps=12,
        competitive=True,
    )
    config = {"configurable": {"thread_id": "s14:comp"}}
    await graph.ainvoke({"transcript": "auth backend", "estimation_id": "comp"}, config)
    snapshot = await graph.aget_state(config)

    assert snapshot.next == ("human_review_gate",)
    values = snapshot.values
    assert values["divergence"]["level"] == "high"
    assert values["estimate"]["range"] == {"low": 100, "high": 400}
    assert values["confidence"] < get_settings().supervisor_confidence_threshold
    get_settings.cache_clear()
