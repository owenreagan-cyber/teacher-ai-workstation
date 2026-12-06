"""Canonical school-calendar intelligence for Newsletter Studio 3.0 (NS3-C).

The authoritative calendar remains the owner-approved markdown contract:

    docs/programs/canvas-llm/canonical-context-pack/school-calendar-2026-27.md

This module parses its track-in/track-out and closure tables deterministically.
It does not create a second calendar standard and never classifies a date from
gaps alone when the source is missing.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CALENDAR_DOC = (
    REPO_ROOT / "docs" / "programs" / "canvas-llm" / "canonical-context-pack"
    / "school-calendar-2026-27.md"
)
WEEKS_PATH = REPO_ROOT / "config" / "curriculum" / "canvas" / "instructional-weeks-2026-2027.json"
THEME_REGISTRY_PATH = (
    REPO_ROOT / "config" / "curriculum" / "canvas" / "themes"
    / "homeroom-theme-registry-2026-2027.json"
)

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}
MONTHS.update({name[:3]: number for name, number in list(MONTHS.items())})
MONTHS["sept"] = 9

STATUS_INSTRUCTIONAL = "CONFIRMED_INSTRUCTIONAL"
STATUS_HOLIDAY = "CONFIRMED_HOLIDAY"
STATUS_NO_SCHOOL = "CONFIRMED_NO_SCHOOL"
STATUS_TEACHER_WORKDAY = "CONFIRMED_TEACHER_WORKDAY"
STATUS_UNEXPECTED_CLOSURE = "UNEXPECTED_CLOSURE"
STATUS_TRACK_OUT = "TRACK_OUT"
STATUS_SUMMER = "SUMMER_BREAK"
STATUS_UNCONFIRMED = "OWNER_CONFIRMATION_REQUIRED"
STATUS_WEEKEND = "NON_INSTRUCTIONAL_WEEKEND"

_SINGLE_RE = re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),\s*(\d{4})")
_RANGE_RE = re.compile(
    r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,\s*(\d{4}))?\s*[–-]\s*"
    r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),\s*(\d{4})"
)


class CalendarError(RuntimeError):
    """The canonical calendar source is missing or unreadable."""


def _month(name: str) -> int | None:
    return MONTHS.get(name.lower().rstrip("."))


def parse_date_range(text: str) -> tuple[date, date]:
    text = " ".join(str(text or "").split())
    match = _RANGE_RE.search(text)
    if match:
        start_month = _month(match.group(1))
        end_month = _month(match.group(4))
        if start_month and end_month:
            end = date(int(match.group(6)), end_month, int(match.group(5)))
            start_year = int(match.group(3)) if match.group(3) else end.year
            if not match.group(3) and start_month > end_month:
                start_year -= 1
            start = date(start_year, start_month, int(match.group(2)))
            if start <= end:
                return start, end
    single = _SINGLE_RE.search(text)
    if single:
        month = _month(single.group(1))
        if month:
            day = date(int(single.group(3)), month, int(single.group(2)))
            return day, day
    raise CalendarError(f"calendar date is not parseable: {text!r}")


def _table_rows(markdown: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not cells or all(set(cell) <= set("-: ") for cell in cells):
            continue
        if cells[0].lower() == "date range" or cells[0].lower() == "date or range":
            continue
        rows.append(cells)
    return rows


def load_calendar(path: Path | None = None) -> dict[str, Any]:
    source = Path(path) if path else CALENDAR_DOC
    try:
        markdown = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise CalendarError(f"canonical school calendar unavailable: {source}") from exc
    periods: list[dict[str, Any]] = []
    closures: list[dict[str, Any]] = []
    for cells in _table_rows(markdown):
        if len(cells) < 2:
            continue
        first, second = cells[0], cells[1]
        classification = second.split("—", 1)[0].strip()
        label = second.split("—", 1)[1].strip() if "—" in second else second.strip()
        if classification not in {
            "TRACK IN", "TRACK OUT", "SUMMER BREAK", "NEXT SCHOOL YEAR",
            STATUS_HOLIDAY, STATUS_NO_SCHOOL, STATUS_TEACHER_WORKDAY,
            STATUS_UNEXPECTED_CLOSURE,
        }:
            continue
        try:
            start, end = parse_date_range(first)
        except CalendarError:
            continue
        record = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "classification": classification,
            "label": label,
            "source": "canonical-school-calendar",
        }
        if classification in {"TRACK IN", "TRACK OUT", "SUMMER BREAK", "NEXT SCHOOL YEAR"}:
            periods.append(record)
        else:
            closures.append(record)
    if not periods:
        raise CalendarError("canonical school calendar has no track periods")
    fingerprint = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    modified = datetime.fromtimestamp(source.stat().st_mtime, tz=timezone.utc).isoformat()
    return {
        "schoolYear": "2026-2027",
        "source": "canonical-school-calendar",
        "sourcePath": str(source),
        "sourceTimestamp": modified,
        "sourceFingerprint": fingerprint,
        "periods": periods,
        "closures": closures,
    }


def _contains(record: dict[str, Any], day: date) -> bool:
    return date.fromisoformat(record["start"]) <= day <= date.fromisoformat(record["end"])


def classify_date(calendar: dict[str, Any], day: date) -> str:
    if day.weekday() >= 5:
        return STATUS_WEEKEND
    for closure in calendar["closures"]:
        if _contains(closure, day):
            label = str(closure.get("label") or "").lower()
            if "track out" in label or "track-out" in label:
                return STATUS_TRACK_OUT
            if "summer" in label:
                return STATUS_SUMMER
            return closure["classification"]
    for period in calendar["periods"]:
        if not _contains(period, day):
            continue
        if period["classification"] == "TRACK IN":
            return STATUS_INSTRUCTIONAL
        if period["classification"] == "TRACK OUT":
            return STATUS_TRACK_OUT
        if period["classification"] == "SUMMER BREAK":
            return STATUS_SUMMER
        if period["classification"] == "NEXT SCHOOL YEAR":
            return STATUS_UNCONFIRMED
    return STATUS_UNCONFIRMED


def _instructional(calendar: dict[str, Any], day: date) -> bool:
    return classify_date(calendar, day) == STATUS_INSTRUCTIONAL


def week_context(calendar: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    start = date.fromisoformat(record["start"])
    end = date.fromisoformat(record["end"])
    days = []
    current = start
    while current <= end:
        status = classify_date(calendar, current)
        days.append({
            "date": current.isoformat(),
            "weekday": current.strftime("%A"),
            "status": status,
            "instructional": status == STATUS_INSTRUCTIONAL,
        })
        current += timedelta(days=1)
    instructional = [item for item in days if item["instructional"]]
    closures = [
        closure for closure in calendar["closures"]
        if date.fromisoformat(closure["start"]) <= end and date.fromisoformat(closure["end"]) >= start
    ]
    track_periods = [
        period for period in calendar["periods"]
        if date.fromisoformat(period["start"]) <= end and date.fromisoformat(period["end"]) >= start
    ]
    previous_day = start - timedelta(days=1)
    for _ in range(60):
        if _instructional(calendar, previous_day):
            break
        previous_day -= timedelta(days=1)
    next_day = end + timedelta(days=1)
    for _ in range(60):
        if _instructional(calendar, next_day):
            break
        next_day += timedelta(days=1)
    return {
        "days": days,
        "instructionalDays": [item["date"] for item in instructional],
        "nonInstructionalDays": [item["date"] for item in days if not item["instructional"]],
        "closures": closures,
        "periods": track_periods,
        "trackOut": any(period["classification"] == "TRACK OUT" for period in track_periods),
        "previousInstructionalDay": previous_day.isoformat(),
        "nextInstructionalDay": next_day.isoformat(),
        "source": "canonical-school-calendar",
        "sourceFingerprint": calendar["sourceFingerprint"],
        "sourceTimestamp": calendar["sourceTimestamp"],
    }


def load_instructional_weeks(path: Path | None = None) -> list[dict[str, Any]]:
    from scripts.instructional_weeks import load_weeks, week_range
    weeks = []
    for item in load_weeks(path or WEEKS_PATH):
        bounds = week_range(item)
        if not bounds:
            continue
        weeks.append({
            "code": item["code"],
            "quarter": int(item["quarter"]),
            "week": int(item["week"]),
            "start": bounds[0].isoformat(),
            "end": bounds[1].isoformat(),
            "startMonth": bounds[0].month,
        })
    weeks.sort(key=lambda item: (item["quarter"], item["week"]))
    return weeks


def previous_week(record: dict[str, Any], weeks: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    weeks = weeks or load_instructional_weeks()
    codes = [item["code"] for item in weeks]
    if record["code"] not in codes:
        return None
    index = codes.index(record["code"])
    return weeks[index - 1] if index > 0 else None


def monthly_theme(record: dict[str, Any]) -> str:
    try:
        registry = json.loads(THEME_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "classic-school"
    return (registry.get("monthlyDefault") or {}).get(str(record["startMonth"])) or "classic-school"


def source_status(path: Path | None = None) -> dict[str, Any]:
    source = Path(path) if path else CALENDAR_DOC
    if not source.exists():
        return {"status": "SOURCE_UNAVAILABLE", "source": "canonical-school-calendar", "detail": str(source)}
    try:
        calendar = load_calendar(source)
    except CalendarError as exc:
        return {"status": "SOURCE_UNAVAILABLE", "source": "canonical-school-calendar", "detail": str(exc)}
    return {
        "status": "AVAILABLE",
        "source": "canonical-school-calendar",
        "sourcePath": calendar["sourcePath"],
        "sourceTimestamp": calendar["sourceTimestamp"],
        "sourceFingerprint": calendar["sourceFingerprint"],
    }


def command_self_test() -> int:
    calendar = load_calendar()
    assert calendar["schoolYear"] == "2026-2027"
    assert len(calendar["periods"]) >= 4
    assert classify_date(calendar, date(2026, 12, 15)) == STATUS_INSTRUCTIONAL
    assert classify_date(calendar, date(2026, 12, 21)) == STATUS_TRACK_OUT
    assert classify_date(calendar, date(2026, 11, 25)) == STATUS_NO_SCHOOL
    assert classify_date(calendar, date(2026, 9, 7)) == STATUS_HOLIDAY
    context = week_context(calendar, {"code": "Q2W9", "start": "2026-12-14", "end": "2026-12-18"})
    assert len(context["instructionalDays"]) == 5, context
    assert context["previousInstructionalDay"] == "2026-12-11"
    assert context["nextInstructionalDay"] == "2027-01-11"
    print("PASS newsletter studio calendar self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
