# AutoPilot AI — Autonomous Task Execution Agent

**Challenge 1: Autonomous Systems (PromptWars Hackathon)**

AutoPilot AI is a secure, accessible, cloud-ready autonomous AI agent that transforms natural-language goals and real-world data (CSV, JSON, notes, public URLs) into dependency-aware execution plans, invokes real internal tools, enforces human-in-the-loop approvals, tracks telemetry/analytics in SQLite, and adaptively replans around failures or rejections.

---

## Core Autonomous Workflow

`GOAL UNDERSTANDING → AUTONOMOUS PLANNING → DECISION MAKING (FUNCTION CALLING) → TOOL EXECUTION → RESULT EVALUATION → ADAPTIVE REPLANNING`

- **Real-World Data Ingestion**:
  - Upload `.csv`, `.json`, `.txt`, or `.md` files (or paste directly) in **Create New Task**.
  - `task_manager` and `schedule_planner` automatically parse structured rows, priorities, owners, and time blocks into live SQLite tasks and conflict-free schedules.
  - Provide any public `https://` reference URL (protected by SSRF DNS/IP validation) or enable **Live Web Research** for real-time public reference grounding.
  - Export any generated deliverable (`checklist`, `schedule`, `invitation`, `research`, `report`) as a `.md` download or clipboard copy.
- **5 Real Stateful Internal Tools**: `task_manager`, `schedule_planner`, `research_simulator`, `report_generator`, `progress_tracker`.
- **Security & Governance**: Prompt-injection sanitization, SSRF URL protection, sliding-window rate limiting, restricted CORS, CSP & security headers, secret redaction, allowlisted tool execution, and Human-in-the-Loop Approve / Reject / Pause / Resume / Cancel controls.
- **Usage & Analytics Dashboard**: Live SQLite telemetry for tasks, Gemini API requests, token counts, retries, API/tool errors, and measured run durations.

---

## Local Installation & Running

```powershell
cd autopilot-ai
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe run.py
```

Open **http://127.0.0.1:8000** in your browser.

---

## Deploy Online (GitHub → Live URL)

This repository includes `Dockerfile`, `render.yaml`, `Procfile`, `.gitignore`, and `.github/workflows/ci.yml`:

### Option A: Deploy on Render (Fastest Free Live URL)
1. Push this project to a GitHub repository.
2. Go to [Render](https://render.com) → **New +** → **Blueprint** (or **Web Service**) and connect your GitHub repo.
3. Render automatically reads `render.yaml` (`pip install -r requirements.txt` and `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`).
4. In Render Environment Variables, optionally add `GEMINI_API_KEY` (leave blank to run Demo Mode live online) and set `ALLOWED_ORIGINS` to your Render URL (`https://your-app.onrender.com`).

### Option B: Deploy on Railway / Docker / Google Cloud Run
- **Railway:** Connect your GitHub repo; Railway uses `Procfile` (`web: uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}`).
- **Google Cloud Run / Docker:**
  ```bash
  docker build -t autopilot-ai .
  docker run -p 8000:8000 -e GEMINI_API_KEY=your_key autopilot-ai
  ```

---

## Google Ecosystem Setup (Optional)

1. **Gemini API**: Set `GEMINI_API_KEY=<your-key>` and `GEMINI_MODEL=gemini-2.5-flash` in `.env` or your cloud host's environment variables.
2. **Firebase Authentication**: Set `FIREBASE_PROJECT_ID`, `FIREBASE_API_KEY`, and `FIREBASE_AUTH_DOMAIN`.
3. **Cloud Firestore Sync**: Deploy [firestore.rules](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/firestore.rules), set `GOOGLE_APPLICATION_CREDENTIALS`, and `FIRESTORE_SYNC_ENABLED=true`.

---

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

See [SECURITY.md](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/SECURITY.md), [ARCHITECTURE.md](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/ARCHITECTURE.md), and [TEST_REPORT.md](file:///C:/Users/HP/.gemini/antigravity/scratch/autopilot-ai/TEST_REPORT.md).
