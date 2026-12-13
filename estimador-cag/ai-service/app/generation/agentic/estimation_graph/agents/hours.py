"""``hours_retrieval_agent`` — horas por tarea (fan-out) + recuperación (join).

Dos nodos cooperan:

* ``estimate_task_hours`` es la RAMA DEL FAN-OUT. El grafo despacha un ``Send``
  por tarea aprobada, así que muchas copias de este nodo corren EN PARALELO, cada
  una haciendo una única búsqueda vectorial determinista sobre el corpus histórico
  de tareas (reutiliza ``estimate_one`` de la Sesión 10). Cada rama devuelve una
  lista de un elemento ``task_hours``; el reducer keyed ``merge_task_hours`` las
  acumula de forma idempotente.

* ``recover_and_handover`` es el JOIN, que corre una vez tras asentarse todas las
  ramas. Marca las tareas dudosas (sin match / contradictorias / fiabilidad baja)
  y, solo si hay alguna, ejecuta UNA VEZ el bucle de recuperación agéntica de la
  Sesión 12 sobre el lote (razona en vez de hacer una única búsqueda). Fusiona las
  horas recuperadas, construye la estimación estructurada y hace el HANDOVER
  explícito a ``analysis_agent`` con ``Command(goto=..., update=...)``.

Mantener la recuperación en el join (un solo bucle gpt-5) en lugar de por rama
acota la concurrencia de gpt-5 y espeja
``app/domain/agent_estimation.py::agent_estimate_task_hours``.
"""

from __future__ import annotations

from typing import Any, cast

import structlog
from langgraph.types import Command

# Imports a nivel de módulo: punto de monkeypatch de tests y del runner offline.
from app.generation.agentic.estimation_agent.recovery_agent import (
    run_task_hours_recovery_agent,
)
from app.generation.agentic.estimation_agent.schemas import AgentTaskRef
from app.generation.agentic.estimation_agent.tools import BudgetSearchBackend, ConsensusFn
from app.generation.agentic.estimation_graph.agents._common import (
    build_estimate,
    flag_reason,
)
from app.generation.agentic.estimation_graph.agents._trace import NodeFn, traced_node
from app.generation.agentic.estimation_graph.agents.personas import persona_for
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)


def make_estimate_task_hours_node(task_hours_estimator: Any) -> NodeFn:
    """Factoría de la rama del fan-out: horas de UNA tarea (sin LLM).

    ``state`` aquí es el argumento del ``Send`` (``{"module", "task",
    "description"}``), NO el estado completo del grafo. La búsqueda es
    determinista y solo usa embeddings.
    """

    @traced_node("estimate_task_hours")
    async def estimate_task_hours(state: EstimationState) -> dict[str, Any]:
        payload = cast(dict[str, Any], state)
        module = payload["module"]
        task = payload["task"]
        description = payload.get("description")
        estimate = await task_hours_estimator(module, task, description)
        log.info(
            "estimate_task_hours.branch",
            module=module,
            task=task,
            has_match=estimate.has_match,
            hours=estimate.estimated_hours,
        )
        # Lista de un elemento: el reducer keyed la acumula en task_hours.
        return {"task_hours": [estimate.model_dump()]}

    return estimate_task_hours


def make_recover_and_handover_node(
    *,
    client: Any,
    backend: BudgetSearchBackend,
    consensus_fn: ConsensusFn,
    model: str,
    reasoning_effort: str,
    max_iterations: int,
    low_reliability: float,
    personas_enabled: bool = False,
) -> NodeFn:
    """Factoría del JOIN: recuperación agéntica, estimación y handover."""

    @traced_node("recover_and_handover")
    async def recover_and_handover(state: EstimationState) -> Command[Any]:
        approved = state.get("approved_modules") or []
        task_hours = list(state.get("task_hours") or [])
        by_key = {(row.get("module"), row.get("task")): row for row in task_hours}
        descriptions = {
            (module.get("name"), task.get("name")): task.get("description")
            for module in approved
            for task in (module.get("tasks") or [])
        }

        flagged: list[AgentTaskRef] = []
        for row in task_hours:
            reason = flag_reason(row, low_reliability)
            if reason is None:
                continue
            flagged.append(
                AgentTaskRef(
                    module=str(row.get("module")),
                    task=str(row.get("task")),
                    description=descriptions.get((row.get("module"), row.get("task"))),
                )
            )

        merged = task_hours
        recovered_count = 0
        if flagged and client is not None:
            log.info("agentic_recovery.start", flagged=len(flagged), total=len(task_hours))
            run = await run_task_hours_recovery_agent(
                flagged,
                client=client,
                model=model,
                backend=backend,
                consensus_fn=consensus_fn,
                reasoning_effort=reasoning_effort,
                max_iterations=max_iterations,
                persona=persona_for("recover_and_handover", enabled=personas_enabled),
            )
            recovered = {
                (derivation.module, derivation.task): derivation
                for derivation in run.recovered
                if derivation.estimated_hours is not None
            }
            recovered_count = len(recovered)
            merged_map = dict(by_key)
            for key, derivation in recovered.items():
                base = merged_map.get(key, {"module": key[0], "task": key[1]})
                merged_map[key] = {
                    **base,
                    "estimated_hours": derivation.estimated_hours,
                    "reliability": derivation.reliability,
                    "has_match": True,
                    # El agente recuperó un punto; descarta cualquier rango obsoleto.
                    "hour_range": None,
                }
            merged = list(merged_map.values())

        estimate = build_estimate(approved, merged)
        log.info(
            "recover_and_handover.done",
            flagged=len(flagged),
            recovered=recovered_count,
            total_engineer_days=estimate.get("total_engineer_days"),
        )
        # Handover explícito: pasa la estimación + las horas fusionadas a analysis.
        return Command(
            goto="analysis_agent",
            update={"estimate": estimate, "task_hours": merged},
        )

    return recover_and_handover
