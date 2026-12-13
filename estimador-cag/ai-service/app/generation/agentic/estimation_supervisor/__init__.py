"""Session 14 — the supervisor multi-agent estimation flow.

A supervisor that routes at runtime over four specialised agents, each holding
only the tools it needs, plus a human-in-the-loop gate that pauses on a
confidence signal. It reorganises the Session 13 "before" graph (the five
sequential nodes kept in ``estimation_graph``) without touching the live graph.

This package never imports ``app.dependencies`` or ``app.generation.rag``: every
agent and the supervisor are factories that receive their dependencies injected
by the composition root (``app/dependencies.py`` / the app lifespan), which keeps
``tests/test_layering.py`` green without new exceptions.
"""

from __future__ import annotations

from typing import Any

__all__ = ["build_supervisor_graph", "render_run"]


def build_supervisor_graph(*args: Any, **kwargs: Any) -> Any:  # pragma: no cover
    """Lazy re-export of :func:`estimation_supervisor.build.build_supervisor_graph`."""

    from app.generation.agentic.estimation_supervisor.build import (
        build_supervisor_graph as _build,
    )

    return _build(*args, **kwargs)


def render_run(*args: Any, **kwargs: Any) -> Any:  # pragma: no cover
    """Lazy re-export of :func:`estimation_supervisor.render.render_run`."""

    from app.generation.agentic.estimation_supervisor.render import render_run as _render

    return _render(*args, **kwargs)
