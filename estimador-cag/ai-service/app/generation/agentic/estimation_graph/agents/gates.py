"""Los dos gates humanos (HITL) — ``interrupt()`` / ``Command(resume=...)``.

Un nodo-gate PAUSA el grafo y expone un payload para que una persona lo revise.
La ejecución queda pausada —su estado guardado por el checkpointer— hasta que el
backend de negocio la reanuda con ``Command(resume=<decision>)``; en ese momento
``interrupt`` DEVUELVE esa decisión y el nodo termina.

Disciplina crítica (el patrón "el estado no sobrevive a la pausa"): el gate llama
a ``interrupt()`` PRIMERO y solo después escribe campos planos last-writer-wins.
Nunca escribe un canal con reducer antes de interrumpir: al reanudar, LangGraph
RE-EJECUTA el nodo entero desde arriba, así que cualquier escritura previa al
``interrupt()`` correría dos veces y, para un reducer, duplicaría la entrada.
"""

from __future__ import annotations

import time
from typing import Any

import structlog
from langgraph.types import interrupt

from app.generation.agentic.estimation_graph.agents._common import (
    modules_from_structure,
    recompute_estimate_totals,
)
from app.generation.agentic.estimation_graph.observability import span
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)


async def human_gate_structure(state: EstimationState) -> dict[str, Any]:
    """GATE HUMANO 1 — revisar/editar el desglose módulo→tarea y aprobar.

    Forma de la decisión de reanudación::

        {"approved": bool, "modules": [{"name": ..., "tasks": [{"name", "description"}]}]}

    ``modules`` es el árbol editado por la persona; omitirlo acepta la estructura
    tal como se propuso.
    """
    decision = interrupt(
        {
            "gate": "structure_review",
            "estimation_id": state.get("estimation_id"),
            "complexity": state.get("complexity"),
            "structure": state.get("structure"),
        }
    )
    started = time.perf_counter()
    with span("node: human_gate_structure"):
        decision = decision or {}
        modules = decision.get("modules") or modules_from_structure(state.get("structure"))
        log.info(
            "human_gate_structure_resumed",
            approved=decision.get("approved"),
            modules=len(modules),
        )
        return {
            "approved_modules": modules,
            "gate1_decision": decision,
            "node_runs": [
                {
                    "name": "human_gate_structure",
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            ],
        }


async def human_gate_analysis(state: EstimationState) -> dict[str, Any]:
    """GATE HUMANO 2 — revisión final: validar, completar datos y decidir.

    Forma de la decisión de reanudación::

        {"validated": bool, "estimate_overrides": {...}, "want_proposal": bool}

    ``estimate_overrides`` son los campos que la persona completó/editó (se
    fusionan sobre la estimación); ``status`` pasa a "validated" o "needs_review";
    ``want_proposal`` conduce el edge condicional hacia el agente de propuesta.
    """
    decision = interrupt(
        {
            "gate": "final_review",
            "estimation_id": state.get("estimation_id"),
            "estimate": state.get("estimate"),
            "analysis_report": state.get("analysis_report"),
        }
    )
    started = time.perf_counter()
    with span("node: human_gate_analysis"):
        decision = decision or {}
        overrides = decision.get("estimate_overrides") or {}
        estimate = {**(state.get("estimate") or {}), **overrides}
        # La fusión de overrides es superficial: si la persona editó las horas
        # módulo→tarea, se recalculan los totales de cabecera para que días,
        # ratio y confianza sigan siendo coherentes con las horas nuevas.
        if estimate.get("modules"):
            estimate = {**estimate, **recompute_estimate_totals(estimate["modules"])}
        status = "validated" if decision.get("validated") else "needs_review"
        log.info(
            "human_gate_analysis_resumed",
            validated=decision.get("validated"),
            want_proposal=decision.get("want_proposal"),
            overrides=len(overrides),
        )
        return {
            "estimate": estimate,
            "gate2_decision": decision,
            "status": status,
            "node_runs": [
                {
                    "name": "human_gate_analysis",
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            ],
        }
