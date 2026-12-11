"""Helpers puros compartidos por los nodos del flujo multi-agente (Sesión 13).

Sin I/O: se pueden testear de forma trivial y los reutilizan la rama del fan-out,
el join de recuperación y el constructor de la estimación sin duplicar la
contabilidad módulo→tarea.
"""

from __future__ import annotations

from typing import Any

# Las referencias históricas son HORAS de ingeniero; la estimación de cabecera se
# expresa en DÍAS de ingeniero. Una jornada laboral = 8 horas.
HOURS_PER_DAY = 8.0

# Una tarea groundada por debajo de esta fiabilidad es lo bastante dudosa como
# para entregarla al agente de recuperación (espejo de
# ``agent_estimation._is_flagged``). El llamador puede pasar el valor de settings.
LOW_RELIABILITY = 0.35


def modules_from_structure(structure: dict[str, Any] | None) -> list[dict[str, Any]]:
    """``AgentStructure`` (dump) → lista con forma de entrada del fan-out.

    ``[{"name": ..., "tasks": [{"name": ..., "description": ...}]}]``: la forma
    que el gate humano entrega al fan-out y que ``estimate_one`` consume por tarea.
    """
    modules: list[dict[str, Any]] = []
    for module in (structure or {}).get("modules") or []:
        modules.append(
            {
                "name": module.get("name"),
                "tasks": [
                    {"name": task.get("name"), "description": task.get("description")}
                    for task in (module.get("tasks") or [])
                    if task.get("name")
                ],
            }
        )
    return modules


def flag_reason(task_hours: dict[str, Any], low_reliability: float = LOW_RELIABILITY) -> str | None:
    """Por qué (si acaso) una fila de horas merece recuperación agéntica.

    Espejo de ``agent_estimation._is_flagged`` pero sobre el dict que acumuló el
    fan-out: sin análogo / rango contradictorio / fiabilidad baja.
    """
    if not task_hours.get("has_match"):
        return "no historical analog under the distance threshold"
    if task_hours.get("hour_range") is not None:
        return "historical analogs contradict (a range, not a point)"
    reliability = task_hours.get("reliability")
    if reliability is not None and reliability < low_reliability:
        return f"low reliability ({reliability})"
    return None


def recompute_estimate_totals(modules: list[dict[str, Any]]) -> dict[str, Any]:
    """Los totales de cabecera derivados de un árbol módulo→tarea.

    Una tarea está "groundada" cuando su ``estimated_hours`` NO es ``None`` (así
    una tarea que el humano rellena en el gate 2 pasa a contar). Lo comparten
    ``build_estimate`` y la ruta de overrides del gate 2, para que la aritmética
    viva en un único sitio.
    """
    total_hours = 0.0
    grounded = 0
    total_tasks = 0
    for module in modules or []:
        for task in module.get("tasks") or []:
            total_tasks += 1
            hours = task.get("estimated_hours")
            if hours is not None:
                total_hours += hours
                grounded += 1

    ratio = round(grounded / total_tasks, 3) if total_tasks else 0.0
    if total_tasks and grounded == total_tasks:
        confidence = "high"
    elif grounded == 0:
        confidence = "low"
    else:
        confidence = "medium"
    return {
        "total_engineer_hours": round(total_hours, 1),
        "total_engineer_days": round(total_hours / HOURS_PER_DAY),
        "grounded_task_ratio": ratio,
        "confidence": confidence,
    }


def build_estimate(
    approved_modules: list[dict[str, Any]], task_hours: list[dict[str, Any]]
) -> dict[str, Any]:
    """Ensambla la estimación estructurada desde el árbol aprobado + horas.

    Recorre el árbol módulo→tarea que aprobó el humano e injerta las horas
    groundadas de cada tarea (emparejadas por ``(module, task)``), luego suma los
    totales. Una tarea sin match conserva ``estimated_hours=None`` (el humano la
    marca en el gate 2).
    """
    by_key = {(row.get("module"), row.get("task")): row for row in task_hours}
    out_modules: list[dict[str, Any]] = []
    for module in approved_modules:
        tasks_out: list[dict[str, Any]] = []
        for task in module.get("tasks") or []:
            row = by_key.get((module.get("name"), task.get("name")))
            tasks_out.append(
                {
                    "name": task.get("name"),
                    "description": task.get("description"),
                    "estimated_hours": row.get("estimated_hours") if row else None,
                    "reliability": row.get("reliability") if row else None,
                    "has_match": bool(row and row.get("has_match")),
                }
            )
        out_modules.append({"name": module.get("name"), "tasks": tasks_out})

    return {"modules": out_modules, **recompute_estimate_totals(out_modules)}
