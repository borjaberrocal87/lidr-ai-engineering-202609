"""``classifier_agent`` — el agente de entrada del flujo (complejidad + brief).

Lee la transcripción cruda de la reunión y hace dos cosas en una sola llamada
estructurada: juzga CUÁN COMPLEJA será la estimación (luego se mapea al
``reasoning_effort`` del agente de estructura) y REFORMULA la transcripción en un
brief de proyecto limpio y autocontenido.

Después hace un HANDOVER explícito a ``structure_agent`` con
``Command(goto=..., update=...)``: pasa control Y estado. Es el primero de los
dos handovers agente-a-agente que destaca la sesión.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from langgraph.types import Command

from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_graph.agents._trace import NodeFn, traced_node
from app.generation.agentic.estimation_graph.agents.personas import persona_for
from app.generation.agentic.estimation_graph.schemas import ComplexityClassification
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)

_CLASSIFIER_SYSTEM_PROMPT = (
    "You are an estimation triage analyst. You are given a raw, messy client meeting "
    "transcript (any language). Do TWO things:\n"
    "1. Judge the COMPLEXITY of the estimation this project will require: 'low' (a "
    "single simple component), 'medium' (a few related components) or 'high' (many "
    "disparate components and/or third-party integrations).\n"
    "2. REFORMULATE the transcript into a clean, self-contained project brief in "
    "concise technical English: the components the client wants, their scope and "
    "constraints, with small talk, anecdotes and digressions removed. Never invent "
    "scope the transcript gives no evidence for.\n"
    "Return the complexity, the reformulated brief and one line on why."
)


def make_classifier_node(
    llm_wrapper: LLMWrapper,
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    personas_enabled: bool = False,
) -> NodeFn:
    """Factoría del nodo: transcripción → (complejidad, brief) → handover."""

    @traced_node("classifier_agent")
    async def classifier_agent(state: EstimationState) -> Command[Any]:
        persona = persona_for("classifier_agent", enabled=personas_enabled)
        system_prompt = (
            f"{persona}\n\n{_CLASSIFIER_SYSTEM_PROMPT}" if persona else _CLASSIFIER_SYSTEM_PROMPT
        )
        result, _meta = await asyncio.to_thread(
            llm_wrapper.complete_structured,
            system_prompt=system_prompt,
            user_message=state["transcript"],
            response_model=ComplexityClassification,
            temperature=temperature,
            max_tokens=max_tokens,
            model_override=model,
        )
        log.info(
            "agent.classifier.done",
            complexity=result.complexity,
            brief_chars=len(result.reformulated_transcript),
        )
        # Handover explícito: pasa control Y el estado producido a structure_agent.
        return Command(
            goto="structure_agent",
            update={
                "complexity": result.complexity,
                "reformulated_transcript": result.reformulated_transcript,
            },
        )

    return classifier_agent
