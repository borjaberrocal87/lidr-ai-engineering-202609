#!/usr/bin/env python3
"""Session 14 - run the SUPERVISOR multi-agent flow end to end.

Drives the compiled supervisor graph
(``app/generation/agentic/estimation_supervisor``) and prints the four things the
exercise asks you to be able to see:

1. ROUTING - every supervisor decision, its reason, and whether the model's choice
   stood or was overridden by the legality guard (``routing_history``).
2. TOOL PRIVILEGE - the declared allowlist per agent.
3. AUDIT TRAIL - every agent action (model or tool), including any DENIED one.
4. HUMAN REVIEW - whether the gate tripped, why, and what decision resumed it.

The pause here is CONDITIONAL: a well-grounded transcript runs straight through and
never stops. Use ``sample_transcript_edge_case.txt`` to see the gate fire.

Run variants::

    # Offline smoke: no DB, canned retrieval (still needs OPENAI_API_KEY for the
    # router + extraction)
    uv run python scripts/run_supervisor_s14.py --memory --stub \\
        --transcript examples/session-14/sample_transcript_happy_path.txt

    # Deliverable run: real retrieval + Postgres checkpointer
    docker compose exec ai-service python scripts/run_supervisor_s14.py \\
        --transcript examples/session-14/sample_transcript_edge_case.txt \\
        --out examples/session-14/trace_edge_case.txt

    # Offline gate demo: no precedent in the corpus (`--stub-empty`), pause and
    # reject the automatic estimate
    uv run python scripts/run_supervisor_s14.py --memory --stub-empty \\
        --transcript examples/session-14/sample_transcript_edge_case.txt \\
        --decision reject --out examples/session-14/trace_edge_case.txt

    # Level 3 demo: an agent reaches for a tool it does not hold and the denial
    # lands in the audit log without killing the run
    uv run python scripts/run_supervisor_s14.py --memory --stub --violate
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

from langgraph.types import Command  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.dependencies import get_llm_wrapper, make_budget_search_backend  # noqa: E402
from app.generation.agentic.estimation_agent.schemas import SearchBudgetsArgs  # noqa: E402
from app.generation.agentic.estimation_agent.tools import BudgetSearchBackend  # noqa: E402
from app.generation.agentic.estimation_graph.observability import configure_logfire  # noqa: E402
from app.generation.agentic.estimation_supervisor.build import (  # noqa: E402
    build_supervisor_graph,
)
from app.generation.agentic.estimation_supervisor.privilege import (  # noqa: E402
    AGENT_PRIVILEGES,
    guarded_dispatch,
)
from app.generation.agentic.estimation_supervisor.render import render_run  # noqa: E402

DEFAULT_TRANSCRIPT = ROOT / "examples" / "session-14" / "sample_transcript_edge_case.txt"
STUB_PATH = ROOT / "examples" / "session-12" / "offline_budget_stub.py"
_THREAD_PREFIX = "s14"


def _load_stub_backend() -> BudgetSearchBackend:
    """Wrap the Session 12 offline retrieval fixture as a BudgetSearchBackend."""

    spec = importlib.util.spec_from_file_location("s14_offline_budget_stub", STUB_PATH)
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


def _thread_config(estimation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{_THREAD_PREFIX}:{estimation_id}"}}


def _empty_backend() -> BudgetSearchBackend:
    """Retrieval that finds nothing: simulates a transcript with no precedent.

    The Session 12 stub is deliberately generous (it matches on the category
    word), so with the offline stub almost every component looks grounded. This
    backend models the opposite: a corpus with no historical analog, which is
    exactly the condition that must trip the human review gate.
    """

    async def backend(_args: SearchBudgetsArgs) -> list[dict[str, Any]]:
        return []

    return backend


async def _probe_violation(backend: BudgetSearchBackend) -> None:
    """Level 3 demo: an agent reaches for a tool it does not hold."""

    print("\n=== NIVEL 3 · SONDA DE PRIVILEGIO ===")
    outcome = await guarded_dispatch(
        "requirements_extractor",
        "search_budgets",
        {"query": "this agent holds no business tools", "filters": None},
        backend=backend,
        step=0,
        estimation_id="privilege-probe",
    )
    print(f"outcome: {outcome['outcome']} — {outcome['summary']}")
    print("(la denegación queda en el log como 'agent_privilege_denied')\n")


def _render_review(review: dict[str, Any]) -> str:
    """Render one human-review checkpoint (the payload + the decision taken)."""

    payload = review.get("payload") or {}
    decision = review.get("decision")
    lines = [
        "=" * 78,
        "HUMAN REVIEW — la puerta se disparó",
        "=" * 78,
        f"gate       : {payload.get('gate', '-')}",
        f"confidence : {payload.get('confidence')}",
        f"threshold  : {payload.get('threshold')}",
        "reasons:",
    ]
    reasons = payload.get("reasons") or []
    if reasons:
        lines += [f"  - {reason}" for reason in reasons]
    else:
        lines.append("  (no reasons recorded)")
    lines.append(f"decision   : {decision if decision is not None else '(pendiente)'}")
    return "\n".join(lines)


async def _run(
    graph: Any,
    transcript: str,
    estimation_id: str,
    *,
    decision: str,
    overrides: dict[str, Any] | None,
    pause_only: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = _thread_config(estimation_id)
    await graph.ainvoke({"transcript": transcript, "estimation_id": estimation_id}, config)
    resumed = 0
    reviews: list[dict[str, Any]] = []
    while True:
        snapshot = await graph.aget_state(config)
        interrupts = getattr(snapshot, "interrupts", ()) or ()
        if not interrupts:
            break
        payload = getattr(interrupts[0], "value", None) or {}
        print("\n=== REVISIÓN HUMANA · la puerta se ha disparado ===")
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        if pause_only:
            reviews.append({"payload": payload, "decision": None})
            print("\n(--pause-only: ejecución dejada pausada en el checkpoint)")
            break
        resume_payload: dict[str, Any] = {"decision": decision}
        if overrides:
            resume_payload["estimate_overrides"] = overrides
        print(f"\nReanudando con decisión: {decision}")
        await graph.ainvoke(Command(resume=resume_payload), config)
        reviews.append({"payload": payload, "decision": decision})
        resumed += 1
    print(f"\nrevisiones humanas reanudadas: {resumed}")
    return getattr(snapshot, "values", {}) or {}, reviews


async def _with_checkpointer(
    args: argparse.Namespace, runner: Any
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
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
    estimation_id = args.estimation_id or f"{_THREAD_PREFIX}-{transcript_path.stem}"

    configure_logfire()  # no FastAPI app in the CLI; spans + httpx only.

    settings = get_settings()
    if args.stub_empty:
        backend: BudgetSearchBackend | None = _empty_backend()
    elif args.stub:
        backend = _load_stub_backend()
    else:
        backend = make_budget_search_backend(
            top_k=settings.graph_search_top_k,
            distance_threshold=settings.graph_search_distance_threshold,
        )
    if backend is None:
        print(
            "ERROR: no budget search backend (missing embeddings configuration).", file=sys.stderr
        )
        return 1

    overrides = json.loads(args.overrides) if args.overrides else None

    print(f"transcript    : {transcript_path}")
    print(f"checkpointer  : {'MemorySaver' if args.memory else 'AsyncPostgresSaver'}")
    print(f"estimation_id : {estimation_id}")
    print(
        f"competition   : {'ON' if args.competition else 'off'} "
        f"(patrón de competición, rango en vez de media)"
    )
    print(
        f"persistence   : {'ON' if args.persistence else 'off'} "
        f"(sandboxing de escritura: save_estimate irreversible tras la puerta)"
    )
    print("tool privileges:")
    for agent, tools in AGENT_PRIVILEGES.items():
        print(f"  - {agent}: {sorted(tools) or '(none)'}")

    if args.violate:
        await _probe_violation(backend)

    async def _build(checkpointer: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        graph = build_supervisor_graph(
            llm_wrapper=get_llm_wrapper(),
            backend=backend,
            checkpointer=checkpointer,
            competitive=args.competition,
            sandboxed=args.persistence,
        )
        return await _run(
            graph,
            transcript,
            estimation_id,
            decision=args.decision,
            overrides=overrides,
            pause_only=args.pause_only,
        )

    state, reviews = await _with_checkpointer(args, _build)
    rendered = render_run(state)
    print("\n" + rendered)

    divergence = state.get("divergence")
    if divergence:
        print("\n=== COMPETICIÓN · DIVERGENCIA (S14 live) ===")
        print(json.dumps(divergence, indent=2, ensure_ascii=False, default=str))
        estimate = state.get("estimate") or {}
        if estimate.get("range"):
            print(f"range: {estimate['range']['low']}..{estimate['range']['high']}h")

    saved = state.get("saved")
    if saved is not None:
        print("\n=== PERSISTENCIA · SANDBOX (S14 live) ===")
        print(json.dumps(saved, indent=2, ensure_ascii=False, default=str))

    if args.out:
        # The delivered trace is self-contained: every human pause (payload +
        # decision) precedes the final rendered state.
        sections = [_render_review(review) for review in reviews]
        out_text = "\n\n".join([*sections, rendered])
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(out_text + "\n", encoding="utf-8")
        print(f"\nrun escrito en: {out_path}")
    return 0


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Session 14 supervisor flow.")
    parser.add_argument("--transcript", default=str(DEFAULT_TRANSCRIPT))
    parser.add_argument("--estimation-id", default=None)
    parser.add_argument("--memory", action="store_true", help="In-process MemorySaver.")
    parser.add_argument("--stub", action="store_true", help="Offline retrieval stub.")
    parser.add_argument(
        "--stub-empty",
        action="store_true",
        help="Offline retrieval that finds nothing (no-precedent condition).",
    )
    parser.add_argument("--out", default=None, help="Write the rendered run here.")
    parser.add_argument(
        "--decision",
        choices=("approve", "adjust", "reject"),
        default="approve",
        help="Human decision used to resume a tripped gate.",
    )
    parser.add_argument("--overrides", default=None, help="JSON of estimate overrides.")
    parser.add_argument(
        "--pause-only",
        action="store_true",
        help="Stop at the gate instead of resuming.",
    )
    parser.add_argument(
        "--violate",
        action="store_true",
        help="Level 3: probe a denied tool call before the run.",
    )
    parser.add_argument(
        "--competition",
        action="store_true",
        help="S14 live: run the estimate as a two-estimator competition (range, not average).",
    )
    parser.add_argument(
        "--persistence",
        action="store_true",
        help="S14 live: append the sandboxed persistence_agent (save_estimate) after the gate.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_main_async(_parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
