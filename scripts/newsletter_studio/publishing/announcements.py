"""Separate announcement review drafts for NS3-D (no inherited page approval)."""
from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from scripts.newsletter_studio.publishing.models import ANNOUNCEMENT_ROOT, PublishingError, atomic_write, load_candidate, sha_payload

ET = ZoneInfo("America/New_York")


def _path(candidate_id: str) -> Path:
    return ANNOUNCEMENT_ROOT / f"{candidate_id}.json"


def _clean(text: Any, *, field: str, limit: int, required: bool = True) -> str:
    value = "" if text is None else text
    if not isinstance(value, str):
        raise PublishingError(f"{field} must be text", code="BAD_ANNOUNCEMENT")
    value = value.replace("\r\n", "\n").strip()
    if "<" in value or ">" in value:
        raise PublishingError(f"{field} cannot contain raw HTML", code="HTML_REJECTED")
    if required and not value:
        raise PublishingError(f"{field} is required", code="BAD_ANNOUNCEMENT")
    if len(value) > limit:
        raise PublishingError(f"{field} is too long (max {limit})", code="TOO_LONG")
    return value


def _schedule(local_value: str | None) -> tuple[str | None, str | None]:
    if not local_value:
        return None, None
    try:
        local = datetime.strptime(local_value, "%Y-%m-%dT%H:%M").replace(tzinfo=ET)
    except ValueError as exc:
        raise PublishingError("scheduled local time must look like 2026-12-18T16:00", code="BAD_SCHEDULE") from exc
    utc = local.astimezone(ZoneInfo("UTC"))
    return utc.isoformat().replace("+00:00", "Z"), local.isoformat()


def prepare(candidate_id: str, *, title: str, body: str, scheduled_local: str | None = None, policy: str = "create_if_new") -> dict[str, Any]:
    candidate, _directory = load_candidate(candidate_id)
    title_value = _clean(title, field="announcement title", limit=160)
    body_value = _clean(body, field="announcement body", limit=6000)
    if policy not in ("create_if_new", "reuse_existing"):
        raise PublishingError("announcement policy must be create_if_new or reuse_existing", code="BAD_POLICY")
    scheduled_utc, scheduled_local_value = _schedule(scheduled_local)
    message_html = "".join(f"<p>{html.escape(paragraph)}</p>" if paragraph else "<p><br></p>" for paragraph in body_value.split("\n"))
    draft = {
        "schemaVersion": 1, "candidateId": candidate_id,
        "courseId": (candidate.get("target") or {}).get("courseId"),
        "title": title_value, "body": body_value, "messageHtml": message_html,
        "scheduledUtc": scheduled_utc, "scheduledLocal": scheduled_local_value,
        "timezone": "America/New_York", "policy": policy,
        "createdAt": datetime.now(ZoneInfo("UTC")).isoformat(),
    }
    draft["announcementHash"] = sha_payload(draft)
    atomic_write(_path(candidate_id), draft)
    return draft


def load(candidate_id: str) -> dict[str, Any] | None:
    path = _path(candidate_id)
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def classify(candidate_id: str, *, transport: Any) -> dict[str, Any]:
    draft = load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    candidate, _directory = load_candidate(candidate_id)
    course_id = draft.get("courseId") or (candidate.get("target") or {}).get("courseId")
    try:
        live = transport.list_announcements(course_id)
    except Exception as exc:  # noqa: BLE001
        return {"classification": "SOURCE_UNAVAILABLE", "detail": f"read-only announcement lookup failed ({type(exc).__name__})", "liveCount": None}
    same_course = [item for item in live if item.get("course_id") in (None, course_id)]
    exact = [item for item in same_course if (item.get("title") or "") == draft["title"] and (item.get("message") or "") == draft["messageHtml"]]
    title_matches = [item for item in same_course if (item.get("title") or "") == draft["title"]]
    if len(title_matches) > 1:
        classification = "AMBIGUOUS"
    elif len(exact) == 1:
        classification = "EXACT_MATCH"
    elif title_matches:
        classification = "TITLE_CHANGED_BODY"
    else:
        classification = "NEW"
    return {
        "classification": classification,
        "detail": {
            "NEW": "No same-title announcement exists.",
            "EXACT_MATCH": "One identical announcement already exists; no write is needed.",
            "TITLE_CHANGED_BODY": "A same-title announcement exists with a different body; explicit reuse policy is required.",
            "AMBIGUOUS": "Multiple same-title announcements exist; resolve before publishing.",
            "SOURCE_UNAVAILABLE": "Read-only announcement lookup is unavailable.",
        }[classification],
        "liveCount": len(live), "sameTitleCount": len(title_matches),
    }
