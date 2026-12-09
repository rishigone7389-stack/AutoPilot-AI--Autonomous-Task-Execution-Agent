"""Research Simulator tool: live SSRF-safe web/URL lookup + dynamic domain synthesis."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import settings
from backend.database import db
from backend.security import validate_public_https_url
from backend.tools.data_parser import parse_real_world_context


class TransientToolError(RuntimeError):
    """Recoverable error raised when a simulated external research dependency times out."""


_LIVE_WEB_CACHE: dict[str, dict[str, Any] | None] = {}


def _strip_html_to_text(raw_html: str) -> str:
    no_scripts = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    plain = re.sub(r"<[^>]+>", " ", no_scripts)
    unescaped = html.unescape(plain)
    return " ".join(unescaped.split())


def _fetch_live_reference(source_url: str, topic: str, use_live_web: bool) -> dict[str, Any] | None:
    """Safely fetch real public data from an https URL or Wikipedia summary API."""
    if not settings.allow_live_web_fetch:
        return None

    headers = {"User-Agent": "AutoPilotAI/2.0 (Autonomous Agent Research; +https://github.com)"}

    if source_url:
        try:
            safe_url = validate_public_https_url(source_url, resolve_dns=True)
            resp = httpx.get(safe_url, timeout=8.0, follow_redirects=False, headers=headers)
            if 200 <= resp.status_code < 300:
                body = resp.text[:200_000]
                ctype = resp.headers.get("content-type", "").lower()
                excerpt = _strip_html_to_text(body) if "html" in ctype else " ".join(body.split())
                return {
                    "source": safe_url,
                    "kind": "live_url",
                    "excerpt": excerpt[:900],
                }
        except Exception as exc:
            return {"source": source_url, "kind": "url_fetch_warning", "excerpt": f"Could not fetch URL ({type(exc).__name__}); continuing with local synthesis."}

    if use_live_web:
        # Query Wikipedia REST summary for real-world factual grounding (cached & fast 1.5s timeout)
        clean_terms = [w for w in re.findall(r"[A-Za-z0-9]{3,}", topic) if w.lower() not in {"organize", "prepare", "complete", "create", "build", "plan", "and", "the", "for"}]
        query_slug = "_".join(clean_terms[:3])
        if not query_slug:
            return None
        if query_slug in _LIVE_WEB_CACHE:
            return _LIVE_WEB_CACHE[query_slug]
        wiki_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(query_slug)}"
        try:
            resp = httpx.get(wiki_url, timeout=1.5, follow_redirects=True, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                extract = str(data.get("extract") or "").strip()
                if extract:
                    result = {
                        "source": data.get("content_urls", {}).get("desktop", {}).get("page", wiki_url),
                        "kind": "wikipedia_live",
                        "title": data.get("title", query_slug),
                        "excerpt": extract[:700],
                    }
                    if len(_LIVE_WEB_CACHE) < 64:
                        _LIVE_WEB_CACHE[query_slug] = result
                    return result
        except Exception:
            if len(_LIVE_WEB_CACHE) < 64:
                _LIVE_WEB_CACHE[query_slug] = None
            return None
    return None


def _extract_domain_signals(topic: str) -> dict[str, Any]:
    """Extract real structural signals from the user's topic to tailor research findings."""
    lowered = topic.lower()
    tokens = [w for w in re.findall(r"[a-zA-Z]{4,}", lowered) if w not in {"plan", "make", "create", "prepare", "complete"}]

    if any(k in lowered for k in ("event", "hackathon", "symposium", "college", "workshop")):
        domain = "Technical Event & Campus Operations"
        stakeholders = ["Student Organizing Team", "Faculty Advisors", "Speakers & Jury", "Registered Participants"]
        default_focus = [
            "Venue Capacity, Power & High-Density Wi-Fi Redundancy",
            "Program Flow: Keynote, Labs, Build Sprint & Judging",
            "Automated QR Registration & Check-in Operations",
            "Sponsorship, Refreshments & Certificate Pipeline",
        ]
        default_risks = [
            {"risk": "Network or AV outage during live demos", "severity": "high", "mitigation": "Pre-test AV 2h prior and cache offline slide decks"},
            {"risk": "Schedule overrun across keynote/judging", "severity": "medium", "mitigation": "Enforce 15-minute transition buffers and strict timer"},
            {"risk": "Registration drop-off before event day", "severity": "medium", "mitigation": "Send T-48h reminder with schedule preview"},
        ]
    elif any(k in lowered for k in ("study", "exam", "course", "weekly", "learning")):
        domain = "Academic & Cognitive Productivity"
        stakeholders = ["Learner", "Study Partners / Mentors", "Course Instructors"]
        default_focus = [
            "Spaced Repetition & Active Recall Cadence",
            "High-Difficulty vs Review Block Balancing",
            "Mock Assessment Feedback Loops",
            "Burnout Prevention & Recovery Buffers",
        ]
        default_risks = [
            {"risk": "Cognitive overload on consecutive dense topics", "severity": "high", "mitigation": "Alternate problem-solving and reading blocks with 15-min breaks"},
            {"risk": "Passive re-reading instead of testing", "severity": "medium", "mitigation": "Require timed recall quiz at end of every week"},
        ]
    elif any(k in lowered for k in ("roadmap", "software", "app", "mvp", "api", "saas", "project")):
        domain = "Software Architecture & Product Delivery"
        stakeholders = ["Product Lead", "Backend/AI Engineers", "Frontend Engineers", "QA & Security"]
        default_focus = [
            "Core API Contracts & Data Schema Stability",
            "Security, Auth & Input Validation Baseline",
            "Automated Testing & CI Verification Gates",
            "Incremental MVP Scope & Launch Readiness",
        ]
        default_risks = [
            {"risk": "Scope creep delaying core MVP demo", "severity": "high", "mitigation": "Freeze MVP feature list by Sprint 2 and defer nice-to-haves"},
            {"risk": "Integration mismatches between UI and API", "severity": "medium", "mitigation": "Validate Pydantic schemas and run automated API tests early"},
        ]
    else:
        domain = "General Autonomous Execution"
        stakeholders = ["Project Owner", "Execution Leads", "Reviewers"]
        key_phrase = ", ".join(tokens[:4]) if tokens else "core deliverables"
        default_focus = [
            f"Objective Decomposition around {key_phrase}",
            "Dependency Ordering & Resource Allocation",
            "Verification Checkpoints & Quality Gates",
            "Stakeholder Communication & Risk Controls",
        ]
        default_risks = [
            {"risk": "Ambiguous acceptance criteria", "severity": "medium", "mitigation": "Define explicit deliverable artifacts before execution"},
            {"risk": "Upstream dependency bottleneck", "severity": "medium", "mitigation": "Identify fallback paths and adaptive replan triggers"},
        ]

    return {
        "domain": domain,
        "keywords": tokens[:8],
        "stakeholders": stakeholders,
        "focus_areas": default_focus,
        "risks": default_risks,
    }


def run_research_simulator(run_id: str, step_key: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Synthesize domain intelligence, live public web/URL context, and user-provided real data."""
    if params.get("force_transient_failure"):
        raise TransientToolError(
            "Upstream research index timed out (HTTP 504). Retry or switch to cached synthesis fallback."
        )

    topic = str(params.get("topic") or "Autonomous Execution").strip()
    source_url = str(params.get("source_url") or "").strip()
    use_live_web = bool(params.get("use_live_web", True))
    context_data = str(params.get("context_data") or "").strip()

    signals = _extract_domain_signals(topic)
    parsed_ctx = parse_real_world_context(context_data)
    live_ref = _fetch_live_reference(source_url, topic, use_live_web) if action == "analyze_topic" else None

    if action == "analyze_topic":
        focus_areas = params.get("focus_areas") or signals["focus_areas"]
        risks = params.get("risks") or signals["risks"]
        findings = list(
            params.get("findings")
            or [
                f"Classified objective under '{signals['domain']}' involving {', '.join(signals['stakeholders'][:3])}.",
                f"Prioritize {focus_areas[0]} before locking downstream timelines.",
                f"Address highest-severity risk ('{risks[0]['risk']}') with preventive mitigation: {risks[0]['mitigation']}.",
            ]
        )

        if parsed_ctx["record_count"] > 0:
            findings.append(
                f"Ingested {parsed_ctx['record_count']} real-world record(s) from uploaded/pasted {parsed_ctx['format'].upper()} data."
            )
        if live_ref and live_ref.get("excerpt"):
            findings.append(f"Live reference ({live_ref['kind']}): {live_ref['excerpt'][:260]}...")

        content_lines = [
            f"# Research & Feasibility Brief: {topic}\n",
            f"**Domain Classification:** {signals['domain']}",
            f"**Key Stakeholders:** {', '.join(signals['stakeholders'])}",
        ]
        if parsed_ctx["record_count"] > 0:
            content_lines.append(
                f"**User Data Ingested:** {parsed_ctx['record_count']} {parsed_ctx['format'].upper()} record(s) -> {len(parsed_ctx['tasks'])} tasks, {len(parsed_ctx['slots'])} time slots"
            )
        if live_ref:
            content_lines.append(f"**Live Source:** {live_ref['source']}\n> {live_ref.get('excerpt', '')[:450]}")

        content_lines.append("\n## Key Focus Areas")
        content_lines.extend([f"- {area}" for area in focus_areas])
        content_lines.append("\n## Actionable Findings")
        content_lines.extend([f"- {item}" for item in findings])
        content_lines.append("\n## Risk Matrix")
        for r in risks:
            content_lines.append(f"- **{r['risk']}** ({r['severity'].upper()}): {r['mitigation']}")

        artifact = db.add_artifact(
            run_id=run_id,
            step_key=step_key,
            artifact_type="research",
            title=f"Research Brief: {topic[:60]}",
            content="\n".join(content_lines),
            metadata={
                "domain": signals["domain"],
                "live_web_used": bool(live_ref),
                "ingested_records": parsed_ctx["record_count"],
            },
        )

        return {
            "action": action,
            "topic": topic,
            "domain": signals["domain"],
            "stakeholders": signals["stakeholders"],
            "focus_areas": focus_areas,
            "findings": findings,
            "risks": risks,
            "live_reference": live_ref,
            "ingested_records": parsed_ctx["record_count"],
            "confidence_score": 0.94 if live_ref or parsed_ctx["record_count"] else 0.92,
            "artifact_id": artifact["id"],
        }

    if action == "benchmark_risks":
        fallback_strategy = params.get(
            "fallback_strategy",
            "Use local structured domain heuristics, dual-channel backups, and staggered checkpoints.",
        )
        return {
            "action": action,
            "topic": topic,
            "domain": signals["domain"],
            "risk_level": "managed",
            "mitigated_risks": signals["risks"],
            "mitigation_applied": fallback_strategy,
            "readiness_delta": "+18%",
        }

    raise ValueError(f"Unsupported research_simulator action: {action}")
