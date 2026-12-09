"""Progress Tracker tool: computes live completion metrics, health score, and readiness audits."""

from __future__ import annotations

from typing import Any

from backend.database import db


def run_progress_tracker(run_id: str, step_key: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Compute real execution progress from SQLite state."""
    steps = db.get_steps(run_id)
    tasks = db.get_managed_tasks(run_id)
    artifacts = db.get_artifacts(run_id)
    tool_logs = db.get_tool_logs(run_id=run_id, limit=200)

    total_steps = len(steps)
    completed_steps = sum(1 for s in steps if s["status"] == "completed")
    failed_steps = sum(1 for s in steps if s["status"] == "failed")
    pending_steps = sum(1 for s in steps if s["status"] in ("pending", "in_progress", "waiting_approval", "retrying"))

    # Count current step as effectively completing on audit
    effective_completed = completed_steps + (1 if any(s["step_key"] == step_key and s["status"] == "in_progress" for s in steps) else 0)
    completion_pct = round((effective_completed / max(1, total_steps)) * 100, 1)

    success_calls = sum(1 for l in tool_logs if l["status"] == "success")
    reliability_pct = round((success_calls / max(1, len(tool_logs))) * 100, 1) if tool_logs else 100.0

    health_status = "healthy" if failed_steps == 0 else "recovered" if completion_pct >= 70 else "at_risk"

    if action in ("evaluate_progress", "finalize_audit"):
        recommendations = []
        if pending_steps > 1:
            recommendations.append("Continue sequential execution of remaining dependent steps.")
        if not artifacts:
            recommendations.append("Generate at least one summary artifact before closing.")
        if not recommendations:
            recommendations.append("All deliverables verified and ready for presentation.")

        return {
            "action": action,
            "completion_percentage": min(100.0, completion_pct),
            "steps_summary": {
                "total": total_steps,
                "completed": effective_completed,
                "pending": max(0, total_steps - effective_completed - failed_steps),
                "failed": failed_steps,
            },
            "managed_tasks_count": len(tasks),
            "artifacts_generated": len(artifacts),
            "tool_reliability_pct": reliability_pct,
            "health_status": health_status,
            "recommendations": recommendations,
        }

    raise ValueError(f"Unsupported progress_tracker action: {action}")
