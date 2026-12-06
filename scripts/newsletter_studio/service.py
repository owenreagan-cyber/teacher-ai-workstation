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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.canvas_llm_rollover import birthdays as birthday_roster
from scripts.homeroom_newsletter import cli as newsletter_cli
from scripts.homeroom_newsletter import content, content_integrity, render, theme_engine, validate
from scripts.instructional_weeks import load_weeks, week_range
from scripts.newsletter_studio import integrity
from scripts.newsletter_studio import themes as theme_store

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
        "sectionsToHighlight": ["important-dates"],
        "holidayTrackOut": {
            "lead": _normalise_text(holiday.get("lead"), field="holiday lead", limit=240),
            "items": _normalise_paragraphs(holiday.get("items"), field="holiday item", limit=8),
            "closing": _normalise_text(holiday.get("closing"), field="holiday closing", limit=240),
        },
        "verification": [
            item for item in (base.get("verification") or []) if isinstance(item, dict)
        ],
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
    try:
        model = content.build_model(plan, roster=roster)
        fragment = render.render_html(model)
        validation = validate.validate_candidate(fragment, model, candidate_path=None)
        integrity_report = content_integrity.check(fragment, plan)
        gaps = content.describe_gaps(model)
    except (content.ContentError, theme_engine.ThemeError, ValueError) as exc:
        return _failed_evaluation(str(exc), verification=verification, birthdays_available=birthdays_available)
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
        "fingerprint": integrity.fingerprint(fragment),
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


def state(code: str | None = None) -> dict[str, Any]:
    record = find_week(code or "Q2W9")
    week_code = record["code"]
    read_only = week_code in BASELINE_WEEKS
    stored, corruption = _load_draft_state(week_code)
    plan = _with_design_defaults(stored or _seed_plan(record) or _plan_from_week(record))
    evaluation = _evaluate(record, plan)
    registry = theme_engine.load_registry()
    theme_catalog = list_themes()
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
    fingerprint = evaluation["fingerprint"]
    return {
        "week": record,
        "html": evaluation["fragment"],
        "preview": document,
        "summary": _summary(evaluation),
        "generatedAt": _now(),
        "layout": plan.get("layout"),
        "design": plan.get("design") or {},
        "theme": plan.get("theme"),
        "fingerprint": fingerprint,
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
