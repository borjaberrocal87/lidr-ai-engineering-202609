"""``/api/v1/supervisor`` — the Session 14 multi-agent flow.

Three verbs over one ``thread_id``:

* ``POST /supervisor/estimate/from-transcript`` — START. Runs until the estimate
  is done, or until the review gate trips. A tripped gate comes back with
  ``status="awaiting_human_review"``.
* ``POST /supervisor/estimations/{estimation_id}/resume`` — RESUME with the human's
  decision (approve / adjust / reject). 409 when nothing is pending.
* ``GET /supervisor/estimations/{estimation_id}/state`` — read the snapshot, so a
  UI can recover a paused run after any delay.

The contract toward the business backend is unchanged — transcript in, estimate
plus ``status`` out. The supervisor, the privilege table and the gate are
implementation; the only thing the client must newly understand is that a run may
pause.

Thread namespace: the supervisor shares the ``AsyncPostgresSaver`` — and therefore
the ``checkpoints`` table — with the Session 13 graph. Without the ``s14:`` prefix,
the same ``estimation_id`` sent to ``/graph`` and to ``/supervisor`` would
interleave two incompatible states on one thread, and LangGraph would happily try
to resume a Session 14 state into the Session 13 topology.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import structlog
from fastapi import APIRouter, HTTPException, Request, status
from langgraph.types import Command

from app.api.rate_limiting import limiter
from app.generation.agentic.estimation_supervisor.render import render_run
from app.generation.agentic.estimation_supervisor.schemas import (
    PendingHumanReview,
    SupervisorEstimateRequest,
    SupervisorResumeRequest,
    SupervisorRunState,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/supervisor", tags=["supervisor"])

_THREAD_PREFIX = "s14"


def _thread_config(estimation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{_THREAD_PREFIX}:{estimation_id}"}}


def _require_graph(request: Request) -> Any:
    graph = getattr(request.app.state, "supervisor_graph", None)
    if graph is None:
        log.error("supervisor_graph.unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El flujo supervisor no está disponible en este despliegue.",
        )
    return graph


def _pending_interrupts(snapshot: Any) -> tuple[Any, ...]:
    return tuple(getattr(snapshot, "interrupts", ()) or ())


def _build_run_state(estimation_id: str, snapshot: Any) -> SupervisorRunState:
    """Turn a LangGraph ``StateSnapshot`` into the public ``SupervisorRunState``."""

    values = getattr(snapshot, "values", {}) or {}
    interrupts = _pending_interrupts(snapshot)

    pending_review = None
    if interrupts:
        payload = getattr(interrupts[0], "value", None) or {}
        pending_review = PendingHumanReview(
            gate=payload.get("gate", "low_confidence_review"),
            estimation_id=estimation_id,
            reasons=payload.get("reasons") or [],
            confidence=payload.get("confidence"),
            threshold=payload.get("threshold"),
            estimate=payload.get("estimate"),
            validation=payload.get("validation"),
        )

    if interrupts:
        state = "paused"
    elif getattr(snapshot, "next", ()) or ():
        state = "running"
    else:
        state = "completed"

    # "awaiting_human_review" is DERIVED, never stored: while paused the run is
    # genuinely mid-node, and writing it into the state before the interrupt would
    # break the interrupt-first discipline the gate depends on.
    run_status = (
        "awaiting_human_review"
        if pending_review is not None
        else (values.get("status") or "needs_review")
    )

    return SupervisorRunState(
        estimation_id=estimation_id,
        state=state,
        status=run_status,
        pending_review=pending_review,
        estimate=values.get("estimate"),
        validation=values.get("validation"),
        confidence=values.get("confidence"),
        requirements=values.get("requirements") or [],
        components=values.get("components") or [],
        budget_matches=values.get("budget_matches") or [],
        routing_history=values.get("routing_history") or [],
        agent_contributions=values.get("agent_contributions") or [],
        human_decision=values.get("human_decision"),
        node_runs=values.get("node_runs") or [],
        errors=values.get("errors") or [],
        run_text=render_run(values),
    )


@router.post(
    "/estimate/from-transcript",
    response_model=SupervisorRunState,
    summary="Arranca el flujo supervisor; termina o pausa para revisión humana",
)
@limiter.limit("10/minute")
async def estimate_with_supervisor(
    request: Request, payload: SupervisorEstimateRequest
) -> SupervisorRunState:
    """START a supervisor run; runs to completion or to the human gate."""

    graph = _require_graph(request)
    estimation_id = payload.estimation_id or str(uuid4())
    config = _thread_config(estimation_id)
    try:
        await graph.ainvoke(
            {"transcript": payload.transcript, "estimation_id": estimation_id},
            config,
        )
        snapshot = await graph.aget_state(config)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — any node/LLM failure → 502.
        log.error(
            "supervisor_estimate_failed",
            estimation_id=estimation_id,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="El flujo supervisor falló al ejecutarse.",
        ) from exc

    return _build_run_state(estimation_id, snapshot)


@router.post(
    "/estimations/{estimation_id}/resume",
    response_model=SupervisorRunState,
    summary="Reanuda el flujo con la decisión humana",
)
@limiter.limit("10/minute")
async def resume_supervisor(
    request: Request,
    estimation_id: str,
    payload: SupervisorResumeRequest,
) -> SupervisorRunState:
    """RESUME with ``Command(resume=...)``; 409 if nothing is pending."""

    graph = _require_graph(request)
    config = _thread_config(estimation_id)
    try:
        snapshot = await graph.aget_state(config)
        if not _pending_interrupts(snapshot):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La ejecución no tiene ninguna revisión humana pendiente.",
            )
        decision: dict[str, Any] = {"decision": payload.decision}
        if payload.estimate_overrides is not None:
            decision["estimate_overrides"] = payload.estimate_overrides
        if payload.note is not None:
            decision["note"] = payload.note
        await graph.ainvoke(Command(resume=decision), config)
        snapshot = await graph.aget_state(config)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — any node/LLM failure → 502.
        log.error(
            "supervisor_resume_failed",
            estimation_id=estimation_id,
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="El flujo supervisor falló al reanudarse.",
        ) from exc

    return _build_run_state(estimation_id, snapshot)


@router.get(
    "/estimations/{estimation_id}/state",
    response_model=SupervisorRunState,
    summary="Snapshot actual de una ejecución del supervisor",
)
async def supervisor_state(request: Request, estimation_id: str) -> SupervisorRunState:
    """Read the current snapshot (pending review + artifacts)."""

    graph = _require_graph(request)
    try:
        snapshot = await graph.aget_state(_thread_config(estimation_id))
    except Exception as exc:
        log.error(
            "supervisor_state_failed",
            estimation_id=estimation_id,
            error=str(exc)[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo leer el estado del flujo supervisor.",
        ) from exc

    return _build_run_state(estimation_id, snapshot)


__all__ = ["router"]
