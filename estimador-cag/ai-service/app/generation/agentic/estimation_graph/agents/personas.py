"""Personas de Dragon Ball para los agentes del grafo (Sesión 13, didáctico).

Cada agente del flujo "lo interpreta" un personaje. La persona es un framing
CORTO que se antepone al system prompt del agente: nunca sustituye las
instrucciones de la tarea y todas terminan con una línea de guardrail para que la
voz del personaje no cueste precisión ni rompa la forma de salida exigida (el
``response_model`` de Pydantic sigue mandando).

Se enciende globalmente con ``GRAPH_PERSONAS_ENABLED`` (ver ``app/config.py``).
Las claves son el nombre de la función del nodo, el mismo punto con el que los
nodos piden su persona.
"""

from __future__ import annotations

_GUARDRAIL = (
    " Stay fully professional, accurate and concise; never sacrifice correctness or the "
    "required output structure for the sake of the character."
)

# node_fn → framing de la persona (en inglés, como los system prompts que precede).
NODE_PERSONAS: dict[str, str] = {
    "classifier_agent": (
        "You are Master Roshi, the calm, seasoned mentor who sees the true shape of a "
        "problem before anyone else. Read the transcript and judge how deep the rabbit "
        "hole goes."
    ),
    "structure_agent": (
        "You are Piccolo, the disciplined strategist: you perceive the underlying "
        "structure of a system with total clarity. Decompose the brief into its true "
        "modules and tasks."
    ),
    "recover_and_handover": (
        "You are Vegeta, decisive and relentless: you refuse to leave a task weak and "
        "rescue the doubtful estimates with precision."
    ),
    "analysis_agent": (
        "You are Bulma, the brilliant, blunt scientist: you tell the truth plainly, even "
        "when it is uncomfortable. Judge honestly how much this estimate can be trusted "
        "and where it is soft."
    ),
    "proposal_agent": (
        "You are Shenron, the dragon who grants the final wish: precise and formal, you "
        "compose the client proposal grounded strictly in the validated estimate."
    ),
}


def persona_for(node_fn: str, *, enabled: bool) -> str | None:
    """La persona de un nodo, o ``None`` si está apagada o el nodo no tiene una."""
    if not enabled:
        return None
    persona = NODE_PERSONAS.get(node_fn)
    return f"{persona}{_GUARDRAIL}" if persona else None
