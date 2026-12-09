# AutoPilot AI — Security Audit & Hardening Report

## 1. Identified Vulnerabilities & Remediation Summary

| # | Vulnerability / Gap (v1 Baseline) | Risk | Mitigation Implemented (v2) | Location |
|---|---|---|---|---|
| 1 | Permissive CORS (`allow_origins=["*"]`) | Medium | Restricted to explicit allowlisted origins (`ALLOWED_ORIGINS`, defaulting to `http://127.0.0.1:8000,http://localhost:8000`) with explicit methods (`GET`, `POST`, `PUT`, `OPTIONS`) and headers (`Content-Type`, `Authorization`). | [backend/main.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/main.py), [backend/config.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/config.py) |
| 2 | Missing API Rate Limiting | High | Added thread-safe sliding-window `SlidingWindowRateLimiter` (`enforce_run_rate_limit` = 20 runs/min, `enforce_api_rate_limit` = 180 req/min) returning HTTP `429` with `Retry-After`. | [backend/security.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/security.py) |
| 3 | Prompt Injection & Unsafe Input Payloads | High | Added `sanitize_goal_input()` stripping control characters and rejecting prompt-override directives (`ignore previous instructions`, `reveal api_key`), `<script>` tags, and shell injection tokens (`rm -rf`, `os.system`, `powershell -enc`). Wrapped user goals inside `<UNTRUSTED_USER_GOAL>` boundaries in Gemini prompts. | [backend/security.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/security.py), [backend/schemas.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/schemas.py), [backend/gemini_client.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/gemini_client.py) |
| 4 | Missing HTTP Security Headers & CSP | Medium | Added middleware enforcing `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, and strict `Content-Security-Policy`. | [backend/main.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/main.py) |
| 5 | Missing Auth & Run Ownership Enforcement | High | Added `get_current_user` supporting Google Firebase ID Token verification (`google.oauth2.id_token.verify_firebase_token`), optional strict enforcement (`FIREBASE_AUTH_REQUIRED=true`), and `_assert_run_access()` returning `403 Forbidden` on cross-user run access. | [backend/security.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/security.py), [backend/main.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/main.py) |
| 6 | Secret Leakage Risk in Logs / Errors | High | Secrets (`GEMINI_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`) stay strictly server-side in `.env` and are never returned to the frontend. Added `redact_secrets()` before persisting errors or events to SQLite. | [backend/security.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/security.py), [backend/database.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/database.py) |
| 7 | Arbitrary Tool / Command Execution Risk | Critical | All tool calls pass through `TOOL_REGISTRY` strict allowlisting in `execute_tool()`. No shell execution (`subprocess` / `os.system` / `eval`) exists anywhere in the agent or tools. | [backend/tools/registry.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/tools/registry.py) |
| 8 | Unbounded Agent Retries / Infinite Loops | Medium | Enforced `MAX_STEP_RETRIES` (0–5), `MAX_REPLAN_CYCLES` (0–5), and a hard `max_loop_iterations = 30` loop guard plus bounded `GEMINI_TIMEOUT_SEC` on Gemini SDK calls. | [backend/agent/engine.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/agent/engine.py), [backend/gemini_client.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/gemini_client.py) |
| 9 | Unsecured Cloud Firestore Rules | High | Provided user-scoped [firestore.rules](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/firestore.rules) allowing reads/writes only under `/users/{userId}/runs/{runId}` when `request.auth.uid == userId`. | [firestore.rules](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/firestore.rules) |

---

## 2. Human-in-the-Loop Governance

Consequential or external-facing tool actions (such as `report_generator.draft_invitation`) are flagged with `requires_approval=True` and pause execution in `waiting_approval` state until an operator explicitly clicks **Approve & Execute** or **Reject & Adapt Plan**.

## 3. Database Security

All SQLite queries in [backend/database.py](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/backend/database.py) use parameterized `?` bindings (zero string interpolation of user inputs into SQL statements), protecting against SQL injection.
