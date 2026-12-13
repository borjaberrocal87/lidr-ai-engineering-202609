"""Registro de actividad por agente en vivo del grafo (Sesión 13, didáctico).

El grafo multi-agente normalmente corre hasta el siguiente gate humano dentro de
un único ``ainvoke`` bloqueante — nada de *qué agente está haciendo qué* llega al
frontend. Para alimentar un panel "ver a los agentes trabajar", los endpoints de
streaming conducen el grafo con ``graph.astream(..., stream_mode="updates")`` (un
evento por nodo al terminar) y añaden aquí una línea corta y legible por evento.

Dos backends intercambiables tras un mismo contrato (``reset`` / ``append`` /
``read``), espejo de :mod:`app.generation.rag.idempotency`:

* **Redis** cuando ``REDIS_URL`` está configurado — una lista
  ``graph:activity:{id}`` con TTL, compartida entre workers.
* **Dict en proceso** en otro caso — para que la función trabaje en tests y
  desarrollo monopuesto sin Redis.

``describe_node`` es una función pura: nombre del nodo (LangGraph) + su
actualización de estado → las líneas didácticas. Lee los mismos campos que cada
agente ya produce. Nunca lanza: una forma desconocida degrada a una línea
genérica, porque corre dentro del bucle de streaming.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any

import structlog

from app.config import Settings

log = structlog.get_logger(__name__)

_KEY_PREFIX = "graph:activity:"
_MAX_ENTRIES = 200

# Nombre del nodo LangGraph → clave estable que agrupa la UI.
_NODE_KEYS: dict[str, str] = {
    "classifier_agent": "classifier",
    "structure_agent": "structure",
    "human_gate_structure": "gate_structure",
    "estimate_task_hours": "hours",
    "recover_and_handover": "recover",
    "analysis_agent": "analysis",
    "human_gate_analysis": "gate_analysis",
    "proposal_agent": "proposal",
}

_NODE_LABELS: dict[str, str] = {
    "classifier": "Clasificador",
    "structure": "Estructura",
    "gate_structure": "Gate 1",
    "hours": "Horas",
    "recover": "Recuperación",
    "analysis": "Análisis",
    "gate_analysis": "Gate 2",
    "proposal": "Propuesta",
}


def _as_updates(update: Any) -> list[dict[str, Any]]:
    """Normaliza el payload de un evento ``updates`` a una lista de dicts."""
    if isinstance(update, dict):
        return [update]
    if isinstance(update, list):
        return [item for item in update if isinstance(item, dict)]
    return []


def describe_node(node_name: str, update: Any) -> list[dict[str, str]]:
    """Convierte (nodo, actualización de estado) en líneas didácticas para la UI.

    Devuelve ``[{"node", "label", "message"}]``; la clave ``node`` casa con la
    identidad visual de cada persona (Dragon Ball) del panel.
    """
    # Al pausarse, ``astream`` rinde ``{"__interrupt__": (Interrupt(...),)}`` en
    # lugar de un nodo normal: lo atribuimos al gate que corresponda.
    if node_name == "__interrupt__":
        items = update if isinstance(update, (list, tuple)) else [update]
        gate_key = "gate_analysis"
        for item in items:
            value = getattr(item, "value", None)
            if not isinstance(value, dict) and isinstance(item, dict):
                value = item
            if (value or {}).get("gate") == "structure_review":
                gate_key = "gate_structure"
        return [
            {
                "node": gate_key,
                "label": _NODE_LABELS[gate_key],
                "message": "Revisión humana pendiente.",
            }
        ]

    key = _NODE_KEYS.get(node_name, node_name)
    label = _NODE_LABELS.get(key, node_name)
    messages: list[str] = []

    try:
        for payload in _as_updates(update):
            if node_name == "classifier_agent" and payload.get("complexity"):
                brief_chars = len(str(payload.get("reformulated_transcript") or ""))
                messages.append(
                    f"Complejidad {payload['complexity']} · brief de {brief_chars} caracteres."
                )
            elif node_name == "structure_agent" and payload.get("structure"):
                modules = payload["structure"].get("modules") or []
                tasks = sum(len(module.get("tasks") or []) for module in modules)
                messages.append(f"Propuestos {len(modules)} módulos y {tasks} tareas.")
            elif node_name == "human_gate_structure":
                modules = payload.get("approved_modules") or []
                messages.append(f"Estructura aprobada: {len(modules)} módulos.")
            elif node_name == "estimate_task_hours":
                for row in payload.get("task_hours") or []:
                    hours = row.get("estimated_hours")
                    detail = f"{hours} h" if hours is not None else "sin análogo"
                    messages.append(f"{row.get('task')}: {detail}.")
            elif node_name == "recover_and_handover" and payload.get("estimate"):
                estimate = payload["estimate"]
                messages.append(
                    "Estimación consolidada: "
                    f"{estimate.get('total_engineer_days')} días de ingeniero."
                )
            elif node_name == "analysis_agent" and payload.get("analysis_report"):
                report = payload["analysis_report"]
                messages.append(
                    f"Confianza {report.get('overall_confidence')} · "
                    f"{len(report.get('weak_points') or [])} puntos débiles."
                )
            elif node_name == "human_gate_analysis":
                messages.append(f"Revisión final: {payload.get('status') or 'pendiente'}.")
            elif node_name == "proposal_agent" and payload.get("proposal"):
                messages.append("Propuesta comercial redactada.")
    except Exception as exc:  # nunca romper el bucle de streaming
        log.warning("graph.activity.describe_failed", node=node_name, error=str(exc)[:200])

    if not messages:
        messages.append("Paso completado.")
    return [{"node": key, "label": label, "message": message} for message in messages]


class GraphActivityLog:
    """Store del feed de actividad, indexado por ``estimation_id``."""

    def __init__(self, redis_client: Any | None = None, ttl: int = 3_600) -> None:
        self._redis = redis_client
        self._ttl = ttl
        self._mem: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings: Settings) -> GraphActivityLog:
        """Construye el store; prefiere Redis y degrada al dict en memoria."""
        redis_client: Any | None = None
        if settings.redis_url:
            try:
                import redis

                redis_client = redis.from_url(
                    settings.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=1,
                    socket_timeout=1,
                )
                redis_client.ping()
            except Exception as exc:
                log.warning(
                    "graph.activity.redis_unavailable",
                    reason="setup_failed",
                    error_type=type(exc).__name__,
                )
                redis_client = None
        return cls(redis_client=redis_client, ttl=settings.graph_activity_ttl)

    def reset(self, estimation_id: str) -> None:
        """Vacía el feed de una ejecución (al arrancar o reanudar)."""
        if self._redis is not None:
            self._redis.delete(_KEY_PREFIX + estimation_id)
            return
        with self._lock:
            self._mem.pop(estimation_id, None)

    def append(self, estimation_id: str, entries: list[dict[str, str]]) -> None:
        """Añade líneas al feed, con secuencia y marca de tiempo."""
        if not entries:
            return
        timestamp = datetime.now(UTC).isoformat()
        if self._redis is not None:
            key = _KEY_PREFIX + estimation_id
            for entry in entries:
                seq = self._redis.rpush(key, json.dumps({**entry, "ts": timestamp}))
                entry["seq"] = seq
            self._redis.expire(key, self._ttl)
            return
        with self._lock:
            bucket = self._mem.setdefault(estimation_id, [])
            for entry in entries:
                bucket.append({"seq": len(bucket) + 1, "ts": timestamp, **entry})
            if len(bucket) > _MAX_ENTRIES:
                del bucket[: len(bucket) - _MAX_ENTRIES]

    def read(self, estimation_id: str) -> list[dict[str, Any]]:
        """Devuelve el feed completo de una ejecución (vacío si no hay)."""
        if self._redis is not None:
            raw = self._redis.lrange(_KEY_PREFIX + estimation_id, 0, -1)
            entries: list[dict[str, Any]] = []
            for index, item in enumerate(raw or []):
                try:
                    entry = json.loads(item)
                except (TypeError, json.JSONDecodeError):
                    continue
                entry.setdefault("seq", index + 1)
                entries.append(entry)
            return entries
        with self._lock:
            return list(self._mem.get(estimation_id, []))

    def touch(self, estimation_id: str) -> None:
        """Renueva el TTL del feed (no-op en el backend en memoria)."""
        if self._redis is not None:
            self._redis.expire(_KEY_PREFIX + estimation_id, self._ttl)
