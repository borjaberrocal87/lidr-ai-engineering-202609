"""Wire and compile the supervisor graph (Session 14).

The topology is a STAR, which is what a supervisor system should look like when
you draw it — not a line with more boxes::

            START
              │
              ▼
       ┌─▶ supervisor ──Command(goto)──┬──▶ requirements_extractor ──┐
       │                               ├──▶ budget_searcher ─────────┤
       │                               ├──▶ estimate_generator ──────┤
       └──────── static return ────────┼──▶ coherence_validator ─────┘
         edges                         │
                                       └──▶ human_review_gate ──▶ END

* **Dynamic edges** — the five ``supervisor → {4 agents, gate}`` hand-overs. These
  do not exist in the graph definition at all: ``Command(goto=...)`` draws them at
  runtime. That is the point of the session.
* **Static edges** — ``START → supervisor``, the four ``agent → supervisor``
  return edges, and ``human_review_gate → END``. Six in total.

``END`` is reached through exactly one edge, whether the gate paused for a human
or fell straight through. One exit is much easier to reason about than two.
"""

from __future__ import annotations

from typing import Any, cast

from langgraph.graph import END, START, StateGraph

from app.config import get_settings
from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_agent.tools import (
    BudgetSearchBackend,
    ConsensusFn,
)
from app.generation.agentic.estimation_supervisor.agents import (
    make_budget_searcher,
    make_coherence_validator,
    make_competitive_estimate_generator,
    make_estimate_generator,
    make_requirements_extractor,
    persistence_agent,
)
from app.generation.agentic.estimation_supervisor.gate import human_review_gate
from app.generation.agentic.estimation_supervisor.sandbox import verify_tool_grants
from app.generation.agentic.estimation_supervisor.state import SupervisorState
from app.generation.agentic.estimation_supervisor.supervisor import make_supervisor


def build_supervisor_graph(
    *,
    llm_wrapper: LLMWrapper,
    backend: BudgetSearchBackend,
    checkpointer: Any | None = None,
    max_steps: int | None = None,
    consensus_fn: ConsensusFn | None = None,
    competitive: bool = False,
    sandboxed: bool = False,
) -> Any:
    """Build and compile the supervisor graph.

    ``checkpointer`` persists state per ``thread_id`` (an ``AsyncPostgresSaver`` in
    the app, a ``MemorySaver`` in tests). It is REQUIRED for the human gate to
    resume: a ``None`` checkpointer compiles fine but cannot pause and come back.

    Two S14-live variants, both OFF by default so the reference graph is unchanged:

    * ``competitive`` swaps the ``estimate_generator`` node body for the two-estimator
      competition (same node NAME, so the router, the dependency ladder and the
      privilege table are untouched).
    * ``sandboxed`` appends a ``persistence_agent`` after the gate — the one WRITE in
      the system — so ``human_review_gate → persistence_agent → END``. The write is
      guarded and the queued irreversible action is what forces the gate to pause.
    """

    # Fail the startup, not a runtime call, if the grant table is inconsistent.
    verify_tool_grants()

    settings = get_settings()

    agent_nodes = {
        "requirements_extractor": make_requirements_extractor(
            llm_wrapper,
            model=settings.graph_extraction_model,
            max_tokens=settings.graph_extraction_max_tokens,
            temperature=settings.temperature,
        ),
        "budget_searcher": make_budget_searcher(backend),
        "estimate_generator": (
            make_competitive_estimate_generator(
                llm_wrapper,
                model=settings.supervisor_competition_model,
                temperature=settings.temperature,
                max_tokens=settings.supervisor_competition_max_tokens,
            )
            if competitive
            else make_estimate_generator()
        ),
        "coherence_validator": make_coherence_validator(),
    }

    supervisor = make_supervisor(
        llm_wrapper,
        model=settings.supervisor_routing_model,
        max_tokens=512,
        temperature=settings.temperature,
        max_steps=max_steps if max_steps is not None else settings.supervisor_max_steps,
    )

    builder = StateGraph(SupervisorState)
    builder.add_node(
        "supervisor",
        cast(Any, supervisor),
        # Declared EXPLICITLY, not inferred: with `from __future__ import
        # annotations` the Command return hint is a string at runtime and
        # LangGraph's destination inference cannot be relied on.
        destinations=(
            "requirements_extractor",
            "budget_searcher",
            "estimate_generator",
            "coherence_validator",
            "human_review_gate",
        ),
    )
    for name, fn in agent_nodes.items():
        builder.add_node(name, cast(Any, fn))
    builder.add_node("human_review_gate", cast(Any, human_review_gate))

    builder.add_edge(START, "supervisor")
    for name in agent_nodes:
        # Every specialist hands control BACK to the router. These return edges
        # are what make the graph cyclic — and what make the step budget mandatory.
        builder.add_edge(name, "supervisor")

    if sandboxed:
        # The write is a terminal leg AFTER the gate: the human pause authorises it.
        builder.add_node("persistence_agent", cast(Any, persistence_agent))
        builder.add_edge("human_review_gate", "persistence_agent")
        builder.add_edge("persistence_agent", END)
    else:
        builder.add_edge("human_review_gate", END)

    return builder.compile(checkpointer=checkpointer)


__all__ = ["build_supervisor_graph"]
