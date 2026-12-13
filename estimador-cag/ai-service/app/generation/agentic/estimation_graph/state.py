"""Typed, shared state threaded through the estimation graph (Session 13).

A LangGraph ``StateGraph`` passes ONE state object through every node; each node
returns a *partial* update and LangGraph merges it in. Most fields merge
last-writer-wins; a field annotated with a **reducer** delegates the merge to
that reducer instead. Three accumulators use ``operator.add``:

* ``budget_matches`` — ``search_budgets`` walks the components one at a time and
  returns only that component's matches, so the list grows along the flow.
* ``errors`` — any node may append a soft failure without clobbering earlier ones.
* ``node_runs`` — owned by the tracing helper: one record per node with its
  duration, so the UI and the CLI can render a timeline without depending on an
  external observability backend.

The live multi-agent flow adds a fourth accumulator that is **keyed**, not a plain
concat: ``task_hours`` grows during the Send fan-out (one branch per approved
task). A re-entry after a human resume would duplicate rows with ``operator.add``,
so it uses :func:`merge_task_hours` (dedupe by ``(module, task)``).

``total=False`` so a node may return a partial dict without every key present and
the initial ``ainvoke`` only supplies ``transcript`` (+ ``estimation_id``).
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class Component(TypedDict):
    """One functional component the project decomposes into."""

    name: str
    category: str


class BudgetMatch(TypedDict):
    """A historical reference budget retrieved for a component.

    ``amount`` carries the matched item's recorded engineer-hours (the grounding
    number the estimate is built from); ``distance`` is its cosine distance from
    the query (lower = closer).
    """

    component: str
    reference_budget_id: str | None
    amount: float
    distance: float


class NodeRun(TypedDict):
    """Observability record for one node execution."""

    name: str
    duration_ms: float


def merge_task_hours(
    existing: list[dict[str, Any]] | None, new: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    """Reducer del acumulador de horas por tarea del fan-out.

    Clave: ``(module, task)``, last-write-wins. A diferencia de ``operator.add``
    es IDEMPOTENTE: si un resume vuelve a entrar en una rama del fan-out (o el
    join reescribe las horas de una tarea), la fila se REEMPLAZA, no se duplica.
    Es la corrección concreta al patrón "los reducers duplican al reanudar" que
    reproduce la sesión en directo.
    """

    by_key: dict[tuple[str, str], dict[str, Any]] = {
        (str(row.get("module")), str(row.get("task"))): row for row in (existing or [])
    }
    for row in new or []:
        by_key[(str(row.get("module")), str(row.get("task")))] = row
    return list(by_key.values())


class EstimationState(TypedDict, total=False):
    """The state threaded through the graph."""

    transcript: str
    estimation_id: str

    # --- classifier_agent -------------------------------------------------- #
    complexity: str | None  # "low" | "medium" | "high"
    reformulated_transcript: str | None  # brief limpio que lee el resto del flujo

    # --- pipeline de componentes previo (se conserva para nodes.py "before") #
    requirements: list[str]
    components: list[Component]
    # Acumulador: crece a medida que se busca cada componente.
    budget_matches: Annotated[list[BudgetMatch], operator.add]

    # --- structure_agent + gate humano 1 ----------------------------------- #
    structure: dict[str, Any] | None  # AgentStructure.model_dump() — módulos → tareas, sin horas
    approved_modules: list[dict[str, Any]] | None  # árbol módulo→tarea aprobado en el gate
    gate1_decision: dict[str, Any] | None  # payload del humano (auditoría)

    # --- hours_retrieval_agent (fan-out + estimación consolidada) ---------- #
    # Reducer keyed: idempotente ante un resume que re-entra en el fan-out.
    task_hours: Annotated[list[dict[str, Any]], merge_task_hours]
    estimate: dict[str, Any] | None

    # --- analysis_agent + gate humano 2 ------------------------------------ #
    analysis_report: dict[str, Any] | None  # ReliabilityReport.model_dump()
    gate2_decision: dict[str, Any] | None

    # --- proposal_agent (bonus) -------------------------------------------- #
    proposal: str | None

    status: str | None  # "validated" | "needs_review"
    node_runs: Annotated[list[NodeRun], operator.add]
    # Acumulador: fallos blandos que cualquier nodo añade sin pisar los previos.
    errors: Annotated[list[str], operator.add]
