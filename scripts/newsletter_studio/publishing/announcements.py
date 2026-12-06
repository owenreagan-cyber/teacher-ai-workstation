"""Separate announcement review drafts for NS3-D (no inherited page approval)."""
from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from scripts.newsletter_studio.publishing.models import ANNOUNCEMENT_ROOT, PublishingError, atomic_write, load_candidate, sha_payload, sha_text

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


def message_html(body: str) -> str:
    """Render plain announcement text into the approved Canvas-safe paragraphs."""
    return "".join(f"<p>{html.escape(paragraph)}</p>" if paragraph else "<p><br></p>" for paragraph in body.split("\n"))


def _schedule(local_value: str | None) -> tuple[str | None, str | None]:
    if not local_value:
        return None, None
    info = dst_info(local_value)
    return info["utc"], datetime.strptime(local_value, "%Y-%m-%dT%H:%M").replace(tzinfo=ET).isoformat()


def prepare(candidate_id: str, *, title: str, body: str, scheduled_local: str | None = None, policy: str = "create_if_new") -> dict[str, Any]:
    candidate, _directory = load_candidate(candidate_id)
    title_value = _clean(title, field="announcement title", limit=160)
    body_value = _clean(body, field="announcement body", limit=6000)
    if policy not in ("create_if_new", "reuse_existing"):
        raise PublishingError("announcement policy must be create_if_new or reuse_existing", code="BAD_POLICY")
    scheduled_utc, scheduled_local_value = _schedule(scheduled_local)
    rendered = message_html(body_value)
    draft = {
        "schemaVersion": 1, "candidateId": candidate_id,
        "courseId": (candidate.get("target") or {}).get("courseId"),
        "title": title_value, "body": body_value, "messageHtml": rendered,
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


# --------------------------------------------------------------------------- NS3-E reconciliation


def dst_info(local_value: str) -> dict[str, Any]:
    """Resolve a New York wall-clock time and report DST edge cases.

    ``scheduledUtc`` remains the authoritative Canvas value. A nonexistent
    spring-forward time is rejected rather than silently shifted, and an
    ambiguous fall-back time is reported so the teacher can confirm it.
    """
    try:
        naive = datetime.strptime(local_value, "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise PublishingError("scheduled local time must look like 2026-12-18T16:00", code="BAD_SCHEDULE") from exc
    first = naive.replace(tzinfo=ET, fold=0)
    second = naive.replace(tzinfo=ET, fold=1)
    first_utc = first.astimezone(ZoneInfo("UTC"))
    second_utc = second.astimezone(ZoneInfo("UTC"))
    round_trip = first_utc.astimezone(ET).replace(tzinfo=None)
    ambiguous = first_utc != second_utc
    nonexistent = round_trip != naive
    if nonexistent:
        raise PublishingError(
            f"{local_value} does not exist in America/New_York because of the DST spring transition",
            code="NONEXISTENT_LOCAL_TIME",
            status=409,
        )
    return {
        "local": naive.isoformat(),
        "utc": first_utc.isoformat().replace("+00:00", "Z"),
        "timezone": "America/New_York",
        "isDst": bool(first.dst()),
        "utcOffsetSeconds": int(first.utcoffset().total_seconds()),
        "ambiguous": ambiguous,
        "alternateUtc": second_utc.isoformat().replace("+00:00", "Z") if ambiguous else None,
    }


def reconcile(candidate_id: str, *, transport: Any) -> dict[str, Any]:
    """Classify existing announcements into the NS3-E 0/1/2+ decision model."""
    draft = load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    candidate, _directory = load_candidate(candidate_id)
    course_id = draft.get("courseId") or (candidate.get("target") or {}).get("courseId")
    try:
        live = transport.list_announcements(course_id)
    except Exception as exc:  # noqa: BLE001
        return {
            "matchCount": None,
            "classification": "SOURCE_UNAVAILABLE",
            "decision": "SOURCE_UNAVAILABLE",
            "requiredScope": None,
            "matches": [],
            "detail": f"read-only announcement lookup failed ({type(exc).__name__})",
            "courseId": course_id,
        }
    same_course = [item for item in live if item.get("course_id") in (None, course_id)]
    title_matches = [item for item in same_course if (item.get("title") or "") == draft["title"]]
    matches = [{
        "id": item.get("id"),
        "title": item.get("title"),
        "messageSha256": sha_text(item.get("message") or ""),
        "published": item.get("published"),
        "delayedPostAt": item.get("delayed_post_at"),
        "postedAt": item.get("posted_at"),
        "bodyMatchesProposal": (item.get("message") or "") == draft["messageHtml"],
    } for item in title_matches]
    count = len(title_matches)
    matches = [{
        **match,
        "scheduleMatchesProposal": (
            draft.get("scheduledUtc") is None or str(match.get("delayedPostAt") or "") == str(draft.get("scheduledUtc") or "")
        ),
    } for match in matches]
    if count >= 2:
        classification = "AMBIGUOUS"
        decision = "BLOCK_RESOLVE"
        required_scope = None
        detail = f"{count} announcements share this exact title; the teacher must resolve the duplicate before any release."
    elif count == 1:
        match = title_matches[0]
        message_matches = (match.get("message") or "") == draft["messageHtml"]
        schedule_matches = draft.get("scheduledUtc") is None or str(match.get("delayed_post_at") or "") == str(draft.get("scheduledUtc") or "")
        if message_matches and schedule_matches:
            classification = "EXACT_MATCH"
            decision = "REUSE_EXISTING"
            required_scope = None
            detail = "One identical announcement already exists. Reusing it requires no write."
        elif message_matches and not schedule_matches:
            classification = "SCHEDULE_CHANGED"
            decision = "REQUIRE_SCHEDULE"
            required_scope = "ANNOUNCEMENT_SCHEDULE"
            detail = "The announcement body is unchanged but the delivery time differs; a schedule approval is required."
        else:
            classification = "TITLE_CHANGED_BODY"
            decision = "REQUIRE_UPDATE"
            required_scope = "ANNOUNCEMENT_UPDATE"
            detail = "One same-title announcement exists with different content. Choose reuse or an explicit update approval."
    else:
        classification = "NEW"
        decision = "CREATE_NEW"
        required_scope = "ANNOUNCEMENT_CREATE"
        detail = "No same-title announcement exists; creating one needs a create approval."
    return {
        "matchCount": count,
        "classification": classification,
        "decision": decision,
        "requiredScope": required_scope,
        "matches": matches,
        "existingAnnouncementId": matches[0]["id"] if count == 1 else None,
        "existingMessageSha256": matches[0]["messageSha256"] if count == 1 else None,
        "detail": detail,
        "courseId": course_id,
        "timezone": draft.get("timezone") or "America/New_York",
        "scheduledUtc": draft.get("scheduledUtc"),
        "scheduledLocal": draft.get("scheduledLocal"),
    }


def propose_update(candidate_id: str, *, resolution: dict[str, Any], body: str, scheduled_local: str | None = None) -> dict[str, Any]:
    """Prepare an explicit update/schedule draft bound to the existing announcement."""
    draft = load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    if resolution.get("decision") not in ("REQUIRE_UPDATE", "REUSE_EXISTING"):
        raise PublishingError("an update requires exactly one resolved same-title announcement", code="ANNOUNCEMENT_TARGET_REQUIRED", status=409)
    body_value = _clean(body, field="announcement body", limit=6000)
    scheduled_utc, scheduled_local_value = _schedule(scheduled_local)
    rendered = message_html(body_value)
    updated = dict(draft)
    updated.update({
        "body": body_value,
        "messageHtml": rendered,
        "scheduledUtc": scheduled_utc,
        "scheduledLocal": scheduled_local_value,
        "existingAnnouncementId": resolution.get("existingAnnouncementId"),
        "beforeMessageSha256": resolution.get("existingMessageSha256"),
        "beforeScheduledUtc": (resolution.get("matches") or [{}])[0].get("delayedPostAt") if resolution.get("matches") else None,
        "updatedAt": datetime.now(ZoneInfo("UTC")).isoformat(),
    })
    updated["announcementHash"] = sha_payload(updated)
    atomic_write(_path(candidate_id), updated)
    return updated


def bind_existing(candidate_id: str, *, resolution: dict[str, Any], simulated_previous_body: str | None = None) -> dict[str, Any]:
    """Persist the exact existing-announcement identity on the draft."""
    draft = load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    draft["existingAnnouncementId"] = resolution.get("existingAnnouncementId")
    draft["beforeMessageSha256"] = resolution.get("existingMessageSha256")
    first = (resolution.get("matches") or [{}])[0]
    draft["beforeScheduledUtc"] = first.get("delayedPostAt")
    if simulated_previous_body is not None:
        draft["simulatedPreviousBody"] = simulated_previous_body
    draft["announcementHash"] = sha_payload(draft)
    atomic_write(_path(candidate_id), draft)
    return draft
