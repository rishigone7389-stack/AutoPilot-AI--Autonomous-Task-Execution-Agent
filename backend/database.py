"""Thread-safe, indexed SQLite persistence layer for AutoPilot AI."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import settings
from backend.security import redact_secrets


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe SQLite storage with connection reuse, indexes, and analytics queries."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or settings.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA temp_store=MEMORY;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield the persistent SQLite connection under an RLock with commit/rollback."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        """Close the underlying SQLite connection cleanly."""
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT 'local_operator',
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    require_approval INTEGER NOT NULL DEFAULT 1,
                    simulate_failure INTEGER NOT NULL DEFAULT 0,
                    context_data TEXT NOT NULL DEFAULT '',
                    source_url TEXT NOT NULL DEFAULT '',
                    use_live_web INTEGER NOT NULL DEFAULT 1,
                    understanding_json TEXT NOT NULL DEFAULT '{}',
                    current_step_key TEXT DEFAULT '',
                    replan_count INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT DEFAULT '',
                    final_summary TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS steps (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_order INTEGER NOT NULL,
                    step_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    tool_action TEXT NOT NULL,
                    tool_params_json TEXT NOT NULL DEFAULT '{}',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    depends_on_json TEXT NOT NULL DEFAULT '[]',
                    estimated_minutes INTEGER NOT NULL DEFAULT 5,
                    requires_approval INTEGER NOT NULL DEFAULT 0,
                    approval_reason TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    evaluation_json TEXT NOT NULL DEFAULT '{}',
                    error_message TEXT DEFAULT '',
                    started_at TEXT DEFAULT '',
                    completed_at TEXT DEFAULT '',
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS tool_logs (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_key TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    tool_action TEXT NOT NULL,
                    input_json TEXT NOT NULL DEFAULT '{}',
                    output_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    tool_action TEXT NOT NULL,
                    payload_preview_json TEXT NOT NULL DEFAULT '{}',
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    decision_note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    decided_at TEXT DEFAULT '',
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_key TEXT NOT NULL,
                    artifact_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS managed_tasks (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'General',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    owner TEXT NOT NULL DEFAULT 'Agent',
                    status TEXT NOT NULL DEFAULT 'todo',
                    due_window TEXT DEFAULT '',
                    checklist_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS llm_telemetry (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

            # Safe lightweight migrations for pre-existing autopilot.db files
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "user_id" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local_operator'")
            if "duration_ms" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN duration_ms INTEGER NOT NULL DEFAULT 0")
            if "context_data" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN context_data TEXT NOT NULL DEFAULT ''")
            if "source_url" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")
            if "use_live_web" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN use_live_web INTEGER NOT NULL DEFAULT 1")

            # Indexes for fast dashboard, history, and analytics queries
            conn.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_runs_user_id ON runs(user_id);
                CREATE INDEX IF NOT EXISTS idx_steps_run_order ON steps(run_id, step_order);
                CREATE INDEX IF NOT EXISTS idx_tool_logs_run_created ON tool_logs(run_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_tool_logs_name ON tool_logs(tool_name);
                CREATE INDEX IF NOT EXISTS idx_events_run_id ON run_events(run_id, id);
                CREATE INDEX IF NOT EXISTS idx_llm_run_id ON llm_telemetry(run_id);
                """
            )

            defaults = {
                "require_approval_default": "true",
                "max_step_retries": str(settings.max_step_retries),
                "max_replan_cycles": str(settings.max_replan_cycles),
                "step_delay_sec": str(settings.step_execution_delay_sec),
            }
            for k, v in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                    (k, v),
                )

    # --- Settings ---
    def get_runtime_settings(self) -> dict[str, Any]:
        with self.connection() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        raw = {r["key"]: r["value"] for r in rows}
        return {
            "require_approval_default": raw.get("require_approval_default", "true") == "true",
            "max_step_retries": int(raw.get("max_step_retries", settings.max_step_retries)),
            "max_replan_cycles": int(raw.get("max_replan_cycles", settings.max_replan_cycles)),
            "step_delay_sec": float(raw.get("step_delay_sec", settings.step_execution_delay_sec)),
        }

    def update_runtime_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self.connection() as conn:
            for key, value in updates.items():
                serialized = "true" if value is True else "false" if value is False else str(value)
                conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, serialized),
                )
        return self.get_runtime_settings()

    # --- Runs ---
    def create_run(
        self,
        goal: str,
        mode: str,
        require_approval: bool = True,
        simulate_failure: bool = False,
        user_id: str = "local_operator",
        context_data: str = "",
        source_url: str = "",
        use_live_web: bool = True,
    ) -> str:
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, user_id, goal, status, mode, require_approval, simulate_failure,
                    context_data, source_url, use_live_web, created_at, updated_at
                ) VALUES (?, ?, ?, 'idle', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    user_id,
                    goal,
                    mode,
                    int(require_approval),
                    int(simulate_failure),
                    context_data,
                    source_url,
                    int(use_live_web),
                    now,
                    now,
                ),
            )
        return run_id

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now()
        if "understanding" in fields:
            fields["understanding_json"] = json.dumps(fields.pop("understanding"))
        if "error_message" in fields and isinstance(fields["error_message"], str):
            fields["error_message"] = redact_secrets(fields["error_message"])
        columns = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [run_id]
        with self.connection() as conn:
            conn.execute(f"UPDATE runs SET {columns} WHERE id = ?", values)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return self._decode_run(row) if row else None

    def list_runs(self, limit: int = 30, user_id: str | None = None) -> list[dict[str, Any]]:
        """Fetch runs with aggregated step counts in a single SQL query (no N+1)."""
        where_clause = "WHERE r.user_id = ?" if user_id else ""
        params: list[Any] = [user_id, limit] if user_id else [limit]
        query = f"""
            SELECT
                r.*,
                COUNT(s.id) AS total_steps,
                COALESCE(SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_steps,
                COALESCE(SUM(CASE WHEN s.status IN ('pending', 'in_progress', 'waiting_approval', 'retrying') THEN 1 ELSE 0 END), 0) AS pending_steps,
                COALESCE(SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_steps,
                COALESCE(SUM(CASE WHEN s.status IN ('skipped', 'adapted') THEN 1 ELSE 0 END), 0) AS adapted_steps
            FROM runs r
            LEFT JOIN steps s ON s.run_id = r.id
            {where_clause}
            GROUP BY r.id
            ORDER BY r.created_at DESC
            LIMIT ?
        """
        with self.connection() as conn:
            rows = conn.execute(query, params).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            run = self._decode_run(row)
            run["metrics"] = {
                "total_steps": row["total_steps"] or 0,
                "completed_steps": row["completed_steps"] or 0,
                "pending_steps": row["pending_steps"] or 0,
                "failed_steps": row["failed_steps"] or 0,
                "adapted_steps": row["adapted_steps"] or 0,
            }
            result.append(run)
        return result

    def _decode_run(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "goal": row["goal"],
            "status": row["status"],
            "mode": row["mode"],
            "require_approval": bool(row["require_approval"]),
            "simulate_failure": bool(row["simulate_failure"]),
            "context_data": row["context_data"] or "",
            "source_url": row["source_url"] or "",
            "use_live_web": bool(row["use_live_web"]),
            "understanding": json.loads(row["understanding_json"] or "{}"),
            "current_step_key": row["current_step_key"] or "",
            "replan_count": row["replan_count"],
            "duration_ms": row["duration_ms"],
            "error_message": row["error_message"] or "",
            "final_summary": row["final_summary"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"] or "",
        }

    # --- Steps ---
    def replace_pending_steps(self, run_id: str, steps: list[dict[str, Any]], start_order: int = 10) -> None:
        with self.connection() as conn:
            for idx, step in enumerate(steps):
                step_id = f"stp_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO steps (
                        id, run_id, step_order, step_key, title, description,
                        tool_name, tool_action, tool_params_json, priority,
                        depends_on_json, estimated_minutes, requires_approval,
                        approval_reason, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        step_id,
                        run_id,
                        start_order + (idx * 10),
                        step["step_key"],
                        step["title"],
                        step["description"],
                        step["tool_name"],
                        step["tool_action"],
                        json.dumps(step.get("tool_params", {})),
                        step.get("priority", "medium"),
                        json.dumps(step.get("depends_on", [])),
                        int(step.get("estimated_minutes", 5)),
                        int(bool(step.get("requires_approval", False))),
                        step.get("approval_reason", ""),
                        step.get("status", "pending"),
                    ),
                )

    def insert_steps_after(self, run_id: str, after_order: int, steps: list[dict[str, Any]]) -> None:
        with self.connection() as conn:
            shift = len(steps) * 10
            conn.execute(
                "UPDATE steps SET step_order = step_order + ? WHERE run_id = ? AND step_order > ?",
                (shift, run_id, after_order),
            )
            for idx, step in enumerate(steps):
                step_id = f"stp_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO steps (
                        id, run_id, step_order, step_key, title, description,
                        tool_name, tool_action, tool_params_json, priority,
                        depends_on_json, estimated_minutes, requires_approval,
                        approval_reason, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        step_id,
                        run_id,
                        after_order + 5 + (idx * 10),
                        step["step_key"],
                        step["title"],
                        step["description"],
                        step["tool_name"],
                        step["tool_action"],
                        json.dumps(step.get("tool_params", {})),
                        step.get("priority", "medium"),
                        json.dumps(step.get("depends_on", [])),
                        int(step.get("estimated_minutes", 5)),
                        int(bool(step.get("requires_approval", False))),
                        step.get("approval_reason", ""),
                        step.get("status", "pending"),
                    ),
                )

    def get_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY step_order ASC",
                (run_id,),
            ).fetchall()
        return [self._decode_step(r) for r in rows]

    def get_step(self, run_id: str, step_key: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM steps WHERE run_id = ? AND step_key = ?",
                (run_id, step_key),
            ).fetchone()
        return self._decode_step(row) if row else None

    def update_step(self, run_id: str, step_key: str, **fields: Any) -> None:
        if not fields:
            return
        if "result" in fields:
            fields["result_json"] = json.dumps(fields.pop("result"))
        if "evaluation" in fields:
            fields["evaluation_json"] = json.dumps(fields.pop("evaluation"))
        if "tool_params" in fields:
            fields["tool_params_json"] = json.dumps(fields.pop("tool_params"))
        if "error_message" in fields and isinstance(fields["error_message"], str):
            fields["error_message"] = redact_secrets(fields["error_message"])
        columns = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [run_id, step_key]
        with self.connection() as conn:
            conn.execute(f"UPDATE steps SET {columns} WHERE run_id = ? AND step_key = ?", values)

    def _decode_step(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "step_order": row["step_order"],
            "step_key": row["step_key"],
            "title": row["title"],
            "description": row["description"],
            "tool_name": row["tool_name"],
            "tool_action": row["tool_action"],
            "tool_params": json.loads(row["tool_params_json"] or "{}"),
            "priority": row["priority"],
            "depends_on": json.loads(row["depends_on_json"] or "[]"),
            "estimated_minutes": row["estimated_minutes"],
            "requires_approval": bool(row["requires_approval"]),
            "approval_reason": row["approval_reason"] or "",
            "status": row["status"],
            "retry_count": row["retry_count"],
            "result": json.loads(row["result_json"] or "{}"),
            "evaluation": json.loads(row["evaluation_json"] or "{}"),
            "error_message": row["error_message"] or "",
            "started_at": row["started_at"] or "",
            "completed_at": row["completed_at"] or "",
        }

    # --- Tool Logs ---
    def add_tool_log(
        self,
        run_id: str,
        step_key: str,
        tool_name: str,
        tool_action: str,
        tool_input: dict[str, Any],
        tool_output: dict[str, Any],
        status: str,
        duration_ms: int,
        error_message: str = "",
    ) -> dict[str, Any]:
        log_id = f"log_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        safe_err = redact_secrets(error_message)
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO tool_logs (
                    id, run_id, step_key, tool_name, tool_action,
                    input_json, output_json, status, duration_ms, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    run_id,
                    step_key,
                    tool_name,
                    tool_action,
                    json.dumps(tool_input),
                    json.dumps(tool_output),
                    status,
                    duration_ms,
                    safe_err,
                    now,
                ),
            )
        return {
            "id": log_id,
            "run_id": run_id,
            "step_key": step_key,
            "tool_name": tool_name,
            "tool_action": tool_action,
            "input": tool_input,
            "output": tool_output,
            "status": status,
            "duration_ms": duration_ms,
            "error_message": safe_err,
            "created_at": now,
        }

    def get_tool_logs(self, run_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.connection() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM tool_logs WHERE run_id = ? ORDER BY created_at DESC LIMIT ?",
                    (run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tool_logs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "step_key": r["step_key"],
                "tool_name": r["tool_name"],
                "tool_action": r["tool_action"],
                "input": json.loads(r["input_json"] or "{}"),
                "output": json.loads(r["output_json"] or "{}"),
                "status": r["status"],
                "duration_ms": r["duration_ms"],
                "error_message": r["error_message"] or "",
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # --- LLM Telemetry ---
    def add_llm_telemetry(
        self,
        run_id: str,
        operation: str,
        provider: str,
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "success",
        error_message: str = "",
    ) -> None:
        tel_id = f"llm_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO llm_telemetry (
                    id, run_id, operation, provider, model, prompt_tokens,
                    completion_tokens, total_tokens, latency_ms, status, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tel_id,
                    run_id,
                    operation,
                    provider,
                    model,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    latency_ms,
                    status,
                    redact_secrets(error_message),
                    now,
                ),
            )

    # --- Approvals ---
    def create_approval(
        self,
        run_id: str,
        step_key: str,
        title: str,
        description: str,
        tool_name: str,
        tool_action: str,
        payload_preview: dict[str, Any],
        reason: str,
    ) -> dict[str, Any]:
        approval_id = f"apr_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    id, run_id, step_key, title, description, tool_name,
                    tool_action, payload_preview_json, reason, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    approval_id,
                    run_id,
                    step_key,
                    title,
                    description,
                    tool_name,
                    tool_action,
                    json.dumps(payload_preview),
                    reason,
                    now,
                ),
            )
        return {
            "id": approval_id,
            "run_id": run_id,
            "step_key": step_key,
            "title": title,
            "description": description,
            "tool_name": tool_name,
            "tool_action": tool_action,
            "payload_preview": payload_preview,
            "reason": reason,
            "status": "pending",
            "decision_note": "",
            "created_at": now,
            "decided_at": "",
        }

    def get_pending_approval(self, run_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE run_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        return self._decode_approval(row) if row else None

    def get_approvals(self, run_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals WHERE run_id = ? ORDER BY created_at DESC",
                (run_id,),
            ).fetchall()
        return [self._decode_approval(r) for r in rows]

    def decide_approval(self, approval_id: str, status: str, note: str = "") -> dict[str, Any] | None:
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                "UPDATE approvals SET status = ?, decision_note = ?, decided_at = ? WHERE id = ?",
                (status, note, now, approval_id),
            )
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return self._decode_approval(row) if row else None

    def _decode_approval(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "step_key": row["step_key"],
            "title": row["title"],
            "description": row["description"],
            "tool_name": row["tool_name"],
            "tool_action": row["tool_action"],
            "payload_preview": json.loads(row["payload_preview_json"] or "{}"),
            "reason": row["reason"],
            "status": row["status"],
            "decision_note": row["decision_note"] or "",
            "created_at": row["created_at"],
            "decided_at": row["decided_at"] or "",
        }

    # --- Artifacts ---
    def add_artifact(
        self,
        run_id: str,
        step_key: str,
        artifact_type: str,
        title: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        artifact_id = f"art_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        meta = metadata or {}
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (
                    id, run_id, step_key, artifact_type, title, content, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (artifact_id, run_id, step_key, artifact_type, title, content, json.dumps(meta), now),
            )
        return {
            "id": artifact_id,
            "run_id": run_id,
            "step_key": step_key,
            "artifact_type": artifact_type,
            "title": title,
            "content": content,
            "metadata": meta,
            "created_at": now,
        }

    def get_artifacts(self, run_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE run_id = ? ORDER BY created_at ASC",
                (run_id,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "step_key": r["step_key"],
                "artifact_type": r["artifact_type"],
                "title": r["title"],
                "content": r["content"],
                "metadata": json.loads(r["metadata_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # --- Events ---
    def add_event(self, run_id: str, event_type: str, message: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        now = utc_now()
        data = payload or {}
        safe_msg = redact_secrets(message)
        with self.connection() as conn:
            cursor = conn.execute(
                "INSERT INTO run_events (run_id, event_type, message, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (run_id, event_type, safe_msg, json.dumps(data), now),
            )
            event_id = cursor.lastrowid
        return {
            "id": event_id,
            "run_id": run_id,
            "event_type": event_type,
            "message": safe_msg,
            "payload": data,
            "created_at": now,
        }

    def get_events(self, run_id: str, after_id: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM run_events WHERE run_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (run_id, after_id, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "event_type": r["event_type"],
                "message": r["message"],
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # --- Managed Tasks ---
    def upsert_managed_tasks(self, run_id: str, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = utc_now()
        saved: list[dict[str, Any]] = []
        with self.connection() as conn:
            for item in tasks:
                task_id = item.get("id") or f"tsk_{uuid.uuid4().hex[:8]}"
                checklist = item.get("checklist", [])
                conn.execute(
                    """
                    INSERT INTO managed_tasks (
                        id, run_id, title, category, priority, owner, status, due_window, checklist_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        category = excluded.category,
                        priority = excluded.priority,
                        owner = excluded.owner,
                        status = excluded.status,
                        due_window = excluded.due_window,
                        checklist_json = excluded.checklist_json
                    """,
                    (
                        task_id,
                        run_id,
                        item.get("title", "Untitled Task"),
                        item.get("category", "General"),
                        item.get("priority", "medium"),
                        item.get("owner", "Organizing Team"),
                        item.get("status", "todo"),
                        item.get("due_window", "TBD"),
                        json.dumps(checklist),
                        now,
                    ),
                )
                saved.append(
                    {
                        "id": task_id,
                        "run_id": run_id,
                        "title": item.get("title", "Untitled Task"),
                        "category": item.get("category", "General"),
                        "priority": item.get("priority", "medium"),
                        "owner": item.get("owner", "Organizing Team"),
                        "status": item.get("status", "todo"),
                        "due_window": item.get("due_window", "TBD"),
                        "checklist": checklist,
                    }
                )
        return saved

    def get_managed_tasks(self, run_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM managed_tasks WHERE run_id = ? ORDER BY created_at ASC",
                (run_id,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "title": r["title"],
                "category": r["category"],
                "priority": r["priority"],
                "owner": r["owner"],
                "status": r["status"],
                "due_window": r["due_window"] or "",
                "checklist": json.loads(r["checklist_json"] or "[]"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # --- Dashboard Overview & Real Analytics ---
    def get_overview_stats(self, user_id: str | None = None) -> dict[str, Any]:
        where_run = "WHERE user_id = ?" if user_id else ""
        params: tuple[Any, ...] = (user_id,) if user_id else ()
        with self.connection() as conn:
            run_counts = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_runs,
                    COALESCE(SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_runs,
                    COALESCE(SUM(CASE WHEN status IN ('planning', 'executing', 'waiting_approval', 'replanning', 'paused') THEN 1 ELSE 0 END), 0) AS active_runs,
                    COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_runs
                FROM runs {where_run}
                """,
                params,
            ).fetchone()
            step_counts = conn.execute(
                f"""
                SELECT
                    COUNT(s.id) AS total_steps,
                    COALESCE(SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_steps,
                    COALESCE(SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_steps
                FROM steps s
                JOIN runs r ON r.id = s.run_id
                {"WHERE r.user_id = ?" if user_id else ""}
                """,
                params,
            ).fetchone()
            tool_counts = conn.execute(
                f"""
                SELECT
                    COUNT(t.id) AS total_tool_calls,
                    COALESCE(SUM(CASE WHEN t.status = 'success' THEN 1 ELSE 0 END), 0) AS successful_calls
                FROM tool_logs t
                JOIN runs r ON r.id = t.run_id
                {"WHERE r.user_id = ?" if user_id else ""}
                """,
                params,
            ).fetchone()
        return {
            "total_runs": run_counts["total_runs"] or 0,
            "completed_runs": run_counts["completed_runs"] or 0,
            "active_runs": run_counts["active_runs"] or 0,
            "failed_runs": run_counts["failed_runs"] or 0,
            "total_steps": step_counts["total_steps"] or 0,
            "completed_steps": step_counts["completed_steps"] or 0,
            "failed_steps": step_counts["failed_steps"] or 0,
            "total_tool_calls": tool_counts["total_tool_calls"] or 0,
            "successful_tool_calls": tool_counts["successful_calls"] or 0,
        }

    def get_analytics_summary(self, user_id: str | None = None) -> dict[str, Any]:
        """Compute real execution, Gemini API, token, retry, and tool analytics from SQLite."""
        user_filter = "WHERE r.user_id = ?" if user_id else ""
        params: tuple[Any, ...] = (user_id,) if user_id else ()

        with self.connection() as conn:
            run_agg = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_runs,
                    COALESCE(SUM(CASE WHEN r.status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_runs,
                    COALESCE(SUM(CASE WHEN r.status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_runs,
                    COALESCE(SUM(CASE WHEN r.status = 'cancelled' THEN 1 ELSE 0 END), 0) AS cancelled_runs,
                    COALESCE(SUM(r.replan_count), 0) AS replan_count,
                    COALESCE(AVG(CASE WHEN r.duration_ms > 0 THEN r.duration_ms END), 0) AS avg_run_duration_ms
                FROM runs r
                {user_filter}
                """,
                params,
            ).fetchone()

            step_agg = conn.execute(
                f"""
                SELECT
                    COUNT(s.id) AS total_tasks,
                    COALESCE(SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_tasks,
                    COALESCE(SUM(CASE WHEN s.status IN ('pending', 'in_progress', 'waiting_approval', 'retrying') THEN 1 ELSE 0 END), 0) AS pending_tasks,
                    COALESCE(SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_tasks,
                    COALESCE(SUM(CASE WHEN s.status IN ('adapted', 'skipped') THEN 1 ELSE 0 END), 0) AS adapted_tasks,
                    COALESCE(SUM(s.retry_count), 0) AS retry_count
                FROM steps s
                JOIN runs r ON r.id = s.run_id
                {user_filter}
                """,
                params,
            ).fetchone()

            tool_agg = conn.execute(
                f"""
                SELECT
                    COUNT(t.id) AS total_tool_calls,
                    COALESCE(SUM(CASE WHEN t.status != 'success' THEN 1 ELSE 0 END), 0) AS tool_errors,
                    COALESCE(AVG(t.duration_ms), 0) AS avg_tool_ms
                FROM tool_logs t
                JOIN runs r ON r.id = t.run_id
                {user_filter}
                """,
                params,
            ).fetchone()

            tool_breakdown_rows = conn.execute(
                f"""
                SELECT
                    t.tool_name,
                    COUNT(t.id) AS calls,
                    COALESCE(SUM(CASE WHEN t.status = 'success' THEN 1 ELSE 0 END), 0) AS successes,
                    COALESCE(ROUND(AVG(t.duration_ms), 1), 0) AS avg_ms
                FROM tool_logs t
                JOIN runs r ON r.id = t.run_id
                {user_filter}
                GROUP BY t.tool_name
                ORDER BY calls DESC
                """,
                params,
            ).fetchall()

            llm_agg = conn.execute(
                f"""
                SELECT
                    COUNT(l.id) AS total_requests,
                    COALESCE(SUM(CASE WHEN l.provider = 'gemini' THEN 1 ELSE 0 END), 0) AS gemini_requests,
                    COALESCE(SUM(l.prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(l.completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(l.total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(CASE WHEN l.status != 'success' THEN 1 ELSE 0 END), 0) AS api_errors,
                    COALESCE(ROUND(AVG(l.latency_ms), 1), 0) AS avg_llm_ms
                FROM llm_telemetry l
                JOIN runs r ON r.id = l.run_id
                {user_filter}
                """,
                params,
            ).fetchone()

            recent_runs_rows = conn.execute(
                f"""
                SELECT
                    r.id,
                    r.goal,
                    r.status,
                    r.duration_ms,
                    r.replan_count,
                    r.created_at,
                    COUNT(s.id) AS steps_total,
                    COALESCE(SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END), 0) AS steps_done
                FROM runs r
                LEFT JOIN steps s ON s.run_id = r.id
                {user_filter}
                GROUP BY r.id
                ORDER BY r.created_at DESC
                LIMIT 8
                """,
                params,
            ).fetchall()

        return {
            "runs": {
                "total": run_agg["total_runs"] or 0,
                "completed": run_agg["completed_runs"] or 0,
                "failed": run_agg["failed_runs"] or 0,
                "cancelled": run_agg["cancelled_runs"] or 0,
                "replan_count": run_agg["replan_count"] or 0,
                "avg_execution_ms": round(float(run_agg["avg_run_duration_ms"] or 0), 1),
            },
            "tasks": {
                "total": step_agg["total_tasks"] or 0,
                "completed": step_agg["completed_tasks"] or 0,
                "pending": step_agg["pending_tasks"] or 0,
                "failed": step_agg["failed_tasks"] or 0,
                "adapted": step_agg["adapted_tasks"] or 0,
                "retry_count": step_agg["retry_count"] or 0,
            },
            "tools": {
                "total_calls": tool_agg["total_tool_calls"] or 0,
                "errors": tool_agg["tool_errors"] or 0,
                "avg_duration_ms": round(float(tool_agg["avg_tool_ms"] or 0), 1),
                "breakdown": [
                    {
                        "tool_name": row["tool_name"],
                        "calls": row["calls"],
                        "successes": row["successes"],
                        "avg_ms": float(row["avg_ms"] or 0),
                    }
                    for row in tool_breakdown_rows
                ],
            },
            "llm": {
                "total_requests": llm_agg["total_requests"] or 0,
                "gemini_requests": llm_agg["gemini_requests"] or 0,
                "prompt_tokens": llm_agg["prompt_tokens"] or 0,
                "completion_tokens": llm_agg["completion_tokens"] or 0,
                "total_tokens": llm_agg["total_tokens"] or 0,
                "api_errors": llm_agg["api_errors"] or 0,
                "avg_latency_ms": float(llm_agg["avg_llm_ms"] or 0),
            },
            "recent_runs": [
                {
                    "id": row["id"],
                    "goal": row["goal"],
                    "status": row["status"],
                    "duration_ms": row["duration_ms"] or 0,
                    "replan_count": row["replan_count"] or 0,
                    "steps_total": row["steps_total"] or 0,
                    "steps_done": row["steps_done"] or 0,
                    "created_at": row["created_at"],
                }
                for row in recent_runs_rows
            ],
        }


db = Database()
