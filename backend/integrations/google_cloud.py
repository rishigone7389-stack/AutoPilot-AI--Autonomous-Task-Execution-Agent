"""Cloud Firestore persistence sync and Firebase configuration provider."""

from __future__ import annotations

import logging
from typing import Any

from backend.config import settings

logger = logging.getLogger("autopilot.firestore")


def _to_firestore_value(value: Any) -> dict[str, Any]:
    """Convert Python primitives into Firestore REST Value objects."""
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, dict):
        return {"mapValue": {"fields": {str(k): _to_firestore_value(v) for k, v in value.items()}}}
    if isinstance(value, list):
        return {"arrayValue": {"values": [_to_firestore_value(v) for v in value]}}
    return {"stringValue": str(value)}


class FirestoreSyncAdapter:
    """Syncs run records to Google Cloud Firestore when service account credentials are configured."""

    def __init__(self) -> None:
        self._session = None
        if settings.is_firestore_configured:
            try:
                from google.auth.transport.requests import AuthorizedSession
                from google.oauth2 import service_account

                creds = service_account.Credentials.from_service_account_file(
                    settings.google_application_credentials,
                    scopes=["https://www.googleapis.com/auth/datastore"],
                )
                self._session = AuthorizedSession(creds)
            except Exception as exc:
                logger.warning("Failed to initialize Firestore AuthorizedSession: %s", type(exc).__name__)
                self._session = None

    @property
    def is_active(self) -> bool:
        return self._session is not None

    def sync_run_snapshot(self, snapshot: dict[str, Any]) -> bool:
        """Persist a user-scoped run summary document to Cloud Firestore."""
        if not self._session or not settings.firebase_project_id:
            return False

        run = snapshot.get("run", {})
        run_id = run.get("id")
        user_id = run.get("user_id", "local_operator")
        if not run_id:
            return False

        doc_url = (
            f"https://firestore.googleapis.com/v1/projects/{settings.firebase_project_id}"
            f"/databases/(default)/documents/users/{user_id}/runs/{run_id}"
        )
        payload = {
            "fields": {
                "run_id": _to_firestore_value(run_id),
                "user_id": _to_firestore_value(user_id),
                "goal": _to_firestore_value(run.get("goal", "")),
                "status": _to_firestore_value(run.get("status", "")),
                "mode": _to_firestore_value(run.get("mode", "")),
                "replan_count": _to_firestore_value(run.get("replan_count", 0)),
                "duration_ms": _to_firestore_value(run.get("duration_ms", 0)),
                "metrics": _to_firestore_value(snapshot.get("metrics", {})),
                "updated_at": _to_firestore_value(run.get("updated_at", "")),
            }
        }
        try:
            resp = self._session.patch(doc_url, json=payload, timeout=5)
            return 200 <= resp.status_code < 300
        except Exception as exc:
            logger.warning("Firestore sync failed for %s: %s", run_id, type(exc).__name__)
            return False

    def get_integration_status(self) -> dict[str, Any]:
        """Return safe non-secret integration metadata for UI & diagnostics."""
        return {
            "gemini": {
                "configured": not settings.is_demo_mode,
                "model": settings.gemini_model,
                "mode": "live" if not settings.is_demo_mode else "demo_fallback",
            },
            "firebase_auth": {
                "configured": settings.is_firebase_auth_configured,
                "required": settings.firebase_auth_required,
                "project_id": settings.firebase_project_id or None,
                "setup_hint": "Set FIREBASE_PROJECT_ID, FIREBASE_API_KEY, and FIREBASE_AUTH_DOMAIN in .env."
                if not settings.is_firebase_auth_configured
                else "Firebase Authentication ready.",
            },
            "cloud_firestore": {
                "configured": self.is_active,
                "project_id": settings.firebase_project_id or None,
                "setup_hint": "Set FIRESTORE_SYNC_ENABLED=true, FIREBASE_PROJECT_ID, and GOOGLE_APPLICATION_CREDENTIALS in .env."
                if not self.is_active
                else "Cloud Firestore live sync active.",
            },
        }


firestore_sync = FirestoreSyncAdapter()
