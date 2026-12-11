"""Helpers puros, feed de actividad y personas del flujo multi-agente."""

from __future__ import annotations

from types import SimpleNamespace

from app.generation.agentic.estimation_graph.activity import (
    GraphActivityLog,
    describe_node,
)
from app.generation.agentic.estimation_graph.agents._common import (
    build_estimate,
    flag_reason,
    modules_from_structure,
    recompute_estimate_totals,
)
from app.generation.agentic.estimation_graph.agents.personas import NODE_PERSONAS, persona_for


def test_modules_from_structure_maps_tasks_and_drops_unnamed() -> None:
    modules = modules_from_structure(
        {
            "modules": [
                {
                    "name": "Backend",
                    "tasks": [
                        {"name": "API", "description": "Orders API"},
                        {"name": "", "description": "ignored"},
                        {"description": "no name"},
                    ],
                }
            ]
        }
    )
    assert modules == [{"name": "Backend", "tasks": [{"name": "API", "description": "Orders API"}]}]


def test_flag_reason_covers_the_three_recovery_triggers() -> None:
    assert flag_reason({"has_match": False}) is not None
    assert flag_reason({"has_match": True, "hour_range": {"low": 1, "high": 2}}) is not None
    assert flag_reason({"has_match": True, "reliability": 0.1}) is not None
    assert flag_reason({"has_match": True, "reliability": 0.9}) is None


def test_recompute_estimate_totals_buckets_confidence() -> None:
    empty = recompute_estimate_totals([])
    assert empty["confidence"] == "low"
    assert empty["grounded_task_ratio"] == 0.0

    partial = recompute_estimate_totals(
        [{"tasks": [{"estimated_hours": 8}, {"estimated_hours": None}]}]
    )
    assert partial["total_engineer_hours"] == 8.0
    assert partial["total_engineer_days"] == 1
    assert partial["grounded_task_ratio"] == 0.5
    assert partial["confidence"] == "medium"

    full = recompute_estimate_totals([{"tasks": [{"estimated_hours": 8}]}])
    assert full["confidence"] == "high"


def test_build_estimate_grafts_hours_by_module_and_task() -> None:
    approved = [
        {
            "name": "Backend",
            "tasks": [
                {"name": "API", "description": "Orders API"},
                {"name": "DB", "description": "Schema"},
            ],
        }
    ]
    rows = [
        {
            "module": "Backend",
            "task": "API",
            "estimated_hours": 16,
            "reliability": 0.8,
            "has_match": True,
        }
    ]
    estimate = build_estimate(approved, rows)
    tasks = estimate["modules"][0]["tasks"]
    assert tasks[0]["estimated_hours"] == 16
    assert tasks[0]["has_match"] is True
    assert tasks[1]["estimated_hours"] is None
    assert estimate["total_engineer_hours"] == 16.0
    assert estimate["confidence"] == "medium"


def test_describe_node_turns_updates_into_didactic_lines() -> None:
    classifier = describe_node(
        "classifier_agent", {"complexity": "high", "reformulated_transcript": "abc"}
    )
    assert classifier[0]["node"] == "classifier"
    assert "high" in classifier[0]["message"]

    structure = describe_node(
        "structure_agent",
        {"structure": {"modules": [{"tasks": [{"name": "API"}, {"name": "DB"}]}]}},
    )
    assert "1 módulos y 2 tareas" in structure[0]["message"]

    hours = describe_node(
        "estimate_task_hours",
        {"task_hours": [{"task": "API", "estimated_hours": 12}, {"task": "DB"}]},
    )
    assert len(hours) == 2
    assert any("12 h" in entry["message"] for entry in hours)
    assert any("sin análogo" in entry["message"] for entry in hours)

    analysis = describe_node(
        "analysis_agent",
        {"analysis_report": {"overall_confidence": "medium", "weak_points": ["a"]}},
    )
    assert "medium" in analysis[0]["message"]

    gate = describe_node(
        "__interrupt__",
        (SimpleNamespace(value={"gate": "structure_review"}),),
    )
    assert gate[0]["node"] == "gate_structure"
    assert gate[0]["message"] == "Revisión humana pendiente."

    final_gate = describe_node(
        "__interrupt__",
        (SimpleNamespace(value={"gate": "final_review"}),),
    )
    assert final_gate[0]["node"] == "gate_analysis"

    generic = describe_node("unknown_node", {"foo": "bar"})
    assert generic[0]["message"] == "Paso completado."


def test_activity_log_reset_append_and_read() -> None:
    log = GraphActivityLog()
    log.append("run", [{"node": "classifier", "label": "Clasificador", "message": "uno"}])
    log.append("run", [{"node": "structure", "label": "Estructura", "message": "dos"}])
    entries = log.read("run")
    assert [entry["message"] for entry in entries] == ["uno", "dos"]
    assert [entry["seq"] for entry in entries] == [1, 2]

    log.reset("run")
    assert log.read("run") == []


def test_persona_for_is_gated_and_covers_the_five_agents() -> None:
    assert set(NODE_PERSONAS) == {
        "classifier_agent",
        "structure_agent",
        "recover_and_handover",
        "analysis_agent",
        "proposal_agent",
    }
    assert "Dragon" not in NODE_PERSONAS["classifier_agent"]  # framing, no meta
    assert persona_for("classifier_agent", enabled=False) is None
    assert persona_for("unknown", enabled=True) is None
    persona = persona_for("classifier_agent", enabled=True)
    assert persona is not None
    assert "Roshi" in persona
    assert "professional" in persona
