"""Smart weekly preparation for Newsletter Studio 3.0 (NS3-C).

Builds an editable proposal from authorized local sources without silently
replacing teacher-authored work. The caller decides merge/replace after seeing
the comparison.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import date, timedelta
from typing import Any

from scripts.newsletter_studio import calendar as calendar_intel
from scripts.newsletter_studio import events as event_intel

MONTHS = (
    "", "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE",
    "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER",
)


def _populated(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(_populated(item) for item in value)
    if isinstance(value, dict):
        return any(_populated(item) for key, item in value.items() if key not in {"source", "include"})
    return True


def _date_label(start: date, end: date) -> str:
    if start == end:
        return f"{start.strftime('%A').upper()}, {MONTHS[start.month]} {start.day}"
    if start.month == end.month:
        return f"{MONTHS[start.month]} {start.day}–{end.day}"
    return f"{MONTHS[start.month]} {start.day} – {MONTHS[end.month]} {end.day}"


def _event_date(event: dict[str, Any]) -> dict[str, Any]:
    start = date.fromisoformat(event.get("effectiveStart") or event["start"])
    end = date.fromisoformat(event.get("effectiveEnd") or event["end"])
    return {
        "dateLabel": _date_label(start, end),
        "event": event["title"],
        "time": event.get("effectiveTime") or event.get("time") or "",
        "note": event.get("description") or "",
        "highlight": bool(event.get("time")),
        "wide": start != end,
        "verificationRequired": event["verification"] != event_intel.VERIFIED,
    }


def _preferred_plan(source_plans: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not source_plans:
        return None
    return sorted(
        source_plans,
        key=lambda item: (
            event_intel.SOURCE_AUTHORITY.get(item.get("source"), 99),
            0 if item.get("source") == event_intel.SOURCE_LOCAL_CANDIDATE else 1,
            str(item.get("path")),
        ),
    )[0]


def _verification_items(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for event in bundle["events"]:
        if event.get("contextOnly"):
            continue
        items.append({
            "id": event["eventId"],
            "item": event["title"],
            "detail": f"{event['effectiveStart']} {event.get('effectiveTime') or ''}".strip(),
            "status": event["verification"],
            "source": event["source"],
            "versionHash": event["versionHash"],
            "sourceFingerprint": event["sourceFingerprint"],
        })
    return items


def _missing(plan: dict[str, Any]) -> list[str]:
    missing = []
    if not _populated((plan.get("teacherGreeting") or {}).get("paragraphs")):
        missing.append("teacher introduction")
    if not plan.get("importantDates"):
        missing.append("important dates")
    if not _populated((plan.get("teacherNote") or {}).get("paragraphs")):
        missing.append("personal closing")
    return missing


def build_proposal(
    record: dict[str, Any],
    *,
    existing: dict[str, Any] | None,
    has_stored_draft: bool,
    bundle: dict[str, Any],
    source_plans: list[dict[str, Any]],
    previous_theme: dict[str, Any] | None,
    monthly_theme: str,
) -> dict[str, Any]:
    preferred = _preferred_plan(source_plans)
    imported_greeting = copy.deepcopy((preferred or {}).get("plan", {}).get("teacherGreeting") or {})
    imported_note = copy.deepcopy((preferred or {}).get("plan", {}).get("teacherNote") or {})
    imported_holiday = copy.deepcopy((preferred or {}).get("plan", {}).get("holidayTrackOut") or {})
    base = copy.deepcopy(existing or {})
    week_start = date.fromisoformat(record["start"])
    week_end = date.fromisoformat(record["end"])
    imported_events = [
        event for event in bundle["events"]
        if not event.get("contextOnly")
        and event["verification"] != event_intel.NOT_APPLICABLE
        and date.fromisoformat(event.get("effectiveStart") or event["start"]) <= week_end + timedelta(days=45)
        and date.fromisoformat(event.get("effectiveEnd") or event["end"]) >= week_start - timedelta(days=7)
    ]
    imported_dates = [_event_date(event) for event in imported_events]

    theme_suggestion: dict[str, Any]
    if not has_stored_draft or not ((base.get("theme") or {}).get("id")):
        if previous_theme and previous_theme.get("id"):
            theme_suggestion = {**previous_theme, "source": "last-week", "available": True}
        else:
            theme_suggestion = {"id": monthly_theme, "source": "monthly-default", "available": True}
    else:
        theme_suggestion = {
            "id": (base.get("theme") or {}).get("id"),
            "source": "current-draft",
            "available": True,
        }
    theme_options = []
    if previous_theme and previous_theme.get("id"):
        theme_options.append({**previous_theme, "source": "last-week", "label": f"Last week: {previous_theme.get('id')}"})
    theme_options.append({"id": monthly_theme, "source": "monthly-default", "label": f"Monthly default: {monthly_theme}"})
    if has_stored_draft and (base.get("theme") or {}).get("id"):
        theme_options.append({"id": base["theme"].get("id"), "source": "current-draft", "label": "Current draft theme"})

    proposed = copy.deepcopy(base)
    proposed.setdefault("theme", {"id": monthly_theme, "mode": "monthly-default", "overrides": None})
    proposed.setdefault("layout", "classic-editorial")
    proposed.setdefault("design", {})
    if not has_stored_draft or not _populated((proposed.get("teacherGreeting") or {}).get("paragraphs")):
        proposed["teacherGreeting"] = {
            "salutation": ((proposed.get("teacherGreeting") or {}).get("salutation") or imported_greeting.get("salutation") or "Hound Families,"),
            "paragraphs": imported_greeting.get("paragraphs") or [],
        }
    if not has_stored_draft or not _populated((proposed.get("teacherNote") or {}).get("paragraphs")):
        proposed["teacherNote"] = {
            "title": ((proposed.get("teacherNote") or {}).get("title") or imported_note.get("title") or "A Note from Mr. Reagan"),
            "salutation": ((proposed.get("teacherNote") or {}).get("salutation") or imported_note.get("salutation") or "Hound Families,"),
            "paragraphs": imported_note.get("paragraphs") or [],
        }
    if not has_stored_draft or not proposed.get("importantDates"):
        proposed["importantDates"] = imported_dates
    if not has_stored_draft or not _populated(proposed.get("holidayTrackOut")):
        proposed["holidayTrackOut"] = imported_holiday or {"lead": "", "items": [], "closing": ""}
    if not has_stored_draft:
        proposed["theme"] = {
            "id": theme_suggestion["id"],
            "mode": theme_suggestion.get("mode") or "weekly-override",
            "overrides": copy.deepcopy(theme_suggestion.get("overrides")),
        }
    proposed["verification"] = _verification_items(bundle)
    proposed["preparation"] = {
        "generatedAt": _now_iso(),
        "sourceIds": sorted({source["id"] for source in bundle["sources"] if source.get("status") == "AVAILABLE"}),
        "calendarFingerprint": (bundle.get("calendar") or {}).get("sourceFingerprint"),
        "eventSummary": bundle["summary"],
        "themeSuggestion": theme_suggestion,
        "missing": _missing(proposed),
        "decision": None,
    }

    imported_values = {
        "teacherGreeting": imported_greeting,
        "importantDates": imported_dates,
        "holidayTrackOut": imported_holiday,
        "teacherNote": imported_note,
    }
    comparisons = []
    for key, label in (
        ("teacherGreeting", "Teacher introduction"),
        ("importantDates", "Important dates"),
        ("holidayTrackOut", "Holiday & track-out"),
        ("teacherNote", "Personal closing"),
    ):
        current = base.get(key)
        imported = imported_values.get(key)
        current_populated = _populated(current)
        imported_populated = _populated(imported)
        comparisons.append({
            "field": key,
            "label": label,
            "currentPopulated": current_populated,
            "changed": current != proposed.get(key),
            "wouldReplace": bool(current_populated and imported_populated and current != imported),
            "current": current,
            "proposed": imported,
            "merged": proposed.get(key),
        })
    comparisons.append({
        "field": "theme",
        "label": "Weekly theme",
        "currentPopulated": bool((base.get("theme") or {}).get("id")),
        "changed": (base.get("theme") or {}).get("id") != proposed["theme"].get("id"),
        "wouldReplace": bool(has_stored_draft and (base.get("theme") or {}).get("id") and (base.get("theme") or {}).get("id") != proposed["theme"].get("id")),
        "current": base.get("theme"),
        "proposed": proposed.get("theme"),
        "suggestion": theme_suggestion,
    })
    return {
        "week": record,
        "hasStoredDraft": has_stored_draft,
        "sources": bundle["sources"],
        "calendar": bundle["calendar"],
        "events": bundle["events"],
        "eventSummary": bundle["summary"],
        "proposed": proposed,
        "imported": {
            "teacherGreeting": imported_greeting,
            "teacherNote": imported_note,
            "importantDates": imported_dates,
            "holidayTrackOut": imported_holiday,
            "theme": {
                "id": theme_suggestion["id"],
                "mode": theme_suggestion.get("mode") or "weekly-override",
                "overrides": copy.deepcopy(theme_suggestion.get("overrides")),
            },
        },
        "comparison": comparisons,
        "replaceRequired": any(item["wouldReplace"] for item in comparisons),
        "themeSuggestion": theme_suggestion,
        "themeOptions": theme_options,
        "missing": _missing(proposed),
        "sourcePlan": {
            "source": (preferred or {}).get("source"),
            "path": str((preferred or {}).get("path") or ""),
            "verification": (preferred or {}).get("verification"),
        },
        "readiness": bundle["summary"]["readiness"],
    }


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def fingerprint_proposal(proposal: dict[str, Any]) -> str:
    payload = {
        "week": proposal["week"]["code"],
        "proposed": proposal["proposed"],
        "sources": [source.get("id") for source in proposal.get("sources", [])],
        "calendar": (proposal.get("calendar") or {}).get("sourceFingerprint"),
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def command_self_test() -> int:
    assert _date_label(date(2026, 12, 15), date(2026, 12, 15)) == "TUESDAY, DECEMBER 15"
    assert _date_label(date(2026, 12, 21), date(2027, 1, 8)) == "DECEMBER 21 – JANUARY 8"
    assert not _populated(["", " "])
    assert _populated(["hello"])
    print("PASS newsletter studio preparation self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
