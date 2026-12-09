"""FastAPI application, security middleware, analytics, and live SSE endpoints for AutoPilot AI."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.agent.engine import agent_engine
from backend.config import settings
from backend.database import db
from backend.gemini_client import planner_client
from backend.integrations.google_cloud import firestore_sync
from backend.schemas import ApprovalDecisionRequest, CreateGoalRequest, RuntimeSettingsUpdate
from backend.security import (
    UserContext,
    enforce_api_rate_limit,
    enforce_run_rate_limit,
    get_current_user,
)
from backend.tools.registry import list_tools_metadata

app = FastAPI(
    title="AutoPilot AI",
    description="Autonomous Task Execution Agent API for Multi-Step Planning, Tool Execution, and Adaptive Replanning.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Attach defensive HTTP security headers to every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://www.gstatic.com; "
        "style-src 'self' 'unsafe-inline'; "
        "connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com; "
        "img-src 'self' data:; "
        "frame-ancestors 'none';"
    )
    return response


PRESET_GOALS = [
    {
        "id": "college_tech_event",
        "title": "College Technical Event (Featured Demo)",
        "badge": "Hackathon Demo",
        "goal": "Organize a college technical event and prepare a complete execution plan.",
        "description": "End-to-end autonomous execution: logistics research, prioritized checklists, full-day schedule, human-approved invitation, readiness audit, and final report.",
    },
    {
        "id": "weekly_study",
        "title": "Weekly Study Schedule",
        "badge": "Academic",
        "goal": "Organize my weekly study schedule for algorithms, system design, and mock assessments.",
        "description": "Balances deep focus blocks, spaced repetition tasks, and weekly accountability tracking.",
    },
    {
        "id": "project_roadmap",
        "title": "Project Development Roadmap",
        "badge": "Engineering",
        "goal": "Create a 4-week project development roadmap for launching an AI SaaS MVP.",
        "description": "Breaks down architecture risks, sprint backlogs, phased schedules, and stakeholder alignment.",
    },
    {
        "id": "research_summary",
        "title": "Topic Research & Executive Summary",
        "badge": "Research",
        "goal": "Research autonomous multi-agent orchestration patterns and prepare an executive summary.",
        "description": "Synthesizes domain research, risk matrices, verification tasks, and a shareable report.",
    },
]


def _scope_user_id(user: UserContext) -> str | None:
    """Scope database queries by uid when authenticated via Firebase."""
    return user.uid if user.auth_mode == "firebase" else None


def _assert_run_access(run: dict[str, Any] | None, run_id: str, user: UserContext) -> dict[str, Any]:
    if not run:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    if user.auth_mode == "firebase" and run.get("user_id") not in (user.uid, "local_operator"):
        raise HTTPException(status_code=403, detail="Forbidden: you do not own this execution run.")
    return run


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "app": "AutoPilot AI",
        "version": "2.0.0",
        "mode": planner_client.active_mode,
        "gemini_configured": not settings.is_demo_mode,
        "gemini_model": settings.gemini_model,
        "integrations": firestore_sync.get_integration_status(),
    }


@app.get("/api/auth/config")
def auth_config(user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    """Return safe client-side Firebase web configuration (never exposes server secrets)."""
    return {
        "firebase_configured": settings.is_firebase_auth_configured,
        "auth_required": settings.firebase_auth_required,
        "current_user": {"uid": user.uid, "email": user.email, "auth_mode": user.auth_mode},
        "firebase_web_config": (
            {
                "apiKey": settings.firebase_api_key,
                "authDomain": settings.firebase_auth_domain or f"{settings.firebase_project_id}.firebaseapp.com",
                "projectId": settings.firebase_project_id,
            }
            if settings.is_firebase_auth_configured
            else None
        ),
    }


@app.get("/api/presets", dependencies=[Depends(enforce_api_rate_limit)])
def get_presets() -> dict[str, Any]:
    return {"presets": PRESET_GOALS}


@app.get("/api/overview", dependencies=[Depends(enforce_api_rate_limit)])
def get_overview(user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    uid = _scope_user_id(user)
    stats = db.get_overview_stats(user_id=uid)
    runs = db.list_runs(limit=12, user_id=uid)
    recent_logs = db.get_tool_logs(limit=15)
    active_run_id = next(
        (r["id"] for r in runs if r["status"] in ("planning", "executing", "waiting_approval", "replanning", "paused")),
        runs[0]["id"] if runs else None,
    )
    return {
        "stats": stats,
        "recent_runs": runs,
        "recent_tool_logs": recent_logs,
        "active_run_id": active_run_id,
        "mode": planner_client.active_mode,
    }


@app.get("/api/analytics", dependencies=[Depends(enforce_api_rate_limit)])
def get_analytics(user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    """Return real backend usage, Gemini token, retry, and execution time analytics."""
    return db.get_analytics_summary(user_id=_scope_user_id(user))


@app.post("/api/runs", status_code=201, dependencies=[Depends(enforce_run_rate_limit)])
def create_run(payload: CreateGoalRequest, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    snapshot = agent_engine.create_and_start_run(
        goal=payload.goal,
        require_approval=payload.require_approval,
        simulate_failure=payload.simulate_failure,
        auto_start=payload.auto_start,
        user_id=user.uid,
        context_data=payload.context_data,
        source_url=payload.source_url,
        use_live_web=payload.use_live_web,
    )
    return snapshot


@app.get("/api/runs", dependencies=[Depends(enforce_api_rate_limit)])
def list_runs(limit: int = 30, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    return {"runs": db.list_runs(limit=min(100, max(1, limit)), user_id=_scope_user_id(user))}


@app.get("/api/runs/{run_id}", dependencies=[Depends(enforce_api_rate_limit)])
def get_run(run_id: str, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    snapshot = agent_engine.get_run_snapshot(run_id)
    _assert_run_access(snapshot["run"] if snapshot else None, run_id, user)
    return snapshot  # type: ignore[return-value]


@app.get("/api/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request, user: UserContext = Depends(get_current_user)) -> StreamingResponse:
    """Server-Sent Events (SSE) stream for live dashboard updates."""
    run = db.get_run(run_id)
    _assert_run_access(run, run_id, user)

    async def event_generator():
        last_fingerprint = ""
        while True:
            if await request.is_disconnected():
                break
            snapshot = agent_engine.get_run_snapshot(run_id)
            if not snapshot:
                break
            fingerprint = json.dumps(
                {
                    "status": snapshot["run"]["status"],
                    "updated_at": snapshot["run"]["updated_at"],
                    "events": len(snapshot["events"]),
                    "logs": len(snapshot["tool_logs"]),
                    "steps": [(s["step_key"], s["status"], s["retry_count"]) for s in snapshot["steps"]],
                },
                sort_keys=True,
            )
            if fingerprint != last_fingerprint:
                last_fingerprint = fingerprint
                yield f"event: snapshot\ndata: {json.dumps(snapshot)}\n\n"
            if snapshot["run"]["status"] in ("completed", "failed", "cancelled"):
                yield f"event: done\ndata: {json.dumps({'status': snapshot['run']['status']})}\n\n"
                break
            await asyncio.sleep(0.1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.post("/api/runs/{run_id}/pause", dependencies=[Depends(enforce_api_rate_limit)])
def pause_run(run_id: str, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    _assert_run_access(db.get_run(run_id), run_id, user)
    return agent_engine.pause_run(run_id)  # type: ignore[return-value]


@app.post("/api/runs/{run_id}/resume", dependencies=[Depends(enforce_api_rate_limit)])
def resume_run(run_id: str, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    _assert_run_access(db.get_run(run_id), run_id, user)
    return agent_engine.resume_run(run_id)  # type: ignore[return-value]


@app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(enforce_api_rate_limit)])
def cancel_run(run_id: str, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    _assert_run_access(db.get_run(run_id), run_id, user)
    return agent_engine.cancel_run(run_id)  # type: ignore[return-value]


@app.post("/api/runs/{run_id}/approvals/{approval_id}", dependencies=[Depends(enforce_api_rate_limit)])
def decide_approval(
    run_id: str,
    approval_id: str,
    payload: ApprovalDecisionRequest,
    user: UserContext = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_run_access(db.get_run(run_id), run_id, user)
    snapshot = agent_engine.submit_approval(
        run_id=run_id,
        approval_id=approval_id,
        decision=payload.decision,
        note=payload.note,
    )
    if not snapshot:
        raise HTTPException(status_code=404, detail="Pending approval not found for this run.")
    return snapshot


@app.get("/api/tools", dependencies=[Depends(enforce_api_rate_limit)])
def get_tools() -> dict[str, Any]:
    return {
        "tools": list_tools_metadata(),
        "recent_logs": db.get_tool_logs(limit=40),
    }


@app.get("/api/settings", dependencies=[Depends(enforce_api_rate_limit)])
def get_settings(user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "runtime": db.get_runtime_settings(),
        "environment": {
            "mode": planner_client.active_mode,
            "gemini_configured": not settings.is_demo_mode,
            "gemini_model": settings.gemini_model,
            "database": settings.db_path.name,
            "rate_limit_runs_per_min": settings.rate_limit_runs_per_min,
            "allowed_origins": settings.allowed_origins,
            "api_key_security": "Stored server-side only in environment variables (never exposed to browser).",
        },
        "integrations": firestore_sync.get_integration_status(),
        "current_user": {"uid": user.uid, "email": user.email, "auth_mode": user.auth_mode},
    }


@app.put("/api/settings", dependencies=[Depends(enforce_api_rate_limit)])
def update_settings(payload: RuntimeSettingsUpdate, user: UserContext = Depends(get_current_user)) -> dict[str, Any]:
    updated = db.update_runtime_settings(payload.model_dump())
    return {"runtime": updated}


if settings.frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(settings.frontend_dir)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    index_path = settings.frontend_dir / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(str(index_path))
