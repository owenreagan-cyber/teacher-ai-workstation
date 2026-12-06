"""Newsletter Studio 3.0 — backend service (NS3-A).

One source of truth for the studio UI: weeks, drafts, preview, validation and
local candidate export. Everything reuses the existing newsletter engine
(`scripts.homeroom_newsletter`); this module adds no second renderer.

No Canvas transport, no network, no credentials.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.canvas_llm_rollover import birthdays as birthday_roster
from scripts.homeroom_newsletter import cli as newsletter_cli
from scripts.homeroom_newsletter import content, content_integrity, render, theme_engine, validate
from scripts.instructional_weeks import load_weeks, week_range
from scripts.newsletter_studio import calendar as calendar_intel
from scripts.newsletter_studio import events as event_intel
from scripts.newsletter_studio import integrity
from scripts.newsletter_studio import prepare as prepare_intel
from scripts.newsletter_studio import print_edition
from scripts.newsletter_studio import themes as theme_store
from scripts.newsletter_studio.publishing import announcements as pub_announcements
from scripts.newsletter_studio.publishing import approvals as pub_approvals
from scripts.newsletter_studio.publishing import models as pub_models
from scripts.newsletter_studio.publishing import preflight as pub_preflight
from scripts.newsletter_studio.publishing import release as pub_release
from scripts.newsletter_studio.publishing import scopes as pub_scopes
from scripts.newsletter_studio.publishing import targets as pub_targets

REPO_ROOT = Path(__file__).resolve().parents[2]
STUDIO_HOME = Path(os.environ.get("NEWSLETTER_STUDIO_HOME") or (REPO_ROOT / ".local" / "newsletter-studio"))
OUTBOX_ROOT = Path(os.environ.get("NEWSLETTER_STUDIO_OUTBOX") or (REPO_ROOT / ".local" / "canvas" / "outbox"))
EXPORT_ROOT = Path(os.environ.get("NEWSLETTER_STUDIO_EXPORT_ROOT") or OUTBOX_ROOT)
DRAFT_ROOT = STUDIO_HOME / "drafts"
PLAN_ROOT = STUDIO_HOME / "plans"
THEME_ROOT = STUDIO_HOME / "themes"
THEME_STORE_PATH = THEME_ROOT / "custom-themes.json"
QA_REPORT_PATH = STUDIO_HOME / "qa" / "ns3b" / "design-qa.json"
BASELINE_WEEKS = {"Q2W8"}
MAX_TEXT = 1600
MAX_DATES = 14
STATUSES = ("DRAFT", "NEEDS VERIFICATION", "VALIDATED LOCAL", "READY FOR APPROVAL", "LIVE VERIFIED")

MONTHS = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


class StudioError(ValueError):
    """A request the studio refuses (bad week, protected week, invalid draft)."""

    def __init__(self, message: str, *, code: str = "STUDIO_ERROR", status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


# --------------------------------------------------------------------------- weeks


def _week_record(week: dict[str, Any]) -> dict[str, Any] | None:
    bounds = week_range(week)
    if not bounds:
        return None
    start, end = bounds
    code = str(week.get("code"))
    return {
        "code": code,
        "quarter": int(week["quarter"]),
        "week": int(week["week"]),
        "title": f"{code} - {MONTHS[start.month]} {start.day}–{end.day}, {start.year}",
        "display": f"{MONTHS[start.month]} {start.day}–{end.day}, {start.year}",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "startMonth": start.month,
    }


def list_weeks() -> list[dict[str, Any]]:
    records = [record for record in (_week_record(week) for week in load_weeks()) if record]
    records.sort(key=lambda item: (item["quarter"], item["week"]))
    return records


def find_week(code: str | None) -> dict[str, Any]:
    wanted = _clean_week(code)
    for record in list_weeks():
        if record["code"] == wanted:
            return record
    raise StudioError(f"unknown instructional week: {code}", code="UNKNOWN_WEEK", status=404)


def _clean_week(code: str | None) -> str:
    text = str(code or "").strip().upper()
    if not re.fullmatch(r"Q[1-4]W\d{1,2}", text):
        raise StudioError("week must look like Q2W9", code="BAD_WEEK")
    return text


# --------------------------------------------------------------------------- draft IO


def _draft_path(code: str) -> Path:
    return DRAFT_ROOT / f"{code.lower()}.json"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plan_from_week(record: dict[str, Any]) -> dict[str, Any]:
    """Skeleton weekly plan with safe placeholders (no invented facts)."""
    return {
        "schemaVersion": 1,
        "status": "DRAFT",
        "week": record["code"],
        "quarter": f"Q{record['quarter']}",
        "weekNumber": record["week"],
        "title": record["title"],
        "slug": f"{record['code'].lower()}-{record['display'].lower().replace('–', '-').replace(',', '').replace(' ', '-')}",
        "dates": {"start": record["start"], "end": record["end"], "display": record["display"]},
        "theme": {"id": "christmas-evergreen", "mode": "weekly-override", "overrides": None},
        "layout": "classic-editorial",
        "design": {},
        "teacherGreeting": {
            "salutation": "Hound Families,",
            "paragraphs": [""],
        },
        "importantDates": [],
        "birthdays": {"source": "private-roster", "include": True},
        "teacherNote": {
            "title": "A Note from Mr. Reagan",
            "salutation": "Hound Families,",
            "paragraphs": [""],
        },
        "sectionsToHighlight": ["important-dates"],
        "holidayTrackOut": {"lead": "", "items": [], "closing": ""},
        "verification": [],
        "sourceNotes": ["Started in Newsletter Studio 3.0"],
    }


def _with_design_defaults(plan: dict[str, Any]) -> dict[str, Any]:
    """Give the UI a complete presentation selection without mutating storage."""
    result = copy.deepcopy(plan)
    result.setdefault("layout", "classic-editorial")
    if not isinstance(result.get("design"), dict):
        result["design"] = {}
    if not isinstance(result.get("theme"), dict):
        result["theme"] = {"id": "classic-school", "mode": "weekly-override", "overrides": None}
    return result


def _seed_plan(record: dict[str, Any]) -> dict[str, Any] | None:
    """Existing approved content for this week, if any. Never invented."""
    code = record["code"]
    candidates = []
    if code == "Q2W8":
        candidates.append(OUTBOX_ROOT / "q2w8" / "premium-candidate-gold" / "weekly-plan.json")
    if code == "Q2W9":
        candidates.append(OUTBOX_ROOT / "q2w9" / "premium-candidate-gold" / "weekly-plan.json")
        candidates.append(OUTBOX_ROOT / "q2w9" / "plans" / "q2w9-plan.json")
    example = REPO_ROOT / "config" / "curriculum" / "canvas" / "examples" / "homeroom-weekly-plan-q2w9-example.json"
    if code == "Q2W9" and example.exists():
        candidates.append(example)
    for path in candidates:
        if not path.exists():
            continue
        try:
            plan = _read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if str(plan.get("week")) != code:
            continue
        plan.pop("exampleOnly", None)
        plan.pop("exampleNote", None)
        plan["status"] = "DRAFT" if code not in BASELINE_WEEKS else "ACCEPTED_BASELINE"
        return plan
    return None


HIGHLIGHT_SECTIONS = ("important-dates", "holiday-track-out")


def _normalise_highlights(value: Any) -> list[str]:
    """Preserve valid highlighted sections instead of resetting to one default."""
    if isinstance(value, list):
        selected = [item for item in value if isinstance(item, str) and item in HIGHLIGHT_SECTIONS]
        if selected:
            return list(dict.fromkeys(selected))
    return ["important-dates"]


def _normalise_text(value: Any, *, field: str, limit: int = MAX_TEXT, allow_empty: bool = True) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise StudioError(f"{field} must be text", code="BAD_TEXT")
    text = value.replace("\r\n", "\n").strip()
    if "<" in text or ">" in text:
        raise StudioError(f"{field} cannot contain HTML", code="HTML_REJECTED")
    if len(text) > limit:
        raise StudioError(f"{field} is too long (max {limit} characters)", code="TOO_LONG")
    if not text and not allow_empty:
        raise StudioError(f"{field} is required", code="REQUIRED")
    return text


def _normalise_paragraphs(value: Any, *, field: str, limit: int = 12) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise StudioError(f"{field} must be a list", code="BAD_LIST")
    if len(value) > limit:
        raise StudioError(f"{field} has too many entries (max {limit})", code="TOO_MANY")
    return [_normalise_text(item, field=field) for item in value]


def _normalise_dates(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise StudioError("importantDates must be a list", code="BAD_LIST")
    if len(value) > MAX_DATES:
        raise StudioError(f"importantDates has too many entries (max {MAX_DATES})", code="TOO_MANY")
    dates = []
    for item in value:
        if not isinstance(item, dict):
            raise StudioError("each date must be an object", code="BAD_DATE")
        label = _normalise_text(item.get("dateLabel"), field="dateLabel", limit=64, allow_empty=False)
        event = _normalise_text(item.get("event"), field="event", limit=120, allow_empty=False)
        entry = {
            "dateLabel": label,
            "event": event,
            "time": _normalise_text(item.get("time"), field="time", limit=48),
            "note": _normalise_text(item.get("note"), field="note", limit=240),
            "highlight": bool(item.get("highlight")),
            "wide": bool(item.get("wide")),
            "verificationRequired": bool(item.get("verificationRequired")),
        }
        dates.append(entry)
    return dates


def _clip_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").strip()
    if "<" in text or ">" in text:
        return ""
    return text[:limit]


def _normalise_verification(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 120:
        raise StudioError("verification must be a bounded list", code="BAD_VERIFICATION")
    items = []
    for item in value:
        if not isinstance(item, dict):
            continue
        entry = {
            "id": _clip_text(item.get("id"), 80),
            "item": _clip_text(item.get("item"), 200),
            "detail": _clip_text(item.get("detail"), 700),
            "status": _clip_text(item.get("status"), 32),
            "source": _clip_text(item.get("source"), 64),
            "versionHash": _clip_text(item.get("versionHash"), 80),
            "sourceFingerprint": _clip_text(item.get("sourceFingerprint"), 80),
        }
        if entry["item"]:
            items.append(entry)
    return items


def _normalise_preparation(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise StudioError("preparation must be an object", code="BAD_PREPARATION")
    return {
        "generatedAt": _normalise_text(value.get("generatedAt"), field="preparation time", limit=48),
        "sourceIds": [
            _normalise_text(item, field="preparation source", limit=64)
            for item in (value.get("sourceIds") or [])[:20]
            if isinstance(item, str)
        ],
        "calendarFingerprint": _normalise_text(value.get("calendarFingerprint"), field="calendar fingerprint", limit=80),
        "eventSummary": {
            key: int((value.get("eventSummary") or {}).get(key) or 0)
            for key in ("total", "verified", "needsVerification", "conflicts", "warnings", "failConflicts")
        },
        "themeSuggestion": {
            "id": _normalise_text((value.get("themeSuggestion") or {}).get("id"), field="theme suggestion", limit=64),
            "source": _normalise_text((value.get("themeSuggestion") or {}).get("source"), field="theme source", limit=32),
        },
        "missing": [
            _normalise_text(item, field="missing field", limit=64)
            for item in (value.get("missing") or [])[:20]
            if isinstance(item, str)
        ],
        "decision": _normalise_text(value.get("decision"), field="preparation decision", limit=16),
    }


def _normalise_plan(record: dict[str, Any], payload: dict[str, Any], *, previous: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise StudioError("draft must be an object", code="BAD_DRAFT")
    base = _seed_plan(record) or _plan_from_week(record)
    theme = payload.get("theme") if isinstance(payload.get("theme"), dict) else {}
    requested_theme = dict(theme)
    requested_theme["id"] = str(theme.get("id") or base["theme"].get("id") or "classic-school")
    registry = theme_engine.load_registry()
    layout_registry = theme_engine.load_layout_registry()
    try:
        theme_selection = theme_store.resolve_selection(
            registry=registry, store_path=THEME_STORE_PATH, theme_payload=requested_theme
        )
    except theme_store.ThemeStoreError as exc:
        raise StudioError(str(exc), code=exc.code, status=exc.status) from exc
    custom_design = theme_selection.pop("_design", {})
    theme_id = str(theme_selection.get("customId") or theme_selection["id"])

    layout_id = str(payload.get("layout") or base.get("layout") or layout_registry.get("defaultLayoutId") or "classic-editorial")
    if layout_id not in layout_registry["layouts"]:
        raise StudioError(f"unknown layout: {layout_id}", code="UNKNOWN_LAYOUT")
    design_payload = payload.get("design")
    if design_payload is None:
        design_payload = base.get("design") if isinstance(base.get("design"), dict) else {}
    if not isinstance(design_payload, dict):
        raise StudioError("design must be an object", code="BAD_DESIGN")
    design = {**custom_design, **design_payload}
    try:
        design = theme_engine.validate_design_shape(design)
    except theme_engine.ThemeError as exc:
        raise StudioError(str(exc), code="BAD_DESIGN") from exc

    greeting = payload.get("teacherGreeting") if isinstance(payload.get("teacherGreeting"), dict) else {}
    note = payload.get("teacherNote") if isinstance(payload.get("teacherNote"), dict) else {}
    birthdays = payload.get("birthdays") if isinstance(payload.get("birthdays"), dict) else {}
    holiday = payload.get("holidayTrackOut") if isinstance(payload.get("holidayTrackOut"), dict) else {}
    highlight_source = payload.get("sectionsToHighlight")
    if highlight_source is None and previous:
        highlight_source = previous.get("sectionsToHighlight")

    plan = {
        **_plan_from_week(record),
        "teacherGreeting": {
            "salutation": _normalise_text(greeting.get("salutation") or base["teacherGreeting"].get("salutation"), field="salutation", limit=80, allow_empty=False),
            "paragraphs": _normalise_paragraphs(greeting.get("paragraphs"), field="greeting paragraph", limit=6),
        },
        "importantDates": _normalise_dates(payload.get("importantDates")),
        "birthdays": {
            "source": "private-roster",
            "include": bool(birthdays.get("include", True)),
        },
        "teacherNote": {
            "title": _normalise_text(note.get("title") or base["teacherNote"].get("title"), field="closing title", limit=80, allow_empty=False),
            "salutation": _normalise_text(note.get("salutation") or base["teacherNote"].get("salutation"), field="closing salutation", limit=80),
            "paragraphs": _normalise_paragraphs(note.get("paragraphs"), field="closing paragraph", limit=6),
        },
        "theme": theme_selection,
        "layout": layout_id,
        "design": design,
        "sectionsToHighlight": _normalise_highlights(highlight_source),
        "holidayTrackOut": {
            "lead": _normalise_text(holiday.get("lead"), field="holiday lead", limit=240),
            "items": _normalise_paragraphs(holiday.get("items"), field="holiday item", limit=8),
            "closing": _normalise_text(holiday.get("closing"), field="holiday closing", limit=240),
        },
        "verification": _normalise_verification(
            payload.get("verification")
            if payload.get("verification") is not None
            else base.get("verification")
        ),
        "preparation": _normalise_preparation(
            payload.get("preparation")
            if payload.get("preparation") is not None
            else base.get("preparation")
        ),
        "sourceNotes": list(base.get("sourceNotes") or []),
        "status": "DRAFT",
    }
    # Preserve a safe text history on the draft itself.
    history = list((previous or {}).get("history") or [])
    history.append({
        "at": _now(),
        "action": "save",
        "theme": theme_id,
        "greetingParagraphs": len(plan["teacherGreeting"]["paragraphs"]),
        "importantDates": len(plan["importantDates"]),
        "closingParagraphs": len(plan["teacherNote"]["paragraphs"]),
    })
    plan["history"] = history[-25:]
    plan["revision"] = int((previous or {}).get("revision") or 0) + 1
    plan["savedAt"] = _now()
    return plan


# --------------------------------------------------------------------------- validation / status


def _live_evidence(record: dict[str, Any]) -> dict[str, Any] | None:
    """Authorized Canvas readback evidence, if this repo started one."""
    week = record["code"].lower()
    root = OUTBOX_ROOT.parent / "deployments" / week / "gold-release"
    candidates = sorted(root.glob("release-report.json")) if root.exists() else []
    for path in candidates:
        try:
            data = _read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        page = data.get("page", {}).get("after") or {}
        if page.get("published") is True and page.get("sections"):
            return {"path": str(path), "releasedAt": data.get("releasedAt"), "page": page}
    return None


def _verification_items(plan: dict[str, Any], model: dict[str, Any] | None) -> list[dict[str, Any]]:
    items = []
    for entry in plan.get("importantDates") or []:
        if entry.get("verificationRequired"):
            items.append({
                "id": f"date:{entry.get('event')}",
                "label": entry.get("event"),
                "detail": "Confirm this date with the school before publishing.",
                "status": "NEEDS_VERIFICATION",
            })
    for item in plan.get("verification") or []:
        if isinstance(item, dict) and item.get("status") == "NEEDS_VERIFICATION":
            items.append({"id": item.get("id"), "label": item.get("item"), "detail": item.get("detail"), "status": "NEEDS_VERIFICATION"})
    return items


def _evaluate(record: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    roster: list[Any] | None = None
    birthdays_available = True
    if plan.get("birthdays", {}).get("include", True):
        try:
            roster = birthday_roster.load_roster()
        except Exception:  # noqa: BLE001 — the private roster is optional for preview
            roster = []
            birthdays_available = False
    verification = _verification_items(plan, None)
    timings: dict[str, float] = {}
    started = time.perf_counter()
    try:
        model = content.build_model(plan, roster=roster)
        timings["modelMs"] = round((time.perf_counter() - started) * 1000, 2)
        render_started = time.perf_counter()
        fragment = render.render_html(model)
        timings["renderMs"] = round((time.perf_counter() - render_started) * 1000, 2)
        validate_started = time.perf_counter()
        validation = validate.validate_candidate(fragment, model, candidate_path=None)
        timings["validateMs"] = round((time.perf_counter() - validate_started) * 1000, 2)
        integrity_started = time.perf_counter()
        integrity_report = content_integrity.check(fragment, plan)
        timings["integrityMs"] = round((time.perf_counter() - integrity_started) * 1000, 2)
        gaps = content.describe_gaps(model)
    except (content.ContentError, theme_engine.ThemeError, ValueError) as exc:
        return _failed_evaluation(str(exc), verification=verification, birthdays_available=birthdays_available)
    fingerprint_started = time.perf_counter()
    fingerprint = integrity.fingerprint(fragment)
    timings["fingerprintMs"] = round((time.perf_counter() - fingerprint_started) * 1000, 2)
    timings["totalMs"] = round((time.perf_counter() - started) * 1000, 2)
    live = _live_evidence(record)
    passed = validation["result"] == "PASS" and integrity_report["result"] == "PASS"
    if live and passed:
        status = "LIVE VERIFIED"
    elif passed and not verification:
        status = "READY FOR APPROVAL"
    elif passed:
        status = "VALIDATED LOCAL"
    elif verification:
        status = "NEEDS VERIFICATION"
    else:
        status = "DRAFT"
    return {
        "model": model,
        "fragment": fragment,
        "fingerprint": fingerprint,
        "timings": timings,
        "validation": validation,
        "integrity": integrity_report,
        "gaps": gaps,
        "verification": verification,
        "live": live,
        "status": status,
        "passed": passed,
        "birthdaysAvailable": birthdays_available,
    }


def _failed_evaluation(message: str, *, verification: list[dict[str, Any]], birthdays_available: bool) -> dict[str, Any]:
    """A plan the engine refuses is a first-class UI state, never a crash."""
    return {
        "model": None,
        "fragment": "",
        "fingerprint": {
            "contentHash": "", "structureHash": "", "sectionCount": 0,
            "sections": [], "linkCount": 0, "textLength": 0,
        },
        "validation": {
            "result": "FAIL",
            "counts": {"checks": 0, "passed": 0, "errors": 1, "warnings": 0},
            "checks": [],
            "issues": [{"severity": "error", "code": "plan-invalid", "message": message}],
            "sections": {"found": [], "required": [], "missing": [], "duplicates": [], "empty": []},
            "contrast": {"failures": []},
            "links": {"quickLinks": 0},
        },
        "integrity": {"result": "FAIL", "phrasesChecked": 0, "missing": [], "subjectLeaks": [], "error": message},
        "gaps": [{"id": "plan", "detail": message}],
        "timings": {},
        "verification": verification,
        "live": None,
        "status": "DRAFT",
        "passed": False,
        "birthdaysAvailable": birthdays_available,
        "error": message,
    }


def _summary(evaluation: dict[str, Any]) -> dict[str, Any]:
    validation = evaluation["validation"]
    fingerprint = evaluation.get("fingerprint") or {}
    model = evaluation.get("model") or {}
    design = model.get("design") or {}
    return {
        "status": evaluation["status"],
        "validationResult": validation["result"],
        "contentHash": fingerprint.get("contentHash", ""),
        "structureHash": fingerprint.get("structureHash", ""),
        "sectionCount": fingerprint.get("sectionCount", 0),
        "linkCount": fingerprint.get("linkCount", 0),
        "layout": design.get("layoutId"),
        "typography": design.get("typography"),
        "density": design.get("density"),
        "themeId": (model.get("theme").theme_id if model.get("theme") else None),
        "counts": validation["counts"],
        "sections": {
            "found": len(validation["sections"]["found"]),
            "required": len(validation["sections"]["required"]),
            "missing": validation["sections"]["missing"],
            "duplicates": validation["sections"]["duplicates"],
        },
        "integrity": {
            "result": evaluation["integrity"]["result"],
            "phrases": evaluation["integrity"]["phrasesChecked"],
            "missing": evaluation["integrity"]["missing"],
            "leaks": evaluation["integrity"]["subjectLeaks"],
            "error": evaluation["integrity"].get("error"),
        },
        "gaps": evaluation["gaps"],
        "verification": evaluation["verification"],
        "birthdaysAvailable": evaluation.get("birthdaysAvailable", True),
        "live": evaluation["live"],
        "error": evaluation.get("error"),
        "checks": validation["checks"],
        "issues": validation["issues"],
        "contrastFailures": len(validation["contrast"]["failures"]),
        "quickLinks": validation["links"]["quickLinks"],
        "timings": evaluation.get("timings") or {},
    }


# --------------------------------------------------------------------------- public API


def design_qa_evidence() -> dict[str, Any]:
    """Read the external browser QA report if this machine produced one."""
    if not QA_REPORT_PATH.exists():
        return {"available": False, "path": str(QA_REPORT_PATH)}
    try:
        report = _read_json(QA_REPORT_PATH)
    except (OSError, json.JSONDecodeError):
        return {"available": False, "path": str(QA_REPORT_PATH), "error": "unreadable"}
    checks = report.get("checks") or []
    failures = report.get("failures") or []
    layouts = sorted({
        str(item.get("id")) for item in (report.get("layouts") or [])
        if isinstance(item, dict) and item.get("id")
    })
    return {
        "available": True,
        "path": str(QA_REPORT_PATH),
        "generatedAt": report.get("generatedAt"),
        "browsers": report.get("browsers") or [],
        "layouts": layouts,
        "checks": len(checks),
        "failures": failures,
        "result": "PASS" if not failures else "FAIL",
        "print": report.get("print") or {},
    }


def list_themes() -> dict[str, Any]:
    registry = theme_engine.load_registry()
    layouts = theme_engine.load_layout_registry()
    return theme_store.catalog(registry, store_path=THEME_STORE_PATH, layout_registry=layouts)


# --------------------------------------------------------------------------- weekly preparation


def _previous_theme(record: dict[str, Any]) -> dict[str, Any] | None:
    weeks = calendar_intel.load_instructional_weeks()
    previous = calendar_intel.previous_week(record, weeks)
    if not previous:
        return None
    code = previous["code"].lower()
    candidates = [
        DRAFT_ROOT / f"{code}.json",
        OUTBOX_ROOT / code / "premium-candidate-gold" / "weekly-plan.json",
    ]
    for path in candidates:
        if not path.exists():
            continue
        try:
            plan = _read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        theme = plan.get("theme") if isinstance(plan.get("theme"), dict) else {}
        if theme.get("id"):
            return {
                "id": theme["id"],
                "customId": theme.get("customId"),
                "label": theme.get("label") or theme["id"],
                "overrides": copy.deepcopy(theme.get("overrides")),
                "mode": theme.get("mode") or "weekly-override",
                "source": "last-week",
                "fromWeek": previous["code"],
            }
    return None


def preparation(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    read_only = record["code"] in BASELINE_WEEKS
    stored, corruption = _load_draft_state(record["code"])
    if corruption:
        raise StudioError(corruption["message"], code="CORRUPT_DRAFT", status=409)
    existing = _with_design_defaults(stored) if stored else _plan_from_week(record)
    bundle = event_intel.load_events(record, outbox_root=OUTBOX_ROOT)
    source_plans = event_intel.load_source_plans(record, OUTBOX_ROOT)
    proposal = prepare_intel.build_proposal(
        record,
        existing=existing,
        has_stored_draft=bool(stored),
        bundle=bundle,
        source_plans=source_plans,
        previous_theme=_previous_theme(record),
        monthly_theme=calendar_intel.monthly_theme(record),
    )
    proposal["fingerprint"] = prepare_intel.fingerprint_proposal(proposal)
    proposal["generatedAt"] = _now()
    proposal["readOnly"] = read_only
    proposal["readOnlyReason"] = "Q2W8 is the accepted historical baseline." if read_only else None
    return proposal


def _preparation_summary(proposal: dict[str, Any]) -> dict[str, Any]:
    return {
        "readiness": proposal.get("readiness"),
        "eventSummary": proposal.get("eventSummary"),
        "sources": [
            {"id": source.get("id"), "label": source.get("label"), "status": source.get("status")}
            for source in proposal.get("sources", [])
        ],
        "themeSuggestion": proposal.get("themeSuggestion"),
        "missing": proposal.get("missing") or [],
        "hasStoredDraft": proposal.get("hasStoredDraft"),
        "replaceRequired": proposal.get("replaceRequired"),
        "sourcePlan": proposal.get("sourcePlan"),
        "calendar": {
            "instructionalDays": (proposal.get("calendar") or {}).get("instructionalDays") or [],
            "closures": (proposal.get("calendar") or {}).get("closures") or [],
            "trackOut": (proposal.get("calendar") or {}).get("trackOut"),
            "sourceFingerprint": (proposal.get("calendar") or {}).get("sourceFingerprint"),
        },
    }


def _has_imported_content(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    for item in value.values():
        if isinstance(item, str) and item.strip():
            return True
        if isinstance(item, list) and any(str(entry).strip() for entry in item):
            return True
    return False


def apply_preparation(code: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = find_week(code)
    if record["code"] in BASELINE_WEEKS:
        raise StudioError("Q2W8 is the accepted baseline and is read-only.", code="PROTECTED_WEEK", status=409)
    if not isinstance(payload, dict):
        raise StudioError("preparation payload must be an object", code="BAD_PREPARATION")
    decision = str(payload.get("decision") or "merge").strip().lower()
    if decision == "discard":
        return {"applied": False, "decision": "discard", "state": state(record["code"])}
    if decision not in {"merge", "replace"}:
        raise StudioError("decision must be merge, replace, or discard", code="BAD_PREPARATION")
    proposal = preparation(record["code"])
    if decision == "replace" and proposal.get("replaceRequired") and payload.get("confirmReplace") is not True:
        raise StudioError(
            "Replacing populated draft fields requires explicit confirmation.",
            code="REPLACE_NOT_CONFIRMED",
            status=409,
        )
    chosen = copy.deepcopy(proposal["proposed"])
    if decision == "replace":
        imported = proposal.get("imported") or {}
        for key in ("teacherGreeting", "teacherNote", "holidayTrackOut"):
            value = imported.get(key)
            if _has_imported_content(value):
                chosen[key] = copy.deepcopy(value)
        if imported.get("importantDates"):
            chosen["importantDates"] = copy.deepcopy(imported["importantDates"])
        if (imported.get("theme") or {}).get("id"):
            chosen["theme"] = copy.deepcopy(imported["theme"])
    prepared = chosen.get("preparation") or {}
    prepared["decision"] = decision
    chosen["preparation"] = prepared
    save_payload = {
        "theme": chosen.get("theme"),
        "layout": chosen.get("layout"),
        "design": chosen.get("design") or {},
        "teacherGreeting": chosen.get("teacherGreeting"),
        "importantDates": chosen.get("importantDates"),
        "birthdays": chosen.get("birthdays"),
        "teacherNote": chosen.get("teacherNote"),
        "holidayTrackOut": chosen.get("holidayTrackOut"),
        "verification": chosen.get("verification"),
        "preparation": chosen.get("preparation"),
    }
    result = save_draft(record["code"], save_payload)
    result["applied"] = True
    result["decision"] = decision
    result["preparation"] = _preparation_summary(proposal)
    return result


def event_bundle(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    return event_intel.load_events(record, outbox_root=OUTBOX_ROOT)


def review_event(code: str | None, event_id: str, action: str, *, note: str = "", resolution: dict[str, Any] | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    if record["code"] in BASELINE_WEEKS:
        raise StudioError("Q2W8 is the accepted baseline and is read-only.", code="PROTECTED_WEEK", status=409)
    try:
        return event_intel.review_event(
            record, event_id, action, note=note, resolution=resolution, outbox_root=OUTBOX_ROOT,
        )
    except event_intel.EventError as exc:
        raise StudioError(str(exc), code=exc.code, status=exc.status) from exc


# --------------------------------------------------------------------------- NS3-D publication


def _latest_candidate(week: str) -> dict[str, Any] | None:
    candidates = pub_models.list_candidates(week)
    return candidates[-1] if candidates else None


def _pub_call(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except pub_models.PublishingError as exc:
        raise StudioError(str(exc), code=exc.code, status=exc.status) from exc


def publishing_state(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    week = record["code"]
    current = state(week)
    candidate = _latest_candidate(week)
    candidate_public = pub_models.candidate_public(candidate) if candidate else None
    target = (candidate or {}).get("target") or _pub_call(pub_targets.resolve_target, week)
    page_approval = pub_approvals.load_approval(candidate["candidateId"], "page") if candidate else None
    announcement = pub_announcements.load(candidate["candidateId"]) if candidate else None
    announcement_approval = pub_approvals.load_approval(candidate["candidateId"], "announcement") if candidate else None
    page_validation = None
    announcement_validation = None
    if candidate:
        page_validation = pub_approvals.validate_approval(candidate, "page", current_target=target)
        announcement_validation = pub_approvals.validate_approval(candidate, "announcement", current_announcement=announcement)
    preflights = pub_preflight.list_preflights(candidate["candidateId"]) if candidate else []
    releases = [item for item in pub_release.history(week) if not candidate or item.get("candidateId") == candidate["candidateId"]]
    return {
        "week": record, "liveWritesEnabled": False,
        "liveWritesMessage": "Live Canvas publication is disabled in NS3-D development mode. All release tests use a fake transport.",
        "candidate": candidate_public,
        "candidates": [pub_models.candidate_public(item) for item in pub_models.list_candidates(week)],
        "target": target, "pageApproval": page_approval, "pageApprovalState": page_validation,
        "announcement": announcement, "announcementApproval": announcement_approval,
        "announcementApprovalState": announcement_validation,
        "preflight": preflights[0] if preflights else None, "preflights": preflights[:5],
        "release": releases[0] if releases else None, "releases": releases[:20],
        "content": {
            "summary": current.get("summary"),
            "draft": {
                "week": current["draft"].get("week"), "theme": current["draft"].get("theme"),
                "layout": current["draft"].get("layout"), "revision": current["draft"].get("revision"),
                "birthdays": current["draft"].get("birthdays"),
            },
        },
        "designQa": current.get("designQa"),
    }


def freeze_publication_candidate(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    if record["code"] in BASELINE_WEEKS:
        raise StudioError("Q2W8 is the accepted baseline and is read-only.", code="PROTECTED_WEEK", status=409)
    stored, corruption = _load_draft_state(record["code"])
    if corruption:
        raise StudioError(corruption["message"], code="CORRUPT_DRAFT", status=409)
    if not stored:
        raise StudioError("Save the draft before freezing a publication candidate.", code="NO_DRAFT", status=409)
    preview_data = preview(record["code"])
    preparation_data = preparation(record["code"])
    target = _pub_call(pub_targets.resolve_target, record["code"])
    prior_candidates = pub_models.list_candidates(record["code"])
    if prior_candidates:
        latest = prior_candidates[-1]
        current_hash = pub_models._verification_hash(preparation_data)
        if (
            latest.get("contentHash") == (preview_data.get("fingerprint") or {}).get("contentHash")
            and latest.get("htmlSha256") == pub_models.sha_text(preview_data.get("html") or "")
            and latest.get("verificationHash") == current_hash
            and str((latest.get("target") or {}).get("pageId")) == str(target.get("pageId"))
        ):
            raise StudioError("Candidate is unchanged; the latest frozen revision is already current.", code="CANDIDATE_UNCHANGED", status=409)
    candidate = _pub_call(
        pub_models.freeze_candidate, week=record["code"], plan=_with_design_defaults(stored),
        preview=preview_data, preparation=preparation_data, target=target,
    )
    for prior in prior_candidates:
        for scope in ("page", "announcement"):
            if pub_approvals.load_approval(prior["candidateId"], scope):
                _pub_call(pub_approvals.revoke, prior["candidateId"], scope, actor="candidate-superseded", reason="A newer candidate revision was frozen.")
    return {"candidate": pub_models.candidate_public(candidate), "state": publishing_state(record["code"])}


def approve_publication(code: str, scope: str, *, approver: str = "teacher", candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    if scope == "page":
        approval = _pub_call(pub_approvals.approve_page, candidate["candidateId"], approver=approver)
    elif scope == "announcement":
        draft = pub_announcements.load(candidate["candidateId"])
        if not draft:
            raise StudioError("Prepare an announcement draft before approving it.", code="ANNOUNCEMENT_NOT_FOUND", status=404)
        approval = _pub_call(pub_approvals.approve_announcement, candidate["candidateId"], draft, approver=approver)
    else:
        raise StudioError("approval scope must be page or announcement", code="BAD_SCOPE")
    return {"approval": approval, "state": publishing_state(record["code"])}


def revoke_publication(code: str, scope: str, *, actor: str = "teacher", candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    approval = _pub_call(pub_approvals.revoke, candidate["candidateId"], scope, actor=actor)
    return {"approval": approval, "state": publishing_state(record["code"])}


def prepare_announcement(code: str, payload: dict[str, Any], *, candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    draft = _pub_call(
        pub_announcements.prepare, candidate["candidateId"], title=str(payload.get("title") or ""),
        body=str(payload.get("body") or ""), scheduled_local=payload.get("scheduledLocal") or None,
        policy=str(payload.get("policy") or "create_if_new"),
    )
    return {"announcement": draft, "state": publishing_state(record["code"])}


def run_publication_preflight(code: str, *, scope: str = "page", candidate_id: str | None = None, transport: Any | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    if transport is None:
        transport = _pub_call(pub_release.sandbox_transport, candidate)
    current_prep = preparation(record["code"])
    report = _pub_call(
        pub_preflight.run_preflight, candidate["candidateId"], scope=scope, transport=transport,
        current_verification_hash=pub_models._verification_hash(current_prep),
    )
    report["transport"] = "fake" if getattr(transport, "transport", "") == "fake" else getattr(transport, "transport", "injected")
    report["liveWritesEnabled"] = False
    return {"preflight": report, "state": publishing_state(record["code"])}


def execute_publication(code: str, *, scope: str, preflight_id: str, confirmation: str, candidate_id: str | None = None, transport: Any | None = None, live: bool = False) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    if transport is None:
        transport = _pub_call(pub_release.sandbox_transport, candidate)
    if scope == "page":
        release = _pub_call(pub_release.execute_page_release, candidate["candidateId"], preflight_id=preflight_id, confirmation=confirmation, transport=transport, live=live)
    elif scope == "announcement":
        release = _pub_call(pub_release.execute_announcement_release, candidate["candidateId"], preflight_id=preflight_id, confirmation=confirmation, transport=transport, live=live)
    else:
        raise StudioError("release scope must be page or announcement", code="BAD_SCOPE")
    release["transport"] = "fake" if getattr(transport, "transport", "") == "fake" else getattr(transport, "transport", "injected")
    return {"release": release, "state": publishing_state(record["code"])}


def reconcile_publication(code: str, release_id: str, *, transport: Any | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _latest_candidate(record["code"])
    if candidate is None:
        raise StudioError("No candidate exists for this week.", code="NO_CANDIDATE", status=404)
    if transport is None:
        candidate, directory = _pub_call(pub_models.load_candidate, candidate["candidateId"])
        released_body = (directory / "newsletter.html").read_text(encoding="utf-8")
        # A dry-run reconciliation audits the fake post-write state, so the
        # sandbox starts from the released candidate body rather than baseline.
        transport = _pub_call(pub_release.sandbox_transport, candidate, body=released_body)
    release = _pub_call(pub_release.reconcile, release_id, transport=transport)
    return {"release": release, "state": publishing_state(record["code"])}


def prepare_publication_recovery(code: str, release_id: str, *, candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    plan = _pub_call(pub_release.prepare_recovery, candidate["candidateId"], release_id=release_id)
    return {"recovery": plan, "state": publishing_state(record["code"])}


def publication_history(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    return {"week": record, "history": pub_release.history(record["code"])}


def _candidate_or_latest(week: str, candidate_id: str | None) -> dict[str, Any]:
    if candidate_id:
        candidate, _directory = _pub_call(pub_models.load_candidate, candidate_id)
        if candidate.get("week") != week:
            raise StudioError("Candidate belongs to a different week.", code="CANDIDATE_WEEK_MISMATCH", status=409)
        return candidate
    candidate = _latest_candidate(week)
    if candidate is None:
        raise StudioError("Freeze a publication candidate first.", code="NO_CANDIDATE", status=404)
    return candidate


def state(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    week_code = record["code"]
    read_only = week_code in BASELINE_WEEKS
    stored, corruption = _load_draft_state(week_code)
    plan = _with_design_defaults(stored or _seed_plan(record) or _plan_from_week(record))
    evaluation = _evaluate(record, plan)
    registry = theme_engine.load_registry()
    theme_catalog = list_themes()
    prep_summary: dict[str, Any] | None = None
    if not corruption:
        try:
            prep_summary = _preparation_summary(preparation(week_code))
        except StudioError as exc:
            prep_summary = {"error": str(exc), "readiness": "FAIL"}
    return {
        "week": record,
        "readOnly": read_only,
        "readOnlyReason": "Q2W8 is the accepted historical baseline." if read_only else None,
        "draft": plan,
        "corruption": corruption,
        "themes": theme_catalog["themes"],
        "customThemes": theme_catalog["customThemes"],
        "layouts": theme_catalog["layouts"],
        "designOptions": theme_catalog["designOptions"],
        "themeStore": theme_catalog.get("warning"),
        "designQa": design_qa_evidence(),
        "preparation": prep_summary,
        "monthlyDefault": registry.get("monthlyDefault", {}).get(str(record["startMonth"])),
        "registrySections": [
            {
                "id": section.get("id"),
                "name": section.get("name"),
                "classification": section.get("classification"),
                "requirement": section.get("requirement"),
            }
            for section in (content.load_section_registry().get("sections") or [])
        ],
        "summary": _summary(evaluation),
        "history": history(week_code),
        "weeks": [
            {**item, "hasDraft": _draft_path(item["code"]).exists(), "readOnly": item["code"] in BASELINE_WEEKS}
            for item in list_weeks()
        ],
    }


def _load_draft_state(code: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    path = _draft_path(code)
    if not path.exists():
        return None, None
    try:
        data = _read_json(path)
        if not isinstance(data, dict) or str(data.get("week")) != code:
            raise ValueError("draft does not match the week")
        return data, None
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return None, {
            "path": str(path),
            "error": type(exc).__name__,
            "message": "This draft could not be read. Start a new draft to replace it; the old file is kept.",
        }


def save_draft(code: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = find_week(code)
    if record["code"] in BASELINE_WEEKS:
        raise StudioError("Q2W8 is the accepted baseline and is read-only.", code="PROTECTED_WEEK", status=409)
    previous, corruption = _load_draft_state(record["code"])
    if corruption:
        _quarantine_draft(record["code"])
        previous = None
    plan = _normalise_plan(record, payload, previous=previous)
    _atomic_write(_draft_path(record["code"]), plan)
    evaluation = _evaluate(record, plan)
    return {
        "draft": plan,
        "summary": _summary(evaluation),
        "status": evaluation["status"],
        "savedAt": plan["savedAt"],
        "revision": plan["revision"],
        "fingerprint": evaluation["fingerprint"],
    }


def _quarantine_draft(code: str) -> None:
    path = _draft_path(code)
    if path.exists():
        target = path.with_suffix(f".corrupt-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json")
        try:
            path.replace(target)
        except OSError:
            pass


def reset_draft(code: str) -> dict[str, Any]:
    record = find_week(code)
    if record["code"] in BASELINE_WEEKS:
        raise StudioError("Q2W8 is the accepted baseline and is read-only.", code="PROTECTED_WEEK", status=409)
    _quarantine_draft(record["code"])
    seed = _seed_plan(record) or _plan_from_week(record)
    seed["revision"] = 0
    seed["history"] = [{"at": _now(), "action": "reset"}]
    return save_draft(record["code"], seed)


def preview(code: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    record = find_week(code)
    if payload:
        stored, _ = _load_draft_state(record["code"])
        plan = _normalise_plan(record, payload, previous=stored)
    else:
        stored, corruption = _load_draft_state(record["code"])
        if corruption:
            raise StudioError(corruption["message"], code="CORRUPT_DRAFT", status=409)
        plan = _with_design_defaults(stored or _seed_plan(record) or _plan_from_week(record))
    evaluation = _evaluate(record, plan)
    document = render.render_preview_document(evaluation["fragment"], title=f"{record['code']} preview")
    print_document = print_edition.render_print_document(
        evaluation["fragment"], title=f"{record['code']} {record['display']}",
    )
    fingerprint = evaluation["fingerprint"]
    return {
        "week": record,
        "html": evaluation["fragment"],
        "preview": document,
        "printPreview": print_document,
        "summary": _summary(evaluation),
        "generatedAt": _now(),
        "layout": plan.get("layout"),
        "design": plan.get("design") or {},
        "theme": plan.get("theme"),
        "fingerprint": fingerprint,
        "printFingerprint": {
            **fingerprint,
            "edition": "compact-print",
            "sourceFingerprint": fingerprint.get("contentHash"),
        },
        "timings": evaluation.get("timings") or {},
        "semanticHash": fingerprint.get("contentHash") or hashlib.sha256(
            re.sub(r"\s+", " ", validate._visible_text(evaluation["fragment"])).encode()
        ).hexdigest(),
    }


# --------------------------------------------------------------------------- theme management


def _theme_catalog_response(action: str, record: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog = list_themes()
    return {"action": action, "theme": record, **catalog}


def save_custom_theme(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise StudioError("theme payload must be an object", code="BAD_THEME")
    action = str(payload.get("action") or "create").strip().lower()
    registry = theme_engine.load_registry()
    try:
        if action == "create":
            record = theme_store.create(
                registry=registry,
                store_path=THEME_STORE_PATH,
                label=payload.get("label"),
                base_theme_id=payload.get("baseThemeId") or payload.get("baseTheme") or "classic-school",
                tokens=payload.get("tokens"),
                design=payload.get("design"),
            )
        elif action == "update":
            record = theme_store.update(
                registry=registry,
                store_path=THEME_STORE_PATH,
                theme_id=payload.get("id"),
                label=payload.get("label"),
                tokens=payload.get("tokens"),
                design=payload.get("design"),
            )
        elif action == "duplicate":
            record = theme_store.duplicate(
                registry=registry,
                store_path=THEME_STORE_PATH,
                theme_id=payload.get("id") or payload.get("themeId"),
                label=payload.get("label"),
            )
        elif action == "rename":
            record = theme_store.rename(
                store_path=THEME_STORE_PATH,
                theme_id=payload.get("id") or payload.get("themeId"),
                label=payload.get("label"),
            )
        elif action == "delete":
            theme_store.delete(
                store_path=THEME_STORE_PATH,
                registry=registry,
                theme_id=payload.get("id") or payload.get("themeId"),
            )
            return _theme_catalog_response("delete", None)
        elif action == "restore":
            record = theme_store.restore(
                registry=registry,
                store_path=THEME_STORE_PATH,
                theme_id=payload.get("id") or payload.get("themeId"),
            )
        else:
            raise StudioError(f"unknown theme action: {action}", code="BAD_THEME_ACTION")
    except theme_store.ThemeStoreError as exc:
        raise StudioError(str(exc), code=exc.code, status=exc.status) from exc
    return _theme_catalog_response(action, record)


def export_candidate(code: str) -> dict[str, Any]:
    record = find_week(code)
    if record["code"] in BASELINE_WEEKS:
        raise StudioError("Q2W8 is the accepted baseline and is read-only.", code="PROTECTED_WEEK", status=409)
    stored, corruption = _load_draft_state(record["code"])
    if corruption:
        raise StudioError(corruption["message"], code="CORRUPT_DRAFT", status=409)
    if not stored:
        raise StudioError("Save a draft before exporting.", code="NO_DRAFT", status=409)
    evaluation = _evaluate(record, stored)
    if evaluation["validation"]["result"] == "FAIL":
        raise StudioError("Fix the validation issues before exporting.", code="VALIDATION_FAILED", status=409)

    PLAN_ROOT.mkdir(parents=True, exist_ok=True)
    plan_path = PLAN_ROOT / f"{record['code'].lower()}.json"
    _atomic_write(plan_path, stored)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = EXPORT_ROOT / record["code"].lower() / f"studio-candidate-{stamp}"

    namespace = type("Args", (), {})()
    namespace.plan = str(plan_path)
    namespace.out = str(out)
    namespace.baseline = str(REPO_ROOT / ".local" / "canvas" / "deployments" / record["code"].lower() / "before" / "Homeroom.json")
    namespace.reference = str(REPO_ROOT / ".local" / "canvas-llm" / "q2w6-build-preview" / "source" / "homeroom-q2w5-source.html")
    namespace.theme = None
    namespace.force = False
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        exit_code = newsletter_cli.command_generate(namespace)
    if exit_code != 0:
        raise StudioError("The candidate could not be exported.", code="EXPORT_FAILED", status=500)
    manifest_path = _resolve_output(out) / "homeroom-manifest.json"
    manifest = _read_json(manifest_path)
    return {
        "output": str(manifest_path.parent),
        "manifest": {
            "week": manifest.get("week"),
            "title": manifest.get("title"),
            "slug": manifest.get("slug"),
            "theme": manifest.get("theme"),
            "layout": (manifest.get("layout") or {}).get("id"),
            "design": (manifest.get("layout") or {}).get("design"),
            "status": manifest.get("status"),
            "candidateSha256": manifest.get("hashes", {}).get("candidateSha256"),
            "validation": manifest.get("validation", {}).get("result"),
            "deployed": manifest.get("authorization", {}).get("deploymentExecuted"),
        },
        "exitCode": exit_code,
    }


def _resolve_output(out: Path) -> Path:
    if (out / "homeroom-manifest.json").exists():
        return out
    version = 2
    while True:
        candidate = out.parent / f"{out.name}-v{version}"
        if (candidate / "homeroom-manifest.json").exists():
            return candidate
        version += 1
        if version > 20:
            return out


def history(code: str) -> list[dict[str, Any]]:
    record = find_week(code)
    items: list[dict[str, Any]] = []
    folder = EXPORT_ROOT / record["code"].lower()
    if folder.exists():
        for manifest_path in sorted(folder.glob("*/homeroom-manifest.json"), reverse=True):
            try:
                manifest = _read_json(manifest_path)
            except (OSError, json.JSONDecodeError):
                continue
            items.append({
                "kind": "candidate",
                "at": manifest.get("generatedAt"),
                "label": manifest_path.parent.name,
                "result": manifest.get("validation", {}).get("result"),
                "sha256": manifest.get("hashes", {}).get("candidateSha256"),
                "path": str(manifest_path.parent),
                "deployed": manifest.get("authorization", {}).get("deploymentExecuted"),
            })
    stored, _ = _load_draft_state(record["code"])
    if stored:
        items.append({
            "kind": "draft",
            "at": stored.get("savedAt"),
            "label": f"Draft revision {stored.get('revision')}",
            "result": stored.get("status"),
            "sha256": None,
            "path": str(_draft_path(record["code"])),
            "deployed": False,
        })
    items.sort(key=lambda item: str(item.get("at") or ""), reverse=True)
    return items[:12]


def command_self_test() -> int:
    weeks = list_weeks()
    assert len(weeks) >= 30, weeks
    assert any(item["code"] == "Q2W9" for item in weeks)
    record = find_week("Q2W9")
    assert record["start"] == "2026-12-14" and record["end"] == "2026-12-18", record
    skeleton = _plan_from_week(record)
    assert skeleton["title"].startswith("Q2W9 - December 14")
    assert skeleton["layout"] == "classic-editorial"
    layouts = theme_engine.load_layout_registry()
    assert len(layouts["layouts"]) == 4, layouts
    try:
        find_week("W99")
        raise AssertionError("bad week accepted")
    except StudioError:
        pass
    try:
        _normalise_text("<script>alert(1)</script>", field="x")
        raise AssertionError("HTML accepted")
    except StudioError:
        pass
    print("PASS newsletter studio service self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())


# --------------------------------------------------------------------------- NS3-E production readiness


def _sandbox_for(candidate: dict[str, Any], *, body: str | None = None) -> Any:
    return _pub_call(pub_release.sandbox_transport, candidate, body=body)


SIMULATED_PREVIOUS_ANNOUNCEMENT = "Earlier version of this announcement."


def _announcement_sim_transport(candidate: dict[str, Any]) -> Any:
    """Fake transport seeded with the draft's bound prior announcement.

    NS3-E cannot read live announcements from the sandbox, so an update
    simulation starts from the deterministic previous body recorded on the
    draft. The fixture is explicitly named as simulated; it is never presented
    as live state.
    """
    draft = pub_announcements.load(candidate["candidateId"]) or {}
    transport = _sandbox_for(candidate)
    previous = draft.get("simulatedPreviousBody")
    if previous:
        transport.announcements["sim-prev-announcement"] = {
            "id": "sim-prev-announcement",
            "course_id": draft.get("courseId") or (candidate.get("target") or {}).get("courseId"),
            "title": draft.get("title"),
            "message": pub_announcements.message_html(previous),
            "published": True,
            "delayed_post_at": draft.get("beforeScheduledUtc"),
            "posted_at": "simulated",
        }
    return transport


def verification_state(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    from scripts.newsletter_studio.publishing import verification as pub_verification

    report = pub_verification.verification_summary(record["code"])
    return {"week": record, "verification": report, "liveWritesEnabled": False}


def audit_state(*, limit: int = 50) -> dict[str, Any]:
    from scripts.newsletter_studio.publishing import audit

    report = audit.export_report(limit=limit)
    return {
        "health": report["health"],
        "events": report["events"],
        "count": report["count"],
        "totalEvents": report["totalEvents"],
        "assurance": report["assurance"],
        "caveat": report["caveat"],
        "liveWritesEnabled": False,
    }


def readiness_state(code: str | None = None) -> dict[str, Any]:
    """Aggregate the six readiness areas for the studio dashboard."""
    from scripts.newsletter_studio import automation
    from scripts.newsletter_studio.publishing import audit, transport, verification

    record = find_week(code or "Q2W9")
    week = record["code"]
    candidate = _latest_candidate(week)
    report = automation.build_report(week)
    target = (candidate or {}).get("target") or _pub_call(pub_targets.resolve_target, week)
    scope_approvals = {}
    approval_states = {}
    if candidate:
        for scope in pub_scopes.all_scopes():
            record_item = pub_approvals.load_approval(candidate["candidateId"], scope)
            if not record_item:
                continue
            scope_approvals[scope] = record_item
            approval_states[scope] = pub_approvals.validate_operation_approval(
                candidate, scope, operation=pub_scopes.definition(scope)["operation"],
                target=(target if pub_scopes.definition(scope)["targetBound"] else None),
            )
    releases = [item for item in pub_release.history(week) if not candidate or item.get("candidateId") == candidate["candidateId"]]
    latest_release = releases[0] if releases else None
    recovery = None
    if latest_release and candidate and latest_release.get("status") == "PUBLISHED_VERIFIED":
        try:
            body = (pub_models.candidate_dir(candidate["candidateId"]) / "newsletter.html").read_text(encoding="utf-8")
            recovery = pub_release.evaluate_release_state(latest_release["releaseId"], transport=_sandbox_for(candidate, body=body), persist=False)
            recovery["simulation"] = True
        except Exception as exc:  # noqa: BLE001
            recovery = {"status": "UNKNOWN", "detail": f"{type(exc).__name__}"}
    verification_report = verification.verification_summary(week)
    audit_report = audit.export_report(limit=5)
    health = audit_report["health"]
    return {
        "week": record,
        "mode": transport.describe_activation()["mode"],
        "liveWritesEnabled": False,
        "liveWritesMessage": "Live Canvas publication is disabled in NS3-E. Every release path is a simulation.",
        "transport": transport.describe_activation(),
        "weeklyPreparation": report,
        "designCertification": {
            "content": {
                "validationResult": (candidate or {}).get("validationResult"),
                "quickLinks": (candidate or {}).get("quickLinks"),
                "sectionCount": (candidate or {}).get("sectionCount"),
                "linkCount": (candidate or {}).get("linkCount"),
                "contrastFailures": (candidate or {}).get("contrastFailures"),
            },
            "designQa": design_qa_evidence(),
            "printCertification": (candidate or {}).get("printCertification"),
        },
        "canvasTarget": {"target": target, "verification": verification_report},
        "approval": {
            "candidate": pub_models.candidate_public(candidate) if candidate else None,
            "scopes": pub_scopes.describe(),
            "approvals": scope_approvals,
            "states": approval_states,
            "legacy": {
                "page": pub_approvals.load_approval(candidate["candidateId"], "page") if candidate else None,
                "announcement": pub_approvals.load_approval(candidate["candidateId"], "announcement") if candidate else None,
            },
        },
        "release": {
            "latest": latest_release,
            "releases": releases[:10],
            "recovery": recovery,
            "preflights": pub_preflight.list_preflights(candidate["candidateId"])[:5] if candidate else [],
        },
        "audit": {"health": health, "recent": audit_report["events"]},
        "automation": automation.automation_status(),
    }


def run_weekly_preparation(code: str | None = None) -> dict[str, Any]:
    from scripts.newsletter_studio import automation

    record = find_week(code or "Q2W9")
    try:
        report = automation.prepare_week(record["code"])
    except Exception as exc:  # noqa: BLE001
        raise StudioError(f"Weekly preparation failed ({type(exc).__name__}).", code="AUTOMATION_FAILED", status=500) from exc
    return {"week": record, "preparation": report, "state": readiness_state(record["code"])}


def approve_scope(code: str, scope: str, *, approver: str = "teacher", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], (payload or {}).get("candidateId"))
    canonical = pub_scopes.normalize_scope(scope)
    payload = payload or {}
    kwargs: dict[str, Any] = {"approver": approver}
    if canonical == pub_scopes.FRONT_PAGE_SELECTION:
        from scripts.newsletter_studio.publishing import front_page

        state = front_page.front_page_state(_sandbox_for(candidate), (candidate.get("target") or {}).get("courseId"))
        kwargs["front_page_request"] = True
        kwargs["current_front_page_id"] = state.get("pageId")
    if canonical in (pub_scopes.ANNOUNCEMENT_UPDATE, pub_scopes.ANNOUNCEMENT_SCHEDULE):
        draft = pub_announcements.load(candidate["candidateId"])
        if not draft:
            raise StudioError("Prepare an announcement draft first.", code="ANNOUNCEMENT_NOT_FOUND", status=404)
        if draft.get("simulatedPreviousBody") is None:
            draft = _pub_call(
                pub_announcements.bind_existing, candidate["candidateId"],
                resolution={"existingAnnouncementId": "sim-prev-announcement", "existingMessageSha256": pub_models.sha_text(pub_announcements.message_html(SIMULATED_PREVIOUS_ANNOUNCEMENT)), "matches": [{"delayedPostAt": None}]},
                simulated_previous_body=SIMULATED_PREVIOUS_ANNOUNCEMENT,
            )
        resolution = _pub_call(pub_announcements.reconcile, candidate["candidateId"], transport=_announcement_sim_transport(candidate))
        if resolution["classification"] not in ("TITLE_CHANGED_BODY", "SCHEDULE_CHANGED"):
            raise StudioError(resolution["detail"], code="ANNOUNCEMENT_IDENTITY_BLOCKED", status=409)
        draft = _pub_call(pub_announcements.bind_existing, candidate["candidateId"], resolution=resolution)
        kwargs["announcement"] = draft
    elif canonical == pub_scopes.ANNOUNCEMENT_CREATE:
        draft = pub_announcements.load(candidate["candidateId"])
        if not draft:
            raise StudioError("Prepare an announcement draft first.", code="ANNOUNCEMENT_NOT_FOUND", status=404)
        kwargs["announcement"] = draft
    elif canonical == pub_scopes.PAGE_BODY_UPDATE:
        kwargs["expected_before_state_sha256"] = (candidate.get("target") or {}).get("baselineBodySha256")
    approval = _pub_call(pub_approvals.approve_operation, candidate["candidateId"], canonical, **kwargs)
    return {"approval": approval, "state": readiness_state(record["code"])}


def revoke_scope(code: str, scope: str, *, actor: str = "teacher", candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    approval = _pub_call(pub_approvals.revoke_operation, candidate["candidateId"], scope, actor=actor)
    return {"approval": approval, "state": readiness_state(record["code"])}


def run_scope_preflight(code: str, scope: str, *, candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    canonical = pub_scopes.normalize_scope(scope)
    transport = _announcement_sim_transport(candidate) if canonical in (pub_scopes.ANNOUNCEMENT_UPDATE, pub_scopes.ANNOUNCEMENT_SCHEDULE) else _sandbox_for(candidate)
    current_prep = preparation(record["code"])
    verification_hash = pub_models._verification_hash(current_prep)
    from scripts.newsletter_studio.publishing import front_page

    if canonical == pub_scopes.FRONT_PAGE_SELECTION:
        approval_record = pub_approvals.load_approval(candidate["candidateId"], canonical)
        report = _pub_call(
            front_page.run_front_page_preflight, candidate["candidateId"], transport=transport,
            explicit_request=bool(approval_record and approval_record.get("frontPageRequest")),
        )
    elif canonical in (pub_scopes.ANNOUNCEMENT_UPDATE, pub_scopes.ANNOUNCEMENT_SCHEDULE):
        report = _pub_call(pub_preflight.run_operation_preflight, candidate["candidateId"], scope=canonical, transport=transport, current_verification_hash=verification_hash)
    elif canonical == pub_scopes.PAGE_BODY_UPDATE:
        report = _pub_call(pub_preflight.run_preflight, candidate["candidateId"], scope=canonical, transport=transport, current_verification_hash=verification_hash)
    elif canonical == pub_scopes.ANNOUNCEMENT_CREATE:
        report = _pub_call(pub_preflight.run_preflight, candidate["candidateId"], scope=canonical, transport=transport, current_verification_hash=verification_hash)
    else:
        raise StudioError(f"no preflight is defined for {canonical}", code="UNSUPPORTED_SCOPE", status=400)
    report["transport"] = "fake"
    report["liveWritesEnabled"] = False
    return {"preflight": report, "state": readiness_state(record["code"])}


def execute_scope_release(code: str, scope: str, *, preflight_id: str, confirmation: str, candidate_id: str | None = None, live: bool = False) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    canonical = pub_scopes.normalize_scope(scope)
    transport = _announcement_sim_transport(candidate) if canonical in (pub_scopes.ANNOUNCEMENT_UPDATE, pub_scopes.ANNOUNCEMENT_SCHEDULE) else _sandbox_for(candidate)
    from scripts.newsletter_studio.publishing import front_page

    if canonical == pub_scopes.FRONT_PAGE_SELECTION:
        release = _pub_call(front_page.execute_front_page_release, candidate["candidateId"], preflight_id=preflight_id, confirmation=confirmation, transport=transport, live=live)
    elif canonical in (pub_scopes.ANNOUNCEMENT_UPDATE, pub_scopes.ANNOUNCEMENT_SCHEDULE):
        release = _pub_call(pub_release.execute_announcement_operation_release, candidate["candidateId"], scope=canonical, preflight_id=preflight_id, confirmation=confirmation, transport=transport, live=live)
    elif canonical == pub_scopes.PAGE_BODY_UPDATE:
        release = _pub_call(pub_release.execute_page_release, candidate["candidateId"], preflight_id=preflight_id, confirmation=confirmation, transport=transport, live=live, scope=canonical)
    elif canonical == pub_scopes.ANNOUNCEMENT_CREATE:
        release = _pub_call(pub_release.execute_announcement_release, candidate["candidateId"], preflight_id=preflight_id, confirmation=confirmation, transport=transport, live=live, strict_schedule_scope=True, scope=canonical)
    else:
        raise StudioError(f"{canonical} is not releasable from the studio", code="UNSUPPORTED_SCOPE", status=400)
    release["transport"] = "fake"
    return {"release": release, "state": readiness_state(record["code"])}


def recovery_state(code: str, release_id: str) -> dict[str, Any]:
    record = find_week(code)
    release, _path = _pub_call(pub_release._release_by_id, release_id)
    candidate = _candidate_or_latest(record["code"], release.get("candidateId"))
    body = (pub_models.candidate_dir(candidate["candidateId"]) / "newsletter.html").read_text(encoding="utf-8")
    evaluation = _pub_call(pub_release.evaluate_release_state, release_id, transport=_sandbox_for(candidate, body=body))
    backup = release.get("backup") or {}
    return {
        "week": record,
        "release": release,
        "evaluation": evaluation,
        "backup": {"path": backup.get("path"), "exists": bool(backup.get("path")) and __import__("pathlib").Path(backup["path"]).exists(), "sha256": backup.get("bodySha256") or backup.get("messageSha256")},
        "rollbackAuthorized": False,
    }


def prepare_rollback(code: str, release_id: str, *, candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    release, _path = _pub_call(pub_release._release_by_id, release_id)
    backup = release.get("backup") or {}
    if not backup.get("path") or not __import__("pathlib").Path(backup["path"]).exists():
        raise StudioError("before-state backup is missing; rollback cannot be prepared", code="BACKUP_MISSING", status=409)
    approval = _pub_call(
        pub_approvals.approve_operation, candidate["candidateId"], pub_scopes.ROLLBACK_EXECUTE,
        operation=pub_scopes.OPERATION_RESTORE_PAGE, release_id=release_id,
        backup_sha256=backup.get("bodySha256") or backup.get("messageSha256"),
    )
    plan = _pub_call(pub_release.prepare_recovery, candidate["candidateId"], release_id=release_id)
    plan["rollbackApprovalId"] = approval["approvalId"]
    plan["liveWriteAuthorized"] = False
    return {"recovery": plan, "approval": approval, "state": readiness_state(record["code"])}


def execute_rollback(code: str, release_id: str, *, confirmation: str, live: bool = False, candidate_id: str | None = None) -> dict[str, Any]:
    record = find_week(code)
    candidate = _candidate_or_latest(record["code"], candidate_id)
    approval = pub_approvals.load_approval(candidate["candidateId"], pub_scopes.ROLLBACK_EXECUTE)
    if not approval:
        raise StudioError("Prepare a rollback approval first.", code="APPROVAL_INVALID", status=409)
    body = (pub_models.candidate_dir(candidate["candidateId"]) / "newsletter.html").read_text(encoding="utf-8")
    transport = _sandbox_for(candidate, body=body)
    report = _pub_call(
        pub_release.simulate_rollback, candidate["candidateId"], release_id=release_id,
        approval=approval, transport=transport, confirmation=confirmation, live=live,
    )
    return {"rollback": report, "state": readiness_state(record["code"])}
