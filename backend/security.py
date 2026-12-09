"""Security utilities: prompt-injection defense, rate limiting, secret redaction, and auth."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from fastapi import Header, HTTPException, Request

from backend.config import settings

logger = logging.getLogger("autopilot.security")

# Patterns commonly used in prompt injection / command-execution attacks
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(your\s+)?(system|safety)\s+(prompt|rules)", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?(api[_\s]?key|secret|env|environment\s+variables)", re.IGNORECASE),
    re.compile(r"\b(rm\s+-rf|powershell\s+-enc|cmd\.exe|/bin/sh|subprocess\.Popen|os\.system)\b", re.IGNORECASE),
    re.compile(r"<\s*script\b", re.IGNORECASE),
]

SECRET_REDACT_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"(api[_-]?key\s*[:=]\s*)['\"]?[A-Za-z0-9\-_]{12,}['\"]?", re.IGNORECASE), r"\1[REDACTED]"),
]


def redact_secrets(text: str) -> str:
    """Strip any accidental API keys or bearer tokens before logging or persisting."""
    cleaned = text
    for pattern, replacement in SECRET_REDACT_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitize_goal_input(raw_goal: str) -> tuple[str, bool]:
    """
    Validate and sanitize natural-language goal input.
    Returns (sanitized_goal, injection_detected).
    Raises ValueError on unsafe control characters or explicit malicious payload attempts.
    """
    # Remove ASCII control chars except basic spaces
    no_ctrl = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_goal)
    collapsed = " ".join(no_ctrl.strip().split())
    if len(collapsed) < 5:
        raise ValueError("Goal must contain at least 5 non-whitespace characters.")

    for pattern in INJECTION_PATTERNS:
        if pattern.search(collapsed):
            logger.warning("Blocked suspected prompt-injection or unsafe command pattern in goal input.")
            raise ValueError(
                "Input blocked by safety policy: goals cannot contain prompt-override directives, "
                "script tags, or system command instructions."
            )
    return collapsed, False


def sanitize_context_data(raw_context: str) -> str:
    """Sanitize pasted or uploaded real-world data (CSV, JSON, notes) preserving newlines."""
    if not raw_context:
        return ""
    no_ctrl = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_context)
    cleaned = no_ctrl.strip()
    if re.search(r"<\s*script\b", cleaned, flags=re.IGNORECASE):
        raise ValueError("Context data cannot contain <script> tags.")
    return cleaned


def validate_public_https_url(raw_url: str, resolve_dns: bool = True) -> str:
    """
    Validate an external reference URL with SSRF protection.
    Allows only https:// public hostnames (blocks localhost, private, link-local, and metadata IPs).
    """
    url = raw_url.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Reference URL must use https:// and include a valid hostname.")

    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "metadata.google.internal"}:
        raise ValueError("Private or local hostnames are blocked for security.")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            raise ValueError("Private or reserved IP addresses are blocked.")
    except ValueError as exc:
        if "blocked" in str(exc):
            raise
        # Not an IP literal -> optionally resolve DNS to block private IP targets
        if resolve_dns:
            try:
                infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
                for info in infos:
                    resolved_ip = ipaddress.ip_address(info[4][0])
                    if (
                        resolved_ip.is_private
                        or resolved_ip.is_loopback
                        or resolved_ip.is_link_local
                        or resolved_ip.is_reserved
                        or resolved_ip.is_multicast
                    ):
                        raise ValueError("Reference URL resolves to a restricted private IP address.")
            except socket.gaierror:
                # Allow validation to pass if offline DNS isn't available; runtime fetch handles errors gracefully
                pass

    return url


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding window rate limiter."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._buckets[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(window_seconds - (now - q[0])))
                return False, retry_after
            q.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


def enforce_run_rate_limit(request: Request) -> None:
    """FastAPI dependency limiting new run creation rate per client IP."""
    client_ip = request.client.host if request.client else "local"
    allowed, retry_after = rate_limiter.check(
        f"runs:{client_ip}", limit=settings.rate_limit_runs_per_min, window_seconds=60
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded for creating agent runs. Retry in {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )


def enforce_api_rate_limit(request: Request) -> None:
    """FastAPI dependency limiting general API burst traffic."""
    client_ip = request.client.host if request.client else "local"
    allowed, retry_after = rate_limiter.check(
        f"api:{client_ip}", limit=settings.rate_limit_api_per_min, window_seconds=60
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Too many API requests. Retry in {retry_after}s.",
            headers={"Retry-After": str(retry_after)},
        )


@dataclass(frozen=True)
class UserContext:
    """Authenticated operator identity (Firebase user or local operator)."""

    uid: str
    email: str
    auth_mode: str  # "firebase" | "local_operator"


def verify_firebase_bearer_token(token: str) -> UserContext:
    """Verify a Firebase ID JWT using Google's official google-auth library."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    if not settings.firebase_project_id:
        raise HTTPException(status_code=503, detail="Firebase Authentication is not configured on this server.")
    try:
        claims = id_token.verify_firebase_token(
            token,
            google_requests.Request(),
            audience=settings.firebase_project_id,
        )
        return UserContext(
            uid=str(claims.get("sub") or claims.get("user_id") or ""),
            email=str(claims.get("email") or "firebase-user"),
            auth_mode="firebase",
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Invalid or expired Firebase auth token: {type(exc).__name__}")


def get_current_user(authorization: Optional[str] = Header(default=None)) -> UserContext:
    """
    Resolve caller identity.
    - If Authorization: Bearer <token> is supplied, verify it via Firebase Auth.
    - If FIREBASE_AUTH_REQUIRED=true and no token is present, reject with 401.
    - Otherwise return the local operator context for hackathon/demo usage.
    """
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        if token:
            return verify_firebase_bearer_token(token)

    if settings.firebase_auth_required:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in with Firebase to access AutoPilot AI.",
        )

    return UserContext(uid="local_operator", email="operator@localhost", auth_mode="local_operator")
