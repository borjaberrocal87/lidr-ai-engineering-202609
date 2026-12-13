"""Endpoints del grafo multi-agente: start/resume/state/progress/proposal."""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.types import Command
from starlette.testclient import TestClient

from app.generation.agentic.estimation_graph.activity import GraphActivityLog
from app.generation.agentic.estimation_graph.schemas import CommercialProposal
from app.main import app

TRANSCRIPT = "x" * 120

STRUCTURE = {
    "modules": [{"name": "Backend", "tasks": [{"name": "API", "description": "Orders API"}]}]
}
ESTIMATE = {
    "modules": [
        {
            "name": "Backend",
            "tasks": [
                {
                    "name": "API",
                    "description": "Orders API",
                    "estimated_hours": 12,
                    "reliability": 0.9,
                    "has_match": True,
                }
            ],
        }
    ],
    "total_engineer_hours": 12.0,
    "total_engineer_days": 2,
    "grounded_task_ratio": 1.0,
    "confidence": "high",
}
ANALYSIS = {
    "overall_confidence": "high",
    "grounded_task_ratio": 1.0,
    "weak_points": [],
    "summary": "Solid.",
}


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


def _paused_structure(estimation_id: str) -> FakeSnapshot:
    return FakeSnapshot(
        {
            "estimation_id": estimation_id,
            "complexity": "medium",
            "structure": STRUCTURE,
        },
        next_nodes=("human_gate_structure",),
        interrupts=(
            FakeInterrupt(
                {
                    "gate": "structure_review",
                    "estimation_id": estimation_id,
                    "complexity": "medium",
                    "structure": STRUCTURE,
                }
            ),
        ),
    )


def _paused_analysis(estimation_id: str) -> FakeSnapshot:
    return FakeSnapshot(
        {
            "estimation_id": estimation_id,
            "structure": STRUCTURE,
            "estimate": ESTIMATE,
            "analysis_report": ANALYSIS,
            "task_hours": [],
        },
        next_nodes=("human_gate_analysis",),
        interrupts=(
            FakeInterrupt(
                {
                    "gate": "final_review",
                    "estimation_id": estimation_id,
                    "estimate": ESTIMATE,
                    "analysis_report": ANALYSIS,
                }
            ),
        ),
    )


class FakeGraph:
    def __init__(self) -> None:
        self.config: dict[str, Any] | None = None
        self.snapshot: FakeSnapshot | None = None
        self.inputs: list[Any] = []

    async def ainvoke(self, graph_input: Any, config: dict[str, Any]) -> dict[str, Any]:
        self.config = config
        self.inputs.append(graph_input)
        estimation_id = config["configurable"]["thread_id"]
        if isinstance(graph_input, Command):
            if self.snapshot and self.snapshot.next == ("human_gate_structure",):
                self.snapshot = _paused_analysis(estimation_id)
            else:
                self.snapshot = FakeSnapshot(
                    {
                        "estimation_id": estimation_id,
                        "estimate": ESTIMATE,
                        "analysis_report": ANALYSIS,
                        "status": "validated",
                    }
                )
        else:
            self.snapshot = _paused_structure(estimation_id)
        return self.snapshot.values

    async def aget_state(self, _config: dict[str, Any]) -> FakeSnapshot:
        assert self.snapshot is not None
        return self.snapshot

    async def astream(
        self, _graph_input: Any, _config: dict[str, Any], stream_mode: str = "updates"
    ):
        assert stream_mode == "updates"
        yield {"classifier_agent": {"complexity": "high", "reformulated_transcript": "brief"}}
        yield {"structure_agent": {"structure": STRUCTURE}}


class FailingGraph:
    async def ainvoke(self, _graph_input: Any, _config: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("node blew up")


def _client(graph: Any, activity: GraphActivityLog | None = None) -> TestClient:
    app.state.graph = graph
    app.state.graph_activity = activity
    return TestClient(app)


def _cleanup() -> None:
    app.state.graph = None
    app.state.graph_activity = None


def test_start_pauses_at_the_structure_gate() -> None:
    graph = FakeGraph()
    try:
        response = _client(graph).post(
            "/api/v1/graph/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["estimation_id"] == "est-1"
    assert payload["state"] == "paused"
    assert payload["pending_gate"]["gate"] == "structure_review"
    assert payload["complexity"] == "medium"
    assert graph.config == {"configurable": {"thread_id": "est-1"}}


def test_start_generates_an_estimation_id_when_omitted() -> None:
    graph = FakeGraph()
    try:
        response = _client(graph).post(
            "/api/v1/graph/estimate/from-transcript",
            json={"transcript": TRANSCRIPT},
        )
    finally:
        _cleanup()

    assert response.status_code == 200
    estimation_id = response.json()["estimation_id"]
    assert estimation_id
    assert graph.config == {"configurable": {"thread_id": estimation_id}}


def test_resume_moves_from_gate_one_to_gate_two() -> None:
    graph = FakeGraph()
    try:
        client = _client(graph)
        client.post(
            "/api/v1/graph/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        response = client.post(
            "/api/v1/graph/estimate/est-1/resume",
            json={"decision": {"approved": True}},
        )
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "paused"
    assert payload["pending_gate"]["gate"] == "final_review"
    assert payload["estimate"]["total_engineer_hours"] == 12.0


def test_resume_without_a_pending_gate_returns_409() -> None:
    graph = FakeGraph()
    try:
        client = _client(graph)
        client.post(
            "/api/v1/graph/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        client.post("/api/v1/graph/estimate/est-1/resume", json={"decision": {}})
        client.post("/api/v1/graph/estimate/est-1/resume", json={"decision": {}})
        response = client.post("/api/v1/graph/estimate/est-1/resume", json={"decision": {}})
    finally:
        _cleanup()

    assert response.status_code == 409


def test_state_reads_the_current_snapshot() -> None:
    graph = FakeGraph()
    try:
        client = _client(graph)
        client.post(
            "/api/v1/graph/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        response = client.get("/api/v1/graph/estimate/est-1/state")
    finally:
        _cleanup()

    assert response.status_code == 200
    assert response.json()["pending_gate"]["gate"] == "structure_review"


def test_state_reports_running_while_a_node_is_in_flight() -> None:
    graph = FakeGraph()
    graph.snapshot = FakeSnapshot(
        {"estimation_id": "est-1", "complexity": "medium"},
        next_nodes=("structure_agent",),
        interrupts=(),
    )
    try:
        response = _client(graph).get("/api/v1/graph/estimate/est-1/state")
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "running"
    assert payload["pending_gate"] is None


def test_progress_reports_running_mid_flight() -> None:
    graph = FakeGraph()
    graph.snapshot = FakeSnapshot(
        {"estimation_id": "est-1", "complexity": "medium"},
        next_nodes=("structure_agent",),
        interrupts=(),
    )
    activity = GraphActivityLog()
    activity.append(
        "est-1", [{"node": "classifier", "label": "Clasificador", "message": "Complejidad medium."}]
    )
    try:
        response = _client(graph, activity).get("/api/v1/graph/estimate/est-1/progress")
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "running"
    assert payload["activity"][0]["node"] == "classifier"


def test_progress_returns_the_activity_feed() -> None:
    graph = FakeGraph()
    activity = GraphActivityLog()
    try:
        client = _client(graph, activity)
        client.post(
            "/api/v1/graph/estimate/from-transcript",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-1"},
        )
        activity.append(
            "est-1",
            [{"node": "classifier", "label": "Clasificador", "message": "Complejidad low."}],
        )
        response = client.get("/api/v1/graph/estimate/est-1/progress")
    finally:
        _cleanup()

    assert response.status_code == 200
    payload = response.json()
    assert payload["state"] == "paused"
    assert payload["activity"][0]["node"] == "classifier"
    assert payload["activity"][0]["message"] == "Complejidad low."


def test_stream_starts_in_the_background_and_logs_activity() -> None:
    graph = FakeGraph()
    activity = GraphActivityLog()
    try:
        response = _client(graph, activity).post(
            "/api/v1/graph/estimate/stream",
            json={"transcript": TRANSCRIPT, "estimation_id": "est-stream"},
        )
        entries = activity.read("est-stream")
    finally:
        _cleanup()

    assert response.status_code == 200
    assert response.json()["state"] == "running"
    assert [entry["node"] for entry in entries] == ["classifier", "structure"]


def test_proposal_is_drafted_over_the_validated_estimate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = FakeGraph()
    graph.snapshot = FakeSnapshot(
        {"estimation_id": "est-1", "estimate": ESTIMATE, "status": "validated"}
    )

    async def fake_build_proposal(*_args: Any, **_kwargs: Any) -> CommercialProposal:
        return CommercialProposal(
            title="Propuesta",
            executive_summary="Resumen.",
            scope=["Backend"],
            total_engineer_days=2,
            body_markdown="# Propuesta",
        )

    monkeypatch.setattr("app.api.graph_estimation.build_proposal", fake_build_proposal)
    try:
        response = _client(graph).post("/api/v1/graph/estimate/est-1/proposal")
    finally:
        _cleanup()

    assert response.status_code == 200
    assert response.json()["title"] == "Propuesta"


def test_proposal_requires_an_estimate() -> None:
    graph = FakeGraph()
    graph.snapshot = FakeSnapshot({"estimation_id": "est-1"})
    try:
        response = _client(graph).post("/api/v1/graph/estimate/est-1/proposal")
    finally:
        _cleanup()

    assert response.status_code == 409


def test_returns_503_without_a_graph() -> None:
    try:
        app.state.graph = None
        response = TestClient(app).post(
            "/api/v1/graph/estimate/from-transcript", json={"transcript": TRANSCRIPT}
        )
    finally:
        _cleanup()

    assert response.status_code == 503
    assert "no está disponible" in response.json()["detail"]


def test_returns_502_when_a_node_fails() -> None:
    response = _client(FailingGraph()).post(
        "/api/v1/graph/estimate/from-transcript", json={"transcript": TRANSCRIPT}
    )
    _cleanup()
    assert response.status_code == 502


def test_rejects_a_short_transcript() -> None:
    response = _client(FakeGraph()).post(
        "/api/v1/graph/estimate/from-transcript", json={"transcript": "too short"}
    )
    _cleanup()
    assert response.status_code == 422
