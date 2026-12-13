"""The four specialised agents — pure ``state -> partial update`` functions.

Each one is a reorganisation of the Session 13 pre-exercise nodes (still in
``estimation_graph/nodes.py``), not a rewrite: the prompts and the deterministic
cost model are imported from there. What changed is the SHAPE — five nodes wired
in a fixed line become four agents the supervisor dispatches, each holding
exactly the tools it needs and nothing more:

===========================  ===================================
agent                        tools
===========================  ===================================
``requirements_extractor``   (none — the model only)
``budget_searcher``          ``search_budgets``
``estimate_generator``       ``calculate_estimate``
``coherence_validator``      ``validate_estimate``
===========================  ===================================

Every tool call goes through ``guarded_dispatch``, never the bare dispatcher —
that is what makes the privilege table load-bearing rather than documentation.
Each agent returns the contributions it collected in ``agent_contributions``, so
the audit trail is assembled by the reducer and the agents stay pure.

Every agent is a **factory of closures** receiving its dependencies injected, so
this package never imports ``app.dependencies`` or ``app.generation.rag``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

import structlog

from app.config import get_settings
from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_agent.tools import (
    CONTINGENCY_FACTOR,
    BudgetSearchBackend,
)
from app.generation.agentic.estimation_graph.nodes import (
    _CLASSIFY_SYSTEM_PROMPT,
    _EXTRACT_SYSTEM_PROMPT,
    _references_for,
)
from app.generation.agentic.estimation_graph.observability import span
from app.generation.agentic.estimation_graph.schemas import (
    ComponentClassification,
    EstimateComponent,
    EstimateReport,
    RequirementsExtraction,
)
from app.generation.agentic.estimation_graph.state import BudgetMatch
from app.generation.agentic.estimation_supervisor.competition import (
    build_competition_subgraph,
    compute_divergence,
)
from app.generation.agentic.estimation_supervisor.privilege import (
    guarded_dispatch,
    record_model_action,
)
from app.generation.agentic.estimation_supervisor.sandbox import ActionRequest, execute_guarded
from app.generation.agentic.estimation_supervisor.state import SupervisorState

log = structlog.get_logger(__name__)

NodeFn = Callable[[SupervisorState], Awaitable[dict[str, Any]]]


def _step_of(state: SupervisorState) -> int:
    """The supervisor step that dispatched this agent (the audit trail's x-axis)."""

    return int(state.get("supervisor_steps") or 0)


def _traced_agent(name: str, fn: NodeFn) -> NodeFn:
    """Wrap an agent: one ``agent: <name>`` span + a ``NodeRun`` in the state."""

    @wraps(fn)
    async def wrapper(state: SupervisorState) -> dict[str, Any]:
        with span(f"agent: {name}"):
            started = time.perf_counter()
            update = await fn(state)
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
        update.setdefault("node_runs", []).append({"name": name, "duration_ms": duration_ms})
        return update

    return wrapper


# --------------------------------------------------------------------------- #
# requirements_extractor — NO business tools                                  #
# --------------------------------------------------------------------------- #
def make_requirements_extractor(
    llm_wrapper: LLMWrapper,
    *,
    model: str,
    max_tokens: int,
    temperature: float,
) -> NodeFn:
    """Transcript → requirements → components. TWO structured calls, ZERO tools.

    Absorbs the pre-exercise ``extract_requirements`` and ``classify_components``:
    both are pure reasoning over text with no retrieval, so splitting them across
    two agents would buy coordination overhead and nothing else. Minimum privilege
    is structural here, not a promise: this closure never imports the tool path of
    ``guarded_dispatch``, and ``AGENT_PRIVILEGES["requirements_extractor"]`` is
    the empty set.
    """

    async def requirements_extractor(state: SupervisorState) -> dict[str, Any]:
        step = _step_of(state)
        estimation_id = state.get("estimation_id")

        extract_started = time.perf_counter()
        extraction, _meta = await asyncio.to_thread(
            llm_wrapper.complete_structured,
            system_prompt=_EXTRACT_SYSTEM_PROMPT,
            user_message=state["transcript"],
            response_model=RequirementsExtraction,
            temperature=temperature,
            max_tokens=max_tokens,
            model_override=model,
        )
        requirements = [item.strip() for item in extraction.requirements if item.strip()]
        contributions = [
            record_model_action(
                "requirements_extractor",
                "extract_requirements",
                step=step,
                estimation_id=estimation_id,
                model=model,
                summary=f"{len(requirements)} requirements extracted from the transcript",
                duration_ms=int((time.perf_counter() - extract_started) * 1000),
            )
        ]

        classify_started = time.perf_counter()
        user_message = "Requirements:\n" + "\n".join(f"- {item}" for item in requirements)
        classification, _meta = await asyncio.to_thread(
            llm_wrapper.complete_structured,
            system_prompt=_CLASSIFY_SYSTEM_PROMPT,
            user_message=user_message,
            response_model=ComponentClassification,
            temperature=temperature,
            max_tokens=max_tokens,
            model_override=model,
        )
        components = [
            {"name": item.name.strip(), "category": item.category.strip()}
            for item in classification.components
            if item.name.strip()
        ]
        contributions.append(
            record_model_action(
                "requirements_extractor",
                "classify_components",
                step=step,
                estimation_id=estimation_id,
                model=model,
                summary=f"{len(components)} components classified",
                duration_ms=int((time.perf_counter() - classify_started) * 1000),
            )
        )
        log.info(
            "supervisor.agent.requirements_extractor",
            requirements=len(requirements),
            components=len(components),
        )
        return {
            "requirements": requirements,
            "components": components,
            "agent_contributions": contributions,
        }

    return _traced_agent("requirements_extractor", requirements_extractor)


# --------------------------------------------------------------------------- #
# budget_searcher — search_budgets                                            #
# --------------------------------------------------------------------------- #
def make_budget_searcher(backend: BudgetSearchBackend) -> NodeFn:
    """For each component, retrieve reference budgets via ``search_budgets``.

    Returns only the NEW matches; the inherited ``operator.add`` reducer appends
    them. A per-component failure is soft: it goes to ``errors`` and the loop
    continues.
    """

    async def budget_searcher(state: SupervisorState) -> dict[str, Any]:
        step = _step_of(state)
        estimation_id = state.get("estimation_id")
        components = state.get("components") or []
        matches: list[dict[str, Any]] = []
        errors: list[str] = []
        contributions: list[dict[str, Any]] = []

        for component in components:
            query = f"{component['name']} ({component['category']})"
            outcome = await guarded_dispatch(
                "budget_searcher",
                "search_budgets",
                {"query": query, "filters": None},
                backend=backend,
                step=step,
                estimation_id=estimation_id,
            )
            contributions.append(outcome["contribution"])
            if outcome["outcome"] == "denied":
                errors.append(f"search_budgets denied for {component['name']!r}")
                continue
            if outcome["outcome"] == "error" or outcome["result"] is None:
                errors.append(
                    f"search_budgets failed for {component['name']!r}: {outcome['error']}"
                )
                continue
            for item in outcome["result"].get("items") or []:
                hours = item.get("estimated_hours")
                if hours is None:
                    continue
                matches.append(
                    {
                        "component": component["name"],
                        "reference_budget_id": item.get("budget_id"),
                        "amount": float(hours),
                        "distance": float(item.get("distance") or 0.0),
                    }
                )

        log.info(
            "supervisor.agent.budget_searcher",
            components=len(components),
            matches=len(matches),
            errors=len(errors),
        )
        update: dict[str, Any] = {
            "budget_matches": matches,
            "agent_contributions": contributions,
        }
        if errors:
            update["errors"] = errors
        return update

    return _traced_agent("budget_searcher", budget_searcher)


# --------------------------------------------------------------------------- #
# estimate_generator — calculate_estimate                                     #
# --------------------------------------------------------------------------- #
def make_estimate_generator() -> NodeFn:
    """Build the deterministic estimate node (median + contingency, no LLM)."""

    return _traced_agent("estimate_generator", _estimate_generator_node)


async def _estimate_generator_node(state: SupervisorState) -> dict[str, Any]:
    """Consolidate components + matches into a deterministic estimate in hours.

    Raw (untraced) so ``make_competitive_estimate_generator`` can reuse the exact
    reference consolidation before layering the competition on top.
    """
    step = _step_of(state)
    estimation_id = state.get("estimation_id")
    components = state.get("components") or []
    matches = state.get("budget_matches") or []

    references_by_component: dict[str, list[BudgetMatch]] = {}
    payload: list[dict[str, Any]] = []
    for component in components:
        refs = _references_for(component["name"], matches)
        references_by_component[component["name"]] = refs
        payload.append(
            {
                "name": component["name"],
                "reference_amounts": [match["amount"] for match in refs],
            }
        )

    outcome = await guarded_dispatch(
        "estimate_generator",
        "calculate_estimate",
        {"components": payload},
        step=step,
        estimation_id=estimation_id,
    )
    contributions = [outcome["contribution"]]
    calculation = outcome["result"] or {"components": [], "total_hours": 0.0}

    report_components: list[EstimateComponent] = []
    for item in calculation.get("components") or []:
        name = str(item["name"])
        refs = references_by_component.get(name, [])
        reference_ids = sorted(
            {
                str(match["reference_budget_id"])
                for match in refs
                if match.get("reference_budget_id")
            }
        )
        if item.get("unbudgeted"):
            rationale = "No historical reference found; not estimated (unbudgeted)."
        else:
            rationale = (
                f"Median of {item.get('reference_count', 0)} historical reference(s) "
                f"plus a {CONTINGENCY_FACTOR:.0%} contingency."
            )
        report_components.append(
            EstimateComponent(
                name=name,
                estimated_hours=float(item.get("estimated_hours") or 0.0),
                unbudgeted=bool(item.get("unbudgeted")),
                reference_budget_ids=reference_ids,
                rationale=rationale,
            )
        )

    report = EstimateReport(
        components=report_components,
        total_hours=float(calculation.get("total_hours") or 0.0),
    )
    log.info(
        "supervisor.agent.estimate_generator",
        components=len(report_components),
        total_hours=report.total_hours,
    )
    return {"estimate": report.model_dump(), "agent_contributions": contributions}


# --------------------------------------------------------------------------- #
# competitive_estimate_generator (S14 LIVE) — same node, run as a competition  #
# --------------------------------------------------------------------------- #
def _competition_brief(state: SupervisorState, estimate: dict[str, Any]) -> str:
    """The shared evidence both estimators read: components, references, base total."""
    components = state.get("components") or []
    matches = state.get("budget_matches") or []
    lines = ["Project components and their historical reference budgets (engineer-hours):"]
    for component in components:
        refs = _references_for(component["name"], matches)
        ref_text = (
            ", ".join(f"{match['amount']:.0f}h" for match in refs)
            if refs
            else "no historical references"
        )
        lines.append(f"- {component['name']} [{component['category']}]: {ref_text}")
    lines.append(f"\nGrounded consolidation total (engineer-hours): {estimate.get('total_hours')}")
    return "\n".join(lines)


def make_competitive_estimate_generator(
    llm_wrapper: LLMWrapper,
    *,
    model: str,
    temperature: float,
    max_tokens: int,
) -> NodeFn:
    """The estimate step, run as a COMPETITION instead of a single consolidation.

    Same node NAME as ``estimate_generator`` so the router, the dependency ladder and the
    privilege table are all untouched — only the body changes. Two steps:

    1. Produce the grounded deterministic estimate exactly as ``estimate_generator``
       does, so ``coherence_validator`` reads the same shape it always has.
    2. Run the two-estimator competition subgraph over the same evidence to get a RANGE
       and the arithmetic ``divergence``. The range is attached to the estimate; the
       divergence is written as a state FACT the validator folds into confidence, so a
       wide spread can trip the human gate on its own.
    """
    competition_graph = build_competition_subgraph(
        llm_wrapper, model=model, temperature=temperature, max_tokens=max_tokens
    )

    async def competitive_estimate_generator(state: SupervisorState) -> dict[str, Any]:
        base = await _estimate_generator_node(state)
        step = _step_of(state)
        estimation_id = state.get("estimation_id")
        brief = _competition_brief(state, base["estimate"])
        sub = await competition_graph.ainvoke({"brief": brief})
        proposals = sub.get("proposals") or []
        divergence = sub.get("divergence") or compute_divergence(proposals)
        synthesis = sub.get("synthesis") or {}

        estimate = dict(base["estimate"])
        if synthesis:
            estimate["range"] = {"low": synthesis.get("low"), "high": synthesis.get("high")}
            estimate["open_questions"] = synthesis.get("open_questions") or []

        contributions = list(base.get("agent_contributions") or [])
        for proposal in proposals:
            contributions.append(
                record_model_action(
                    "estimate_generator",
                    f"competition_{proposal.get('stance')}",
                    step=step,
                    estimation_id=estimation_id,
                    model=model,
                    summary=f"{proposal.get('stance')} total = {proposal.get('total_hours')}h",
                )
            )
        contributions.append(
            record_model_action(
                "estimate_generator",
                "competition_synthesis",
                step=step,
                estimation_id=estimation_id,
                model=model,
                summary=f"range {synthesis.get('low')}..{synthesis.get('high')}h, "
                f"divergence {divergence.get('ratio')} ({divergence.get('level')})",
            )
        )

        log.info(
            "supervisor.agent.competitive_estimate_generator",
            divergence=divergence.get("ratio"),
            level=divergence.get("level"),
        )
        return {
            **base,
            "estimate": estimate,
            "proposals": proposals,
            "divergence": divergence,
            "synthesis": synthesis,
            "agent_contributions": contributions,
        }

    return _traced_agent("estimate_generator", competitive_estimate_generator)


# --------------------------------------------------------------------------- #
# persistence_agent (S14 LIVE) — the one WRITE, fully sandboxed                #
# --------------------------------------------------------------------------- #
async def persistence_agent(state: SupervisorState) -> dict[str, Any]:
    """Persist the validated estimate — the ONLY write in the system.

    Isolating the write in its own agent is layer one of the sandbox: the four read
    agents cannot save even by accident, because the capability is not in their grant.
    The write goes through ``execute_guarded`` (privilege + argument + tenancy checks,
    then audit). An irreversible action with no human approval is DEFERRED, not executed
    — which is why the flow forces the gate to pause first: the human pause IS the
    authorisation for the irreversible write. A rejected estimate is therefore never
    persisted.
    """
    step = _step_of(state)
    estimation_id = state.get("estimation_id")
    request = ActionRequest(
        agent="persistence_agent",
        tool="save_estimate",
        args={"estimation_id": estimation_id, "estimate": state.get("estimate") or {}},
        estimation_id=estimation_id,
        step=step,
    )
    result, contribution = await execute_guarded(request, state)
    log.info("supervisor.agent.persistence", outcome=contribution.get("outcome"))
    return {"saved": result, "agent_contributions": [contribution]}


# --------------------------------------------------------------------------- #
# coherence_validator — validate_estimate + the FACT signal                   #
# --------------------------------------------------------------------------- #
def _apply_divergence_penalty(confidence: float, divergence: dict[str, Any] | None) -> float:
    """Fold estimator disagreement into the confidence the gate reads.

    A wide spread between the two competing estimators is uncertainty that grounding
    cannot see, so it must be able to trip the human gate on its own. The penalty is
    ``supervisor_divergence_penalty * ratio`` where ``ratio`` is arithmetic
    (``competition.compute_divergence``). No divergence (competition off) → no change,
    so the reference path is byte-for-byte unaffected.
    """
    ratio = float((divergence or {}).get("ratio") or 0.0)
    if ratio <= 0.0:
        return confidence
    penalty = get_settings().supervisor_divergence_penalty * min(ratio, 1.0)
    return round(max(0.0, min(1.0, confidence - penalty)), 3)


def make_coherence_validator() -> NodeFn:
    """Run the guardrails and write the facts the human gate reads.

    This agent writes FACTS (``confidence``, ``out_of_range``,
    ``grounded_components``, ``validation``); ``gate.py`` owns the VERDICT. That
    split is what lets the threshold move via configuration without touching this
    code, and it is why nothing here reads a clock or a random source.
    """

    async def coherence_validator(state: SupervisorState) -> dict[str, Any]:
        step = _step_of(state)
        estimation_id = state.get("estimation_id")
        estimate = state.get("estimate") or {}
        matches = state.get("budget_matches") or []
        components = estimate.get("components") or []

        lines: list[dict[str, Any]] = []
        grounded = 0
        out_of_range = False
        for component in components:
            name = str(component.get("name", "?"))
            hours = float(component.get("estimated_hours") or 0.0)
            refs = _references_for(name, matches)
            reference_amounts = [float(match["amount"]) for match in refs]
            lines.append(
                {
                    "name": name,
                    "estimated_hours": hours,
                    "reference_amounts": reference_amounts,
                }
            )
            if reference_amounts and not component.get("unbudgeted"):
                grounded += 1
                low = min(reference_amounts) * 0.5
                high = max(reference_amounts) * 2.0
                if not low <= hours <= high:
                    out_of_range = True

        outcome = await guarded_dispatch(
            "coherence_validator",
            "validate_estimate",
            {
                "components": lines,
                "total_hours": float(estimate.get("total_hours") or 0.0),
            },
            step=step,
            estimation_id=estimation_id,
        )
        contributions = [outcome["contribution"]]
        validation = outcome["result"] or {
            "ok": False,
            "issues": ["validate_estimate did not run"],
            "summary": "",
        }
        issues = validation.get("issues") or []

        total = len(lines)
        ratio = (grounded / total) if total else 0.0
        penalty = min(0.3, 0.1 * len(issues))
        confidence = round(max(0.0, ratio - penalty), 3)
        # Competition (S14 live): a wide spread between the two estimators is
        # structural uncertainty grounding cannot see. Fold it into the SAME
        # confidence the gate reads, so divergence alone can trip the pause.
        # Absent when competition is off (ratio 0 → no change).
        confidence = _apply_divergence_penalty(confidence, state.get("divergence"))

        log.info(
            "supervisor.agent.coherence_validator",
            grounded=grounded,
            total=total,
            out_of_range=out_of_range,
            confidence=confidence,
            issues=len(issues),
        )
        update: dict[str, Any] = {
            "validation": validation,
            "confidence": confidence,
            "out_of_range": out_of_range,
            "grounded_components": grounded,
            "agent_contributions": contributions,
        }
        if issues:
            update["errors"] = issues
        # Sandboxing (S14 live): when an irreversible save is enabled, declare it here
        # so the gate pauses to authorise it (see gate.review_reasons +
        # persistence_agent). The human pause on this estimate doubles as approval of
        # the no-undo write.
        if get_settings().supervisor_persistence_enabled:
            update["persist_requested"] = True
        return update

    return _traced_agent("coherence_validator", coherence_validator)


__all__ = [
    "make_budget_searcher",
    "make_coherence_validator",
    "make_competitive_estimate_generator",
    "make_estimate_generator",
    "make_requirements_extractor",
    "persistence_agent",
]
