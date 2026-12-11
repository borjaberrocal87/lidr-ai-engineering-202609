#!/usr/bin/env python3
"""Session 13 - run the estimation graph over a transcript, end to end.

Drives the compiled LangGraph ``StateGraph``
(``app/generation/agentic/estimation_graph``) sequentially:

    extract_requirements -> classify_components -> search_budgets
      -> generate_estimate -> validate_and_consolidate

and prints the final state (node timeline -> requirements -> components ->
budget matches -> estimate -> status). This is the script that produces the
deliverable run/trace.

Persistence + observability (Levels 2):

* By default it opens the SAME Postgres the project uses (pgvector) as the
  checkpointer; pass ``--memory`` to use an in-process ``MemorySaver`` instead.
* Set ``LOGFIRE_TOKEN`` to export one span per node to Pydantic Logfire and get
  the trace link. With no token the spans run locally and export nothing; the
  node timeline still comes from the ``node_runs`` accumulator.

Cost discipline: debug the mechanics first with ``--memory --stub`` and the
simple transcript (only two cheap LLM calls, no Docker/Postgres); the deliverable
run uses the real checkpointer + retrieval on the complex transcript:

Multi-agent (live) mode: ``--live`` drives the multi-agent graph instead, pausing
at each human gate (structure review, then final review) and reading the decision
as JSON from stdin; ``--auto`` accepts every gate. It needs the real retrieval
stack (``estimate_one`` over the historical-task corpus); ``--stub`` only applies
to the 5-node "before" graph.

    # offline mechanics smoke (needs OPENAI_API_KEY only)
    uv run python scripts/run_graph_s13.py --memory --stub \\
        --transcript examples/session-12/sample_transcript_simple.txt

    # deliverable run (stack up + both corpora ingested)
    docker compose exec ai-service python scripts/run_graph_s13.py \\
        --transcript examples/session-12/sample_transcript_complex.txt \\
        --out examples/session-13/trace_complex.txt
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.dependencies import (  # noqa: E402
    get_async_openai_client,
    get_llm_wrapper,
    make_budget_search_backend,
    make_task_hours_estimator,
)
from app.generation.agentic.estimation_agent.schemas import SearchBudgetsArgs  # noqa: E402
from app.generation.agentic.estimation_agent.tools import BudgetSearchBackend  # noqa: E402
from app.generation.agentic.estimation_graph.build import (  # noqa: E402
    build_component_graph,
    build_graph,
)
from app.generation.agentic.estimation_graph.observability import configure_logfire  # noqa: E402
from app.generation.agentic.estimation_graph.render import render_run  # noqa: E402
from app.generation.rag.task_hours import distance_weighted_consensus  # noqa: E402

DEFAULT_TRANSCRIPT = ROOT / "examples" / "session-12" / "sample_transcript_complex.txt"
STUB_PATH = ROOT / "examples" / "session-12" / "offline_budget_stub.py"


def _load_stub_backend() -> BudgetSearchBackend:
    """Wrap the Session 12 offline retrieval fixture as a BudgetSearchBackend."""
    spec = importlib.util.spec_from_file_location("s13_offline_budget_stub", STUB_PATH)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Could not load the offline stub from {STUB_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    async def backend(args: SearchBudgetsArgs) -> list[dict[str, Any]]:
        filters = None
        if args.filters and (args.filters.sectors or args.filters.component_type):
            filters = {
                "sectors": args.filters.sectors,
                "component_type": args.filters.component_type,
            }
        return module.search_budgets_stub(args.query, filters)

    return backend


async def _run(graph: Any, transcript: str, estimation_id: str) -> dict[str, Any]:
    config = {"configurable": {"thread_id": estimation_id}}
    return await graph.ainvoke(
        {"transcript": transcript, "estimation_id": estimation_id},
        config,
    )


def _default_decision(gate: dict[str, Any]) -> dict[str, Any]:
    """Decisión por defecto de un gate: aceptar lo propuesto."""
    if gate.get("gate") == "structure_review":
        return {"approved": True}
    return {"validated": True, "want_proposal": False}


def _read_decision(gate: dict[str, Any]) -> dict[str, Any]:
    """Lee la decisión humana por stdin (JSON); Enter acepta la propuesta."""
    print("\nDecisión para el gate (JSON; Enter acepta lo propuesto):")
    raw = input("> ").strip()
    if not raw:
        return _default_decision(gate)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"JSON inválido ({exc}); se acepta lo propuesto por defecto.")
        return _default_decision(gate)


async def _run_live(
    graph: Any,
    transcript: str,
    estimation_id: str,
    *,
    auto: bool,
) -> dict[str, Any]:
    """Conduce el flujo multi-agente parándose en cada gate humano."""
    from langgraph.types import Command

    config = {"configurable": {"thread_id": estimation_id}}
    await graph.ainvoke({"transcript": transcript, "estimation_id": estimation_id}, config)
    while True:
        snapshot = await graph.aget_state(config)
        interrupts = getattr(snapshot, "interrupts", ()) or ()
        if not interrupts:
            break
        gate = getattr(interrupts[0], "value", None) or {}
        print(f"\n=== GATE HUMANO: {gate.get('gate')} ===")
        print(json.dumps(gate, indent=2, ensure_ascii=False, default=str))
        decision = _default_decision(gate) if auto else _read_decision(gate)
        await graph.ainvoke(Command(resume=decision), config)
    return getattr(snapshot, "values", {}) or {}


async def _with_checkpointer(args: argparse.Namespace, runner: Any) -> dict[str, Any]:
    """Ejecuta ``runner`` con un MemorySaver o el checkpointer de Postgres."""
    if args.memory:
        from langgraph.checkpoint.memory import MemorySaver

        return await runner(MemorySaver())
    from app.generation.agentic.estimation_graph.checkpointer import open_checkpointer

    async with open_checkpointer() as checkpointer:
        return await runner(checkpointer)


async def _main_async(args: argparse.Namespace) -> int:
    transcript_path = Path(args.transcript)
    if not transcript_path.is_file():
        print(f"ERROR: transcript not found: {transcript_path}", file=sys.stderr)
        return 1
    transcript = transcript_path.read_text(encoding="utf-8")
    estimation_id = args.estimation_id or f"s13-{transcript_path.stem}"

    configure_logfire()  # no FastAPI app in the CLI; spans + httpx only.

    settings = get_settings()
    wrapper = get_llm_wrapper()
    print(f"transcript    : {transcript_path}")
    print(f"checkpointer  : {'MemorySaver' if args.memory else 'AsyncPostgresSaver'}")
    print(f"modo          : {'multi-agente (gates)' if args.live else '5 nodos (before)'}")
    print(f"estimation_id : {estimation_id}\n")

    if args.live:
        if args.stub:
            print(
                "ERROR: --stub no aplica al flujo multi-agente (necesita estimate_one real).",
                file=sys.stderr,
            )
            return 1
        task_hours_estimator = make_task_hours_estimator()
        recovery_backend = make_budget_search_backend(
            top_k=settings.agent_search_top_k,
            distance_threshold=settings.agent_search_distance_threshold,
        )
        if task_hours_estimator is None or recovery_backend is None:
            print(
                "ERROR: no hay infraestructura de embeddings para el flujo multi-agente.",
                file=sys.stderr,
            )
            return 1

        async def _live(checkpointer: Any) -> dict[str, Any]:
            graph = build_graph(
                llm_wrapper=wrapper,
                task_hours_estimator=task_hours_estimator,
                recovery_backend=recovery_backend,
                consensus_fn=distance_weighted_consensus,
                openai_client=get_async_openai_client(),
                checkpointer=checkpointer,
            )
            return await _run_live(graph, transcript, estimation_id, auto=args.auto)

        state = await _with_checkpointer(args, _live)
    else:
        if args.stub:
            backend: BudgetSearchBackend | None = _load_stub_backend()
        else:
            backend = make_budget_search_backend(
                top_k=settings.graph_search_top_k,
                distance_threshold=settings.graph_search_distance_threshold,
            )
        if backend is None:
            print(
                "ERROR: no budget search backend (missing embeddings configuration).",
                file=sys.stderr,
            )
            return 1

        async def _before(checkpointer: Any) -> dict[str, Any]:
            graph = build_component_graph(
                llm_wrapper=wrapper,
                backend=backend,
                checkpointer=checkpointer,
            )
            return await _run(graph, transcript, estimation_id)

        state = await _with_checkpointer(args, _before)

    rendered = render_run(state)
    print(rendered)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
        print(f"\n(run written to {out_path})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Session 13 estimation graph.")
    parser.add_argument(
        "--transcript",
        default=str(DEFAULT_TRANSCRIPT),
        help="Path to a meeting transcript .txt (default: the complex one from S12).",
    )
    parser.add_argument(
        "--estimation-id",
        help="thread_id for the checkpointer (default derived from the transcript name).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Drive the multi-agent flow (human gates) instead of the 5-node graph.",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="In --live, accept every gate automatically (no stdin prompts).",
    )
    parser.add_argument(
        "--memory",
        action="store_true",
        help="Use an in-process MemorySaver instead of the Postgres checkpointer.",
    )
    parser.add_argument(
        "--stub",
        action="store_true",
        help="Use the offline retrieval stub (no database for search_budgets).",
    )
    parser.add_argument(
        "--out",
        default=str(ROOT / "examples" / "session-13" / "trace_complex.txt"),
        help="Write the rendered run to this file.",
    )
    args = parser.parse_args()
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
