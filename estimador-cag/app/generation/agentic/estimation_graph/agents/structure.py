"""``structure_agent`` — propone el desglose módulo → tarea.

Reutiliza el agente de la fase 1 de la Sesión 12 (``run_structure_agent``): una
llamada a la Responses API sobre el brief reformulado que devuelve un
``AgentStructure`` (módulos → tareas, sin horas ni fuentes). La ``complexity``
del clasificador se mapea al ``reasoning_effort`` del agente, de modo que una
transcripción más rica recibe más presupuesto de razonamiento.
"""

from __future__ import annotations

from typing import Any

import structlog

# Import a nivel de módulo: es el punto de monkeypatch de tests y del runner offline.
from app.generation.agentic.estimation_agent.structure_agent import run_structure_agent
from app.generation.agentic.estimation_graph.agents._trace import NodeFn, traced_node
from app.generation.agentic.estimation_graph.agents.personas import persona_for
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)


def make_structure_node(
    client: Any,
    *,
    model: str,
    effort_by_complexity: dict[str, str],
    default_effort: str,
    personas_enabled: bool = False,
) -> NodeFn:
    """Factoría del nodo: brief reformulado → estructura módulo→tarea."""

    @traced_node("structure_agent")
    async def structure_agent(state: EstimationState) -> dict[str, Any]:
        if client is None:
            raise RuntimeError("Async OpenAI client is not available (no OpenAI key).")

        brief = state.get("reformulated_transcript") or state.get("transcript") or ""
        effort = effort_by_complexity.get(state.get("complexity") or "medium", default_effort)
        run = await run_structure_agent(
            brief,
            client=client,
            model=model,
            reasoning_effort=effort,
            persona=persona_for("structure_agent", enabled=personas_enabled),
        )
        task_count = sum(len(module.tasks) for module in run.structure.modules)
        log.info(
            "agent.structure_node.done",
            modules=len(run.structure.modules),
            tasks=task_count,
            effort=effort,
        )
        return {"structure": run.structure.model_dump()}

    return structure_agent
