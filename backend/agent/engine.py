"""Autonomous Task Execution Engine for AutoPilot AI."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from backend.database import db, utc_now
from backend.gemini_client import planner_client
from backend.integrations.google_cloud import firestore_sync
from backend.tools.registry import execute_tool


@dataclass
class RunControl:
    """Thread-safe execution controls for an active agent run."""

    pause_requested: bool = False
    cancel_requested: bool = False
    resume_event: threading.Event = field(default_factory=threading.Event)
    approval_event: threading.Event = field(default_factory=threading.Event)
    approval_decision: str = ""
    approval_note: str = ""

    def __post_init__(self) -> None:
        self.resume_event.set()


class AutonomousAgentEngine:
    """Coordinates goal understanding, planning, tool execution, human approval, and replanning."""

    def __init__(self) -> None:
        self._controls: dict[str, RunControl] = {}
        self._lock = threading.Lock()

    def _get_or_create_control(self, run_id: str) -> RunControl:
        with self._lock:
            if run_id not in self._controls:
                self._controls[run_id] = RunControl()
            return self._controls[run_id]

    def create_and_start_run(
        self,
        goal: str,
        require_approval: bool = True,
        simulate_failure: bool = False,
        auto_start: bool = True,
        user_id: str = "local_operator",
        context_data: str = "",
        source_url: str = "",
        use_live_web: bool = True,
    ) -> dict[str, Any]:
        """Create a new run in SQLite and optionally launch its autonomous worker thread."""
        mode = planner_client.active_mode
        run_id = db.create_run(
            goal=goal,
            mode=mode,
            require_approval=require_approval,
            simulate_failure=simulate_failure,
            user_id=user_id,
            context_data=context_data,
            source_url=source_url,
            use_live_web=use_live_web,
        )
        db.add_event(
            run_id,
            "run_created",
            f"Initialized autonomous run in {mode.upper()} mode.",
            {"goal": goal, "require_approval": require_approval, "simulate_failure": simulate_failure},
        )
        self._get_or_create_control(run_id)
        if auto_start:
            self.start_worker(run_id)
        return self.get_run_snapshot(run_id)  # type: ignore[return-value]

    def start_worker(self, run_id: str) -> None:
        """Spawn the background execution thread for a run."""
        thread = threading.Thread(target=self._execute_run_loop, args=(run_id,), daemon=True, name=f"agent-{run_id}")
        thread.start()

    def pause_run(self, run_id: str) -> dict[str, Any] | None:
        run = db.get_run(run_id)
        if not run:
            return None
        if run["status"] in ("completed", "failed", "cancelled"):
            return self.get_run_snapshot(run_id)

        ctrl = self._get_or_create_control(run_id)
        ctrl.pause_requested = True
        ctrl.resume_event.clear()
        db.update_run(run_id, status="paused")
        db.add_event(run_id, "run_paused", "Execution paused by operator.")
        return self.get_run_snapshot(run_id)

    def resume_run(self, run_id: str) -> dict[str, Any] | None:
        run = db.get_run(run_id)
        if not run:
            return None
        ctrl = self._get_or_create_control(run_id)
        ctrl.pause_requested = False
        ctrl.resume_event.set()
        if run["status"] == "paused":
            next_status = "waiting_approval" if db.get_pending_approval(run_id) else "executing"
            db.update_run(run_id, status=next_status)
            db.add_event(run_id, "run_resumed", "Execution resumed by operator.")
        return self.get_run_snapshot(run_id)

    def cancel_run(self, run_id: str) -> dict[str, Any] | None:
        run = db.get_run(run_id)
        if not run:
            return None
        ctrl = self._get_or_create_control(run_id)
        ctrl.cancel_requested = True
        ctrl.pause_requested = False
        ctrl.resume_event.set()
        ctrl.approval_decision = "cancel"
        ctrl.approval_event.set()

        if run["status"] not in ("completed", "failed", "cancelled"):
            for step in db.get_steps(run_id):
                if step["status"] in ("pending", "waiting_approval", "retrying"):
                    db.update_step(run_id, step["step_key"], status="skipped", error_message="Workflow cancelled by user.")
            pending_apr = db.get_pending_approval(run_id)
            if pending_apr:
                db.decide_approval(pending_apr["id"], "cancelled", "Workflow cancelled by user.")
            db.update_run(run_id, status="cancelled", current_step_key="", completed_at=utc_now())
            db.add_event(run_id, "run_cancelled", "Workflow cancelled by user.")
            self._sync_cloud(run_id)

        return self.get_run_snapshot(run_id)

    def submit_approval(self, run_id: str, approval_id: str, decision: str, note: str = "") -> dict[str, Any] | None:
        run = db.get_run(run_id)
        if not run:
            return None
        pending = db.get_pending_approval(run_id)
        if not pending or pending["id"] != approval_id:
            return None

        status_value = "approved" if decision == "approve" else "rejected"
        db.decide_approval(approval_id, status_value, note)
        db.add_event(
            run_id,
            f"approval_{status_value}",
            f"Human reviewer {status_value} action '{pending['title']}'.",
            {"approval_id": approval_id, "note": note},
        )

        ctrl = self._get_or_create_control(run_id)
        ctrl.approval_decision = decision
        ctrl.approval_note = note
        ctrl.approval_event.set()
        return self.get_run_snapshot(run_id)

    def get_run_snapshot(self, run_id: str) -> dict[str, Any] | None:
        """Assemble full state of a run for the live dashboard."""
        run = db.get_run(run_id)
        if not run:
            return None
        steps = db.get_steps(run_id)
        tool_logs = db.get_tool_logs(run_id=run_id, limit=100)
        approvals = db.get_approvals(run_id)
        pending_approval = next((a for a in approvals if a["status"] == "pending"), None)
        artifacts = db.get_artifacts(run_id)
        managed_tasks = db.get_managed_tasks(run_id)
        events = db.get_events(run_id)

        metrics = {
            "total_steps": len(steps),
            "completed_steps": sum(1 for s in steps if s["status"] == "completed"),
            "pending_steps": sum(1 for s in steps if s["status"] in ("pending", "in_progress", "waiting_approval", "retrying")),
            "failed_steps": sum(1 for s in steps if s["status"] == "failed"),
            "adapted_steps": sum(1 for s in steps if s["status"] in ("adapted", "skipped")),
            "tool_calls": len(tool_logs),
            "artifacts_count": len(artifacts),
        }

        return {
            "run": run,
            "steps": steps,
            "metrics": metrics,
            "pending_approval": pending_approval,
            "approvals": approvals,
            "tool_logs": tool_logs,
            "artifacts": artifacts,
            "managed_tasks": managed_tasks,
            "events": events,
        }

    def _sync_cloud(self, run_id: str) -> None:
        if firestore_sync.is_active:
            snap = self.get_run_snapshot(run_id)
            if snap:
                firestore_sync.sync_run_snapshot(snap)

    # --- Internal Execution Loop ---
    def _sleep_interruptible(self, seconds: float, ctrl: RunControl) -> bool:
        deadline = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < deadline:
            if ctrl.cancel_requested:
                return False
            if ctrl.pause_requested:
                return True
            time.sleep(0.08)
        return not ctrl.cancel_requested

    def _wait_if_paused(self, ctrl: RunControl) -> bool:
        while ctrl.pause_requested and not ctrl.cancel_requested:
            ctrl.resume_event.wait(timeout=0.2)
        return not ctrl.cancel_requested

    def _execute_run_loop(self, run_id: str) -> None:
        ctrl = self._get_or_create_control(run_id)
        runtime = db.get_runtime_settings()
        max_retries = int(runtime["max_step_retries"])
        max_replans = int(runtime["max_replan_cycles"])
        step_delay = float(runtime["step_delay_sec"])
        run_started = time.perf_counter()

        try:
            run = db.get_run(run_id)
            if not run:
                return

            # Phase 1: Goal Understanding & Planning
            db.update_run(run_id, status="planning")
            db.add_event(run_id, "planning_started", "Analyzing goal, identifying dependencies, and building execution plan...")

            if not self._sleep_interruptible(min(step_delay, 0.4), ctrl):
                return
            if not self._wait_if_paused(ctrl):
                return

            plan, mode_used, plan_note = planner_client.create_plan(
                run["goal"],
                simulate_failure=run["simulate_failure"],
                run_id=run_id,
                context_data=run.get("context_data", ""),
                source_url=run.get("source_url", ""),
            )
            db.update_run(
                run_id,
                mode=mode_used,
                understanding=plan.understanding.model_dump(),
            )
            step_dicts = [s.model_dump() for s in plan.steps]
            db.replace_pending_steps(run_id, step_dicts)
            db.add_event(
                run_id,
                "plan_ready",
                f"Execution plan created with {len(step_dicts)} steps. {plan_note}",
                {"mode": mode_used, "step_count": len(step_dicts)},
            )

            # Phase 2: Autonomous Step Execution Loop (bounded to prevent infinite loops)
            db.update_run(run_id, status="executing")
            max_loop_iterations = 30
            iterations = 0

            while iterations < max_loop_iterations:
                iterations += 1
                if ctrl.cancel_requested or not self._wait_if_paused(ctrl):
                    return

                run = db.get_run(run_id)
                if not run or run["status"] in ("cancelled", "failed", "completed"):
                    return

                steps = db.get_steps(run_id)
                finished_keys = {
                    s["step_key"]
                    for s in steps
                    if s["status"] in ("completed", "adapted", "skipped")
                }
                for key in list(finished_keys):
                    if key.endswith("_adapted"):
                        finished_keys.add(key[: -len("_adapted")])

                next_step = None
                for candidate in steps:
                    if candidate["status"] == "pending":
                        deps = candidate.get("depends_on", [])
                        if all(dep in finished_keys for dep in deps):
                            next_step = candidate
                            break

                if next_step is None:
                    remaining_pending = [s for s in steps if s["status"] == "pending"]
                    if remaining_pending:
                        err = "Dependency deadlock detected: remaining steps depend on unrecoverable failed steps."
                        elapsed_ms = max(1, int((time.perf_counter() - run_started) * 1000))
                        db.update_run(run_id, status="failed", error_message=err, current_step_key="", duration_ms=elapsed_ms)
                        db.add_event(run_id, "run_failed", err)
                        self._sync_cloud(run_id)
                        return
                    break

                step_key = next_step["step_key"]
                db.update_run(run_id, status="executing", current_step_key=step_key)

                # Decision Making: confirm tool via Gemini Function Calling when live
                selected_tool, selected_action, fn_args = planner_client.select_tool_via_function_calling(
                    goal=run["goal"],
                    step_description=f"{next_step['title']}: {next_step['description']}",
                    default_tool=next_step["tool_name"],
                    default_action=next_step["tool_action"],
                    run_id=run_id,
                )

                # Check Human Approval Gate
                if run["require_approval"] and next_step["requires_approval"]:
                    db.update_step(run_id, step_key, status="waiting_approval")
                    db.update_run(run_id, status="waiting_approval")
                    approval = db.create_approval(
                        run_id=run_id,
                        step_key=step_key,
                        title=next_step["title"],
                        description=next_step["description"],
                        tool_name=selected_tool,
                        tool_action=selected_action,
                        payload_preview=next_step["tool_params"],
                        reason=next_step["approval_reason"] or "High-impact action requires human confirmation.",
                    )
                    db.add_event(
                        run_id,
                        "approval_requested",
                        f"Awaiting human approval before executing '{next_step['title']}'.",
                        {"approval_id": approval["id"], "step_key": step_key},
                    )

                    ctrl.approval_event.clear()
                    ctrl.approval_decision = ""
                    while not ctrl.approval_event.is_set():
                        if ctrl.cancel_requested:
                            return
                        ctrl.approval_event.wait(timeout=0.25)

                    if ctrl.cancel_requested:
                        return

                    if ctrl.approval_decision == "reject":
                        db.update_step(
                            run_id,
                            step_key,
                            status="adapted",
                            error_message=f"Rejected by reviewer: {ctrl.approval_note or 'External action declined.'}",
                            completed_at=utc_now(),
                        )
                        if run["replan_count"] < max_replans:
                            db.update_run(run_id, status="replanning", replan_count=run["replan_count"] + 1)
                            db.add_event(
                                run_id,
                                "replanning_started",
                                f"Action '{next_step['title']}' rejected. Adapting plan to internal-safe workflow...",
                            )
                            completed_keys = [s["step_key"] for s in steps if s["status"] == "completed"]
                            recovery_specs = planner_client.build_replan_recovery(
                                run["goal"],
                                next_step,
                                f"User rejected approval: {ctrl.approval_note}",
                                completed_keys,
                                run_id=run_id,
                            )
                            db.insert_steps_after(
                                run_id,
                                next_step["step_order"],
                                [spec.model_dump() for spec in recovery_specs],
                            )
                            db.add_event(
                                run_id,
                                "plan_adapted",
                                f"Inserted {len(recovery_specs)} adapted step(s) respecting human governance.",
                            )
                        db.update_run(run_id, status="executing")
                        continue

                    db.update_run(run_id, status="executing")

                # Execute Step with bounded Retries
                attempt = 0
                step_completed = False
                last_error = ""
                params = {**fn_args, **dict(next_step["tool_params"])}
                if run.get("context_data"):
                    params.setdefault("context_data", run["context_data"])
                if run.get("source_url"):
                    params.setdefault("source_url", run["source_url"])
                params.setdefault("use_live_web", run.get("use_live_web", True))

                while attempt <= max_retries:
                    if ctrl.cancel_requested or not self._wait_if_paused(ctrl):
                        return

                    step_status = "in_progress" if attempt == 0 else "retrying"
                    db.update_step(
                        run_id,
                        step_key,
                        status=step_status,
                        retry_count=attempt,
                        started_at=next_step["started_at"] or utc_now(),
                    )
                    db.add_event(
                        run_id,
                        "step_started" if attempt == 0 else "step_retrying",
                        f"{'Executing' if attempt == 0 else f'Retrying (attempt {attempt}/{max_retries})'} {next_step['title']} via {selected_tool}.{selected_action}",
                        {"step_key": step_key, "tool": selected_tool, "attempt": attempt},
                    )

                    if not self._sleep_interruptible(step_delay, ctrl):
                        return
                    if not self._wait_if_paused(ctrl):
                        return

                    success, output, error = execute_tool(
                        run_id=run_id,
                        step_key=step_key,
                        tool_name=selected_tool,
                        tool_action=selected_action,
                        params=params,
                    )
                    evaluation = planner_client.evaluate_step(next_step, success, output, error)

                    if evaluation.passed:
                        db.update_step(
                            run_id,
                            step_key,
                            status="completed",
                            result=output,
                            evaluation=evaluation.model_dump(),
                            error_message="",
                            completed_at=utc_now(),
                        )
                        db.add_event(
                            run_id,
                            "step_completed",
                            f"Completed '{next_step['title']}'. {evaluation.summary}",
                            {"step_key": step_key, "tool": selected_tool},
                        )
                        step_completed = True
                        break

                    last_error = error or evaluation.summary
                    db.add_event(
                        run_id,
                        "step_error",
                        f"Step '{next_step['title']}' encountered an error: {last_error}",
                        {"step_key": step_key, "attempt": attempt, "will_retry": evaluation.should_retry and attempt < max_retries},
                    )

                    if evaluation.should_retry and attempt < max_retries:
                        attempt += 1
                        continue
                    break

                if not step_completed:
                    db.update_step(
                        run_id,
                        step_key,
                        status="failed",
                        error_message=last_error,
                        evaluation={"passed": False, "summary": last_error},
                        completed_at=utc_now(),
                    )
                    run = db.get_run(run_id) or run
                    if run["replan_count"] < max_replans:
                        db.update_run(run_id, status="replanning", replan_count=run["replan_count"] + 1)
                        db.add_event(
                            run_id,
                            "replanning_started",
                            f"Step '{next_step['title']}' failed after retries. Initiating adaptive replanning...",
                            {"step_key": step_key, "reason": last_error},
                        )
                        if not self._sleep_interruptible(min(step_delay, 0.4), ctrl):
                            return
                        completed_keys = [s["step_key"] for s in db.get_steps(run_id) if s["status"] == "completed"]
                        recovery_specs = planner_client.build_replan_recovery(
                            run["goal"], next_step, last_error, completed_keys, run_id=run_id
                        )
                        db.insert_steps_after(
                            run_id,
                            next_step["step_order"],
                            [spec.model_dump() for spec in recovery_specs],
                        )
                        db.add_event(
                            run_id,
                            "plan_adapted",
                            f"Adaptive recovery plan generated: added '{recovery_specs[0].title}'.",
                            {"adapted_step_key": recovery_specs[0].step_key},
                        )
                        db.update_run(run_id, status="executing")
                    else:
                        elapsed_ms = max(1, int((time.perf_counter() - run_started) * 1000))
                        err = f"Run stopped: '{next_step['title']}' failed and max replan cycles ({max_replans}) reached."
                        db.update_run(run_id, status="failed", error_message=err, current_step_key="", duration_ms=elapsed_ms)
                        db.add_event(run_id, "run_failed", err)
                        self._sync_cloud(run_id)
                        return

            # Phase 3: Finalize Successful Run
            elapsed_ms = max(1, int((time.perf_counter() - run_started) * 1000))
            final_steps = db.get_steps(run_id)
            artifacts = db.get_artifacts(run_id)
            completed_count = sum(1 for s in final_steps if s["status"] == "completed")
            failed_count = sum(1 for s in final_steps if s["status"] == "failed")
            summary = (
                f"Autonomous execution finished in {elapsed_ms} ms: {completed_count}/{len(final_steps)} steps completed"
                + (f" ({failed_count} failed & recovered via adaptive replanning)" if failed_count else "")
                + f", generating {len(artifacts)} deliverable artifact(s)."
            )
            db.update_run(
                run_id,
                status="completed",
                current_step_key="",
                final_summary=summary,
                duration_ms=elapsed_ms,
                completed_at=utc_now(),
            )
            db.add_event(run_id, "run_completed", summary)
            self._sync_cloud(run_id)

        except Exception as exc:
            elapsed_ms = max(1, int((time.perf_counter() - run_started) * 1000))
            err = f"Unexpected agent engine error: {type(exc).__name__}"
            db.update_run(run_id, status="failed", error_message=err, current_step_key="", duration_ms=elapsed_ms)
            db.add_event(run_id, "run_failed", err)
            self._sync_cloud(run_id)


agent_engine = AutonomousAgentEngine()
