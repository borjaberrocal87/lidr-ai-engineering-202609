"""Supervisor endpoints: start, resume, state; 503/502/409 postures."""

from __future__ import annotations

from typing import Any

from langgraph.types import Command
from starlette.testclient import TestClient

from app.main import app

TRANSCRIPT = "x" * 120

ESTIMATE = {
    "components": [{"name": "Authentication", "estimated_hours": 12.0, "unbudgeted": False}],
    "total_hours": 12.0,
}
VALIDATION = {"ok": True, "issues": [], "summary": "ok"}


class FakeInterrupt:
    def __init__(self, value: dict[str, Any]) -> None:
        self.value = value


class FakeSnapshot:
    def __init__(
        self,
        values: dict[str, Any],
        next_nodes: tuple[str, ...] = (),
        interrupts: tuple[FakeInterrupt, ...] = (),
    ) -> None:
        self.values = values
        self.next = next_nodes
        self.interrupts = interrupts


def _paused(estimation_id: str) -> FakeSnapshot:
    return FakeSnapshot(
        {
            "estimation_id": estimation_id,
            "estimate": ESTIMATE,
            "validation": VALIDATION,
            "confidence": 0.1,
        },
        next_nodes=("human_review_gate",),
        interrupts=(
            FakeInterrupt(
                {
                    "gate": "low_confidence_review",
                    "estimation_id": estimation_id,
                    "reasons": ["confidence 0.10 is below the 0.60 threshold"],
                    "confidence": 0.1,
                    "threshold": 0.6,
                    "estimate": ESTIMATE,
                    "validation": VALIDATION,
                }
            ),
        ),
    )


def _completed(estimation_id: str) -> FakeSnapshot:
    return FakeSnapshot(
        {
            "estimation_id": estimation_id,
            "estimate": ESTIMATE,
            "validation": VALIDATION,
            "confidence": 0.9,
            "status": "validated",
            "human_decision": {"decision": "approve"},
            "routing_history": [{"step": 1, "next_agent": "human_review_gate", "source": "llm"}],
            "agent_contributions": [{"step": 1, "agent": "supervisor", "action": "route"}],
        }
    )


class FakeGraph:
    def __init__(self) -> None:
        self.config: dict[str, Any] | None = None
        self.snapshot: FakeSnapshot | None = None
        self.inputs: list[Any] = []

    async def ainvoke(self, graph_input: Any, config: dict[str, Any]) -> dict[str, Any]:
        self.config = config
        self.inputs.append(graph_input)
        estimation_id = config["configurable"]["thread_id"].split(":", 1)[1]
        if isinstance(graph_input, Command):
            self.snapshot = _completed(estimation_id)
        else:
            self.snapshot = _paused(estimation_id)
        return self.snapshot.values

    async def aget_state(self, _config: dict[str, Any]) -> FakeSnapshot:
        assert self.snapshot is not None
        return self.snapshot


class FailingGraph:
    async def ainvoke(self, _graph_input: Any, _config: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("node blew up")


def _client(graph: Any) -> TestClient:
    app.state.supervisor_graph = graph
    return TestClient(app)


def _cleanup() -> None:
    app.state.supervisor_graph = None


def test_start_pauses_for_human_review() -> None:
    graph = FakeGraph()
    try:
        response = _client(graph).post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["estimation_id"] == "est-1"
    assert payload["state"] == "paused"
    assert payload["status"] == "awaiting_human_review"
    assert payload["pending_review"]["reasons"]
    assert graph.config == {"configurable": {"thread_id": "s14:est-1"}}


def test_start_generates_an_estimation_id_when_omitted() -> None:
    graph = FakeGraph()
    try:
        response = _client(graph).post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT},
        )
    finally:
        _cleanup()

    assert response.status_code == 200
    estimation_id = response.json()["estimation_id"]
    assert estimation_id
    assert graph.config == {"configurable": {"thread_id": f"s14:{estimation_id}"}}


def test_resume_finishes_the_run() -> None:
    graph = FakeGraph()
    try:
        client = _client(graph)
        client.post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        response = client.post(
            "/api/v1/supervisor/estimations/est-1/resume",
            json={"decision": "approve"},
        )
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "completed"
    assert payload["status"] == "validated"
    assert payload["human_decision"]["decision"] == "approve"


def test_resume_without_pending_review_returns_409() -> None:
    graph = FakeGraph()
    try:
        client = _client(graph)
        client.post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        client.post("/api/v1/supervisor/estimations/est-1/resume", json={"decision": "approve"})
        response = client.post(
            "/api/v1/supervisor/estimations/est-1/resume", json={"decision": "approve"}
        )
    finally:
        _cleanup()

    assert response.status_code == 409


def test_state_reads_the_current_snapshot() -> None:
    graph = FakeGraph()
    try:
        client = _client(graph)
        client.post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        response = client.get("/api/v1/supervisor/estimations/est-1/state")
    finally:
        _cleanup()

    assert response.status_code == 200
    assert response.json()["pending_review"]["gate"] == "low_confidence_review"


def test_unavailable_graph_returns_503() -> None:
    try:
        response = _client(None).post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT},
        )
    finally:
        _cleanup()

    assert response.status_code == 503


def test_failing_graph_returns_502() -> None:
    try:
        response = _client(FailingGraph()).post(
            "/api/v1/supervisor/estimate/from-transcript",
            json={"transcript": TRANSCRIPT},
        )
    finally:
        _cleanup()

    assert response.status_code == 502
