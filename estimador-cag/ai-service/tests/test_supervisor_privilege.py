"""Tool privilege: the allowlist is enforced BEFORE the dispatcher runs."""

from __future__ import annotations

from typing import Any

import pytest

from app.generation.agentic.estimation_supervisor import privilege
from app.generation.agentic.estimation_supervisor.privilege import (
    AGENT_PRIVILEGES,
    PrivilegeViolation,
    allowed_tools,
    assert_allowed,
    guarded_dispatch,
)


def test_allowlist_shape() -> None:
    assert allowed_tools("requirements_extractor") == frozenset()
    assert allowed_tools("supervisor") == frozenset()
    assert allowed_tools("budget_searcher") == frozenset({"search_budgets"})
    assert allowed_tools("estimate_generator") == frozenset({"calculate_estimate"})
    assert allowed_tools("coherence_validator") == frozenset({"validate_estimate"})
    assert allowed_tools("unknown-agent") == frozenset()
    assert "search_budgets" in AGENT_PRIVILEGES["budget_searcher"]


def test_assert_allowed_raises_outside_the_allowlist() -> None:
    assert_allowed("budget_searcher", "search_budgets")
    with pytest.raises(PrivilegeViolation):
        assert_allowed("requirements_extractor", "search_budgets")


async def test_denied_call_never_reaches_the_real_dispatcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def spy(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        return {"ok": True}

    monkeypatch.setattr(privilege, "dispatch_tool", spy)
    outcome = await guarded_dispatch(
        "requirements_extractor",
        "search_budgets",
        {"query": "x", "filters": None},
        step=1,
    )

    assert called is False
    assert outcome["outcome"] == "denied"
    assert outcome["result"] is None
    assert outcome["contribution"]["outcome"] == "denied"
    # The denied attempt still carries an identity for the audit trail.
    assert outcome["contribution"]["args_digest"]


async def test_allowed_call_dispatches_and_records_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_dispatch(tool: str, raw_args: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        assert tool == "search_budgets"
        return {"items": [], "count": 0, "summary": "none"}

    monkeypatch.setattr(privilege, "dispatch_tool", fake_dispatch)
    outcome = await guarded_dispatch(
        "budget_searcher",
        "search_budgets",
        {"query": "x", "filters": None},
        step=2,
        estimation_id="est-1",
    )

    assert outcome["outcome"] == "ok"
    assert outcome["result"]["summary"] == "none"
    assert outcome["contribution"]["agent"] == "budget_searcher"


async def test_tool_failure_is_a_soft_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("backend down")

    monkeypatch.setattr(privilege, "dispatch_tool", boom)
    outcome = await guarded_dispatch("budget_searcher", "search_budgets", {"query": "x"})

    assert outcome["outcome"] == "error"
    assert "backend down" in (outcome["error"] or "")
