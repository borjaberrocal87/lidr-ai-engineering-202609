"""The hand-built supervisor: the node that decides WHO acts next.

In Session 13 the order was written in ``build.py`` at authoring time; here the
MODEL reads the state and picks the next specialist, and the graph obeys. That —
not the node count, not the naming — is what separates a workflow from an
agentic system.

Built by hand with ``StateGraph`` + ``Command`` rather than ``create_supervisor``,
because every routing decision has to be visible, overridable and logged, and
that means the decision has to be OUR code. The model chooses; three
deterministic brakes decide whether the choice survives:

* **A step budget** (``supervisor_max_steps``): cyclic return edges plus an LLM
  router is exactly how a graph ping-pongs forever.
* **A legality guard** (``_is_legal``): rejects a target whose inputs do not
  exist yet, and re-visits of an agent already dispatched.
* **A deterministic fallback** (``_fallback_next``): the canonical dependency
  ladder, used when the model raises, returns an illegal target or is unavailable.
  The graph terminates correctly even with the LLM router completely broken,
  which is also what keeps the tests network-free.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog
from langgraph.types import Command

from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_graph.observability import span
from app.generation.agentic.estimation_supervisor.privilege import record_model_action
from app.generation.agentic.estimation_supervisor.schemas import SupervisorDecision
from app.generation.agentic.estimation_supervisor.state import SupervisorState

log = structlog.get_logger(__name__)

SupervisorTarget = Literal[
    "requirements_extractor",
    "budget_searcher",
    "estimate_generator",
    "coherence_validator",
    "human_review_gate",
]

SupervisorNode = Callable[[SupervisorState], Awaitable[Command[SupervisorTarget]]]

# The canonical dependency ladder: each agent needs what the previous one
# produces. Used as the fallback route AND as the legality precondition table.
_ORDER: tuple[SupervisorTarget, ...] = (
    "requirements_extractor",
    "budget_searcher",
    "estimate_generator",
    "coherence_validator",
)

_SYSTEM_PROMPT = """\
You are the SUPERVISOR of a software-estimation multi-agent system. You do not do
any estimation work yourself: you read the current state and decide which
specialist acts next.

The specialists and what each one produces:

- requirements_extractor: reads the raw transcript and produces `requirements` and
  `components`. It holds no tools. Needs: the transcript.
- budget_searcher: searches the historical budget corpus and produces
  `budget_matches` (reference hours per component). Needs: `components`.
- estimate_generator: turns references into a consolidated `estimate` in
  engineer-hours. Needs: the budget search to have run.
- coherence_validator: runs guardrails over the estimate and produces
  `validation` plus a confidence signal. Needs: `estimate`.

Rules:
- Choose the ONE agent that can make progress right now, given what the state
  already holds.
- Never choose an agent whose inputs do not exist yet.
- Never re-run an agent whose output is already in the state.
- Choose "finish" once the estimate has been produced AND validated.
- Explain your choice in one line: what the state has, what is missing, why this
  agent.
"""


def _summarise(state: SupervisorState) -> str:
    """The compact, factual digest the router reads.

    Deliberately NOT the raw transcript or a message history. The router needs to
    know what EXISTS, not what it says: pass everything and the context grows
    without bound; pass a summary and whatever is missing does not exist for the
    next decision. This is the explicit choice for a routing decision.
    """

    components = state.get("components") or []
    matches = state.get("budget_matches") or []
    done = [record.get("next_agent") for record in (state.get("routing_history") or [])]

    component_names = ", ".join(str(c.get("name")) for c in components[:6]) or "—"
    grounded = len({match.get("component") for match in matches})
    return "\n".join(
        [
            "Estimation state so far:",
            f"- transcript: {len(state.get('transcript') or '')} characters",
            f"- requirements: {len(state.get('requirements') or [])} extracted",
            f"- components: {len(components)} classified ({component_names})",
            f"- budget_matches: {len(matches)} references covering "
            f"{grounded}/{len(components)} components",
            f"- estimate: {'produced' if state.get('estimate') else 'not produced yet'}",
            f"- validation: {'run' if state.get('validation') else 'not run yet'}",
            f"- agents already dispatched: {', '.join(str(d) for d in done) or 'none'}",
            "",
            "Which agent must act next?",
        ]
    )


def _dispatched(state: SupervisorState) -> set[str]:
    return {
        str(record.get("next_agent"))
        for record in (state.get("routing_history") or [])
        if record.get("next_agent")
    }


def _is_legal(
    target: SupervisorTarget,
    state: SupervisorState,
    dispatched: set[str],
    *,
    budget_hit: bool,
) -> bool:
    if target == "human_review_gate":
        has_estimate = bool(state.get("estimate"))
        has_validation = bool(state.get("validation"))
        return (has_estimate and has_validation) or budget_hit
    if target in dispatched:
        # "Did it act?" is the honest question; "did it produce?" is answered by
        # the validator. Keying on the routing history avoids the infinite loop a
        # search that legitimately finds nothing would cause.
        return False
    if target == "requirements_extractor":
        return bool(state.get("transcript"))
    if target == "budget_searcher":
        return bool(state.get("components"))
    if target == "estimate_generator":
        return "budget_searcher" in dispatched
    if target == "coherence_validator":
        return bool(state.get("estimate"))
    return False


def _fallback_next(state: SupervisorState, dispatched: set[str]) -> SupervisorTarget:
    """The first agent that can make progress, in canonical order; else the gate."""

    for agent in _ORDER:
        if agent not in dispatched and _is_legal(
            agent, state, dispatched, budget_hit=False
        ):
            return agent
    return "human_review_gate"


def make_supervisor(
    llm_wrapper: LLMWrapper,
    *,
    model: str,
    max_tokens: int,
    temperature: float,
    max_steps: int,
) -> SupervisorNode:
    """Build the routing node, with its three deterministic brakes."""

    async def supervisor(state: SupervisorState) -> Command[SupervisorTarget]:
        with span("supervisor: route"):
            started = time.perf_counter()
            step = int(state.get("supervisor_steps") or 0) + 1
            dispatched = _dispatched(state)
            budget_hit = step > max_steps

            target: SupervisorTarget | None = None
            reason = ""
            source = "fallback"

            if not budget_hit:
                try:
                    decision, _meta = await asyncio.to_thread(
                        llm_wrapper.complete_structured,
                        system_prompt=_SYSTEM_PROMPT,
                        user_message=_summarise(state),
                        response_model=SupervisorDecision,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        model_override=model,
                    )
                    chosen = decision.next_agent
                    target = "human_review_gate" if chosen == "finish" else chosen
                    reason = decision.reason or ""
                    source = "llm"
                except Exception as exc:  # noqa: BLE001 — a broken router falls back.
                    log.warning("supervisor.route_failed", error=str(exc)[:200])
                    target = None
                    reason = f"router unavailable: {exc}"

            if budget_hit:
                source = "limit"
                target = "human_review_gate"
                reason = f"step budget exhausted ({max_steps}); finishing"

            if target is None or not _is_legal(
                target, state, dispatched, budget_hit=budget_hit
            ):
                fallback = _fallback_next(state, dispatched)
                reason = f"{reason} | guard -> {fallback}".strip(" |")
                target = fallback
                source = "fallback"

            duration_ms = int((time.perf_counter() - started) * 1000)
            contribution = record_model_action(
                "supervisor",
                "route",
                step=step,
                estimation_id=state.get("estimation_id"),
                model=model,
                summary=f"-> {target} ({source}): {reason}"[:300],
                duration_ms=duration_ms,
            )
            record = {
                "step": step,
                "next_agent": target,
                "reason": reason,
                "source": source,
            }
            log.info(
                "supervisor.route",
                step=step,
                next_agent=target,
                source=source,
                reason=reason[:200],
            )
            update = {
                "supervisor_steps": step,
                "routing_history": [record],
                "agent_contributions": [contribution],
                "node_runs": [{"name": "supervisor", "duration_ms": duration_ms}],
            }
            return Command[SupervisorTarget](goto=target, update=update)

    return supervisor


__all__ = ["SupervisorNode", "SupervisorTarget", "make_supervisor"]
