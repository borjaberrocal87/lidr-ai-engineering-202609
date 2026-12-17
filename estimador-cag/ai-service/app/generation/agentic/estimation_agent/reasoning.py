"""Bloques ``reasoning`` condicionales para los caminos que van directos al SDK.

El wrapper filtra ``reasoning_effort`` internamente (ver
``app.foundation.llm.wrapper._allows_reasoning_effort``), pero el agente de la
Sesión 12 y sus agentes de estructura/recovery llaman a la Responses API sin
pasar por él. En modelos no-razonadores (gpt-4o, gpt-4o-mini) ese parámetro es
rechazado con 400 ``unsupported_parameter``; este helper lo omite cuando no
aplica.
"""

from __future__ import annotations

from typing import Any

from app.foundation.llm.wrapper import model_supports_reasoning_effort


def reasoning_kwargs(model: str, effort: str) -> dict[str, Any]:
    """Devuelve ``{"reasoning": {...}}`` solo si el modelo lo admite, si no ``{}``."""
    if model_supports_reasoning_effort(model):
        return {"reasoning": {"effort": effort, "summary": "auto"}}
    return {}
