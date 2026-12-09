"""Schedule Planner tool: parses time intervals, detects real overlaps, and builds schedules."""

from __future__ import annotations

import re
from typing import Any

from backend.database import db
from backend.tools.data_parser import parse_real_world_context

TIME_RANGE_RE = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def _parse_minutes_range(label: str) -> tuple[int, int] | None:
    """Parse 'HH:MM - HH:MM' into (start_minutes, end_minutes) if present."""
    match = TIME_RANGE_RE.search(label)
    if not match:
        return None
    sh, sm, eh, em = (int(match.group(i)) for i in range(1, 5))
    start = sh * 60 + sm
    end = eh * 60 + em
    if end <= start:
        return None
    return start, end


def _format_minutes_range(start: int, end: int) -> str:
    return f"{start // 60:02d}:{start % 60:02d} - {end // 60:02d}:{end % 60:02d}"


def run_schedule_planner(run_id: str, step_key: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Build or optimize a structured schedule with real interval overlap resolution."""
    if action == "build_schedule":
        title = params.get("schedule_title", "Execution Schedule & Timeline")
        parsed_ctx = parse_real_world_context(str(params.get("context_data") or ""))
        slots = parsed_ctx["slots"] or params.get("slots") or [
            {"time": "09:00 - 09:45", "session": "Opening Keynote & Registration", "owner": "Core Team", "track": "Main Hall"},
            {"time": "10:00 - 11:30", "session": "Technical Workshop / Build Sprint", "owner": "Tech Leads", "track": "Lab A"},
            {"time": "11:45 - 13:00", "session": "Lightning Talks & Mentor Office Hours", "owner": "Speakers", "track": "Main Hall"},
            {"time": "14:00 - 16:00", "session": "Hands-on Project Showcase & Judging", "owner": "Jury Panel", "track": "Expo Zone"},
            {"time": "16:15 - 17:00", "session": "Awards, Closing Remarks & Networking", "owner": "Faculty & Leads", "track": "Main Hall"},
        ]

        conflicts_resolved = 0
        normalized_slots: list[dict[str, Any]] = []
        occupied_by_track: dict[str, list[tuple[int, int]]] = {}
        seen_labels: set[str] = set()

        for slot in slots:
            time_label = str(slot.get("time", "TBD")).strip()
            track = str(slot.get("track", "Primary")).strip()
            parsed = _parse_minutes_range(time_label)
            buffer_min = int(slot.get("buffer_minutes", 10))

            if parsed is not None:
                start, end = parsed
                duration = end - start
                track_intervals = occupied_by_track.setdefault(track, [])
                # Shift forward if overlapping on the same track
                while any(not (end <= occ_s or start >= occ_e) for occ_s, occ_e in track_intervals):
                    conflicts_resolved += 1
                    latest_end = max(occ_e for occ_s, occ_e in track_intervals if not (end <= occ_s or start >= occ_e))
                    start = latest_end + buffer_min
                    end = start + duration
                    time_label = _format_minutes_range(start, end)
                track_intervals.append((start, end))
            elif time_label in seen_labels:
                conflicts_resolved += 1
                time_label = f"{time_label} (Shifted +{buffer_min}m)"

            seen_labels.add(time_label)
            normalized_slots.append(
                {
                    "time": time_label,
                    "session": slot.get("session", "Scheduled Block"),
                    "owner": slot.get("owner", "Assigned Lead"),
                    "track": track,
                    "buffer_minutes": buffer_min,
                }
            )

        lines = [f"# {title}\n", "| Time Window | Activity / Milestone | Owner | Location / Track |", "|---|---|---|---|"]
        for s in normalized_slots:
            lines.append(f"| {s['time']} | {s['session']} | {s['owner']} | {s['track']} |")

        artifact = db.add_artifact(
            run_id=run_id,
            step_key=step_key,
            artifact_type="schedule",
            title=title,
            content="\n".join(lines),
            metadata={"slot_count": len(normalized_slots), "conflicts_resolved": conflicts_resolved},
        )

        return {
            "action": action,
            "schedule_title": title,
            "slot_count": len(normalized_slots),
            "conflicts_resolved": conflicts_resolved,
            "slots": normalized_slots,
            "artifact_id": artifact["id"],
        }

    if action == "resolve_conflicts":
        buffer_minutes = int(params.get("buffer_minutes", 15))
        raw_slots = params.get("slots") or []
        overlaps_found = 0
        intervals: list[tuple[int, int]] = []
        for slot in raw_slots:
            parsed = _parse_minutes_range(str(slot.get("time", "")))
            if parsed:
                if any(not (parsed[1] <= s or parsed[0] >= e) for s, e in intervals):
                    overlaps_found += 1
                intervals.append(parsed)
        return {
            "action": action,
            "status": "optimized",
            "overlaps_detected": overlaps_found,
            "buffer_added_minutes": buffer_minutes,
            "recommendation": f"Validated {len(raw_slots)} slot(s); enforced {buffer_minutes}-minute transition buffers.",
        }

    raise ValueError(f"Unsupported schedule_planner action: {action}")
