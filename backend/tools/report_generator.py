"""Text and Report Generator tool: produces invitations, summaries, and final execution reports."""

from __future__ import annotations

from typing import Any

from backend.database import db


def run_report_generator(run_id: str, step_key: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Generate polished text deliverables and persist them as artifacts."""
    if action == "draft_invitation":
        event_name = params.get("event_name", "TechPulse Annual College Tech Summit")
        date_label = params.get("date_label", "Saturday, Upcoming Semester | 09:00 AM - 05:00 PM")
        venue = params.get("venue", "Main Innovation Auditorium & CS Labs")
        highlights = params.get("highlights") or [
            "Keynote on Applied AI & Autonomous Systems",
            "Hands-on Build Sprint & Mentorship",
            "Live Project Expo, Judging & Awards",
        ]
        highlight_bullets = "\n".join(f"- {h}" for h in highlights)

        body = (
            f"# Official Invitation: {event_name}\n\n"
            f"**Subject:** You're Invited: {event_name} — Build, Learn & Compete!\n\n"
            f"Dear Students, Faculty, and Tech Enthusiasts,\n\n"
            f"We are excited to invite you to **{event_name}**, a full-day technical showcase designed "
            f"to bring together builders, innovators, and problem-solvers across campus.\n\n"
            f"### Event Details\n"
            f"- **When:** {date_label}\n"
            f"- **Where:** {venue}\n"
            f"- **Registration:** Open via Campus Portal (Limited seats for lab workshops)\n\n"
            f"### What to Expect\n"
            f"{highlight_bullets}\n\n"
            f"Bring your curiosity, laptop, and team spirit. Light refreshments and participation "
            f"certificates will be provided to all registered attendees.\n\n"
            f"Warm regards,\n"
            f"**Technical Event Organizing Committee**"
        )

        artifact = db.add_artifact(
            run_id=run_id,
            step_key=step_key,
            artifact_type="invitation",
            title=f"Draft Invitation: {event_name}",
            content=body,
            metadata={"channel": "email_and_campus_board", "approved_for_dispatch": True},
        )

        return {
            "action": action,
            "event_name": event_name,
            "word_count": len(body.split()),
            "artifact_id": artifact["id"],
            "preview": body[:240] + "...",
        }

    if action in ("generate_report", "draft_summary"):
        run = db.get_run(run_id)
        tasks = db.get_managed_tasks(run_id)
        steps = db.get_steps(run_id)
        artifacts = db.get_artifacts(run_id)
        title = params.get("report_title", "Autonomous Execution Final Report")

        completed_steps = [s for s in steps if s["status"] == "completed"]
        lines = [
            f"# {title}\n",
            f"**Goal:** {run['goal'] if run else params.get('topic', 'N/A')}",
            f"**Steps Completed:** {len(completed_steps)}/{len(steps)}",
            f"**Managed Tasks Tracked:** {len(tasks)}",
            f"**Deliverables Generated:** {len(artifacts)}\n",
            "## Key Execution Outcomes",
        ]
        for s in completed_steps:
            lines.append(f"- **{s['title']}** (`{s['tool_name']}`): Completed")

        if params.get("executive_notes"):
            lines.append("\n## Executive Summary")
            lines.append(str(params["executive_notes"]))

        content = "\n".join(lines)
        artifact = db.add_artifact(
            run_id=run_id,
            step_key=step_key,
            artifact_type="report",
            title=title,
            content=content,
            metadata={"steps_included": len(completed_steps), "tasks_included": len(tasks)},
        )
        return {
            "action": action,
            "title": title,
            "word_count": len(content.split()),
            "artifact_id": artifact["id"],
            "summary": f"Compiled final report covering {len(completed_steps)} completed steps and {len(artifacts)} deliverables.",
        }

    raise ValueError(f"Unsupported report_generator action: {action}")
