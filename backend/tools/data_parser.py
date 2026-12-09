"""Real-world structured data parser for CSV, JSON, and plain-text/Markdown notes."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

PRIORITY_ALIASES = {
    "p0": "critical",
    "urgent": "critical",
    "critical": "critical",
    "p1": "high",
    "high": "high",
    "p2": "medium",
    "medium": "medium",
    "normal": "medium",
    "p3": "low",
    "low": "low",
}

TIME_PATTERN = re.compile(r"\b(\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2})\b")


def _normalize_priority(raw: Any) -> str:
    val = str(raw or "medium").strip().lower()
    return PRIORITY_ALIASES.get(val, "medium")


def _row_to_task(row: dict[str, Any], index: int) -> dict[str, Any]:
    title = (
        row.get("title")
        or row.get("task")
        or row.get("name")
        or row.get("item")
        or row.get("session")
        or f"Task Item #{index + 1}"
    )
    return {
        "title": str(title).strip()[:160],
        "category": str(row.get("category") or row.get("track") or row.get("department") or "Imported Data").strip(),
        "priority": _normalize_priority(row.get("priority")),
        "owner": str(row.get("owner") or row.get("assignee") or row.get("lead") or "Assigned Owner").strip(),
        "due_window": str(row.get("due_window") or row.get("due") or row.get("deadline") or row.get("date") or "Upcoming").strip(),
        "status": str(row.get("status") or "todo").strip().lower() if str(row.get("status") or "").strip().lower() in {"todo", "in_progress", "completed"} else "todo",
        "checklist": row.get("checklist") if isinstance(row.get("checklist"), list) else [f"Verify: {str(title).strip()[:80]}"],
    }


def _row_to_slot(row: dict[str, Any], index: int) -> dict[str, Any] | None:
    time_val = row.get("time") or row.get("time_window") or row.get("slot") or row.get("schedule")
    session_val = row.get("session") or row.get("title") or row.get("task") or row.get("activity")
    if not time_val and not session_val:
        return None
    return {
        "time": str(time_val or f"Block {index + 1}").strip(),
        "session": str(session_val or f"Session {index + 1}").strip(),
        "owner": str(row.get("owner") or row.get("speaker") or row.get("assignee") or "Lead").strip(),
        "track": str(row.get("track") or row.get("location") or row.get("category") or "Primary").strip(),
    }


def parse_real_world_context(context_data: str) -> dict[str, Any]:
    """
    Parse real-world CSV, JSON, or plain-text notes into structured tasks, slots, and summary metrics.
    Returns empty lists safely if no structured records are found.
    """
    text = (context_data or "").strip()
    if not text:
        return {"format": "none", "record_count": 0, "tasks": [], "slots": [], "notes": []}

    # 1. Try JSON (list of dicts or dict with tasks/items/slots)
    if text.startswith("[") or text.startswith("{"):
        try:
            parsed = json.loads(text)
            rows: list[dict[str, Any]] = []
            if isinstance(parsed, list):
                rows = [r for r in parsed if isinstance(r, dict)]
            elif isinstance(parsed, dict):
                for key in ("tasks", "items", "rows", "slots", "records", "agenda"):
                    if isinstance(parsed.get(key), list):
                        rows = [r for r in parsed[key] if isinstance(r, dict)]
                        break
                if not rows:
                    rows = [parsed]
            if rows:
                tasks = [_row_to_task(r, i) for i, r in enumerate(rows[:25])]
                slots = [s for i, r in enumerate(rows[:25]) if (s := _row_to_slot(r, i)) is not None]
                return {"format": "json", "record_count": len(rows), "tasks": tasks, "slots": slots, "notes": []}
        except json.JSONDecodeError:
            pass

    # 2. Try CSV (must have at least 2 lines and comma-separated header)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 2 and "," in lines[0]:
        try:
            reader = csv.DictReader(io.StringIO("\n".join(lines)))
            if reader.fieldnames and len(reader.fieldnames) >= 2:
                rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader]
                rows = [r for r in rows if any(r.values())]
                if rows:
                    tasks = [_row_to_task(r, i) for i, r in enumerate(rows[:25])]
                    slots = [s for i, r in enumerate(rows[:25]) if (s := _row_to_slot(r, i)) is not None]
                    return {"format": "csv", "record_count": len(rows), "tasks": tasks, "slots": slots, "notes": []}
        except csv.Error:
            pass

    # 3. Parse plain text / Markdown lines or bullets
    tasks: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []
    notes: list[str] = []
    for idx, line in enumerate(lines[:30]):
        cleaned = re.sub(r"^[-*•\d.)]+\s*", "", line).strip()
        if not cleaned:
            continue
        notes.append(cleaned)
        prio = "medium"
        prio_match = re.search(r"\[(critical|high|medium|low|urgent)\]", cleaned, re.IGNORECASE)
        if prio_match:
            prio = _normalize_priority(prio_match.group(1))
            cleaned_title = TIME_PATTERN.sub("", re.sub(r"\[[^\]]+\]", "", cleaned)).strip(" -:|")
        else:
            cleaned_title = TIME_PATTERN.sub("", cleaned).strip(" -:|")

        time_match = TIME_PATTERN.search(cleaned)
        if time_match:
            slots.append(
                {
                    "time": time_match.group(1),
                    "session": cleaned_title or f"Scheduled Item {idx + 1}",
                    "owner": "Team",
                    "track": "Primary",
                }
            )
        if len(cleaned_title) >= 4:
            tasks.append(
                {
                    "title": cleaned_title[:160],
                    "category": "Imported Notes",
                    "priority": prio,
                    "owner": "Assigned Owner",
                    "due_window": "Upcoming",
                    "status": "todo",
                    "checklist": [f"Complete: {cleaned_title[:80]}"],
                }
            )

    return {"format": "text", "record_count": len(notes), "tasks": tasks[:20], "slots": slots[:20], "notes": notes[:20]}
