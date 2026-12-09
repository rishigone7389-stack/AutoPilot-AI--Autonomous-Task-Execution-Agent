# AutoPilot AI — Automated Test & Performance Report

## 1. Automated Test Suite (`pytest`)

- **Framework:** `pytest 9.2.0` (`tests/test_autopilot.py`, `tests/conftest.py`)
- **Command Executed:** `.venv\Scripts\python.exe -m pytest -v`
- **Duration:** `8.62s`
- **Results:** **12 passed, 0 failed, 0 skipped**

| Test Name | Scope Covered | Result |
|---|---|---|
| `test_prompt_injection_and_input_validation` | Goal whitespace normalization, min length, prompt injection & XSS/shell rejection | PASSED |
| `test_secret_redaction_and_safe_tool_allowlist` | API key / Bearer token redaction & non-allowlisted tool blocking | PASSED |
| `test_security_headers_and_rate_limiting` | `X-Content-Type-Options`, `X-Frame-Options`, `CSP`, sliding-window 429 limit | PASSED |
| `test_auth_required_and_ownership_authorization` | `401` when auth required, mocked Firebase ID token verification, `403` cross-user access | PASSED |
| `test_schedule_planner_real_overlap_resolution` | Interval parsing (`HH:MM - HH:MM`) and automatic track conflict shifting | PASSED |
| `test_database_analytics_aggregation` | `llm_telemetry` recording & SQLite `get_analytics_summary()` aggregation | PASSED |
| `test_mocked_gemini_planner_and_function_calling` | Mocked Gemini structured JSON planning, token usage metadata & Function Calling | PASSED |
| `test_end_to_end_demo_approval_and_analytics` | Full college technical event workflow, human approval gate, 6 steps & analytics check | PASSED |
| `test_failure_retry_limit_and_adaptive_replanning` | Transient tool failure, bounded retry (`retry_count=1`), `step_1_adapted` recovery | PASSED |
| `test_rejection_triggers_adaptive_replanning_and_pause_resume_cancel` | Human rejection replanning (`*_adapted`), plus live `pause`, `resume`, `cancel` | PASSED |
| `test_invalid_inputs_and_frontend_accessibility_markers` | `422` validation errors, `404` missing runs, skip-link, `aria-current`, analytics, real-data input & `role="alert"` | PASSED |
| `test_real_world_csv_json_ingestion_and_ssrf_guard` | SSRF `https://` public URL validation, private/metadata IP blocking, CSV task/schedule ingestion | PASSED |

---

## 2. Measured Performance Comparison (Local `http://127.0.0.1:8000`)

Measured using `httpx.Client` against the live FastAPI/Uvicorn server before and after database connection pooling, index creation, and N+1 query elimination:

| Endpoint | Baseline (v1) | Post-Optimization (v2) | Optimization Applied |
|---|---|---|---|
| `GET /api/overview` | `66.51 ms` | `2.40 ms` | Eliminated N+1 per-run SQL queries via single `LEFT JOIN` + persistent SQLite connection + indexes |
| `GET /api/health` | `24.70 ms` | `1.07 ms` | Persistent DB/config lookup without connection teardown overhead |
| `GET /api/analytics` | N/A (new) | `2.07 ms` | Single-pass SQLite aggregations across `runs`, `steps`, `tool_logs`, and `llm_telemetry` |

---

## 3. Configuration Scope Note

- Live Gemini API network calls were verified via mocked `google-genai` responses in `pytest` to avoid incurring API charges; live calls activate automatically when `GEMINI_API_KEY` is provided in `.env`.
- Firebase Auth token verification was tested with mocked `google.oauth2.id_token.verify_firebase_token`; live Google Sign-In and Cloud Firestore sync require configuring `FIREBASE_PROJECT_ID`, `FIREBASE_API_KEY`, and `GOOGLE_APPLICATION_CREDENTIALS` in `.env`.
