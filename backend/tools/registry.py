"""Safe tool registry and execution dispatcher with logging and latency tracking."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from backend.database import db
from backend.tools.progress_tracker import run_progress_tracker
from backend.tools.report_generator import run_report_generator
from backend.tools.research_sim import run_research_simulator
from backend.tools.schedule_planner import run_schedule_planner
from backend.tools.task_manager import run_task_manager


@dataclass(frozen=True)
class ToolDefinition:
    """Metadata describing an internal agent tool."""

    name: str
    display_name: str
    description: str
    actions: list[str]
    external_impact: bool
    handler: Callable[[str, str, str, dict[str, Any]], dict[str, Any]]


TOOL_REGISTRY: dict[str, ToolDefinition] = {
    "task_manager": ToolDefinition(
        name="task_manager",
        display_name="Task Manager",
        description="Creates, prioritizes, updates, and persists structured task boards and checklists in SQLite.",
        actions=["create_breakdown", "prioritize_backlog", "update_status"],
        external_impact=False,
        handler=run_task_manager,
    ),
    "schedule_planner": ToolDefinition(
        name="schedule_planner",
        display_name="Schedule Planner",
        description="Builds time-blocked schedules, assigns owners, and resolves timeline conflicts.",
        actions=["build_schedule", "resolve_conflicts"],
        external_impact=False,
        handler=run_schedule_planner,
    ),
    "research_simulator": ToolDefinition(
        name="research_simulator",
        display_name="Research Simulator",
        description="Synthesizes domain research, best practices, feasibility findings, and risk matrices.",
        actions=["analyze_topic", "benchmark_risks"],
        external_impact=False,
        handler=run_research_simulator,
    ),
    "report_generator": ToolDefinition(
        name="report_generator",
        display_name="Text & Report Generator",
        description="Drafts polished invitations, executive summaries, and multi-section markdown reports.",
        actions=["draft_invitation", "generate_report", "draft_summary"],
        external_impact=True,
        handler=run_report_generator,
    ),
    "progress_tracker": ToolDefinition(
        name="progress_tracker",
        display_name="Progress Tracker",
        description="Computes real-time completion percentages, tool reliability, and final readiness audits.",
        actions=["evaluate_progress", "finalize_audit"],
        external_impact=False,
        handler=run_progress_tracker,
    ),
}


def list_tools_metadata() -> list[dict[str, Any]]:
    """Return UI-friendly metadata for all registered tools."""
    return [
        {
            "name": tool.name,
            "display_name": tool.display_name,
            "description": tool.description,
            "actions": tool.actions,
            "external_impact": tool.external_impact,
            "status": "connected",
        }
        for tool in TOOL_REGISTRY.values()
    ]


def execute_tool(
    run_id: str,
    step_key: str,
    tool_name: str,
    tool_action: str,
    params: dict[str, Any],
) -> tuple[bool, dict[str, Any], str]:
    """
    Validate and execute an allowlisted internal tool.
    Returns (success, output_dict, error_message).
    """
    tool = TOOL_REGISTRY.get(tool_name)
    if not tool:
        err = f"Security block: '{tool_name}' is not an allowlisted internal tool."
        db.add_tool_log(
            run_id=run_id,
            step_key=step_key,
            tool_name=tool_name,
            tool_action=tool_action,
            tool_input=params,
            tool_output={},
            status="blocked",
            duration_ms=0,
            error_message=err,
        )
        return False, {}, err

    if tool_action not in tool.actions:
        err = f"Invalid action '{tool_action}' for tool '{tool_name}'. Allowed: {tool.actions}"
        db.add_tool_log(
            run_id=run_id,
            step_key=step_key,
            tool_name=tool_name,
            tool_action=tool_action,
            tool_input=params,
            tool_output={},
            status="error",
            duration_ms=0,
            error_message=err,
        )
        return False, {}, err

    started = time.perf_counter()
    try:
        output = tool.handler(run_id, step_key, tool_action, params)
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        db.add_tool_log(
            run_id=run_id,
            step_key=step_key,
            tool_name=tool_name,
            tool_action=tool_action,
            tool_input=params,
            tool_output=output,
            status="success",
            duration_ms=elapsed_ms,
        )
        return True, output, ""
    except Exception as exc:
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        err = str(exc)
        db.add_tool_log(
            run_id=run_id,
            step_key=step_key,
            tool_name=tool_name,
            tool_action=tool_action,
            tool_input=params,
            tool_output={},
            status="error",
            duration_ms=elapsed_ms,
            error_message=err,
        )
        return False, {}, err
