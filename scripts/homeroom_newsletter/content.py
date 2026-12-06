"""Load and validate Homeroom newsletter source content and weekly plans.

Permanent content comes from two owner-approved records:

* ``homeroom-newsletter-content-2026-2027.json`` (behavior, carpool, links, motto)
* ``homeroom-permanent-content-2026-2027.json`` (expectations, routines, emergency)

Weekly inputs come from a plan. Birthday values come only from the private,
owner-approved Class 4-A roster under ``.local/``; plans may not inline names.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from scripts.canvas_llm_rollover import birthdays as bday

from .theme_engine import (
    Theme,
    load_layout_registry,
    load_registry,
    resolve_design,
    resolve_theme,
    validate_design_shape,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CANVAS_CONFIG = REPO_ROOT / "config" / "curriculum" / "canvas"
CANONICAL_PATH = CANVAS_CONFIG / "homeroom-newsletter-content-2026-2027.json"
PERMANENT_PATH = CANVAS_CONFIG / "homeroom-permanent-content-2026-2027.json"
SECTION_REGISTRY_PATH = CANVAS_CONFIG / "homeroom-section-registry-2026-2027.json"

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTHS = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

REQUIRED_PLAN_KEYS = (
    "week", "quarter", "weekNumber", "title", "slug", "dates", "theme",
    "teacherGreeting", "importantDates", "birthdays", "teacherNote",
)


class ContentError(RuntimeError):
    """Raised when source content or a weekly plan is missing/invalid."""


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ContentError(f"{label} unavailable: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ContentError(f"{label} is not valid JSON: {path}") from exc


def load_canonical(path: Path | None = None) -> dict[str, Any]:
    data = _load_json(Path(path) if path else CANONICAL_PATH, "canonical content")
    if not isinstance(data.get("sections"), dict):
        raise ContentError("canonical content has no sections")
    return data


def load_permanent(path: Path | None = None) -> dict[str, Any]:
    data = _load_json(Path(path) if path else PERMANENT_PATH, "permanent content")
    if not isinstance(data.get("sections"), dict):
        raise ContentError("permanent content has no sections")
    return data


def load_section_registry(path: Path | None = None) -> dict[str, Any]:
    data = _load_json(Path(path) if path else SECTION_REGISTRY_PATH, "section registry")
    sections = data.get("sections")
    if not isinstance(sections, list) or not sections:
        raise ContentError("section registry has no sections")
    ids = [s.get("id") for s in sections]
    if len(ids) != len(set(ids)):
        raise ContentError("section registry has duplicate ids")
    return data


def load_plan(path: str | Path) -> dict[str, Any]:
    return _load_json(Path(path), "weekly plan")


def parse_iso(value: Any, field_name: str) -> date:
    if not isinstance(value, str) or not _ISO_RE.match(value):
        raise ContentError(f"{field_name} must be an ISO date (YYYY-MM-DD)")
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ContentError(f"{field_name} is not a real calendar date") from exc


def format_date_range(start: date, end: date) -> str:
    if start.year == end.year and start.month == end.month:
        return f"{_MONTHS[start.month]} {start.day}–{end.day}, {end.year}"
    if start.year == end.year:
        return f"{_MONTHS[start.month]} {start.day} – {_MONTHS[end.month]} {end.day}, {end.year}"
    return (
        f"{_MONTHS[start.month]} {start.day}, {start.year} – "
        f"{_MONTHS[end.month]} {end.day}, {end.year}"
    )


def expected_slug(week: str, start: date, end: date) -> str:
    if start.year == end.year and start.month == end.month:
        return f"{week.lower()}-{_MONTHS[start.month].lower()}-{start.day}-{end.day}-{end.year}"
    return (
        f"{week.lower()}-{_MONTHS[start.month].lower()}-{start.day}-"
        f"{_MONTHS[end.month].lower()}-{end.day}-{end.year}"
    )


def _require(value: Any, name: str) -> Any:
    if value in (None, "", [], {}):
        raise ContentError(f"plan field {name!r} is required")
    return value


def validate_plan(plan: dict[str, Any], *, registry: dict[str, Any], allow_example: bool = False) -> dict[str, Any]:
    """Validate a weekly plan and return normalised date metadata."""
    if not isinstance(plan, dict):
        raise ContentError("plan must be a JSON object")
    for key in REQUIRED_PLAN_KEYS:
        _require(plan.get(key), key)

    if plan.get("exampleOnly") and not allow_example:
        raise ContentError("example plans are documentation only and cannot be generated")

    week = str(plan["week"]).strip().upper()
    if not re.match(r"^Q[1-4]W\d{1,2}$", week):
        raise ContentError(f"week must look like Q2W8, got {week!r}")

    dates = plan["dates"]
    if not isinstance(dates, dict):
        raise ContentError("dates must be an object")
    start = parse_iso(dates.get("start"), "dates.start")
    end = parse_iso(dates.get("end"), "dates.end")
    if end < start:
        raise ContentError("dates.end must not precede dates.start")
    if (end - start).days > 6:
        raise ContentError("a weekly newsletter may not span more than seven days")

    display = dates.get("display")
    computed = format_date_range(start, end)
    if display != computed:
        raise ContentError(
            f"dates.display must match the dates ({computed!r}), got {display!r}"
        )

    if plan["title"] != f"{week} - {computed}":
        raise ContentError(
            f"title must be {week + ' - ' + computed!r}, got {plan['title']!r}"
        )

    slug = str(plan["slug"]).strip()
    if slug != expected_slug(week, start, end):
        raise ContentError(
            f"slug must be {expected_slug(week, start, end)!r}, got {slug!r}"
        )

    theme = plan["theme"]
    if not isinstance(theme, dict) or not theme.get("id"):
        raise ContentError("theme.id is required")
    if theme["id"] not in registry["themes"]:
        raise ContentError(f"unknown theme id: {theme['id']!r}")
    overrides = theme.get("overrides")
    if overrides is not None and not isinstance(overrides, dict):
        raise ContentError("theme.overrides must be an object")
    if theme["id"] == "custom" and not overrides:
        raise ContentError("a custom theme requires theme.overrides")

    layout_registry = load_layout_registry()
    layout_id = plan.get("layout") or layout_registry.get("defaultLayoutId")
    if layout_id not in layout_registry["layouts"]:
        raise ContentError(f"unknown layout id: {layout_id!r}")
    design = plan.get("design")
    if design is not None:
        if not isinstance(design, dict):
            raise ContentError("design must be an object")
        try:
            validate_design_shape(design)
        except Exception as exc:  # ThemeError carries the actionable field
            raise ContentError(str(exc)) from exc

    greeting = plan["teacherGreeting"]
    if not isinstance(greeting, dict) or not greeting.get("salutation"):
        raise ContentError("teacherGreeting.salutation is required")
    paragraphs = greeting.get("paragraphs")
    if not isinstance(paragraphs, list) or not paragraphs or not all(
        isinstance(p, str) and p.strip() for p in paragraphs
    ):
        raise ContentError("teacherGreeting.paragraphs must be a non-empty string list")

    note = plan["teacherNote"]
    if not isinstance(note, dict) or not note.get("title"):
        raise ContentError("teacherNote.title is required")
    note_paragraphs = note.get("paragraphs")
    if not isinstance(note_paragraphs, list) or not note_paragraphs:
        raise ContentError("teacherNote.paragraphs must be a non-empty string list")

    dates_list = plan["importantDates"]
    if not isinstance(dates_list, list) or not dates_list:
        raise ContentError("importantDates must be a non-empty list")
    for index, item in enumerate(dates_list):
        if not isinstance(item, dict):
            raise ContentError(f"importantDates[{index}] must be an object")
        if not item.get("event") or not item.get("dateLabel"):
            raise ContentError(f"importantDates[{index}] needs dateLabel and event")

    birthday_plan = plan["birthdays"]
    if not isinstance(birthday_plan, dict):
        raise ContentError("birthdays must be an object")
    if birthday_plan.get("source") != "private-roster":
        raise ContentError(
            "birthdays.source must be 'private-roster'; inline student data is never allowed"
        )
    if "entries" in birthday_plan:
        raise ContentError("birthdays.entries is forbidden; use the private roster")

    highlight = plan.get("sectionsToHighlight") or []
    if not isinstance(highlight, list) or not all(isinstance(h, str) for h in highlight):
        raise ContentError("sectionsToHighlight must be a list of section ids")

    return {
        "week": week,
        "start": start,
        "end": end,
        "month": start.month,
        "display": computed,
        "title": plan["title"],
        "slug": slug,
    }


def build_birthday_model(
    plan: dict[str, Any],
    meta: dict[str, Any],
    *,
    roster: list[bday.Birthday] | None = None,
) -> dict[str, Any]:
    """Resolve birthdays from the private roster only; never inline values."""
    if plan["birthdays"].get("include") is False:
        return {"entries": [], "shoutout": "", "monthLabel": ""}
    if roster is None:
        try:
            roster = bday.load_roster()
        except bday.BirthdayRosterError as exc:
            raise ContentError(f"private birthday roster unavailable: {exc}") from exc

    groups = bday.monthly_birthdays(meta["start"], meta["end"], roster=roster)
    entries: list[dict[str, Any]] = []
    for month, items in groups:
        for item in items:
            # Month list year: the week's start year, plus one when the listed
            # month is earlier in the calendar than the start month (e.g. a
            # December 28 – January 1 week lists January in the next year).
            year = meta["start"].year + (1 if item.month < meta["start"].month else 0)
            try:
                occurrence = date(year, item.month, item.day)
            except ValueError:
                occurrence = None  # Feb 29 in a non-leap year
            entries.append(
                {
                    "name": item.name,
                    "monthLabel": bday.month_label(month),
                    "day": item.day,
                    "dateLabel": f"{bday.month_label(month)} {item.day}",
                    "weekdayLabel": occurrence.strftime("%A") if occurrence else "",
                    "isWeekend": bool(occurrence and occurrence.weekday() >= 5),
                }
            )
    shoutout = bday.weekly_shoutout(meta["start"], meta["end"], roster=roster)
    month_names = ", ".join(bday.month_label(m) for m, _ in groups)
    return {"entries": entries, "shoutout": shoutout, "monthLabel": month_names}


def build_model(
    plan: dict[str, Any],
    *,
    canonical: dict[str, Any] | None = None,
    permanent: dict[str, Any] | None = None,
    registry: dict[str, Any] | None = None,
    section_registry: dict[str, Any] | None = None,
    roster: list[bday.Birthday] | None = None,
) -> dict[str, Any]:
    canonical = canonical or load_canonical()
    permanent = permanent or load_permanent()
    registry = registry or load_registry()
    section_registry = section_registry or load_section_registry()

    meta = validate_plan(plan, registry=registry)
    theme: Theme = resolve_theme(
        registry,
        month=meta["month"],
        override_id=plan["theme"].get("id"),
        overrides=plan["theme"].get("overrides"),
    )
    layout_registry = load_layout_registry()
    design = resolve_design(
        layout_registry,
        layout_id=plan.get("layout"),
        theme_design=theme.design,
        overrides=plan.get("design"),
    )
    cs = canonical["sections"]
    ps = permanent["sections"]

    # All school/family URLs stay in the single approved canonical link record.
    canonical_links = {link["label"]: link["url"] for link in cs["familyQuickLinks"]["links"]}
    snacks = json.loads(json.dumps(ps["snacksAndLunch"]))
    snacks["lunchbox"]["linkUrl"] = canonical_links["My Hot Lunchbox"]
    canvas_comm = json.loads(json.dumps(ps["canvasCommunication"]))
    canvas_comm["buttonUrl"] = canonical_links["Canvas"]

    # Time-sensitive holiday/track-out details belong to the weekly plan, not to
    # permanent content. Permanent content supplies a safe generic fallback.
    holiday = json.loads(json.dumps(ps["holidayTrackOut"]))
    if isinstance(plan.get("holidayTrackOut"), dict):
        holiday.update(plan["holidayTrackOut"])

    behavior = dict(cs["behaviorTracker"])
    stale_intro = "Beginning Monday, October 12, we are adding a new behavior tracker to the back of each student's stamp sheet."
    current_intro = "Earlier this quarter, we added a new behavior tracker to the back of each student's stamp sheet."
    if stale_intro in behavior["body"]:
        behavior["body"] = behavior["body"].replace(stale_intro, current_intro)
        behavior["policyDateAdapted"] = True
    behavior.setdefault("policyDateAdapted", False)

    birthdays = build_birthday_model(plan, meta, roster=roster)

    model = {
        "meta": meta,
        "theme": theme,
        "design": design,
        "layout": design["layoutId"],
        "sectionRegistry": section_registry,
        "hero": {
            "eyebrow": f"CLASS 4A · {meta['week']}",
            "title": "4th Grade Happenings",
            "tagline": "Class 4A: Level Up Together.",
            "yearBadge": "2026–2027",
            "weekBadge": f"{meta['display']}",
            "badge": "LEVEL UP TOGETHER ⚡",
        },
        "greeting": plan["teacherGreeting"],
        "importantDates": plan["importantDates"],
        "motto": {
            "title": cs["classMotto"]["title"],
            "motto": cs["classMotto"]["motto"],
            "description": cs["classMotto"]["description"],
        },
        "birthdays": birthdays,
        "expectations": ps["classroomExpectations"],
        "behaviorTracker": behavior,
        "waterBottles": cs["waterBottlesAndDrinks"],
        "routines": ps["generalRoutines"],
        "attendance": ps["attendanceMatters"],
        "morningReadiness": ps["morningReadiness"],
        "readingAtHome": ps["readingAtHome"],
        "snacksAndLunch": snacks,
        "carpool": cs["carpool"],
        "holidayTrackOut": holiday,
        "scienceHistoryNotes": cs["scienceAndHistoryNotes"],
        "emergency": ps["emergencyCommunication"],
        "canvas": canvas_comm,
        "quickLinks": cs["familyQuickLinks"],
        "contact": cs["contactGuidance"],
        "teacherNote": plan["teacherNote"],
        "footer": ps["footer"],
        "highlightSections": plan.get("sectionsToHighlight") or [],
        "verification": plan.get("verification") or [],
        "sourceNotes": plan.get("sourceNotes") or [],
        "plan": plan,
    }
    return model


def describe_gaps(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Return required sections with no renderable content (never silently drop)."""
    registry = model["sectionRegistry"]
    gaps: list[dict[str, Any]] = []
    content_map = {
        "teacher-greeting": model["greeting"].get("paragraphs"),
        "important-dates": model["importantDates"],
        "class-motto": model["motto"].get("motto"),
        "building-strong-habits": model["expectations"].get("expectations"),
        "behavior-tracker": model["behaviorTracker"].get("rules"),
        "water-bottles-drinks": model["waterBottles"].get("body"),
        "classroom-routines": model["routines"].get("items"),
        "carpool": model["carpool"].get("rules"),
        "attendance": model["attendance"].get("body"),
        "holiday-track-out": model["holidayTrackOut"].get("items"),
        "science-history-notes": model["scienceHistoryNotes"].get("body"),
        "emergency-alerts": model["emergency"].get("paragraphs"),
        "canvas-communication": model["canvas"].get("capabilities"),
        "family-quick-links": model["quickLinks"].get("links"),
        "contact-guidance": model["contact"].get("body"),
        "teacher-note": model["teacherNote"].get("paragraphs"),
    }
    for section in registry["sections"]:
        if section["id"] == "hero-banner":
            continue
        if section["id"] == "birthdays":
            if section["requirement"] == "required" and not model["birthdays"]["entries"]:
                gaps.append({"id": section["id"], "reason": "required but empty"})
            continue
        if section["requirement"] != "required":
            continue
        if not content_map.get(section["id"]):
            gaps.append({"id": section["id"], "reason": "required but empty"})
    return gaps


def command_self_test() -> int:
    canonical = load_canonical()
    permanent = load_permanent()
    section_registry = load_section_registry()
    assert len(canonical["sections"]["familyQuickLinks"]["links"]) == 11
    assert len(section_registry["sections"]) >= 18
    assert format_date_range(date(2026, 12, 7), date(2026, 12, 11)) == "December 7–11, 2026"
    assert expected_slug("Q2W8", date(2026, 12, 7), date(2026, 12, 11)) == "q2w8-december-7-11-2026"
    print("PASS homeroom content self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
