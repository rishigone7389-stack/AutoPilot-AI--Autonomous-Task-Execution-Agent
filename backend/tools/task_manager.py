"""Task Manager tool: creates, prioritizes, and persists structured task checklists."""

from __future__ import annotations

from typing import Any

from backend.database import db
from backend.tools.data_parser import parse_real_world_context

PRIORITY_WEIGHT = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def run_task_manager(run_id: str, step_key: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Execute a Task Manager action and persist tasks to SQLite."""
    if action == "create_breakdown":
        parsed_ctx = parse_real_world_context(str(params.get("context_data") or ""))
        raw_tasks = parsed_ctx["tasks"] or params.get("tasks") or []
        if not raw_tasks:
            topic = params.get("topic") or "Project Execution"
            raw_tasks = [
                {
                    "title": f"Define scope and objectives for {topic}",
                    "category": "Strategy",
                    "priority": "critical",
                    "owner": "Lead Coordinator",
                    "due_window": "Phase 1",
                    "status": "completed",
                    "checklist": ["Clarify success criteria", "Identify key stakeholders", "Confirm constraints"],
                },
                {
                    "title": f"Allocate resources and assign roles for {topic}",
                    "category": "Operations",
                    "priority": "high",
                    "owner": "Operations Lead",
                    "due_window": "Phase 1",
                    "status": "in_progress",
                    "checklist": ["Assign core owners", "Confirm budget & tooling", "Set communication channel"],
                },
                {
                    "title": f"Execute core deliverables for {topic}",
                    "category": "Execution",
                    "priority": "high",
                    "owner": "Execution Team",
                    "due_window": "Phase 2",
                    "status": "todo",
                    "checklist": ["Complete primary milestones", "Run quality checks", "Log progress updates"],
                },
                {
                    "title": f"Final review and stakeholder handoff for {topic}",
                    "category": "Wrap-up",
                    "priority": "medium",
                    "owner": "Lead Coordinator",
                    "due_window": "Phase 3",
                    "status": "todo",
                    "checklist": ["Verify checklist completion", "Collect feedback", "Publish final summary"],
                },
            ]

        saved_tasks = db.upsert_managed_tasks(run_id, raw_tasks)
        ordered = sorted(saved_tasks, key=lambda t: PRIORITY_WEIGHT.get(t["priority"], 2), reverse=True)

        checklist_lines = [f"# Prioritized Action Checklist\n"]
        for idx, t in enumerate(ordered, start=1):
            checklist_lines.append(
                f"## {idx}. [{t['priority'].upper()}] {t['title']} ({t['due_window']})"
            )
            checklist_lines.append(f"- **Category:** {t['category']} | **Owner:** {t['owner']} | **Status:** {t['status']}")
            for chk in t.get("checklist", []):
                box = "x" if t["status"] == "completed" else " "
                checklist_lines.append(f"  - [{box}] {chk}")
            checklist_lines.append("")

        artifact = db.add_artifact(
            run_id=run_id,
            step_key=step_key,
            artifact_type="checklist",
            title=params.get("checklist_title", "Prioritized Task Checklist"),
            content="\n".join(checklist_lines),
            metadata={"task_count": len(ordered)},
        )

        return {
            "action": action,
            "tasks_created": len(ordered),
            "priority_breakdown": {
                level: sum(1 for t in ordered if t["priority"] == level)
                for level in ("critical", "high", "medium", "low")
            },
            "tasks": ordered,
            "artifact_id": artifact["id"],
        }

    if action == "prioritize_backlog":
        existing = db.get_managed_tasks(run_id)
        ordered = sorted(existing, key=lambda t: PRIORITY_WEIGHT.get(t["priority"], 2), reverse=True)
        return {
            "action": action,
            "total_tasks": len(ordered),
            "top_priority_tasks": [t["title"] for t in ordered[:3]],
            "ordered_ids": [t["id"] for t in ordered],
        }

    if action == "update_status":
        existing = db.get_managed_tasks(run_id)
        target_status = params.get("target_status", "completed")
        updated = []
        for task in existing:
            if not params.get("only_category") or task["category"] == params["only_category"]:
                task["status"] = target_status
                updated.append(task)
        if updated:
            db.upsert_managed_tasks(run_id, updated)
        return {
            "action": action,
            "updated_count": len(updated),
            "target_status": target_status,
        }

    raise ValueError(f"Unsupported task_manager action: {action}")
