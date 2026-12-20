#!/usr/bin/env python3
"""Chief of Staff — read-only Canvas announcement monitor.

Reuses the canonical lifecycle (`scheduling.py`), content verification
(`announcement_verification.py`), and write ledger (`write_ledger.py`).
No Canvas writes and no scheduler installation.
"""
from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts.canvas_llm_intake import announcement_verification as verify  # noqa: E402
from scripts.canvas_llm_intake import scheduling  # noqa: E402
from scripts.canvas_llm_intake.canvas_readonly import (  # noqa: E402
    CanvasReadOnly,
    CanvasTransportError,
)

MONITOR_ROOT = Path(os.environ.get("TAW_ANNOUNCEMENT_MONITOR_ROOT")
                    or (REPO / ".local" / "canvas-llm" / "announcement-monitor"))
RECORDS_PATH = MONITOR_ROOT / "records.json"
SNAPSHOT_DIR = MONITOR_ROOT / "snapshots"
Q2W6_SNAPSHOT = Path(os.environ.get("TAW_Q2W6_MONITOR_SNAPSHOT")
                    or (REPO / ".local" / "canvas-llm" / "q2w6-deployment" / "monitor" / "latest.json"))
PKG = Path(os.environ.get("TAW_CANVAS_ANNOUNCEMENT_PREVIEW_PKG")
           or (REPO / ".local" / "canvas-llm" / "q2w6-deployment-preview"))

COOLDOWN_MINUTES = 15
POST_RELEASE_COOLDOWN_MINUTES = 60
UPCOMING_HORIZON_HOURS = 24
MAX_RETRIES = 2


def _parse(ts: str | None) -> datetime | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        parsed = datetime.fromisoformat(
            ts.strip().replace("Z", "+00:00").replace("z", "+00:00")
        )
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


_MAX_CANVAS_ID = 2**63 - 1


def _valid_numeric_id(value: Any) -> int | None:
    """Return a positive finite integer Canvas ID, or None.

    JSON permits ``NaN``/``Infinity`` and numeric literals such as ``1e999``
    can overflow float-to-int conversion. Every such value fails closed.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        candidate = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        candidate = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or not text.isdigit():
            return None
        try:
            candidate = int(text)
        except (ValueError, OverflowError):
            return None
    else:
        return None
    if candidate <= 0 or candidate > _MAX_CANVAS_ID:
        return None
    return candidate


def default_records() -> list[dict[str, Any]]:
    seed = [
        ("Q2W6-READING-REMINDER", 26442, 168496,
         "Reading Assessment Reminder — November 18",
         "announcements/reading-assessment-reminder.html",
         "2026-11-15T16:19:40Z"),
        ("Q2W6-MATH-REMINDER", 26404, 168497,
         "Math Assessment Reminder — November 19",
         "announcements/math-assessment-reminder.html",
         "2026-11-15T16:19:41Z"),
    ]
    records = []
    for rid, cid, aid, title, rel, created in seed:
        content = (PKG / rel).read_text()
        records.append({
            "record_id": rid,
            "course_id": cid,
            "announcement_id": aid,
            "title": title,
            "content_path": str(PKG / rel),
            "content_hash": verify.semantic_hash(content, cid),
            "created_at": created,
            "intended_delayed_post_at": "2026-11-15T21:00:00Z",
            "timezone": "America/New_York",
            "last_verified_at": None,
            "lifecycle_state": scheduling.SCHEDULED_PENDING,
            "last_observed": {},
            "verification_outcome": "NOT_YET_CHECKED",
            "evidence_limitations": [],
            "alert": None,
        })
    return records


def _state_error_record(message: str) -> dict[str, Any]:
    return {
        "record_id": "MONITOR-STATE-ERROR",
        "course_id": None,
        "announcement_id": None,
        "title": "Monitor state error",
        "content_path": "",
        "intended_delayed_post_at": None,
        "timezone": "America/New_York",
        "last_verified_at": None,
        "lifecycle_state": scheduling.FAILED,
        "last_observed": {},
        "verification_outcome": "STATE_CORRUPT",
        "evidence_limitations": ["Monitor state could not be loaded; no Canvas call was made."],
        "alert": message,
        "error": message,
    }


def _has_authoritative_visibility_evidence(record: dict[str, Any]) -> bool:
    if not isinstance(record, dict):
        return False
    ev = record.get("lifecycle_evidence")
    if not isinstance(ev, dict) or ev.get("student_visibility_verified") is not True:
        return False
    return scheduling.authoritative_release_evidence_valid(
        ev.get("release_evidence"),
        announcement_id=record.get("announcement_id"),
        course_id=record.get("course_id"),
        title=record.get("title"),
    )


def _record_validation_error(record: Any) -> str | None:
    if not isinstance(record, dict):
        return "record is not a JSON object"
    if record.get("error"):
        return str(record["error"])
    if record.get("course_id") in (None, "") or record.get("announcement_id") in (None, ""):
        return "missing course_id or announcement_id"
    if _valid_numeric_id(record.get("course_id")) is None:
        return "course_id must be a positive finite numeric ID"
    if _valid_numeric_id(record.get("announcement_id")) is None:
        return "announcement_id must be a positive finite numeric ID"
    if not isinstance(record.get("title"), str) or not record["title"].strip():
        return "title must be a non-empty string"
    if not isinstance(record.get("content_path"), str) or not record["content_path"].strip():
        return "content_path must be a non-empty string"
    if "intended_delayed_post_at" not in record:
        return "missing intended_delayed_post_at"
    release_raw = record.get("intended_delayed_post_at")
    if not isinstance(release_raw, str) or _parse(release_raw) is None:
        return "intended_delayed_post_at is not a timezone-aware ISO timestamp"
    release = _parse(release_raw)
    last = record.get("last_verified_at")
    if last is not None and _parse(last) is None:
        return "last_verified_at is not a timezone-aware ISO timestamp"
    state = record.get("lifecycle_state")
    if state not in scheduling.LIFECYCLE_STATES:
        return f"invalid lifecycle_state {state!r}"
    ev = record.get("lifecycle_evidence")
    if ev is not None and not isinstance(ev, dict):
        return "lifecycle_evidence must be an object"
    if state == scheduling.POSTED_VERIFIED:
        if not _has_authoritative_visibility_evidence(record):
            return "POSTED_VERIFIED lacks bound authoritative student-visibility evidence"
        last_dt = _parse(last)
        if last_dt is None:
            return "POSTED_VERIFIED requires a last_verified_at timestamp"
        if last_dt < release:
            return "stale POSTED_VERIFIED verification predates intended release"
    return None


def _invalid_record_result(record: Any, reason: str) -> dict[str, Any]:
    base = dict(record) if isinstance(record, dict) else {}
    base.setdefault("record_id", "INVALID-RECORD")
    base.setdefault("course_id", None)
    base.setdefault("announcement_id", None)
    base["title"] = str(base.get("title") or "INVALID RECORD")
    base["lifecycle_state"] = scheduling.FAILED
    base["verification_outcome"] = "UNKNOWN"
    base["alert"] = f"Invalid monitor record: {reason}"
    base["last_observed"] = {}
    base["lifecycle_evidence"] = {}
    base["publication_evidence"] = None
    base["evidence_limitations"] = [
        "Monitor record failed validation; no Canvas call was made."
    ]
    base["invalid_reason"] = reason
    return base


def _normalize_record(record: Any) -> dict[str, Any]:
    reason = _record_validation_error(record)
    if reason is not None:
        return _invalid_record_result(record, reason)
    return dict(record)


def load_records() -> list[dict[str, Any]]:
    try:
        if RECORDS_PATH.exists():
            data = json.loads(RECORDS_PATH.read_text())
            if not isinstance(data, list):
                return [_state_error_record("records.json is not a JSON list")]
            return [_normalize_record(item) for item in data]
        records = default_records()
        save_records(records)
        return records
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        return [_state_error_record(f"state unreadable: {type(exc).__name__}: {exc}")]


def save_records(records: list[dict[str, Any]]) -> None:
    MONITOR_ROOT.mkdir(parents=True, exist_ok=True)
    text = json.dumps(records, indent=2) + "\n"
    json.loads(text)
    tmp = RECORDS_PATH.with_suffix(".json.tmp")
    tmp.write_text(text)
    os.replace(tmp, RECORDS_PATH)


RETRYABLE_CLIENT_STATUSES = frozenset({408, 429})


def _is_retryable(exc: BaseException) -> bool:
    """Retry transport failures, server errors, 408 and 429 only.

    Permanent client errors (401/403/400/422 ...) are not retried. Unknown
    exception types keep the existing bounded retry behavior so injected
    fakes and unexpected faults still fail closed with a bounded count.
    """
    if isinstance(exc, CanvasTransportError):
        if exc.status is None:
            return True
        return exc.status in RETRYABLE_CLIENT_STATUSES or exc.status >= 500
    return True


def _fetch_with_retries(fetch, course_id: int, announcement_id: int | str,
                        retries: int = MAX_RETRIES) -> tuple[Any, list[str], int]:
    """Fetch with bounded retries, counting every attempted GET.

    A 404 is a completed GET that returns ``None``: it counts as one attempt.
    """
    errors: list[str] = []
    attempts = 0
    for _ in range(retries + 1):
        attempts += 1
        try:
            return fetch(course_id, announcement_id), errors, attempts
        except Exception as exc:  # noqa: BLE001 - read-only monitor
            errors.append(f"{type(exc).__name__}: {exc}")
            if not _is_retryable(exc):
                break
    return None, errors, attempts


def _duplicate_check(
    record: dict[str, Any],
    list_announcements: Callable[[int], list[dict[str, Any]]] | None,
) -> dict[str, Any]:
    """Verify the intended announcement identity in the course inventory.

    Identity passes only when the inventory contains exactly one row with the
    expected title and exactly one row with the expected announcement id, they
    are the same row, and all rows are in the expected course. A successful
    empty list means zero duplicates but does **not** verify identity.
    Malformed rows or transport failures are UNAVAILABLE, never a PASS.
    """
    base = {"status": "SKIPPED", "count": None, "id_matches": None,
            "identity_ok": False, "course_ok": None, "error": None,
            "get_attempts": 0}
    if list_announcements is None:
        return {**base, "detail": "duplicate listing not requested"}

    items = None
    error = None
    attempts = 0
    for _ in range(MAX_RETRIES + 1):
        attempts += 1
        try:
            items = list_announcements(int(record["course_id"]))
            error = None
            break
        except Exception as exc:  # noqa: BLE001 - read-only monitor
            items = None
            error = f"duplicate_check_unavailable: {type(exc).__name__}: {exc}"
            if not _is_retryable(exc):
                break
    if error is not None:
        return {**base, "status": "UNAVAILABLE", "error": error,
                "get_attempts": attempts}
    if not isinstance(items, list):
        return {**base, "status": "UNAVAILABLE",
                "error": "duplicate_check_unavailable: non-list payload",
                "get_attempts": attempts}
    for item in items:
        if not isinstance(item, dict) or "id" not in item or "title" not in item:
            return {**base, "status": "UNAVAILABLE",
                    "error": "duplicate_check_unavailable: malformed announcement entry",
                    "get_attempts": attempts}
        if not isinstance(item.get("title"), str):
            return {**base, "status": "UNAVAILABLE",
                    "error": "duplicate_check_unavailable: non-string announcement title",
                    "get_attempts": attempts}
        if _valid_numeric_id(item.get("id")) is None:
            return {**base, "status": "UNAVAILABLE",
                    "error": "duplicate_check_unavailable: non-numeric announcement id",
                    "get_attempts": attempts}

    expected_id = int(record["announcement_id"])
    expected_course = int(record["course_id"])
    title_matches = [a for a in items
                     if (a.get("title") or "").strip() == record["title"]]
    id_matches = [a for a in items if str(a.get("id")) == str(expected_id)]
    course_ok = True
    for item in items:
        course_id = item.get("course_id")
        context_code = item.get("context_code")
        if course_id is None and context_code is None:
            return {**base, "status": "UNAVAILABLE",
                    "error": "duplicate_check_unavailable: missing course context",
                    "get_attempts": attempts}
        if course_id is not None and str(course_id) != str(expected_course):
            course_ok = False
        if context_code is not None and context_code != f"course_{expected_course}":
            course_ok = False

    identity_ok = bool(
        course_ok
        and len(title_matches) == 1
        and len(id_matches) == 1
        and str(title_matches[0].get("id")) == str(expected_id)
    )
    return {
        "status": "OK",
        "count": len(title_matches),
        "id_matches": len(id_matches),
        "identity_ok": identity_ok,
        "course_ok": course_ok,
        "error": None,
        "get_attempts": attempts,
        "detail": ("verified exactly one intended identity" if identity_ok
                   else f"inventory title_matches={len(title_matches)} "
                        f"id_matches={len(id_matches)} course_ok={course_ok}"),
    }


def verify_record(
    record: dict[str, Any],
    *,
    fetch: Callable[[int, int | str], dict[str, Any] | None],
    list_announcements: Callable[[int], list[dict[str, Any]]] | None = None,
    now: datetime | None = None,
    authoritative_release_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    live, errors, attempts = _fetch_with_retries(fetch, int(record["course_id"]),
                                                record["announcement_id"])
    record = dict(record)
    record["last_verified_at"] = now.isoformat()
    # Count every Canvas GET this record actually performs. Detail attempts
    # include successes, 404s, failures, and retries; the duplicate listing
    # below adds one more when it is attempted.
    record["get_requests"] = attempts
    detail_not_found = 1 if (live is None and not errors) else 0
    record["get_breakdown"] = {
        "detail_attempts": attempts,
        "detail_successes": attempts - len(errors) - detail_not_found,
        "detail_not_found": detail_not_found,
        "detail_failures": len(errors),
        "duplicate_listing_attempts": 0,
    }
    record["evidence_limitations"] = [
        "Teacher/admin Canvas credentials cannot establish student visibility."
    ]
    if live is None:
        record.update({
            "lifecycle_state": scheduling.FAILED,
            "verification_outcome": "MISSING_OR_UNREACHABLE",
            "alert": "Announcement missing or GET failed after bounded retries.",
            "last_observed": {},
            "fetch_errors": errors,
        })
        return record

    payload_error = None
    if not isinstance(live, dict):
        payload_error = "live announcement payload is not an object"
    else:
        for field in ("title", "message", "delayed_post_at", "posted_at", "created_at"):
            value = live.get(field)
            if value is not None and not isinstance(value, str):
                payload_error = f"live announcement field {field} has invalid type"
                break
        if payload_error is None:
            published_raw = live.get("published")
            if not isinstance(published_raw, bool):
                payload_error = "live announcement field published must be boolean"
        if payload_error is None:
            for field in ("delayed_post_at", "posted_at", "created_at"):
                value = live.get(field)
                if value not in (None, "") and _parse(value) is None:
                    payload_error = f"live announcement field {field} is not a timezone-aware timestamp"
                    break
    if payload_error is not None:
        record.update({
            "lifecycle_state": scheduling.FAILED,
            "verification_outcome": "INVALID_API_PAYLOAD",
            "alert": payload_error,
            "last_observed": {},
            "fetch_errors": errors,
        })
        return record

    record["last_observed"] = {
        k: live.get(k) for k in ("title", "published", "delayed_post_at",
                                 "posted_at", "created_at")
    }
    title_ok = (live.get("title") or "") == record["title"]
    delayed_ok = (live.get("delayed_post_at") or "") == record["intended_delayed_post_at"]
    try:
        local_html = Path(record["content_path"]).read_text()
    except OSError as exc:
        record.update({
            "lifecycle_state": scheduling.FAILED,
            "verification_outcome": "CONTENT_UNREADABLE",
            "alert": f"local content unreadable: {type(exc).__name__}",
            "last_observed": {},
            "fetch_errors": errors,
        })
        return record
    content = verify.compare_announcement_html(
        local_html,
        live.get("message") or "",
        course_id=int(record["course_id"]),
        required_file_ids=[r["file_id"] for r in verify.extract_file_refs(local_html)],
    )

    duplicate_check = _duplicate_check(record, list_announcements)
    listing_attempts = int(duplicate_check.get("get_attempts") or 0)
    record["get_requests"] += listing_attempts
    record["get_breakdown"]["duplicate_listing_attempts"] = listing_attempts
    duplicates = duplicate_check["count"]
    duplicate_status = duplicate_check.get("status")
    identity_verified = bool(
        title_ok and duplicate_status == "OK" and duplicate_check.get("identity_ok")
    )
    verification_errors = []
    if duplicate_check.get("error"):
        verification_errors.append(duplicate_check["error"])
    elif duplicate_status != "OK":
        verification_errors.append(
            f"duplicate_check_{str(duplicate_status or 'unavailable').lower()}: "
            "announcement identity was not independently verified"
        )
    elif not duplicate_check.get("identity_ok"):
        verification_errors.append(
            "identity_unverified: intended announcement not present exactly "
            "once in course inventory"
        )

    if (
        not title_ok
        or not delayed_ok
        or not content["ok"]
        or (duplicates or 0) > 1
        or not identity_verified
    ):
        reasons = []
        if not title_ok:
            reasons.append("title drift")
        if not delayed_ok:
            reasons.append("scheduled timestamp drift")
        if not content["ok"]:
            reasons.extend(content["reasons"])
        if (duplicates or 0) > 1:
            reasons.append("duplicate identity")
        if not identity_verified and duplicate_status == "UNAVAILABLE":
            reasons.append("duplicate check unavailable")
        elif not identity_verified and not (duplicates or 0) > 1:
            reasons.append("identity unverified")
        record.update({
            "lifecycle_state": scheduling.FAILED,
            "verification_outcome": "FAILED_VERIFICATION",
            "alert": "; ".join(reasons),
            "content_check": content,
            "duplicate_count": duplicates,
            "duplicate_check": duplicate_check,
            "verification_errors": verification_errors,
            "fetch_errors": errors,
            "lifecycle_evidence": {
                "release_observed": False,
                "student_visibility_verified": False,
            },
            "publication_evidence": None,
        })
        return record

    result = scheduling.evaluate_announcement_lifecycle(
        now=now,
        exists=True,
        published=live.get("published"),
        delayed_post_at=live.get("delayed_post_at"),
        posted_at=live.get("posted_at"),
        created_at=live.get("created_at"),
        intended_release_at=record["intended_delayed_post_at"],
        fresh_readback=True,
        content_matches=bool(content["ok"]),
        duplicate_identity=bool((duplicates or 0) > 1),
        identity_verified=identity_verified,
        authoritative_release_evidence=authoritative_release_evidence,
        announcement_id=record.get("announcement_id"),
        course_id=record.get("course_id"),
        title=record.get("title"),
    )
    verification_outcome = result["state"]
    if result["state"] == scheduling.SCHEDULED_PENDING and not verification_errors:
        verification_outcome = "SCHEDULED_OK"
    record.update({
        "lifecycle_state": result["state"],
        "verification_outcome": verification_outcome,
        "alert": None,
        "content_check": content,
        "duplicate_count": duplicates,
        "duplicate_check": duplicate_check,
        "verification_errors": verification_errors,
        "fetch_errors": errors,
        "lifecycle_evidence": result["evidence"],
        "publication_evidence": result["evidence"].get("release_observation"),
    })
    if result["state"] == scheduling.DELIVERY_UNVERIFIED:
        record["evidence_limitations"] = [
            "Release time has elapsed.",
            "Canvas teacher/admin API fields cannot conclusively establish student visibility.",
        ]
    return record


def _needs_check(record: dict[str, Any], now: datetime) -> bool:
    release = _parse(record.get("intended_delayed_post_at"))
    last = _parse(record.get("last_verified_at"))
    if release is None:
        return True
    if now < release:
        if now < release - timedelta(hours=UPCOMING_HORIZON_HOURS):
            return False
        if last and now - last < timedelta(minutes=COOLDOWN_MINUTES):
            return False
        return True
    if last and last >= release and now - last < timedelta(minutes=POST_RELEASE_COOLDOWN_MINUTES):
        return False
    return True


def run_monitor(
    records: list[dict[str, Any]],
    *,
    fetch: Callable[[int, int | str], dict[str, Any] | None],
    list_announcements: Callable[[int], list[dict[str, Any]]] | None = None,
    now: datetime | None = None,
    authoritative_release_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    updated = []
    get_count = 0
    skipped = 0
    errors: list[str] = []
    if not isinstance(records, list):
        failed = _invalid_record_result({}, "records input is not a list")
        return {
            "generated_at": now.isoformat(),
            "records": [failed],
            "get_count": 0,
            "skipped_due_to_cooldown_or_horizon": 0,
            "errors": [failed["alert"]],
        }
    for record in records:
        invalid_reason = _record_validation_error(record)
        if invalid_reason is not None:
            failed = _invalid_record_result(record, invalid_reason)
            updated.append(failed)
            errors.append(failed["alert"])
            continue
        if not _needs_check(record, now):
            skipped += 1
            updated.append(record)
            continue
        checked = verify_record(
            record, fetch=fetch, list_announcements=list_announcements,
            now=now, authoritative_release_evidence=authoritative_release_evidence)
        get_count += int(checked.get("get_requests", 1))
        errors.extend(checked.get("fetch_errors") or [])
        errors.extend(checked.get("verification_errors") or [])
        updated.append(checked)
    return {
        "generated_at": now.isoformat(),
        "records": updated,
        "get_count": get_count,
        "skipped_due_to_cooldown_or_horizon": skipped,
        "errors": errors,
    }


def _release_observation(record: dict[str, Any]) -> dict[str, Any] | None:
    """Return release evidence, deriving it from the last snapshot when needed.

    Historical evidence without explicit identity proof fails closed: a missing
    ``duplicate_check`` / ``duplicate_count`` is not treated as verified.
    """
    if not isinstance(record, dict):
        return None
    obs = record.get("publication_evidence")
    if isinstance(obs, dict) and "release_observed" in obs:
        return obs
    ev = record.get("lifecycle_evidence")
    if not isinstance(ev, dict) or not ev:
        return None
    observed_at = _parse(record.get("last_verified_at")) or datetime.now(timezone.utc)

    duplicate_check = record.get("duplicate_check")
    if isinstance(duplicate_check, dict) and duplicate_check.get("status"):
        identity_verified = bool(duplicate_check.get("identity_ok"))
    else:
        count = record.get("duplicate_count")
        duplicate_identity = ev.get("duplicate_identity")
        identity_verified = bool(
            isinstance(count, int) and count == 1 and duplicate_identity is False
        )

    return scheduling.observe_release(
        fresh_readback=bool(ev.get("fresh_readback")),
        exists=bool(ev.get("exists")),
        published=ev.get("published"),
        delayed_post_at=ev.get("delayed_post_at"),
        posted_at=ev.get("posted_at"),
        created_at=ev.get("created_at"),
        intended_release_at=ev.get("intended_release_at"),
        content_matches=bool(ev.get("content_matches")),
        identity_verified=identity_verified,
        now=observed_at,
    )


def _publication_status(record: dict[str, Any],
                        observation: dict[str, Any] | None) -> str:
    state = record.get("lifecycle_state")
    if state == scheduling.CANCELLED:
        return "CANCELLED"
    if observation and observation.get("release_observed"):
        return "CONFIRMED"
    if state == scheduling.SCHEDULED_PENDING:
        return "NOT DUE"
    if state in (scheduling.DRAFT, scheduling.TEACHER_APPROVED):
        return "NOT PUBLISHED"
    if state in (scheduling.RELEASE_TIME_ELAPSED, scheduling.DELIVERY_UNVERIFIED):
        reasons = (observation or {}).get("reasons") or []
        if reasons:
            return f"NOT CONFIRMED ({reasons[0]})"
        return "NOT CONFIRMED"
    return "UNCONFIRMED"


VISIBILITY_FRESHNESS_HOURS = 24


def _format_age(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    if hours < 48:
        return f"{hours}h"
    return f"{hours // 24} days"


def _visibility_status(
    record: dict[str, Any],
    *,
    now: datetime | None = None,
    offline: bool = False,
) -> str:
    if record.get("lifecycle_state") != scheduling.POSTED_VERIFIED or \
            not _has_authoritative_visibility_evidence(record):
        return "NOT INDEPENDENTLY VERIFIED"
    verified_raw = record.get("last_verified_at")
    verified_at = _parse(verified_raw)
    if verified_at is None:
        return ("INDEPENDENTLY VERIFIED as of unknown time — freshness unconfirmed; "
                "not freshly verified")
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    delta = reference - verified_at
    age_text = _format_age(delta)
    stale = delta > timedelta(hours=VISIBILITY_FRESHNESS_HOURS)
    if offline or stale:
        qualifier = (
            "offline snapshot — not freshly verified"
            if offline else "historical observation — not freshly verified"
        )
        return (f"INDEPENDENTLY VERIFIED as of {verified_raw} — {qualifier}; "
                f"last verified {age_text} ago")
    return (f"INDEPENDENTLY VERIFIED as of {verified_raw}; "
            f"last verified {age_text} ago")


def _content_status(record: dict[str, Any]) -> str:
    content = record.get("content_check")
    if not isinstance(content, dict):
        return "NOT CHECKED"
    if content.get("ok"):
        return "PASS"
    return "FAIL — " + "; ".join(content.get("reasons") or ["content drift"])


def _release_observed_detail(observation: dict[str, Any] | None) -> str:
    if not observation:
        return "NO — not checked"
    if not observation.get("release_observed"):
        reasons = observation.get("reasons") or ["release not observed"]
        return "NO — " + reasons[0]
    delta = observation.get("delta_seconds")
    delta_text = f"{delta:+.1f}s" if isinstance(delta, (int, float)) else "n/a"
    posted = str(observation.get("actual_posted_at") or "").replace("+00:00", "Z")
    intended = str(observation.get("intended_release_at") or "").replace("+00:00", "Z")
    return (f"YES — posted_at {posted} "
            f"({delta_text} vs intended {intended})")


def _duplicate_status(record: dict[str, Any]) -> str:
    check = record.get("duplicate_check")
    if isinstance(check, dict) and check.get("status"):
        return str(check["status"])
    if isinstance(record.get("duplicate_count"), int):
        return "OK"
    return "NOT CHECKED"


def render_status(snapshot: dict[str, Any]) -> str:
    if not isinstance(snapshot, dict):
        snapshot = {}
    raw_records = snapshot.get("records")
    if not isinstance(raw_records, list):
        raw_records = [raw_records] if raw_records is not None else []
    records = [_normalize_record(item) for item in raw_records]
    view_time = _parse(snapshot.get("generated_at")) or datetime.now(timezone.utc)
    offline = snapshot.get("offline") is True
    groups = {state: [] for state in scheduling.LIFECYCLE_STATES}
    upcoming = []
    for record in records:
        record.setdefault("title", "UNKNOWN")
        groups.setdefault(record.get("lifecycle_state"), []).append(record)
        release = _parse(record.get("intended_delayed_post_at"))
        if release and release > datetime.now(timezone.utc) and \
                record.get("lifecycle_state") == scheduling.SCHEDULED_PENDING:
            upcoming.append(record)

    lines = ["CHIEF OF STAFF — CANVAS ANNOUNCEMENT STATUS", ""]
    lines.append("UPCOMING")
    if upcoming:
        lines.extend(f"  {r['title']}" for r in upcoming)
    else:
        lines.append("  None")
    lines.append("")
    lines.append("SCHEDULED PENDING")
    if groups.get(scheduling.SCHEDULED_PENDING):
        for r in groups[scheduling.SCHEDULED_PENDING]:
            local = _parse(r.get("intended_delayed_post_at"))
            if local is None:
                lines.append(f"  {r['title']} — INVALID TIMESTAMP")
                continue
            stamp = local.astimezone(ZoneInfo("America/New_York")).strftime(
                "%b %d, %-I:%M %p ET")
            lines.append(f"  {r['title']} — {stamp}")
    else:
        lines.append("  None")
    for state, label in [
        (scheduling.RELEASE_TIME_ELAPSED, "RELEASE TIME ELAPSED"),
        (scheduling.POSTED_VERIFIED, "POSTED VERIFIED"),
        (scheduling.DELIVERY_UNVERIFIED, "DELIVERY UNVERIFIED"),
        (scheduling.FAILED, "FAILED"),
        (scheduling.CANCELLED, "CANCELLED"),
    ]:
        lines.append("")
        lines.append(label)
        if groups.get(state):
            for r in groups[state]:
                detail = f" — {r['alert']}" if r.get("alert") else ""
                lines.append(f"  {r['title']}{detail}")
        else:
            lines.append("  None")
    lines.append("")
    lines.append("PUBLICATION vs STUDENT VISIBILITY")
    for record in records:
        observation = _release_observation(record)
        lines.append(f"  {record['title']}")
        lines.append(f"    Canvas publication: "
                     f"{_publication_status(record, observation)}")
        lines.append(f"    Release observed: {_release_observed_detail(observation)}")
        lines.append(f"    Student visibility: "
                     f"{_visibility_status(record, now=view_time, offline=offline)}")
        lines.append(f"    Content integrity: {_content_status(record)}")
        lines.append(f"    Duplicate check: {_duplicate_status(record)}")
        lines.append(f"    Lifecycle: {record.get('lifecycle_state')}")
        lines.append(f"    Observed at: {record.get('last_verified_at') or 'never'}")
    last = max((r.get("last_verified_at") for r in records
                if isinstance(r.get("last_verified_at"), str)
                and _parse(r.get("last_verified_at")) is not None), default=None)
    errors_list = snapshot.get("errors")
    if not isinstance(errors_list, list):
        errors_list = [str(errors_list)] if errors_list else []
    lines.extend([
        "",
        "LAST VERIFICATION",
        f"  Timestamp: {last or 'never'}",
        f"  Canvas GET requests: {snapshot.get('get_count', 0)}",
        f"  Verification errors: {', '.join(str(e) for e in errors_list) or 'none'}",
        "",
        "CANVAS WRITES: 0",
    ])
    return "\n".join(lines)


def save_snapshot(snapshot: dict[str, Any]) -> None:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = snapshot["generated_at"].replace(":", "").replace("-", "")[:15]
    (SNAPSHOT_DIR / f"status-{stamp}.json").write_text(
        json.dumps(snapshot, indent=2) + "\n")
    if any(str(r.get("record_id", "")).startswith("Q2W6-") for r in snapshot["records"]):
        Q2W6_SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        Q2W6_SNAPSHOT.write_text(json.dumps(snapshot, indent=2) + "\n")


def offline_status() -> dict[str, Any]:
    records = [_normalize_record(item) for item in load_records()]
    errors = [
        record.get("alert") for record in records
        if record.get("invalid_reason")
    ]
    return {"generated_at": datetime.now(timezone.utc).isoformat(),
            "records": records, "get_count": 0,
            "offline": True,
            "skipped_due_to_cooldown_or_horizon": len(records),
            "errors": errors}


def command_self_test() -> int:
    now = datetime(2026, 11, 15, 16, 0, tzinfo=timezone.utc)
    rec = default_records()[0]
    local = Path(rec["content_path"]).read_text()

    def ok_fetch(cid, aid):
        return {"title": rec["title"], "message": local, "published": True,
                "delayed_post_at": "2026-11-15T21:00:00Z",
                "posted_at": "2026-11-15T16:19:40Z",
                "created_at": "2026-11-15T16:19:40Z"}

    def valid_listing(cid):
        return [{"id": rec["announcement_id"], "title": rec["title"],
                 "course_id": rec["course_id"]}]

    snap = run_monitor([rec], fetch=ok_fetch,
                       list_announcements=valid_listing, now=now)
    assert snap["records"][0]["lifecycle_state"] == scheduling.SCHEDULED_PENDING
    assert snap["get_count"] == 2

    # Distant future is not polled.
    distant = dict(rec, intended_delayed_post_at="2026-12-15T21:00:00Z")
    def fail_fetch(cid, aid):
        raise AssertionError("should not fetch")
    snap = run_monitor([distant], fetch=fail_fetch, now=now)
    assert snap["get_count"] == 0

    # Release elapsed without authoritative evidence.
    after = datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc)
    def released(cid, aid):
        return {"title": rec["title"], "message": local, "published": True,
                "delayed_post_at": "2026-11-15T21:00:00Z",
                "posted_at": "2026-11-15T16:19:40Z",
                "created_at": "2026-11-15T16:19:40Z"}
    snap = run_monitor([dict(rec, lifecycle_state=scheduling.SCHEDULED_PENDING)],
                       fetch=released, list_announcements=valid_listing, now=after)
    assert snap["records"][0]["lifecycle_state"] == scheduling.DELIVERY_UNVERIFIED
    # posted_at still equals created_at: publication not confirmed.
    assert snap["records"][0]["lifecycle_evidence"]["release_observed"] is False

    # Q2W6 post-release transition: release observed, visibility still unverified.
    def released_posted(cid, aid):
        return {"title": rec["title"], "message": local, "published": True,
                "delayed_post_at": "2026-11-15T21:00:00Z",
                "posted_at": "2026-11-15T21:00:01Z",
                "created_at": "2026-11-15T16:19:40Z"}
    snap = run_monitor([dict(rec, lifecycle_state=scheduling.SCHEDULED_PENDING)],
                       fetch=released_posted, now=after,
                       list_announcements=valid_listing)
    checked = snap["records"][0]
    assert checked["lifecycle_state"] == scheduling.DELIVERY_UNVERIFIED
    assert checked["duplicate_check"]["identity_ok"] is True
    assert checked["lifecycle_evidence"]["release_observed"] is True
    assert checked["publication_evidence"]["delta_seconds"] == 1.0
    assert checked["lifecycle_evidence"]["student_visibility_verified"] is False
    rendered = render_status(snap)
    assert "Canvas publication: CONFIRMED" in rendered
    assert "Release observed: YES" in rendered
    assert "Student visibility: NOT INDEPENDENTLY VERIFIED" in rendered
    assert "Content integrity: PASS" in rendered

    # Duplicate listing failure is surfaced, never a silent PASS.
    def broken_listing(cid):
        raise RuntimeError("HTTP 500 from listing")
    snap = run_monitor([dict(rec, lifecycle_state=scheduling.SCHEDULED_PENDING)],
                       fetch=released_posted, now=after,
                       list_announcements=broken_listing)
    checked = snap["records"][0]
    assert checked["duplicate_check"]["status"] == "UNAVAILABLE"
    assert checked["duplicate_count"] is None
    assert checked["lifecycle_evidence"]["release_observed"] is False
    assert any("duplicate_check_unavailable" in e for e in snap["errors"])
    assert "Verification errors: none" not in render_status(snap)

    # Successful empty listing means zero duplicates but does NOT verify identity.
    snap = run_monitor([dict(rec, lifecycle_state=scheduling.SCHEDULED_PENDING)],
                       fetch=released_posted, now=after,
                       list_announcements=lambda cid: [])
    checked = snap["records"][0]
    assert checked["duplicate_count"] == 0
    assert checked["duplicate_check"]["status"] == "OK"
    assert checked["duplicate_check"]["identity_ok"] is False
    assert checked["lifecycle_evidence"]["release_observed"] is False

    # Bounded retries then failed.
    attempts = {"n": 0}
    def broken(cid, aid):
        attempts["n"] += 1
        raise RuntimeError("boom")
    snap = run_monitor([dict(rec, intended_delayed_post_at="2026-11-15T21:00:00Z")],
                       fetch=broken, now=now)
    assert snap["records"][0]["lifecycle_state"] == scheduling.FAILED
    assert attempts["n"] == MAX_RETRIES + 1
    assert snap["get_count"] == MAX_RETRIES + 1

    print("PASS announcement monitor self-test")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--self-test" in argv:
        return command_self_test()
    if "--offline" in argv:
        snapshot = offline_status()
    else:
        client = CanvasReadOnly.from_env()
        snapshot = run_monitor(
            load_records(),
            fetch=lambda cid, aid: client.get_announcement(cid, aid),
            list_announcements=lambda cid: client.list_announcements(cid),
        )
        save_records(snapshot["records"])
        save_snapshot(snapshot)
    print(render_status(snapshot))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
