"""``proposal_agent`` (BONUS) — redacta una propuesta comercial desde la estimación.

Corre solo después de que el gate humano final haya VALIDADO la estimación (y la
persona haya pedido propuesta). Escribe una propuesta orientada al cliente,
fundamentada estrictamente en la estimación validada: sin alcance nuevo ni cifras
inventadas. Lo gobiernan ``GRAPH_PROPOSAL_ENABLED`` y el flag
``want_proposal`` del gate 2 (ver ``build.route_after_gate2``).
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_graph.agents._trace import NodeFn, traced_node
from app.generation.agentic.estimation_graph.agents.personas import persona_for
from app.generation.agentic.estimation_graph.schemas import CommercialProposal
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)

_PROPOSAL_SYSTEM_PROMPT = (
    "You are a delivery lead writing a concise commercial proposal for a client, based "
    "STRICTLY on a validated software estimate (modules → tasks with engineer-days) and "
    "its reliability report. Write a title, a 2-4 sentence executive summary, a bullet "
    "scope of the modules/deliverables, echo the total engineer-days, and a full "
    "proposal body in Markdown. Do NOT invent scope, prices or numbers not present in "
    "the estimate. Keep it honest and client-ready."
)


def _proposal_input(estimate: dict[str, Any], analysis_report: dict[str, Any]) -> str:
    lines = [
        f"total_engineer_days: {estimate.get('total_engineer_days')}",
        f"confidence: {estimate.get('confidence')}",
        f"reliability_summary: {(analysis_report or {}).get('summary', '')}",
        "modules:",
    ]
    for module in estimate.get("modules") or []:
        task_hours = [
            task.get("estimated_hours")
            for task in (module.get("tasks") or [])
            if task.get("estimated_hours")
        ]
        lines.append(
            f"  - {module.get('name')}: {len(module.get('tasks') or [])} tasks, "
            f"{sum(task_hours)}h total"
        )
    return "\n".join(lines)


async def build_proposal(
    llm_wrapper: LLMWrapper,
    estimate: dict[str, Any],
    analysis_report: dict[str, Any],
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    persona: str | None = None,
) -> CommercialProposal:
    """Redacta una ``CommercialProposal`` completa desde una estimación validada.

    El núcleo reutilizable del agente de propuesta: puro sobre sus dicts de
    ``estimate`` / ``analysis_report``, así que alimenta tanto el nodo del grafo
    COMO el endpoint ``POST …/{id}/proposal`` (generar una propuesta tras
    completar la ejecución, sin re-ejecutar el grafo).
    """
    system_prompt = (
        f"{persona}\n\n{_PROPOSAL_SYSTEM_PROMPT}" if persona else _PROPOSAL_SYSTEM_PROMPT
    )
    user_message = _proposal_input(estimate or {}, analysis_report or {})
    proposal, _meta = await asyncio.to_thread(
        llm_wrapper.complete_structured,
        system_prompt=system_prompt,
        user_message=user_message,
        response_model=CommercialProposal,
        temperature=temperature,
        max_tokens=max_tokens,
        model_override=model,
    )
    return proposal


def make_proposal_node(
    llm_wrapper: LLMWrapper,
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    personas_enabled: bool = False,
) -> NodeFn:
    """Factoría del nodo: estimación validada → propuesta comercial (Markdown)."""

    @traced_node("proposal_agent")
    async def proposal_agent(state: EstimationState) -> dict[str, Any]:
        persona = persona_for("proposal_agent", enabled=personas_enabled)
        proposal = await build_proposal(
            llm_wrapper,
            state.get("estimate") or {},
            state.get("analysis_report") or {},
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            persona=persona,
        )
        log.info("agent.proposal.done", title=proposal.title, scope=len(proposal.scope))
        return {"proposal": proposal.body_markdown}

    return proposal_agent
