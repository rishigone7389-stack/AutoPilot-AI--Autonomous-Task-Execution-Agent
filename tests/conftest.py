"""Pytest fixtures and isolated test database setup for AutoPilot AI."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Configure isolated test DB before importing backend modules
TEST_DB_PATH = Path(tempfile.gettempdir()) / f"autopilot_pytest_{os.getpid()}.db"
os.environ["AUTOPILOT_DB_PATH"] = str(TEST_DB_PATH)
os.environ["STEP_EXECUTION_DELAY_SEC"] = "0.05"
os.environ["RATE_LIMIT_RUNS_PER_MIN"] = "50"
os.environ["RATE_LIMIT_API_PER_MIN"] = "300"

from backend.database import db  # noqa: E402
from backend.security import rate_limiter  # noqa: E402


@pytest.fixture(autouse=True)
def reset_state():
    """Ensure fast step delays and clean rate-limiter state for each test."""
    db.update_runtime_settings({"step_delay_sec": 0.05, "max_step_retries": 1, "max_replan_cycles": 2})
    rate_limiter.reset()
    yield
    rate_limiter.reset()


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_db():
    yield
    db.close()
    for ext in ("", "-wal", "-shm"):
        p = Path(str(TEST_DB_PATH) + ext)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass


@pytest.fixture
def mock_gemini_response():
    """Factory for mocked Gemini structured responses with usage metadata."""
    def _make(text: str, prompt_tokens: int = 120, completion_tokens: int = 85, function_calls=None):
        resp = MagicMock()
        resp.text = text
        resp.function_calls = function_calls or []
        usage = MagicMock()
        usage.prompt_token_count = prompt_tokens
        usage.candidates_token_count = completion_tokens
        usage.total_token_count = prompt_tokens + completion_tokens
        resp.usage_metadata = usage
        return resp
    return _make
