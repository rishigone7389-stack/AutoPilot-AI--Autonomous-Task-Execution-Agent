# AutoPilot AI — System Architecture

## 1. High-Level Autonomous Agent Architecture

AutoPilot AI implements a closed-loop autonomous task execution lifecycle:

```text
[User Natural Language Goal]
          │
          ▼
[Security & Sanitization] ──► Prompt-injection check, rate limiting, Firebase auth
          │
          ▼
[Goal Understanding & Planning] ──► Gemini Structured JSON (or Demo Planner)
          │                         Produces deliverables, priorities & depends_on DAG
          ▼
[Autonomous Execution Loop] ◄───────────────────────────────────────────┐
   ├─► Dependency Resolver (selects next runnable step)                 │
   ├─► Decision Making (Gemini Function Calling / Tool Selection)       │
   ├─► Human Approval Gate (pauses on external-impact actions)          │
   ├─► Safe Tool Execution (allowlisted internal Python tools + SQLite) │
   ├─► Result Evaluation (quality & error classification)               │
   └─► Retry / Adaptive Replanning ──► Inserts *_adapted recovery steps ┘
          │
          ▼
[Final Deliverables & Live Telemetry] ──► SSE Stream + Analytics + Firestore Sync
```

---

## 2. Module Breakdown

| Layer | File | Responsibility |
|---|---|---|
| **Config** | [backend/config.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/config.py) | Loads `.env`, CORS origins, rate limits, Gemini & Firebase/Firestore configuration. |
| **Security** | [backend/security.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/security.py) | Input sanitization, prompt-injection defense, sliding-window rate limiter, secret redaction, Firebase ID Token verification. |
| **Schemas** | [backend/schemas.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/schemas.py) | Pydantic v2 validation for goals, plans, step specs, evaluations, approvals, and runtime settings. |
| **Persistence** | [backend/database.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/database.py) | Thread-safe persistent SQLite connection with WAL mode, indexes, single-query aggregated `list_runs`, `llm_telemetry`, and `get_analytics_summary()`. |
| **AI Planner** | [backend/gemini_client.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/gemini_client.py) | `google-genai` structured JSON planning, Gemini Function Calling (`FunctionDeclaration`), bounded request timeouts, token telemetry logging, and Demo Mode fallback. |
| **Agent Engine** | [backend/agent/engine.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/agent/engine.py) | Background execution worker with pause/resume/cancel events, approval gate, bounded retries, adaptive replanning, and duration tracking. |
| **Internal Tools** | [backend/tools/registry.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/tools/registry.py) | Allowlisted dispatcher for `task_manager`, `schedule_planner` (real interval overlap resolution), `research_simulator` (domain signal extraction), `report_generator`, and `progress_tracker`. |
| **Google Cloud** | [backend/integrations/google_cloud.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/integrations/google_cloud.py) | Cloud Firestore REST sync via `google-auth` service-account `AuthorizedSession` + integration status diagnostics. |
| **API & SSE** | [backend/main.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/main.py) | FastAPI REST routes, `/api/analytics`, `/api/auth/config`, SSE `/api/runs/{id}/stream`, security headers, static frontend serving. |
| **Frontend UI** | [frontend/index.html](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/frontend/index.html), [frontend/styles.css](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/frontend/styles.css), [frontend/app.js](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/frontend/app.js) | WCAG 2.2 AA dark glassmorphism SaaS dashboard with 7 sections (`Overview`, `Create New Task`, `Agent Workspace`, `Analytics`, `Execution History`, `Tools & Integrations`, `Settings`) and optional Firebase Google Sign-In. |

---

## 3. Google Ecosystem Integration Status

| Service | Implementation | Current Env Status |
|---|---|---|
| **Gemini API (`google-genai`)** | Structured JSON planning, Gemini Function Calling tool selection, token/latency telemetry, timeout protection. | Active when `GEMINI_API_KEY` is set in `.env`; automatically operates in **Demo Mode** when unset. |
| **Firebase Authentication** | Frontend Google Sign-In + backend `verify_firebase_bearer_token` + `403` user ownership checks. | Ready in code; activates when `FIREBASE_PROJECT_ID` & `FIREBASE_API_KEY` are set in `.env`. |
| **Cloud Firestore** | User-scoped `users/{uid}/runs/{run_id}` document sync + [firestore.rules](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/firestore.rules). | Ready in code; activates when `FIRESTORE_SYNC_ENABLED=true`, `FIREBASE_PROJECT_ID`, and `GOOGLE_APPLICATION_CREDENTIALS` are set. |
