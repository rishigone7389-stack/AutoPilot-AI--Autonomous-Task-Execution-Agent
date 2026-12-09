"""Application configuration and environment settings."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"

if ENV_PATH.exists():
    load_dotenv(ENV_PATH)


def _parse_origins(raw: str) -> list[str]:
    items = [o.strip() for o in raw.split(",") if o.strip()]
    for env_key in ("RENDER_EXTERNAL_URL", "PUBLIC_URL"):
        extra = os.getenv(env_key, "").strip().rstrip("/")
        if extra and extra not in items:
            items.append(extra)
    if not items:
        return ["http://127.0.0.1:8000", "http://localhost:8000"]
    return items


def _resolve_port() -> int:
    # Cloud platforms (Render, Railway, Cloud Run, Heroku) inject PORT
    raw = os.getenv("PORT") or os.getenv("AUTOPILOT_PORT") or "8000"
    return int(raw)


def _resolve_host() -> str:
    explicit = os.getenv("AUTOPILOT_HOST", "").strip()
    if explicit:
        return explicit
    return "0.0.0.0" if os.getenv("PORT") else "127.0.0.1"


def _resolve_db_path() -> Path:
    raw = os.getenv("AUTOPILOT_DB_PATH", "autopilot.db").strip() or "autopilot.db"
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (BASE_DIR / candidate)


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    base_dir: Path = BASE_DIR
    frontend_dir: Path = BASE_DIR / "frontend"
    db_path: Path = field(default_factory=_resolve_db_path)

    # Gemini AI
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    gemini_timeout_sec: float = max(5.0, min(60.0, float(os.getenv("GEMINI_TIMEOUT_SEC", "25.0"))))

    # Server & Security
    host: str = field(default_factory=_resolve_host)
    port: int = field(default_factory=_resolve_port)
    allowed_origins: list[str] = field(
        default_factory=lambda: _parse_origins(
            os.getenv("ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000")
        )
    )
    rate_limit_runs_per_min: int = max(2, min(120, int(os.getenv("RATE_LIMIT_RUNS_PER_MIN", "20"))))
    rate_limit_api_per_min: int = max(20, min(600, int(os.getenv("RATE_LIMIT_API_PER_MIN", "180"))))

    # Real-world external research fetch (SSRF-protected)
    allow_live_web_fetch: bool = os.getenv("ALLOW_LIVE_WEB_FETCH", "true").strip().lower() == "true"

    # Agent safety limits
    max_step_retries: int = max(0, min(5, int(os.getenv("MAX_STEP_RETRIES", "2"))))
    max_replan_cycles: int = max(0, min(5, int(os.getenv("MAX_REPLAN_CYCLES", "2"))))
    step_execution_delay_sec: float = max(0.0, min(5.0, float(os.getenv("STEP_EXECUTION_DELAY_SEC", "0.15"))))

    # Google Firebase & Cloud Firestore (optional, configured via env)
    firebase_project_id: str = os.getenv("FIREBASE_PROJECT_ID", "").strip()
    firebase_api_key: str = os.getenv("FIREBASE_API_KEY", "").strip()
    firebase_auth_domain: str = os.getenv("FIREBASE_AUTH_DOMAIN", "").strip()
    firebase_auth_required: bool = os.getenv("FIREBASE_AUTH_REQUIRED", "false").strip().lower() == "true"
    google_application_credentials: str = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    firestore_sync_enabled: bool = os.getenv("FIRESTORE_SYNC_ENABLED", "false").strip().lower() == "true"

    @property
    def is_demo_mode(self) -> bool:
        """Return True when no Gemini API key is configured."""
        return not bool(self.gemini_api_key)

    @property
    def is_firebase_auth_configured(self) -> bool:
        """Return True when Firebase Web + Project ID are configured."""
        return bool(self.firebase_project_id and self.firebase_api_key)

    @property
    def is_firestore_configured(self) -> bool:
        """Return True when Cloud Firestore sync is enabled and configured."""
        return bool(
            self.firestore_sync_enabled
            and self.firebase_project_id
            and self.google_application_credentials
            and Path(self.google_application_credentials).exists()
        )


settings = Settings()
