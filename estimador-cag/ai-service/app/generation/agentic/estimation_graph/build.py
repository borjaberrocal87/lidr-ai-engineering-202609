"""Cablea y compila el grafo de estimación multi-agente (Sesión 13, en directo).

El grafo del pre-ejercicio eran cinco nodos secuenciales por componente
(``build_component_graph``, conservado abajo como el "before"). La sesión en
directo lo re-expresa como un pipeline de AGENTES ESPECIALIZADOS con dos
handovers explícitos y dos gates humanos:

    START -> classifier_agent
    classifier_agent      --Command(goto)--> structure_agent      (HANDOVER 1)
    structure_agent       --edge-->          human_gate_structure (interrupt #1)
    human_gate_structure  --Send fan-out-->  estimate_task_hours x N (paralelo)
    estimate_task_hours   --edge-->          recover_and_handover (join)
    recover_and_handover  --Command(goto)--> analysis_agent       (HANDOVER 2)
    analysis_agent        --edge-->          human_gate_analysis  (interrupt #2)
    human_gate_analysis   --conditional-->   proposal_agent | END

Dos nodos enrutan con ``Command(goto=..., update=...)`` — los handovers que pasan
control Y estado. Dos nodos llaman a ``interrupt()`` — los gates humanos. El
fan-out usa la API ``Send`` (una rama por tarea aprobada) con el reducer keyed
``merge_task_hours`` acumulando resultados. El checkpointer es OBLIGATORIO: los
interrupts persisten el estado a través de las pausas humanas.

Los nodos del pre-ejercicio siguen en ``nodes.py`` como el "before"; simplemente
ya no se cablean aquí.
"""

from __future__ import annotations

from typing import Any, cast

import structlog
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.config import get_settings
from app.foundation.llm.wrapper import LLMWrapper
from app.generation.agentic.estimation_agent.tools import (
    BudgetSearchBackend,
    ConsensusFn,
)
from app.generation.agentic.estimation_graph.agents import (
    human_gate_analysis,
    human_gate_structure,
    make_analysis_node,
    make_classifier_node,
    make_estimate_task_hours_node,
    make_proposal_node,
    make_recover_and_handover_node,
    make_structure_node,
)
from app.generation.agentic.estimation_graph.nodes import (
    make_classify_components_node,
    make_extract_requirements_node,
    make_generate_estimate_node,
    make_search_budgets_node,
    make_validate_and_consolidate_node,
)
from app.generation.agentic.estimation_graph.state import EstimationState

log = structlog.get_logger(__name__)


# --------------------------------------------------------------------------- #
# Edges del flujo multi-agente                                                 #
# --------------------------------------------------------------------------- #
def fan_out_hours(state: EstimationState) -> list[Send] | str:
    """Edge condicional tras el gate 1: un ``Send`` por tarea aprobada.

    Cada ``Send`` lleva una única tarea como estado de su rama, de modo que
    ``estimate_task_hours`` corre una vez por tarea EN PARALELO. Sin tareas
    aprobadas enruta directo al join para que el grafo nunca se atasque.
    """
    modules = state.get("approved_modules") or []
    sends = [
        Send(
            "estimate_task_hours",
            {
                "module": module["name"],
                "task": task["name"],
                "description": task.get("description"),
            },
        )
        for module in modules
        for task in (module.get("tasks") or [])
        if task.get("name")
    ]
    return sends or "recover_and_handover"


def route_after_gate2(state: EstimationState) -> str:
    """Edge condicional tras el gate 2: redactar propuesta, o terminar.

    Enruta al ``proposal_agent`` (bonus) solo cuando está habilitado Y la persona
    la pidió en el gate final; en caso contrario la ejecución termina.
    """
    settings = get_settings()
    decision = state.get("gate2_decision") or {}
    if settings.graph_proposal_enabled and decision.get("want_proposal"):
        return "proposal"
    return "end"


def build_graph(
    *,
    llm_wrapper: LLMWrapper,
    task_hours_estimator: Any,
    recovery_backend: BudgetSearchBackend,
    consensus_fn: ConsensusFn,
    openai_client: Any,
    checkpointer: Any | None = None,
    personas_enabled: bool | None = None,
) -> Any:
    """Construye y compila el grafo de estimación multi-agente.

    ``checkpointer`` persiste el estado por ``thread_id`` (``AsyncPostgresSaver``
    en la app, ``MemorySaver`` en tests). Es OBLIGATORIO para que los interrupts
    puedan reanudarse; un ``None`` compila pero no puede pausar/reanudar en los
    gates humanos.
    """
    settings = get_settings()
    personas = settings.graph_personas_enabled if personas_enabled is None else personas_enabled

    classifier = make_classifier_node(
        llm_wrapper,
        model=settings.graph_classifier_model,
        temperature=settings.temperature,
        max_tokens=settings.graph_classifier_max_tokens,
        personas_enabled=personas,
    )
    structure = make_structure_node(
        openai_client,
        model=settings.agent_model,
        effort_by_complexity=settings.graph_structure_effort_by_complexity,
        default_effort=settings.agent_reasoning_effort,
        personas_enabled=personas,
    )
    task_hours = make_estimate_task_hours_node(task_hours_estimator)
    recover = make_recover_and_handover_node(
        client=openai_client,
        backend=recovery_backend,
        consensus_fn=consensus_fn,
        model=settings.agent_model,
        reasoning_effort=settings.agent_reasoning_effort,
        max_iterations=settings.agent_max_iterations,
        low_reliability=settings.agent_recovery_reliability_threshold,
        personas_enabled=personas,
    )
    analysis = make_analysis_node(
        llm_wrapper,
        model=settings.graph_analysis_model,
        temperature=settings.temperature,
        max_tokens=settings.graph_analysis_max_tokens,
        personas_enabled=personas,
    )
    proposal = make_proposal_node(
        llm_wrapper,
        model=settings.graph_proposal_model,
        temperature=settings.temperature,
        max_tokens=settings.graph_proposal_max_tokens,
        personas_enabled=personas,
    )

    builder = StateGraph(EstimationState)
    builder.add_node("classifier_agent", cast(Any, classifier))
    builder.add_node("structure_agent", cast(Any, structure))
    builder.add_node("human_gate_structure", cast(Any, human_gate_structure))
    builder.add_node("estimate_task_hours", cast(Any, task_hours))
    builder.add_node("recover_and_handover", cast(Any, recover))
    builder.add_node("analysis_agent", cast(Any, analysis))
    builder.add_node("human_gate_analysis", cast(Any, human_gate_analysis))
    builder.add_node("proposal_agent", cast(Any, proposal))

    builder.add_edge(START, "classifier_agent")
    # classifier → structure es un HANDOVER Command(goto) (sin edge estático).
    builder.add_edge("structure_agent", "human_gate_structure")
    # Gate 1 → fan-out de una rama por tarea aprobada.
    builder.add_conditional_edges(
        "human_gate_structure",
        fan_out_hours,
        ["estimate_task_hours", "recover_and_handover"],
    )
    # Todas las ramas del fan-out confluyen en recover_and_handover (una vez por
    # super-step).
    builder.add_edge("estimate_task_hours", "recover_and_handover")
    # recover → analysis es un HANDOVER Command(goto) (sin edge estático).
    builder.add_edge("analysis_agent", "human_gate_analysis")
    # Gate 2 → propuesta (bonus) o END.
    builder.add_conditional_edges(
        "human_gate_analysis",
        route_after_gate2,
        {"proposal": "proposal_agent", "end": END},
    )
    builder.add_edge("proposal_agent", END)

    return builder.compile(checkpointer=checkpointer)


# --------------------------------------------------------------------------- #
# Grafo del pre-ejercicio (el "before"), conservado como referencia            #
# --------------------------------------------------------------------------- #
def route_on_status(state: EstimationState) -> str:
    """Router del edge condicional del "before": ramifica por ``status`` (Level 3)."""
    return "needs_review" if state.get("status") == "needs_review" else "validated"


def build_component_graph(
    *,
    llm_wrapper: LLMWrapper,
    backend: BudgetSearchBackend,
    checkpointer: Any | None = None,
) -> Any:
    """Compila el grafo de 5 nodos por componente (el "before" de la sesión)."""
    settings = get_settings()
    extract = make_extract_requirements_node(
        llm_wrapper,
        model=settings.graph_extraction_model,
        max_tokens=settings.graph_extraction_max_tokens,
        temperature=settings.temperature,
    )
    classify = make_classify_components_node(
        llm_wrapper,
        model=settings.graph_extraction_model,
        max_tokens=settings.graph_extraction_max_tokens,
        temperature=settings.temperature,
    )

    builder = StateGraph(EstimationState)
    builder.add_node("extract_requirements", cast(Any, extract))
    builder.add_node("classify_components", cast(Any, classify))
    builder.add_node("search_budgets", cast(Any, make_search_budgets_node(backend)))
    builder.add_node("generate_estimate", cast(Any, make_generate_estimate_node()))
    builder.add_node(
        "validate_and_consolidate",
        cast(Any, make_validate_and_consolidate_node()),
    )

    builder.add_edge(START, "extract_requirements")
    builder.add_edge("extract_requirements", "classify_components")
    builder.add_edge("classify_components", "search_budgets")
    builder.add_edge("search_budgets", "generate_estimate")
    builder.add_edge("generate_estimate", "validate_and_consolidate")
    builder.add_conditional_edges(
        "validate_and_consolidate",
        route_on_status,
        {"validated": END, "needs_review": END},
    )

    return builder.compile(checkpointer=checkpointer)
