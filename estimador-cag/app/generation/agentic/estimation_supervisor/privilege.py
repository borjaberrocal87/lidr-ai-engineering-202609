"""Minimum privilege over tools + the audit trail (Session 14).

"Each agent only accesses its own tools" is a sentence until something enforces
it. This module is the enforcement: a declarative allowlist per agent and a
guarded dispatcher that checks the table BEFORE executing and records every
attempt — allowed or denied — as a structlog event.

Why privilege matters beyond security hygiene: the session's argument is that a
single decision space holding eight or twelve tools makes the model choose worse.
Each agent here sees at most ONE tool, so there is nothing to get wrong. The
safety property and the accuracy property come from the same split.

The audit shape is fixed on purpose: every action emits an ``agent_action`` event
with the same key set, so a whole run replays from the log in order. Denials
additionally emit ``agent_privilege_denied`` at error level, so they surface
without needing to know the estimation id.

The dispatch delegates to the Session 12 ``dispatch_tool`` — this session
redistributes those tools, it does not create new ones. ``dispatch_tool`` is
imported at module level ON PURPOSE: it is the seam the tests wrap with a spy to
prove a denied call never reaches the real dispatcher.
"""

from __future__ import annotations

import hashlib
import json
from time import perf_counter
from typing import Any, cast

import structlog

from app.config import get_settings
from app.generation.agentic.estimation_agent.tools import dispatch_tool

log = structlog.get_logger(__name__)


# The exercise names four specialists over the Session 12 tools. No new tools.
AGENT_PRIVILEGES: dict[str, frozenset[str]] = {
    # Routes only. Holding no tools is what keeps the supervisor a router rather
    # than a fifth worker that happens to also dispatch.
    "supervisor": frozenset(),
    # NO business tools: pure reasoning over the transcript. The emptiness of
    # this row is the point, not an oversight.
    "requirements_extractor": frozenset(),
    "budget_searcher": frozenset({"search_budgets"}),
    "estimate_generator": frozenset({"calculate_estimate"}),
    "coherence_validator": frozenset({"validate_estimate"}),
}


class PrivilegeViolation(RuntimeError):
    """An agent attempted a tool outside its declared allowlist."""

    def __init__(self, agent: str, tool: str, allowed: frozenset[str]) -> None:
        self.agent = agent
        self.tool = tool
        self.allowed = allowed
        super().__init__(
            f"agent {agent!r} attempted tool {tool!r}; its declared privilege is "
            f"{sorted(allowed) or 'NO tools'}"
        )


def allowed_tools(agent: str) -> frozenset[str]:
    """The tools ``agent`` may call. An unknown agent has no privilege at all."""

    return AGENT_PRIVILEGES.get(agent, frozenset())


def assert_allowed(agent: str, tool: str) -> None:
    """Raise ``PrivilegeViolation`` unless ``tool`` is in ``agent``'s allowlist."""

    allowed = allowed_tools(agent)
    if tool not in allowed:
        raise PrivilegeViolation(agent, tool, allowed)


def _digest(args: dict[str, Any]) -> str:
    """Short, stable fingerprint of a tool call's arguments."""

    canonical = json.dumps(args, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _preview(args: dict[str, Any]) -> str:
    limit = get_settings().supervisor_audit_args_preview_chars
    return json.dumps(args, sort_keys=True, default=str)[:limit]


def record_model_action(
    agent: str,
    action: str,
    *,
    step: int,
    summary: str,
    estimation_id: str | None = None,
    duration_ms: int | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Audit a MODEL-only action (no tool) and return its contribution row.

    Without this the tool-free agents (the extractor, the supervisor) would be
    invisible in the trail, and "the run is reconstructible from the log" would
    quietly stop being true.
    """

    log.info(
        "agent_action",
        estimation_id=estimation_id,
        step=step,
        agent=agent,
        tool=None,
        action=action,
        outcome="ok",
        model=model,
        summary=summary,
        duration_ms=duration_ms,
    )
    return {
        "step": step,
        "agent": agent,
        "action": action,
        "tool": None,
        "outcome": "ok",
        "summary": summary,
        "args_digest": None,
        "duration_ms": duration_ms,
    }


async def guarded_dispatch(
    agent: str,
    tool: str,
    raw_args: dict[str, Any],
    *,
    backend: Any | None = None,
    consensus_fn: Any | None = None,
    step: int = 0,
    estimation_id: str | None = None,
) -> dict[str, Any]:
    """Check the allowlist BEFORE executing ``tool`` and record the attempt.

    Returns a dict with ``outcome`` (``"ok"`` | ``"denied"`` | ``"error"``),
    ``result`` (the tool payload, or ``None``), ``summary`` and the ``contribution``
    row ready to append to ``agent_contributions``. A denial never raises and never
    reaches ``dispatch_tool``: an agent reaching outside its privilege is a prompt
    bug, not a reason to lose the whole run — but it is recorded, not swallowed.
    """

    digest = _digest(raw_args)
    started = perf_counter()

    try:
        assert_allowed(agent, tool)
    except PrivilegeViolation as exc:
        duration_ms = int((perf_counter() - started) * 1000)
        log.error(
            "agent_privilege_denied",
            estimation_id=estimation_id,
            step=step,
            agent=agent,
            tool=tool,
            args=_preview(raw_args),
        )
        log.info(
            "agent_action",
            estimation_id=estimation_id,
            step=step,
            agent=agent,
            tool=tool,
            action=tool,
            outcome="denied",
            summary=str(exc),
            args_digest=digest,
            duration_ms=duration_ms,
        )
        return {
            "tool": tool,
            "outcome": "denied",
            "result": None,
            "error": str(exc),
            "summary": f"DENIED: {exc}",
            "args_digest": digest,
            "duration_ms": duration_ms,
            "contribution": {
                "step": step,
                "agent": agent,
                "action": tool,
                "tool": tool,
                "outcome": "denied",
                "summary": str(exc),
                "args_digest": digest,
                "duration_ms": duration_ms,
            },
        }

    try:
        result = await dispatch_tool(
            tool,
            raw_args,
            backend=cast(Any, backend),
            consensus_fn=cast(Any, consensus_fn),
        )
        outcome = "ok"
        error = None
        summary = str(result.get("summary") or "")
    except Exception as exc:
        result = None
        outcome = "error"
        error = str(exc)
        summary = f"tool {tool!r} failed: {exc}"

    duration_ms = int((perf_counter() - started) * 1000)
    log.info(
        "agent_action",
        estimation_id=estimation_id,
        step=step,
        agent=agent,
        tool=tool,
        action=tool,
        outcome=outcome,
        summary=summary,
        args_digest=digest,
        duration_ms=duration_ms,
    )
    return {
        "tool": tool,
        "outcome": outcome,
        "result": result,
        "error": error,
        "summary": summary,
        "args_digest": digest,
        "duration_ms": duration_ms,
        "contribution": {
            "step": step,
            "agent": agent,
            "action": tool,
            "tool": tool,
            "outcome": outcome,
            "summary": summary,
            "args_digest": digest,
            "duration_ms": duration_ms,
        },
    }


__all__ = [
    "AGENT_PRIVILEGES",
    "PrivilegeViolation",
    "allowed_tools",
    "assert_allowed",
    "guarded_dispatch",
    "record_model_action",
]
