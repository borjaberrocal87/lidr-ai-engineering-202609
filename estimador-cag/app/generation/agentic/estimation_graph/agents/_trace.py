"""Trazado común de los nodos-agente del flujo multi-agente (Sesión 13).

Cada nodo corre dentro de un span de Logfire y deja un registro en el acumulador
``node_runs`` para que la UI y el CLI pinten una timeline sin depender de un
backend de observabilidad externo.

A diferencia de ``nodes._traced_node`` (que solo admite dicts), esta variante
entiende también ``Command`` — los dos handovers explícitos del flujo devuelven
``Command(goto=..., update=...)`` y aun así deben aparecer en la timeline.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from langgraph.types import Command

from app.generation.agentic.estimation_graph.observability import span
from app.generation.agentic.estimation_graph.state import EstimationState

NodeResult = dict[str, Any] | Command[Any]
NodeFn = Callable[[EstimationState], Awaitable[NodeResult]]


def traced_node(name: str) -> Callable[[NodeFn], NodeFn]:
    """Decora un nodo: un span Logfire + un ``NodeRun`` en su actualización."""

    def decorator(fn: NodeFn) -> NodeFn:
        @wraps(fn)
        async def wrapper(state: EstimationState) -> NodeResult:
            with span(f"node: {name}"):
                started = time.perf_counter()
                result = await fn(state)
                duration_ms = round((time.perf_counter() - started) * 1000, 3)

            record = {"name": name, "duration_ms": duration_ms}
            if isinstance(result, Command):
                update = dict(result.update or {})
                update["node_runs"] = [*update.get("node_runs", []), record]
                return Command[Any](goto=result.goto, update=update)

            result.setdefault("node_runs", []).append(record)
            return result

        return wrapper

    return decorator
