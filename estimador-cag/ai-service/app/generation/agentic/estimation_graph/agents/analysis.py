"""``analysis_agent`` — valida los datos y escribe un informe de fiabilidad.

Después de que el agente de horas entrega la estimación, este agente la lee y
escribe un informe breve para la revisión final de la persona: una confianza
global, la fracción de tareas con horas groundadas y los puntos débiles concretos
(tareas sin groundar, análogos contradictorios, fiabilidad baja). NO cambia los
números: dice CUÁNTO fiarse de ellos y DÓNDE la estimación es blanda, para que el
gate 2 sea una revisión informada.

El ratio determinista de tareas groundadas se calcula aquí y se entrega al LLM
para que la cifra de cabecera del informe sea fiable; el LLM redacta la prosa de
los puntos débiles.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_graph.agents._trace import NodeFn, traced_node
from app.generation.agentic.estimation_graph.agents.personas import persona_for
from app.generation.agentic.estimation_graph.schemas import ReliabilityReport
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)

_ANALYSIS_SYSTEM_PROMPT = (
    "You are an estimation reviewer. You are given a structured software estimate: "
    "modules → tasks, each task with derived engineer-hours, a reliability score "
    "(0..1) and whether it matched a historical analog. Write a RELIABILITY REPORT for "
    "the human who will approve it:\n"
    "- overall_confidence: how much to trust the estimate as a whole.\n"
    "- grounded_task_ratio: the fraction of tasks with grounded hours (use the value "
    "given in the input; do not recompute).\n"
    "- weak_points: the specific soft spots the human must check or complete — tasks "
    "with no match, low reliability, or contradictory analogs. Be concrete.\n"
    "- summary: a short honest prose read. Never invent numbers; only judge the ones given."
)


def _grounded_ratio(estimate: dict[str, Any]) -> float:
    tasks = [
        task for module in estimate.get("modules") or [] for task in (module.get("tasks") or [])
    ]
    if not tasks:
        return 0.0
    grounded = sum(1 for task in tasks if task.get("estimated_hours") is not None)
    return round(grounded / len(tasks), 3)


def _estimate_digest(estimate: dict[str, Any], ratio: float) -> str:
    """Digest compacto y legible por el LLM para la llamada del informe."""
    lines = [
        f"total_engineer_days: {estimate.get('total_engineer_days')}",
        f"total_engineer_hours: {estimate.get('total_engineer_hours')}",
        f"grounded_task_ratio: {ratio}",
        "tasks:",
    ]
    for module in estimate.get("modules") or []:
        for task in module.get("tasks") or []:
            hours = task.get("estimated_hours")
            hours_text = f"{hours}h" if hours is not None else "NO MATCH"
            lines.append(
                f"  - [{module.get('name')}] {task.get('name')}: {hours_text} "
                f"(reliability={task.get('reliability')}, has_match={task.get('has_match')})"
            )
    return "\n".join(lines)


def make_analysis_node(
    llm_wrapper: LLMWrapper,
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    personas_enabled: bool = False,
) -> NodeFn:
    """Factoría del nodo: estimación → informe de fiabilidad (llamada estructurada)."""

    @traced_node("analysis_agent")
    async def analysis_agent(state: EstimationState) -> dict[str, Any]:
        estimate = state.get("estimate") or {}
        ratio = _grounded_ratio(estimate)
        user_message = _estimate_digest(estimate, ratio)
        persona = persona_for("analysis_agent", enabled=personas_enabled)
        system_prompt = (
            f"{persona}\n\n{_ANALYSIS_SYSTEM_PROMPT}" if persona else _ANALYSIS_SYSTEM_PROMPT
        )
        report, _meta = await asyncio.to_thread(
            llm_wrapper.complete_structured,
            system_prompt=system_prompt,
            user_message=user_message,
            response_model=ReliabilityReport,
            temperature=temperature,
            max_tokens=max_tokens,
            model_override=model,
        )
        # El ratio determinista manda sobre lo que el modelo haya repetido.
        report.grounded_task_ratio = ratio
        log.info(
            "agent.analysis.done",
            overall_confidence=report.overall_confidence,
            grounded_task_ratio=ratio,
            weak_points=len(report.weak_points),
        )
        return {"analysis_report": report.model_dump()}

    return analysis_agent
