"""Normalized event intelligence and editorial verification for NS3-C.

Sources are local and authorized first:

* canonical school calendar (owner-approved markdown contract)
* local weekly plans and candidate plans under the configured outbox
* a Canvas read-only adapter contract that reports SOURCE_UNAVAILABLE unless an
  existing authorized client is supplied by the caller

No network is performed here. No Canvas write path exists. Student data is never
part of an event record.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio import calendar as calendar_intel

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_ROOT = REPO_ROOT / "config" / "curriculum" / "canvas"
OUTBOX_DEFAULT = REPO_ROOT / ".local" / "canvas" / "outbox"
STUDIO_HOME = Path(os.environ.get("NEWSLETTER_STUDIO_HOME") or (REPO_ROOT / ".local" / "newsletter-studio"))
APPROVAL_PATH = STUDIO_HOME / "verification" / "approvals.json"
VERIFICATION_MAX_AGE_DAYS = 30

VERIFIED = "VERIFIED"
NEEDS_VERIFICATION = "NEEDS_VERIFICATION"
CONFLICT = "CONFLICT"
SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
NOT_APPLICABLE = "NOT_APPLICABLE"
EVENT_STATUSES = (VERIFIED, NEEDS_VERIFICATION, CONFLICT, SOURCE_UNAVAILABLE, NOT_APPLICABLE)

SOURCE_OWNER_APPROVED = "owner-approved-local-plan"
SOURCE_SCHOOL_CALENDAR = "canonical-school-calendar"
SOURCE_LOCAL_CANDIDATE = "local-verified-candidate"
SOURCE_LOCAL_PLAN = "local-weekly-plan"
SOURCE_CANVAS = "canvas-readonly"
SOURCE_AUTHORITY = {
    SOURCE_OWNER_APPROVED: 1,
    SOURCE_SCHOOL_CALENDAR: 2,
    SOURCE_LOCAL_CANDIDATE: 3,
    SOURCE_LOCAL_PLAN: 4,
    SOURCE_CANVAS: 5,
}

_WEEKDAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
_MONTHS = {
    "JANUARY": 1, "FEBRUARY": 2, "MARCH": 3, "APRIL": 4, "MAY": 5, "JUNE": 6,
    "JULY": 7, "AUGUST": 8, "SEPTEMBER": 9, "OCTOBER": 10, "NOVEMBER": 11,
    "DECEMBER": 12, "SEPT": 9,
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_SINGLE_RE = re.compile(rf"({_MONTH_RE})\s+(\d{{1,2}})(?:,\s*(\d{{4}}))?")
_RANGE_SAME_MONTH_RE = re.compile(rf"({_MONTH_RE})\s+(\d{{1,2}})\s*[–-]\s*(\d{{1,2}})(?:,\s*(\d{{4}}))?")
_RANGE_CROSS_MONTH_RE = re.compile(
    rf"({_MONTH_RE})\s+(\d{{1,2}})\s*[–-]\s*({_MONTH_RE})\s+(\d{{1,2}})(?:,\s*(\d{{4}}))?"
)


class EventError(ValueError):
    def __init__(self, message: str, *, code: str = "EVENT_ERROR", status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", delete=False, encoding="utf-8")
    try:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(handle.name, path)


def _clean(text: Any, limit: int = 240) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        raise EventError("event text must be a string", code="BAD_EVENT_TEXT")
    value = text.replace("\r\n", "\n").strip()
    if "<" in value or ">" in value:
        raise EventError("event text cannot contain HTML", code="HTML_REJECTED")
    if len(value) > limit:
        raise EventError(f"event text is too long (max {limit})", code="TOO_LONG")
    return value


def parse_date_label(label: str, anchor: date) -> tuple[date, date]:
    """Parse the approved plan's human date labels without inventing a date."""
    text = " ".join(str(label or "").upper().split())
    for weekday in _WEEKDAYS:
        text = re.sub(rf"^{weekday},?\s+", "", text)
    def inferred_year(month: int, explicit: str | None = None) -> int:
        if explicit:
            return int(explicit)
        delta = month - anchor.month
        if delta < -6:
            return anchor.year + 1
        if delta > 6:
            return anchor.year - 1
        return anchor.year

    cross = _RANGE_CROSS_MONTH_RE.search(text)
    if cross:
        start_month = _MONTHS[cross.group(1)]
        end_month = _MONTHS[cross.group(3)]
        start_year = inferred_year(start_month)
        end_year = int(cross.group(5)) if cross.group(5) else start_year
        if end_month < start_month and not cross.group(5):
            end_year = start_year + 1
        start = date(start_year, start_month, int(cross.group(2)))
        end = date(end_year, end_month, int(cross.group(4)))
        return start, end
    same = _RANGE_SAME_MONTH_RE.search(text)
    if same:
        month = _MONTHS[same.group(1)]
        year = inferred_year(month, same.group(4))
        return date(year, month, int(same.group(2))), date(year, month, int(same.group(3)))
    single = _SINGLE_RE.search(text)
    if single:
        month = _MONTHS[single.group(1)]
        year = inferred_year(month, single.group(3))
        value = date(year, month, int(single.group(2)))
        return value, value
    raise EventError(f"event date label is not parseable: {label!r}", code="BAD_EVENT_DATE")


def _event_id(source: str, source_event_id: str, title: str) -> str:
    return _sha({"source": source, "sourceEventId": source_event_id, "title": title.lower()})[:24]


def _event_record(
    *,
    source: str,
    source_event_id: str,
    title: str,
    start: date,
    end: date,
    time_label: str = "",
    category: str = "homeroom",
    description: str = "",
    source_path: str = "",
    source_timestamp: str | None = None,
    source_fingerprint: str = "",
    source_status: str = "AVAILABLE",
    verification: str = NEEDS_VERIFICATION,
    all_day: bool = True,
) -> dict[str, Any]:
    title = _clean(title, 160)
    time_label = _clean(time_label, 80)
    description = _clean(description, 600)
    event_id = _event_id(source, source_event_id, title)
    version_hash = _sha({
        "title": title, "start": start.isoformat(), "end": end.isoformat(),
        "time": time_label, "category": category, "description": description,
    })
    return {
        "eventId": event_id,
        "sourceEventId": source_event_id,
        "title": title,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "time": time_label,
        "allDay": all_day,
        "timezone": "America/New_York",
        "source": source,
        "sourcePath": source_path,
        "sourceTimestamp": source_timestamp,
        "sourceFingerprint": source_fingerprint,
        "sourceStatus": source_status,
        "verification": verification,
        "category": category,
        "description": description,
        "lastConfirmedAt": source_timestamp if verification == VERIFIED else None,
        "versionHash": version_hash,
        "conflicts": [],
        "warnings": [],
        "approval": None,
        "effectiveStart": start.isoformat(),
        "effectiveEnd": end.isoformat(),
        "effectiveTime": time_label,
    }


def _calendar_events(record: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        cal = calendar_intel.load_calendar()
        context = calendar_intel.week_context(cal, record)
    except calendar_intel.CalendarError as exc:
        return [], {"id": SOURCE_SCHOOL_CALENDAR, "label": "Canonical school calendar", "status": SOURCE_UNAVAILABLE, "detail": str(exc)}
    events: list[dict[str, Any]] = []
    week_start = date.fromisoformat(record["start"])
    week_end = date.fromisoformat(record["end"])
    for closure in cal["closures"]:
        start = date.fromisoformat(closure["start"])
        end = date.fromisoformat(closure["end"])
        if end < week_start or start > week_end + timedelta(days=7):
            continue
        event = _event_record(
            source=SOURCE_SCHOOL_CALENDAR,
            source_event_id=f"{closure['classification']}:{closure['start']}:{closure['label']}",
            title=closure["label"] or closure["classification"],
            start=start,
            end=end,
            category="school-calendar",
            description=closure["classification"],
            source_path=cal["sourcePath"],
            source_timestamp=cal["sourceTimestamp"],
            source_fingerprint=cal["sourceFingerprint"],
            verification=VERIFIED,
            all_day=True,
        )
        event["contextOnly"] = True
        events.append(event)
    return events, {
        "id": SOURCE_SCHOOL_CALENDAR,
        "label": "Canonical school calendar",
        "status": "AVAILABLE",
        "detail": "Owner-approved calendar contract",
        "sourcePath": cal["sourcePath"],
        "sourceTimestamp": cal["sourceTimestamp"],
        "sourceFingerprint": cal["sourceFingerprint"],
        "eventCount": len(events),
        "context": context,
    }


def _plan_event_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    rows = plan.get("importantDates")
    if rows is None:
        rows = plan.get("important_dates")
    return [row for row in (rows or []) if isinstance(row, dict)]


def _events_from_plan(
    plan: dict[str, Any],
    *,
    record: dict[str, Any],
    source: str,
    source_path: Path,
    verification: str,
    label: str,
) -> list[dict[str, Any]]:
    anchor = date.fromisoformat(record["start"])
    events: list[dict[str, Any]] = []
    fingerprint = _file_sha(source_path)
    timestamp = _mtime(source_path)
    for index, row in enumerate(_plan_event_rows(plan)):
        title = row.get("event") or row.get("title") or ""
        date_label = row.get("dateLabel") or row.get("date_label") or ""
        if not title or not date_label:
            continue
        try:
            start, end = parse_date_label(str(date_label), anchor)
        except EventError:
            continue
        time_label = row.get("time") or ""
        events.append(_event_record(
            source=source,
            source_event_id=f"{record['code']}:{index}:{date_label}:{title}",
            title=str(title),
            start=start,
            end=end,
            time_label=str(time_label) if time_label else "",
            category="homeroom",
            description=str(row.get("note") or ""),
            source_path=str(source_path),
            source_timestamp=timestamp,
            source_fingerprint=fingerprint,
            verification=verification,
            all_day=not bool(time_label),
        ))
    return events


def load_source_plans(record: dict[str, Any], outbox_root: Path | None = None) -> list[dict[str, Any]]:
    """Load authorized local weekly-plan records for one instructional week."""
    outbox = Path(outbox_root) if outbox_root else OUTBOX_DEFAULT
    week = record["code"].lower()
    candidates: list[tuple[Path, str, str]] = []
    candidate_path = outbox / week / "premium-candidate-gold" / "weekly-plan.json"
    if candidate_path.exists():
        candidates.append((candidate_path, SOURCE_LOCAL_CANDIDATE, "Local verified candidate"))
    else:
        plans_dir = outbox / week / "plans"
        if plans_dir.exists():
            for path in sorted(plans_dir.glob("*.json")):
                candidates.append((path, SOURCE_LOCAL_CANDIDATE, "Local weekly plan"))
    for path in sorted(CONFIG_ROOT.glob("homeroom-*-plan.json")):
        candidates.append((path, SOURCE_LOCAL_PLAN, "Tracked local plan"))
    loaded: list[dict[str, Any]] = []
    for path, source, label in candidates:
        if not path.exists():
            continue
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        week_obj = plan.get("week") if isinstance(plan.get("week"), dict) else {}
        code = str(week_obj.get("code") or plan.get("week") or "").upper()
        if code != record["code"]:
            continue
        authority = str(plan.get("authority") or "").upper()
        approved = "OWNER_APPROVED" in authority or str(plan.get("status") or "").upper() == "APPROVED"
        if approved:
            source = SOURCE_OWNER_APPROVED
            label = "Owner-approved local plan"
        loaded.append({
            "source": source,
            "label": label,
            "path": path,
            "plan": plan,
            "verification": VERIFIED if approved else NEEDS_VERIFICATION,
            "sourceTimestamp": _mtime(path),
            "sourceFingerprint": _file_sha(path),
        })
    return loaded


def _local_plan_sources(record: dict[str, Any], outbox_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    loaded = load_source_plans(record, outbox_root)
    for item in loaded:
        plan = item["plan"]
        path = item["path"]
        source = item["source"]
        plan_events = _events_from_plan(
            plan, record=record, source=source, source_path=path,
            verification=item["verification"], label=item["label"],
        )
        events.extend(plan_events)
        sources.append({
            "id": source,
            "label": item["label"],
            "status": "AVAILABLE",
            "detail": str(path),
            "sourcePath": str(path),
            "sourceTimestamp": item["sourceTimestamp"],
            "sourceFingerprint": item["sourceFingerprint"],
            "eventCount": len(plan_events),
        })
    if not sources:
        sources.append({
            "id": SOURCE_LOCAL_PLAN,
            "label": "Local weekly plan",
            "status": SOURCE_UNAVAILABLE,
            "detail": "No authorized local weekly plan exists for this week.",
            "eventCount": 0,
        })
    return events, sources


def _canvas_source() -> dict[str, Any]:
    return {
        "id": SOURCE_CANVAS,
        "label": "Canvas read-only calendar",
        "status": SOURCE_UNAVAILABLE,
        "detail": "No authorized Canvas read-only client is attached to this local session.",
        "eventCount": 0,
    }


def _overlaps_week(event: dict[str, Any], record: dict[str, Any]) -> bool:
    start = date.fromisoformat(event["start"])
    end = date.fromisoformat(event["end"])
    week_start = date.fromisoformat(record["start"])
    week_end = date.fromisoformat(record["end"])
    return start <= week_end and end >= week_start


def _normalise_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _detect_conflicts(events: list[dict[str, Any]], record: dict[str, Any], cal: dict[str, Any] | None) -> None:
    groups: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        groups.setdefault(_normalise_title(event["title"]), []).append(event)
    for title, group in groups.items():
        dates = {event["start"] for event in group}
        times = {event["time"] for event in group}
        sources = {event["source"] for event in group}
        if len(group) > 1 and len(dates) == 1:
            same_source = len({event["source"] for event in group}) == 1
            for event in group:
                event["warnings"].append({
                    "code": "duplicate-event",
                    "severity": "WARN" if same_source else "INFO",
                    "message": f"Duplicate event import: {event['title']} appears {len(group)} times.",
                })
        if len(dates) > 1 and len(sources) > 1:
            for event in group:
                event["conflicts"].append({
                    "code": "conflicting-event-dates",
                    "severity": "FAIL",
                    "message": f"{event['title']} has conflicting dates across sources: {', '.join(sorted(dates))}.",
                })
        if len(times) > 1 and len(sources) > 1:
            for event in group:
                event["conflicts"].append({
                    "code": "conflicting-event-times",
                    "severity": "FAIL",
                    "message": f"{event['title']} has conflicting times across sources: {', '.join(sorted(times))}.",
                })
    for event in events:
        if event.get("contextOnly"):
            continue
        if not _overlaps_week(event, record):
            event["warnings"].append({
                "code": "outside-selected-week",
                "severity": "WARN",
                "message": "Event falls outside the selected instructional week.",
            })
        if cal:
            start = date.fromisoformat(event["start"])
            end = date.fromisoformat(event["end"])
            day = start
            non_instructional = []
            while day <= end:
                status = calendar_intel.classify_date(cal, day)
                if status != calendar_intel.STATUS_INSTRUCTIONAL and day.weekday() < 5:
                    non_instructional.append(f"{day.isoformat()} {status}")
                day += timedelta(days=1)
            if non_instructional:
                event["warnings"].append({
                    "code": "non-instructional-day",
                    "severity": "WARN",
                    "message": "Event falls on a non-instructional day: " + ", ".join(non_instructional),
                })
        if not event.get("sourceTimestamp"):
            event["warnings"].append({
                "code": "missing-source-timestamp",
                "severity": "WARN",
                "message": "Source timestamp is missing; freshness cannot be proven.",
            })
        else:
            try:
                observed = datetime.fromisoformat(event["sourceTimestamp"])
                age = datetime.now(timezone.utc) - observed
                if age > timedelta(days=VERIFICATION_MAX_AGE_DAYS):
                    event["warnings"].append({
                        "code": "expired-verification",
                        "severity": "WARN",
                        "message": f"Source observation is {age.days} days old.",
                    })
            except ValueError:
                pass
        if not event.get("time") and not event.get("description"):
            event["warnings"].append({
                "code": "missing-event-details",
                "severity": "WARN",
                "message": "Event has no time or detail.",
            })


def _load_approvals() -> dict[str, Any]:
    if not APPROVAL_PATH.exists():
        return {"schemaVersion": 1, "events": {}}
    try:
        data = json.loads(APPROVAL_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("events"), dict):
            raise ValueError("malformed approval store")
        return data
    except (OSError, json.JSONDecodeError, ValueError):
        target = APPROVAL_PATH.with_suffix(f".corrupt-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json")
        try:
            APPROVAL_PATH.replace(target)
        except OSError:
            pass
        return {"schemaVersion": 1, "events": {}}


def _save_approvals(data: dict[str, Any]) -> None:
    _atomic_write(APPROVAL_PATH, data)


def _apply_approval(event: dict[str, Any], approval: dict[str, Any] | None) -> None:
    if not approval:
        return
    event["approval"] = {
        "status": approval.get("status"),
        "at": approval.get("at"),
        "note": approval.get("note"),
        "versionHash": approval.get("versionHash"),
        "sourceFingerprint": approval.get("sourceFingerprint"),
        "resolution": approval.get("resolution"),
    }
    same_version = approval.get("versionHash") == event["versionHash"]
    same_source = approval.get("sourceFingerprint") == event["sourceFingerprint"]
    if not same_version or not same_source:
        event["approval"]["stale"] = True
        event["warnings"].append({
            "code": "approval-stale",
            "severity": "WARN",
            "message": "The event changed after the teacher approved it; re-review is required.",
        })
        event["verification"] = NEEDS_VERIFICATION
        return
    status = approval.get("status")
    if status == "APPROVED":
        event["verification"] = VERIFIED
        event["lastConfirmedAt"] = approval.get("at")
    elif status == "EXCLUDED":
        event["verification"] = NOT_APPLICABLE
    elif status == "CHANGES_REQUESTED":
        event["verification"] = NEEDS_VERIFICATION
        event["requestedCorrection"] = approval.get("note")
    elif status == "REOPENED":
        event["verification"] = NEEDS_VERIFICATION
    if approval.get("resolution"):
        resolution = approval["resolution"]
        event["resolution"] = resolution
        event["effectiveStart"] = resolution.get("start") or event["effectiveStart"]
        event["effectiveEnd"] = resolution.get("end") or event["effectiveEnd"]
        event["effectiveTime"] = resolution.get("time") or event["effectiveTime"]
        event["verification"] = VERIFIED


def _finalise_status(event: dict[str, Any]) -> None:
    approval = event.get("approval") or {}
    if event["conflicts"] and approval.get("status") != "APPROVED":
        event["verification"] = CONFLICT
    elif approval.get("status") == "EXCLUDED":
        event["verification"] = NOT_APPLICABLE
    elif event["warnings"] and event["verification"] == VERIFIED:
        # A verified calendar event may still carry advisory warnings.
        pass


def load_events(record: dict[str, Any], *, outbox_root: Path | None = None) -> dict[str, Any]:
    outbox = Path(outbox_root) if outbox_root else OUTBOX_DEFAULT
    try:
        cal = calendar_intel.load_calendar()
        context = calendar_intel.week_context(cal, record)
    except calendar_intel.CalendarError as exc:
        cal = None
        context = {"error": str(exc), "days": [], "instructionalDays": []}
    calendar_events, calendar_source = _calendar_events(record)
    local_events, local_sources = _local_plan_sources(record, outbox)
    sources = [calendar_source, *local_sources, _canvas_source()]
    events = calendar_events + local_events
    _detect_conflicts(events, record, cal)
    approvals = _load_approvals()
    for event in events:
        _apply_approval(event, approvals["events"].get(event["eventId"]))
        _finalise_status(event)
    events.sort(key=lambda item: (item["start"], item["title"].lower()))
    counts = {status: 0 for status in EVENT_STATUSES}
    for event in events:
        counts[event["verification"]] = counts.get(event["verification"], 0) + 1
    approved = {
        event["eventId"] for event in events
        if (event.get("approval") or {}).get("status") == "APPROVED"
    }
    fail_conflicts = sum(
        1 for event in events if event["eventId"] not in approved
        for conflict in event["conflicts"] if conflict["severity"] == "FAIL"
    )
    warnings = sum(
        1 for event in events if event["eventId"] not in approved
        for warning in event["warnings"] if warning["severity"] == "WARN"
    )
    info = sum(
        1 for event in events for warning in event["warnings"]
        if warning["severity"] == "INFO"
    )
    readiness = (
        "FAIL" if fail_conflicts
        else "WARN" if (warnings or counts.get(NEEDS_VERIFICATION, 0))
        else "PASS"
    )
    return {
        "week": record,
        "calendar": context,
        "calendarSource": calendar_source,
        "sources": sources,
        "events": events,
        "summary": {
            "total": len(events),
            "verified": counts.get(VERIFIED, 0),
            "needsVerification": counts.get(NEEDS_VERIFICATION, 0),
            "conflicts": counts.get(CONFLICT, 0),
            "sourceUnavailable": counts.get(SOURCE_UNAVAILABLE, 0),
            "notApplicable": counts.get(NOT_APPLICABLE, 0),
            "warnings": warnings,
            "info": info,
            "failConflicts": fail_conflicts,
            "unavailableSources": sum(1 for source in sources if source.get("status") == SOURCE_UNAVAILABLE),
            "readiness": readiness,
        },
        "approvalStore": str(APPROVAL_PATH),
    }


def review_event(record: dict[str, Any], event_id: str, action: str, *, note: str = "", resolution: dict[str, Any] | None = None, outbox_root: Path | None = None) -> dict[str, Any]:
    action = str(action or "").strip().lower()
    if action not in {"approve", "exclude", "request-correction", "reopen", "resolve"}:
        raise EventError(f"unknown review action: {action}", code="BAD_REVIEW_ACTION")
    if not re.fullmatch(r"[0-9a-f]{24}", str(event_id or "")):
        raise EventError("event id is invalid", code="BAD_EVENT_ID")
    bundle = load_events(record, outbox_root=outbox_root)
    event = next((item for item in bundle["events"] if item["eventId"] == event_id), None)
    if event is None:
        raise EventError("event not found", code="EVENT_NOT_FOUND", status=404)
    if action == "approve" and event["verification"] == CONFLICT:
        raise EventError("Resolve the conflict before approving this event.", code="CONFLICT_UNRESOLVED", status=409)
    if action == "resolve":
        if not isinstance(resolution, dict):
            raise EventError("resolution is required", code="BAD_RESOLUTION")
        start = str(resolution.get("start") or "").strip()
        end = str(resolution.get("end") or start).strip()
        try:
            date.fromisoformat(start)
            date.fromisoformat(end)
        except ValueError as exc:
            raise EventError("resolution dates must be ISO dates", code="BAD_RESOLUTION") from exc
        if end < start:
            raise EventError("resolution end must not precede start", code="BAD_RESOLUTION")
        resolution = {
            "start": start, "end": end,
            "time": _clean(resolution.get("time") or "", 80),
            "note": _clean(resolution.get("note") or note or "", 240),
        }
    approvals = _load_approvals()
    current = approvals["events"].get(event_id) or {}
    status = {
        "approve": "APPROVED",
        "exclude": "EXCLUDED",
        "request-correction": "CHANGES_REQUESTED",
        "reopen": "REOPENED",
        "resolve": "APPROVED",
    }[action]
    history = list(current.get("history") or [])
    entry = {
        "at": _now(),
        "action": action,
        "status": status,
        "note": _clean(note, 240),
        "versionHash": event["versionHash"],
        "sourceFingerprint": event["sourceFingerprint"],
    }
    if resolution:
        entry["resolution"] = resolution
    history.append(entry)
    targets = [event]
    if action == "resolve":
        # A conflict is surfaced for a title group (for example the school
        # calendar and the local plan disagree about Track Out). Recording the
        # same documented resolution for the group is what makes the decision
        # auditable rather than silently choosing one source.
        targets = [
            item for item in bundle["events"]
            if _normalise_title(item["title"]) == _normalise_title(event["title"])
        ]
    for target in targets:
        target_history = list((approvals["events"].get(target["eventId"]) or {}).get("history") or [])
        target_history.append({
            **entry,
            "versionHash": target["versionHash"],
            "sourceFingerprint": target["sourceFingerprint"],
        })
        approvals["events"][target["eventId"]] = {
            "eventId": target["eventId"],
            "title": target["title"],
            "status": status,
            "at": entry["at"],
            "note": entry["note"],
            "versionHash": target["versionHash"],
            "sourceFingerprint": target["sourceFingerprint"],
            "source": target["source"],
            "resolution": resolution or current.get("resolution"),
            "history": target_history[-50:],
        }
    _save_approvals(approvals)
    return load_events(record, outbox_root=outbox_root)


def command_self_test() -> int:
    anchor = date(2026, 12, 14)
    assert parse_date_label("TUESDAY, DECEMBER 15", anchor) == (date(2026, 12, 15), date(2026, 12, 15))
    assert parse_date_label("DECEMBER 21 – JANUARY 8", anchor) == (date(2026, 12, 21), date(2027, 1, 8))
    assert parse_date_label("NOVEMBER 23–27", anchor) == (date(2026, 11, 23), date(2026, 11, 27))
    print("PASS newsletter studio event self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
