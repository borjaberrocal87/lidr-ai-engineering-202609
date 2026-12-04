"""Render a supervisor run to a plain-text summary (Session 14).

Shared by the HTTP endpoint (``run_text``) and the CLI script so the UI, the
download and the terminal all show the same thing. Mirrors the Session 13
``render_run`` and the Session 12 ``trace_text`` idea: the server renders it once
and the UI just prints/downloads.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def render_run(state: Mapping[str, Any]) -> str:
    """Render the final supervisor state as a human-readable run summary."""

    lines = [
        "=" * 78,
        "SESSION 14 — SUPERVISOR MULTI-AGENT RUN",
        "=" * 78,
        f"estimation_id : {state.get('estimation_id') or '-'}",
        f"status        : {state.get('status') or '-'}",
        f"confidence    : {state.get('confidence')}",
        "",
        "ROUTING HISTORY",
    ]
    routing = state.get("routing_history") or []
    if not routing:
        lines.append("  (no routing recorded)")
    for record in routing:
        lines.append(
            f"  {record.get('step'):>2}. {record.get('next_agent')} "
            f"[{record.get('source')}] — {record.get('reason')}"
        )

    lines += ["", "AGENT CONTRIBUTIONS"]
    contributions = state.get("agent_contributions") or []
    if not contributions:
        lines.append("  (no contributions recorded)")
    for contribution in contributions:
        tool = contribution.get("tool") or "—"
        lines.append(
            f"  {contribution.get('step'):>2}. {contribution.get('agent')} · "
            f"{contribution.get('action')} · tool={tool} · "
            f"outcome={contribution.get('outcome')} · "
            f"{contribution.get('duration_ms')} ms — {contribution.get('summary')}"
        )

    lines += ["", "REQUIREMENTS"]
    requirements = state.get("requirements") or []
    if not requirements:
        lines.append("  (none)")
    for requirement in requirements:
        lines.append(f"  - {requirement}")

    lines += ["", "COMPONENTS"]
    components = state.get("components") or []
    if not components:
        lines.append("  (none)")
    for component in components:
        lines.append(f"  - {component.get('name')} [{component.get('category')}]")

    matches = state.get("budget_matches") or []
    lines += ["", f"BUDGET MATCHES ({len(matches)})"]
    if not matches:
        lines.append("  (none)")
    for match in matches:
        lines.append(
            f"  - {match.get('component')}: {match.get('amount')}h "
            f"(ref {match.get('reference_budget_id')}, distance {match.get('distance')})"
        )

    lines += ["", "ESTIMATE"]
    estimate = state.get("estimate") or {}
    estimate_components = estimate.get("components") or []
    if not estimate_components:
        lines.append("  (none)")
    for component in estimate_components:
        hours = component.get("estimated_hours")
        hours_text = "unbudgeted" if component.get("unbudgeted") else f"{hours}h"
        lines.append(
            f"  - {component.get('name')}: {hours_text} — "
            f"{component.get('rationale', '')}"
        )
    lines.append(f"  TOTAL: {estimate.get('total_hours', 0)}h")

    validation = state.get("validation") or {}
    if validation:
        lines += ["", "VALIDATION"]
        lines.append(f"  ok: {validation.get('ok')}")
        for issue in validation.get("issues") or []:
            lines.append(f"  - {issue}")

    decision = state.get("human_decision")
    if decision:
        lines += ["", "HUMAN DECISION"]
        lines.append(
            f"  decision: {decision.get('decision') or decision.get('action') or 'approve'}"
        )
        if decision.get("note"):
            lines.append(f"  note: {decision['note']}")

    errors = state.get("errors") or []
    if errors:
        lines += ["", "ERRORS / ISSUES"]
        lines += [f"  - {error}" for error in errors]

    return "\n".join(lines)


__all__ = ["render_run"]
