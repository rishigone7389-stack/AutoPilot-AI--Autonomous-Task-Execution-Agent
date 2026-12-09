"""Convenient launcher for AutoPilot AI."""

from __future__ import annotations

import uvicorn

from backend.config import settings


def main() -> None:
    print(f"Starting AutoPilot AI on http://{settings.host}:{settings.port}")
    print(f"AI Mode: {'LIVE GEMINI (' + settings.gemini_model + ')' if not settings.is_demo_mode else 'DEMO MODE (no GEMINI_API_KEY set)'}")
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
