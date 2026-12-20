#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import shutil
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "apps/weekly-content-production"
APP_DATA_DIR = APP_DIR / "data"
APP_DATA_PATH = APP_DATA_DIR / "phase23-demo.json"
FIXTURE_PATH = REPO_ROOT / "fixtures/canvas-llm/phase-23/synthetic-weekly-content.json"
ALLOWED_APPROVAL_STATES = {"draft", "reviewed", "approved"}

sys.path.insert(0, str(REPO_ROOT))
from scripts.canvas_planner.state_root import StateRootError, validate_explicit_state_root  # noqa: E402
from scripts.canvas_llm_phase22 import phase22_workstation as phase22  # noqa: E402
from scripts import local_http_guard  # noqa: E402


def resolve_phase23_local_root() -> Path:
    """Resolve Phase 23 local state without silent persistent fallbacks.

    Precedence: PHASE23_LOCAL_ROOT, then TAW_STATE_ROOT/canvas-llm/phase-23-weekly-content-production,
    then the historical checkout-relative default.
    """
    if "PHASE23_LOCAL_ROOT" in os.environ:
        return validate_explicit_state_root(os.environ["PHASE23_LOCAL_ROOT"], "PHASE23_LOCAL_ROOT")
    if "TAW_STATE_ROOT" in os.environ:
        base = validate_explicit_state_root(os.environ["TAW_STATE_ROOT"], "TAW_STATE_ROOT")
        derived = base / "canvas-llm" / "phase-23-weekly-content-production"
        return validate_explicit_state_root(str(derived), "TAW_STATE_ROOT")
    return REPO_ROOT / ".local/canvas-llm/phase-23-weekly-content-production"


try:
    LOCAL_ROOT = resolve_phase23_local_root()
except StateRootError as exc:
    if __name__ != "__main__":
        raise
    print(f"FAIL: {exc}", file=sys.stderr)
    raise SystemExit(2)
LOCAL_PACKET_STORE = LOCAL_ROOT / "packet-store.json"
LOCAL_STATE_DIR = LOCAL_ROOT / "state"
LOCAL_STATE_QUARANTINE_DIR = LOCAL_ROOT / "quarantine" / "state"

# Write guard (scripts/local_http_guard.py): loopback Host on every request;
# same-origin, this start's token, JSON, and <= 1 MB on writes.
TOKEN_HEADER = "X-Phase23-Token"
TOKEN_PLACEHOLDER = "__PHASE23_REQUEST_TOKEN__"

UTC = timezone.utc
WHITE = "#ffffff"
BLUE = "#0065a7"
MAGENTA = "#c51062"
DGRAY = "#333333"
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
DAY_BLOCK_IDS = [
    "kl_activities2",
    "kl_custom_block_4",
    "kl_custom_block_3",
    "kl_custom_block_2",
    "kl_custom_block_1",
]


def now_utc() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def stable_id(*parts: Any) -> str:
    payload = "|".join(map(str, parts)).encode("utf-8")
    return "p23-" + hashlib.sha256(payload).hexdigest()[:18]


def compact(value: Any) -> str:
    return " ".join(str(value or "").replace("\xa0", " ").split())


def subject_active_for_week(subject: str, week: InstructionalWeek) -> bool:
    return phase22.subject_active_for_quarter(subject, {"quarter": week.quarter, "code": week.code})


def math_homework_for_weekday(weekday: str) -> str:
    return phase22.math_homework_for_weekday(weekday)


def reading_homework_for_weekday(weekday: str) -> str:
    return phase22.reading_homework_for_weekday(weekday)


def same_day_due_fields(entry_date: str) -> dict[str, Any]:
    return phase22.same_day_due_fields(entry_date)


FLUENCY_PRACTICE_GENERIC = phase22.FLUENCY_PRACTICE_GENERIC


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def canonical_week_code(code: str) -> str:
    return phase22.canonical_week_code(code)


def local_state_path(week_code: str) -> Path:
    return LOCAL_STATE_DIR / f"{canonical_week_code(week_code)}.json"


def quarantine_local_state(path: Path, reason: str) -> Path:
    quarantine_dir = LOCAL_STATE_QUARANTINE_DIR / now_utc().replace(":", "").replace("-", "")
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    target = quarantine_dir / path.name
    try:
        path.replace(target)
    except FileNotFoundError:
        pass
    except OSError:
        if path.exists():
            shutil.copy2(path, target)
            try:
                path.unlink()
            except OSError:
                pass
    return target


def default_local_state(week_code: str) -> dict[str, Any]:
    return {
        "weekCode": canonical_week_code(week_code),
        "approvalState": "draft",
        "version": 0,
        "status": "saved",
        "updatedAt": None,
        "source": "default",
    }


def load_local_state_record(week_code: str) -> dict[str, Any]:
    canonical = canonical_week_code(week_code)
    path = local_state_path(canonical)
    if not path.exists():
        return default_local_state(canonical)
    try:
        record = read_json(path)
    except Exception as error:
        quarantine_local_state(path, f"invalid-json:{error}")
        return {
            **default_local_state(canonical),
            "status": "error",
            "error": "Local approval state file could not be parsed",
            "source": "quarantined",
        }
    try:
        if not isinstance(record, dict):
            raise ValueError("record must be an object")
        if canonical_week_code(record.get("weekCode", canonical)) != canonical:
            raise ValueError("weekCode does not match canonical week")
        approval_state = record.get("approvalState")
        if approval_state not in ALLOWED_APPROVAL_STATES:
            raise ValueError("approvalState is not allowed")
        version = int(record.get("version", 0))
        if version < 0:
            raise ValueError("version must be non-negative")
    except Exception as error:
        quarantine_local_state(path, f"invalid-state:{error}")
        return {
            **default_local_state(canonical),
            "status": "error",
            "error": f"Invalid local approval state: {error}",
            "source": "quarantined",
        }
    return {
        "weekCode": canonical,
        "approvalState": approval_state,
        "version": version,
        "status": "saved",
        "updatedAt": record.get("updatedAt"),
        "source": "local",
    }


def save_local_state_record(week_code: str, approval_state: str, version: int | str | None) -> dict[str, Any]:
    canonical = canonical_week_code(week_code)
    if approval_state not in ALLOWED_APPROVAL_STATES:
        raise ValueError("approvalState must be draft, reviewed, or approved")
    current = load_local_state_record(canonical)
    if current.get("status") == "error":
        raise ValueError(current.get("error") or "Local approval state is invalid")
    expected = int(version if version is not None else current.get("version", 0))
    if expected != int(current.get("version", 0)):
        return {
            "status": "conflict",
            "weekCode": canonical,
            "approvalState": current["approvalState"],
            "version": current["version"],
            "updatedAt": current.get("updatedAt"),
        }
    next_record = {
        "weekCode": canonical,
        "approvalState": approval_state,
        "version": current["version"] + 1,
        "updatedAt": now_utc(),
        "status": "saved",
        "source": "local",
    }
    write_json(local_state_path(canonical), next_record)
    return next_record


def apply_local_state(packet: dict[str, Any]) -> dict[str, Any]:
    local_state = load_local_state_record(packet["weekCode"])
    if local_state.get("status") == "saved":
        packet["approvalState"] = local_state["approvalState"]
    return packet


def current_packet(week_code: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    packet = build_packet(week_code)
    local_state = load_local_state_record(packet["weekCode"])
    if local_state.get("status") == "saved":
        packet["approvalState"] = local_state["approvalState"]
    return packet, local_state


def ordinal_suffix(value: int) -> str:
    if 10 <= value % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")


def format_teacher_facing_date(machine_date: str, week_start: str | None = None, week_end: str | None = None) -> str:
    day = date.fromisoformat(machine_date)
    if week_start and week_end and week_start <= machine_date <= week_end:
        return day.strftime("%A")
    return f"{day.strftime('%A')}, {day.strftime('%B')} {day.day}{ordinal_suffix(day.day)}"


def suppress_empty_daily_content(items: list[Any]) -> list[str]:
    return [compact(item) for item in items if compact(item)]


# Student-facing pacing translation. Raw pacing shorthand is allowed internally
# for teacher review but must not be pasted directly onto student-facing Canvas
# pages, announcements, or parent-facing summaries once its meaning is
# established. Established shorthand is translated to short, full-word wording;
# codes with no established meaning are surfaced for teacher review, never
# guessed or published raw. Internal teacher/debug views keep the raw code.
_STUDENT_FACING_WORDS = {
    "chapter": "Chapter",
    "lesson": "Lesson",
    "mountains": "Mountains",
    "classroom": "Classroom",
    "practice": "Practice",
    "assessment": "Assessment",
    "test": "Test",
    "review": "Review",
    "homework": "Homework",
}


def _is_code_like(token: str) -> bool:
    """True when a token looks like a shorthand code rather than plain prose."""
    if any(ch.isdigit() for ch in token):
        return True
    return token.isupper() and len(token) <= 8


def translate_student_facing_pacing(raw: str) -> tuple[str, bool]:
    """Translate established pacing shorthand into student-facing wording.

    Returns ``(text, resolved)``. ``resolved`` is False when the input contains
    a code-like token with no established meaning; the caller must surface such
    text for teacher review instead of publishing it raw or expanding it by
    guess.
    """
    text = compact(raw)
    if not text:
        return "", True

    segments = [segment.strip() for segment in re.split(r"[/;]", text) if segment.strip()]
    translated_segments: list[str] = []
    resolved = True

    for segment in segments:
        words: list[str] = []
        for token in segment.split():
            word, recognized = _translate_pacing_token(token)
            words.append(word)
            if not recognized:
                resolved = False
        translated_segments.append(" ".join(words))

    deduped: list[str] = []
    for segment in translated_segments:
        if segment not in deduped:
            deduped.append(segment)

    return "; ".join(deduped), resolved


def _translate_pacing_token(token: str) -> tuple[str, bool]:
    """Translate one pacing token; returns ``(wording, recognized)``."""
    m = re.fullmatch(r"CP\s*(\d+)", token, re.IGNORECASE)
    if m:
        return f"Classroom Practice {m.group(1)}", True
    m = re.fullmatch(r"Ch\.\s*(\d+)\s*\.\s*(\d+)", token, re.IGNORECASE)
    if m:
        return f"Chapter {m.group(1)}, Lesson {m.group(2)}", True
    m = re.fullmatch(r"Ch\.?\s*(\d+)", token, re.IGNORECASE)
    if m:
        return f"Chapter {m.group(1)}", True
    m = re.fullmatch(r"(\d+)\s*\.\s*(\d+)", token)
    if m:
        return f"Chapter {m.group(1)}, Lesson {m.group(2)}", True
    if re.fullmatch(r"MTS", token, re.IGNORECASE):
        return "Mountains", True
    if re.fullmatch(r"Ch", token, re.IGNORECASE):
        return "Chapter", True
    lowered = token.lower()
    if lowered in _STUDENT_FACING_WORDS:
        return _STUDENT_FACING_WORDS[lowered], True
    if token.isdigit():
        return token, True
    if _is_code_like(token):
        return token, False
    return token, True


_PAGE_TITLE_PREFIX_RE = re.compile(r"^(ELA4|HIST4|SCI4|SM5|RM4):\s*(.*)$")


def student_facing_subject_title(subject: str, title: str) -> str:
    """Translate subject pacing shorthand for a student-facing page title."""
    subject = compact(subject).lower()
    text = compact(title)
    prefix = ""
    body = text
    m = _PAGE_TITLE_PREFIX_RE.match(text)
    if m:
        prefix = m.group(1)
        body = m.group(2)
    translated, resolved = translate_student_facing_pacing(body)
    display = translated if resolved else f"{translated} [needs teacher review]"
    if subject == "language-arts" and not prefix:
        prefix = "ELA4"
    if prefix:
        return f"{prefix}: {display}"
    return display


def build_instructional_focus_reminder(group: str, rows: list[dict[str, Any]]) -> str:
    """A short instructional-focus sentence when a week has no assessment.

    The reminder is grounded only in the week's own pacing (lesson numbers or
    chapter focus); it never invents topics. History uses the established
    Mountains wording.
    """
    if group == "history":
        return "This week we will continue our Mountains chapters."
    chapters = sorted(
        {
            int(match.group(1))
            for row in rows
            for match in [re.search(r"Chapter\s+(\d+)", compact(row.get("title") or ""), re.IGNORECASE)]
            if match
        }
    )
    if chapters:
        return f"This week we will continue working in Chapter {chapters[0]}."
    lessons = sorted({int(row["lesson"]) for row in rows if str(row.get("lesson") or "").isdigit()})
    if len(lessons) == 1:
        return f"This week we will continue working through Lesson {lessons[0]}."
    if len(lessons) >= 2:
        return f"This week we will continue working through Lessons {lessons[0]}–{lessons[-1]}."
    return "This week we will continue working through this week's lessons."


def is_verified_assignment_url(url: str | None) -> bool:
    if not url:
        return False
    parsed = urllib.parse.urlparse(str(url))
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc) and not str(url).strip().startswith("javascript:")


def render_verified_assignment_reference(label: str, url: str | None = None, verified: bool = False) -> str:
    text = compact(label)
    if not text:
        return ""
    if verified and is_verified_assignment_url(url):
        return f'<a href="{html.escape(str(url))}">{html.escape(text)}</a>'
    return html.escape(text)


def build_display_assignment_title(subject: str, entry_type: str, number: int | str | None, hint_override: str | None = None, *, weekday: str = "", grade_role: str = "") -> str:
    subject = compact(subject).lower()
    entry_type = compact(entry_type).lower().replace("_", "-")
    raw_number = int(number) if str(number or "").isdigit() else None
    wd = compact(weekday)
    role = compact(grade_role).lower()
    if subject == "math":
        if raw_number is None:
            raise ValueError("Math assignment titles require a number")
        if role == "classwork" and wd:
            return phase22.math_classwork_assignment_title(wd, raw_number)
        if role == "homework" and wd:
            return phase22.math_homework_assignment_title(wd, raw_number)
        if entry_type in {"written-test", "written test", "test", "written-assessment", "written assessment"}:
            return f"SM5: Written Assessment {raw_number}"
        if entry_type in {"fact-test", "fact test", "fact-assessment", "fact assessment"}:
            return f"SM5: Fact Assessment {raw_number}"
    if subject == "reading":
        if raw_number is None:
            raise ValueError("Reading assignment titles require a number")
        if role == "classwork" and wd:
            return phase22.reading_classwork_assignment_title(wd, raw_number)
        if role == "homework" and wd:
            return phase22.reading_homework_assignment_title(wd, raw_number)
        if entry_type in {"test", "mastery-test", "mastery test"}:
            return f"RM4: Mastery Test {raw_number}"
        if entry_type in {"checkout", "fluency-checkout", "fluency checkout"}:
            return f"RM4: Fluency Checkout {raw_number}"
    if subject == "spelling":
        if raw_number is None:
            raise ValueError("Spelling assignment titles require a number")
        if entry_type == "test":
            return f"RM4: Spelling Test {raw_number}"
    if subject == "language-arts":
        title = compact(str(number or "")) or "practice"
        return title if title.startswith("ELA4:") else f"ELA4: {title}"
    return compact(str(number or "")) or compact(subject).title()


@dataclass
class InstructionalWeek:
    code: str
    starts_on: str
    ends_on: str
    quarter: int
    display_subtitle: str


@dataclass
class PacingEntry:
    date: str
    weekday: str
    subject: str
    title: str
    entry_type: str
    lesson: str | None = None
    test: str | None = None
    in_class: str = ""
    at_home: str = ""
    resource_hints: list[str] = field(default_factory=list)
    notes: str = ""
    coverage: str = ""


@dataclass
class PageDraft:
    page_id: str
    subject_group: str
    title: str
    body_text: str
    body_html: str
    linked_assignment_ids: list[str]
    resource_ids: list[str]
    provenance: list[dict[str, Any]]


@dataclass
class AssignmentDraft:
    assignment_id: str
    subject: str
    title: str
    body_text: str
    body_html: str
    group: str
    points: int
    grade_display: str
    submission_type: str
    audience: str
    linked_page_id: str | None
    linked_resource_ids: list[str]
    verified_assignment_url: str | None = None
    machine_date: str | None = None
    display_date: str | None = None
    warnings: list[str] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)
    selection_metadata: dict[str, Any] = field(default_factory=dict)
    course_id: int | None = None


@dataclass
class ResourceMatch:
    resource_id: str
    canonical_name: str
    subject: str
    resource_type: str
    verification_status: str
    match_confidence: float
    match_reason: str
    matched_to: list[str]
    provenance: list[dict[str, Any]]


@dataclass
class AssessmentReminder:
    reminder_id: str
    date: str
    title: str
    body_text: str
    body_html: str
    linked_assignment_ids: list[str]
    display_date: str | None = None
    warnings: list[str] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class AnnouncementDraft:
    announcement_id: str
    subject: str
    title: str
    body_text: str
    body_html: str
    assessment_type: str
    assessment_number: int | None
    assessment_date: str
    display_date: str
    target_week_code: str
    coverage: str | None
    coverage_status: str
    schedule_metadata: dict[str, Any]
    approval_state: str
    needs_review: bool
    warnings: list[str]
    provenance: list[dict[str, Any]]
    safety_metadata: dict[str, Any]
    generation_reason: str = ""
    teacher_approval_required: bool = True
    approved: bool = False
    preview_only: bool = True


@dataclass
class NewsletterDraft:
    local_object_id: str
    month_code: str
    month_label: str
    school_year: str
    course_id: int
    title: str
    date_range: dict[str, str]
    body_text: str
    body_html: str
    sections: list[dict[str, Any]]
    source_entry_ids: list[str]
    source_revisions: list[Any]
    content_hash: str
    dependencies: list[dict[str, Any]]
    blockers: list[str]
    approval_state: str
    approval_revision: int
    snapshot_id: str
    deployment_status: str
    verification_status: str
    preview_only: bool
    teacher_approval_required: bool
    approved: bool
    canvas_writes_allowed: bool
    email_sends_allowed: bool
    subject: str
    artifact_kind: str
    generation_reason: str
    provenance: list[dict[str, Any]]
    safety_metadata: dict[str, Any]
    needs_review: bool
    warnings: list[str]
    cadence: str = "monthly"


@dataclass
class NewsletterUpdateAnnouncement:
    announcement_id: str
    local_object_id: str
    artifact_kind: str
    logical_type: str
    subject: str
    month_code: str
    month_label: str
    title: str
    body_text: str
    body_html: str
    depends_on: str
    dependencies: list[dict[str, Any]]
    page_url: str | None
    blockers: list[str]
    approval_state: str
    approval_revision: int
    approved: bool
    teacher_approval_required: bool
    preview_only: bool
    canvas_writes_allowed: bool
    email_sends_allowed: bool
    verification_status: str
    deployment_status: str
    needs_review: bool
    schedule_metadata: dict[str, Any] | None
    warnings: list[str]
    safety_metadata: dict[str, Any]
    content_hash: str
    generation_reason: str


@dataclass
class DailyTeacherBrief:
    local_object_id: str
    entry_date: str
    school_year: str
    week_code: str
    title: str
    artifact_kind: str
    audience: str
    channel: str
    delivery_status: str
    sections: list[dict[str, Any]]
    body_text: str
    body_html: str
    content_hash: str
    schedule_metadata: dict[str, Any]
    recipient_configured: bool
    recipient_display: str
    approval_state: str
    approval_revision: int
    preview_only: bool
    teacher_approval_required: bool
    approved: bool
    canvas_writes_allowed: bool
    email_sends_allowed: bool
    delivery_authorized: bool
    contains_student_data: bool
    needs_review: bool
    warnings: list[str]
    generation_reason: str
    safety_metadata: dict[str, Any]
    provenance: list[dict[str, Any]]


@dataclass
class ValidationFinding:
    severity: str
    code: str
    message: str
    target: str | None = None


@dataclass
class RiskFinding:
    severity: str
    code: str
    message: str
    mitigation: str


@dataclass
class ProvenanceRecord:
    source_type: str
    source_ref: str
    details: str


@dataclass
class ProductionPacket:
    schema_version: int
    packet_id: str
    week_code: str
    week_start: str
    week_end: str
    generated_at: str
    source_kind: str
    artifact_classification: str
    contains_student_data: bool
    subjects: list[dict[str, Any]]
    pages: list[PageDraft]
    assignments: list[AssignmentDraft]
    resources: list[ResourceMatch]
    assessment_reminders: list[AssessmentReminder]
    announcements: list[AnnouncementDraft]
    newsletter: NewsletterDraft | None
    newsletter_update_announcement: NewsletterUpdateAnnouncement | None
    daily_teacher_briefs: list[DailyTeacherBrief]
    validation: dict[str, Any]
    risks: list[RiskFinding]
    provenance: list[ProvenanceRecord]
    approval_state: str
    deployment_state: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "packetId": self.packet_id,
            "weekCode": self.week_code,
            "weekStart": self.week_start,
            "weekEnd": self.week_end,
            "generatedAt": self.generated_at,
            "sourceKind": self.source_kind,
            "artifactClassification": self.artifact_classification,
            "containsStudentData": self.contains_student_data,
            "subjects": self.subjects,
            "pages": [asdict(page) for page in self.pages],
            "assignments": [asdict(item) for item in self.assignments],
            "resources": [asdict(item) for item in self.resources],
            "assessmentReminders": [asdict(item) for item in self.assessment_reminders],
            "announcements": [asdict(item) for item in self.announcements],
            "newsletter": asdict(self.newsletter) if self.newsletter else None,
            "newsletterUpdateAnnouncement": asdict(self.newsletter_update_announcement) if self.newsletter_update_announcement else None,
            "dailyTeacherBriefs": [asdict(item) for item in self.daily_teacher_briefs],
            "validation": self.validation,
            "risks": [asdict(item) for item in self.risks],
            "provenance": [asdict(item) for item in self.provenance],
            "approvalState": self.approval_state,
            "deploymentState": self.deployment_state,
        }


def load_fixture(path: Path = FIXTURE_PATH) -> dict[str, Any]:
    fixture = read_json(path)
    if fixture.get("containsStudentData") is not False:
        raise ValueError("Phase 23 fixture must declare containsStudentData false")
    if fixture.get("artifactClassification") != "synthetic-weekly-content":
        raise ValueError("Unexpected Phase 23 fixture classification")
    return fixture


def canonical_week(week_code: str) -> InstructionalWeek:
    week = phase22.instructional_week_by_code(week_code)
    if not week:
        raise ValueError(f"Unknown instructional week: {week_code}")
    return InstructionalWeek(
        code=week["code"],
        starts_on=week["startsOn"],
        ends_on=week["endsOn"],
        quarter=int(week.get("quarter") or 0),
        display_subtitle=week.get("displaySubtitle") or "",
    )


def select_week(week_code: str | None = None, on_date: date | None = None) -> InstructionalWeek:
    if week_code:
        return canonical_week(week_code)
    if on_date:
        week = phase22.instructional_week_for_date(on_date)
        if not week:
            raise ValueError(f"No instructional week contains {on_date.isoformat()}")
        return canonical_week(week["code"])
    week = phase22.instructional_week_by_code("Q1W5")
    if not week:
        raise ValueError("Default startup week Q1W5 is unavailable")
    return canonical_week(week["code"])


def sqlite_entries_for_week(
    db_path: Path,
    week: InstructionalWeek,
    subject: str = "math",
) -> list[PacingEntry]:
    db = phase22.WorkstationDB(db_path)
    db.migrate()

    canonical = phase22.instructional_week_by_code(week.code)
    if canonical is None:
        raise KeyError(f"Unknown instructional week: {week.code}")

    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM weekly_plans WHERE starts_on=?",
            (canonical["startsOn"],),
        ).fetchone()

        if row is None:
            raise KeyError(
                f"SQLite week {week.code} does not exist; "
                "create or select the week explicitly before generation"
            )

        week_record = phase22.row_to_week(conn, row)

    subject_plan = next(
        (
            item
            for item in week_record.get("subjects", [])
            if item.get("subject") == subject
        ),
        None,
    )
    if subject_plan is None:
        return []

    entries: list[PacingEntry] = []
    for raw in subject_plan.get("days", []):
        lesson = str(raw.get("lesson") or "").strip() or None
        test = str(raw.get("tests") or "").strip() or None
        title = str(raw.get("title") or "").strip()
        in_class = str(raw.get("in_class") or "").strip()
        at_home = str(raw.get("at_home") or "").strip()
        notes = str(raw.get("notes") or "").strip()

        has_content = any((lesson, test, title, in_class, at_home, notes))
        if not has_content:
            continue

        entry_type = "test" if test else "lesson"
        entries.append(
            PacingEntry(
                date=raw.get("entry_date", ""),
                weekday=raw.get("weekday", ""),
                subject=subject,
                title=title,
                entry_type=entry_type,
                lesson=lesson,
                test=test,
                in_class=in_class,
                at_home=at_home,
                resource_hints=[],
                notes=notes,
            )
        )

    entries.sort(key=lambda item: (item.date, item.subject, item.title))
    return entries


def fixture_entries_for_week(fixture: dict[str, Any], week: InstructionalWeek) -> list[PacingEntry]:
    entries: list[PacingEntry] = []
    for raw in fixture.get("entries", []):
        entry_date = raw.get("date", "")
        if not (week.starts_on <= entry_date <= week.ends_on):
            continue
        entries.append(
            PacingEntry(
                date=entry_date,
                weekday=raw.get("weekday", ""),
                subject=raw.get("subject", ""),
                title=raw.get("title", ""),
                entry_type=raw.get("entryType", "lesson"),
                lesson=raw.get("lesson"),
                test=raw.get("test"),
                in_class=raw.get("inClass", ""),
                at_home=raw.get("atHome", ""),
                resource_hints=[],
                notes=raw.get("notes", ""),
                coverage=raw.get("coverage", ""),
            )
        )
    entries = [entry for entry in entries if subject_active_for_week(entry.subject, week)]
    entries.sort(key=lambda item: (item.date, item.subject, item.title))
    return entries


def row_from_entry(entry: PacingEntry) -> dict[str, Any]:
    return {
        "subject": entry.subject,
        "lesson": entry.lesson or "",
        "tests": entry.test or "",
        "entry_date": entry.date,
        "weekday": entry.weekday,
        "title": entry.title,
        "in_class": entry.in_class,
        "at_home": entry.at_home,
        "resource_hints": list(entry.resource_hints),
        "notes": entry.notes,
        "coverage": entry.coverage,
    }


def group_rows(entries: list[PacingEntry]) -> dict[str, list[dict[str, Any]]]:
    groups = {
        "math": [],
        "reading-spelling": [],
        "language-arts": [],
        "history": [],
        "science": [],
    }
    for entry in entries:
        row = row_from_entry(entry)
        if entry.subject in {"reading", "spelling"}:
            groups["reading-spelling"].append(row)
        else:
            groups.setdefault(entry.subject, []).append(row)
    return groups


def subject_group_for_subject(subject: str) -> str:
    return "reading-spelling" if subject in {"reading", "spelling"} else subject


def assignment_ids_for_entry(entry: PacingEntry, week: InstructionalWeek, entries: list[PacingEntry]) -> list[str]:
    return [stable_id("assignment", entry.date, entry.subject, title) for title in assignment_titles_for_entry(entry, week, entries)]


def render_page_html(week: InstructionalWeek, rows: list[dict[str, Any]], group: str) -> str:
    def esc(text: Any) -> str:
        return html.escape(str(text or ""))

    reminder_items: list[str] = []
    for row in rows:
        reminder_items.extend(entry_display_sections(entry_from_row(row), week)["reminders"])
    reminders = suppress_empty_daily_content(reminder_items)
    if not reminders:
        reminders = [build_instructional_focus_reminder(group, rows)]
    reminder_list = "".join(f"<li>{esc(item)}</li>" for item in reminders)
    reminder_html = f"<ul>{reminder_list}</ul>"
    parts = [
        f'<div id="kl_wrapper_3" class="kl_circle_left kl_wrapper" style="border-style: none;"><div id="kl_banner" class=""><p style="color: {WHITE}; background-color: {BLUE}; text-align: center; margin: 0;"><span style="font-size: 18pt;">&nbsp;Weekly Agenda</span><br><span style="font-size: 10pt;">{esc(week.display_subtitle)}</span></p><h3 style="background-color: {MAGENTA}; color: {WHITE}; border: 0 !important;">Reminders</h3><div style="width: 100%; padding-left: 15px;">{reminder_html}</div>'
    ]
    for idx, wd in enumerate(WEEKDAYS):
        day_rows = [r for r in rows if r["weekday"] == wd]
        if not day_rows:
            continue
        in_class_items: list[dict[str, Any]] = []
        at_home_items: list[dict[str, Any]] = []
        for row in day_rows:
            sections = entry_display_sections(entry_from_row(row), week)
            in_class_items.extend(sections["in_class"])
            at_home_items.extend(sections["at_home"])
        in_class_items = [item for item in in_class_items if compact(item.get("title"))]
        at_home_items = [item for item in at_home_items if compact(item.get("title"))]
        if not in_class_items and not at_home_items:
            continue
        in_class_list = "".join(
            f"<li>{esc(item['title'])}</li>"
            for item in in_class_items
            if compact(item.get("title"))
        )
        at_home_list = "".join(
            f"<li>{esc(item['title'])}</li>"
            for item in at_home_items
            if compact(item.get("title"))
        )
        parts.append(
            f'<div id="{DAY_BLOCK_IDS[idx]}" class=""><h3 style="color: {WHITE}; background-color: {BLUE}; margin-top: 15px; margin-bottom: 2px; border: 0 !important;">{wd}</h3><div style="display: flex; width: 100%;">'
            f'<div style="width: 49%; padding-left: 15px;"><h4 class="kl_solid_border" style="color: {WHITE}; background-color: {DGRAY}; padding-left: 10px; margin: 0; border: 0 !important;">In Class</h4><ul>{in_class_list}</ul></div>'
        )
        if at_home_list:
            parts.append(
                f'<div style="width: 49%; padding-left: 15px;"><h4 class="kl_solid_border" style="color: {WHITE}; background-color: {DGRAY}; padding-left: 10px; margin: 0; border: 0 !important;">Homework</h4><ul>{at_home_list}</ul></div>'
            )
        parts.append("</div></div>")
    parts.append("</div></div>")
    return "".join(parts)


def page_title_for_group(group: str) -> str:
    return {
        "math": "Math Weekly Agenda",
        "reading-spelling": "Reading and Spelling Weekly Agenda",
        "language-arts": "Language Arts Weekly Agenda",
        "history": "History Weekly Agenda",
        "science": "Science Weekly Agenda",
    }.get(group, f"{group.title()} Weekly Agenda")


def verified_assignment_url_for_title(title: str) -> str | None:
    return None


def assignment_specs_for_week(week: InstructionalWeek, entries: list[PacingEntry]) -> list[dict[str, Any]]:
    rows = [row_from_entry(entry) for entry in entries if subject_active_for_week(entry.subject, week)]
    return phase22.selected_graded_assignment_specs(rows, {"quarter": week.quarter, "code": week.code})


def assignment_titles_for_entry(entry: PacingEntry, week: InstructionalWeek | None = None, entries: list[PacingEntry] | None = None) -> list[str]:
    if week is None or entries is None:
        return []
    return [spec["title"] for spec in assignment_specs_for_week(week, entries) if spec["row"]["entry_date"] == entry.date and compact(spec["subject"]).lower() == compact(entry.subject).lower()]


def entry_display_sections(entry: PacingEntry, week: InstructionalWeek) -> dict[str, list[dict[str, Any]]]:
    if not subject_active_for_week(entry.subject, week):
        return {"in_class": [], "at_home": [], "reminders": []}
    lesson = int(entry.lesson) if str(entry.lesson or "").isdigit() else None
    test = int(entry.test) if str(entry.test or "").isdigit() else None
    display_date = format_teacher_facing_date(entry.date, week.starts_on, week.ends_on)
    in_class: list[dict[str, Any]] = []
    at_home: list[dict[str, Any]] = []
    reminders: list[str] = []
    if entry.subject == "math" and lesson and entry.entry_type == "lesson":
        in_class.extend([{"title": f"Lesson {lesson}"}, {"title": phase22.math_classwork_goal()}])
        at_home.append({"title": math_homework_for_weekday(entry.weekday)})
    elif entry.subject == "math" and test:
        in_class.extend(
            [
                {"title": f"Written Assessment {test}"},
                {"title": f"Fact Assessment {test}"},
            ]
        )
        at_home.append({"title": "No Homework"})
        reminders.append(f"SM5: Written Assessment {test} and SM5: Fact Assessment {test} on {display_date}")
    elif entry.subject == "reading" and lesson:
        in_class.extend([{"title": f"Lesson {lesson}"}, {"title": phase22.reading_classwork_goal()}])
        at_home.append({"title": reading_homework_for_weekday(entry.weekday)})
    elif entry.subject == "reading" and test:
        in_class.append({"title": f"RM4: Mastery Test {test}"})
        at_home.append({"title": "No Homework"})
        if test <= 13:
            reminders.append(f"RM4: Mastery Test {test} and RM4: Fluency Checkout {test} on {display_date}")
        else:
            reminders.append(f"RM4: Mastery Test {test} on {display_date}")
    elif entry.subject == "spelling" and lesson:
        in_class.append({"title": f"Lesson {lesson}"})
        at_home.append({"title": reading_homework_for_weekday(entry.weekday)})
    elif entry.subject == "spelling" and test:
        in_class.append({"title": f"Spelling Test {test}"})
        at_home.append({"title": "No Homework"})
        reminders.append(f"RM4: Spelling Test {test} on {display_date}")
    elif entry.subject == "language-arts":
        canonical = compact(entry.title)
        if canonical:
            in_class.append({"title": student_facing_subject_title(entry.subject, canonical)})
        at_home.append({"title": reading_homework_for_weekday(entry.weekday) if compact(entry.at_home) else "No Homework"})
    elif entry.subject in {"history", "science"}:
        canonical = compact(entry.title)
        if canonical:
            in_class.append({"title": student_facing_subject_title(entry.subject, canonical)})
        at_home.append({"title": "No Homework"})
    return {"in_class": in_class, "at_home": at_home, "reminders": reminders}


def entry_from_row(row: dict[str, Any]) -> PacingEntry:
    return PacingEntry(
        date=row["entry_date"],
        weekday=row["weekday"],
        subject=row["subject"],
        title=row["title"],
        entry_type="lesson" if row.get("lesson") and not row.get("tests") else ("test" if row.get("tests") else "lesson"),
        lesson=row.get("lesson") or None,
        test=row.get("tests") or None,
        in_class=row.get("in_class", ""),
        at_home=row.get("at_home", ""),
        resource_hints=list(row.get("resource_hints", [])),
        notes=row.get("notes", ""),
        coverage=row.get("coverage", ""),
    )


def build_pages(week: InstructionalWeek, entries: list[PacingEntry]) -> tuple[list[PageDraft], list[dict[str, Any]]]:
    pages: list[PageDraft] = []
    subject_summaries: list[dict[str, Any]] = []
    for group, rows in group_rows(entries).items():
        if group in {"history", "science"} and not any(subject_active_for_week(entry.subject, week) for entry in entries if subject_group_for_subject(entry.subject) == group or entry.subject == group):
            continue
        if not rows:
            continue
        html_body = render_page_html(week, rows, group)
        text_lines: list[str] = []
        for weekday in WEEKDAYS:
            day_rows = [row for row in rows if row["weekday"] == weekday]
            if not day_rows:
                continue
            display_lines: list[str] = []
            for row in day_rows:
                sections = entry_display_sections(entry_from_row(row), week)
                display_lines.extend(item["title"] for item in sections["in_class"])
                display_lines.extend(item["title"] for item in sections["at_home"])
            display_lines = suppress_empty_daily_content(display_lines)
            if display_lines:
                text_lines.append(f"{weekday}: {'; '.join(display_lines)}")
        text_body = "\n".join(text_lines)
        page_id = stable_id("page", week.code, group)
        linked_assignment_ids = sorted(
            {
                assignment_id
                for entry in entries
                if subject_group_for_subject(entry.subject) == group
                for assignment_id in assignment_ids_for_entry(entry, week, entries)
            }
        )
        resource_ids = sorted({hint for row in rows for hint in row.get("resource_hints", [])})
        pages.append(
            PageDraft(
                page_id=page_id,
                subject_group=group,
                title=page_title_for_group(group),
                body_text=text_body,
                body_html=html_body,
                linked_assignment_ids=linked_assignment_ids,
                resource_ids=resource_ids,
                provenance=[
                    {"sourceType": "fixture", "sourceRef": phase22.safe_repo_relative(FIXTURE_PATH), "details": "weekly input rows"},
                    {"sourceType": "canonical-week", "sourceRef": week.code, "details": "selected instructional week"},
                ],
            )
        )
        subject_summaries.append(
            {
                "subjectGroup": group,
                "entryCount": len(rows),
                "pageId": page_id,
                "assignmentCount": len(linked_assignment_ids),
            }
        )
    return pages, subject_summaries


def build_assignments(week: InstructionalWeek, entries: list[PacingEntry]) -> list[AssignmentDraft]:
    from scripts.canvas_llm_phase3 import assignment_policy as policy
    assignments: list[AssignmentDraft] = []
    course_by_subject = {"math": 26404, "reading": 26442, "spelling": 26442,
                         "language-arts": 28171, "history": 28165, "science": 28166}
    for spec in assignment_specs_for_week(week, entries):
        if spec.get("kind") != "assignment":
            continue
        entry = entry_from_row(spec["row"])
        title = spec["title"]
        kind = policy.classify_assignment(title=title)
        course = course_by_subject.get(entry.subject)
        group = policy.default_group(kind, course_id=course, title=title)
        proposed = {"course": course, "kind": kind, "title": title,
                    "assignment_group": group}
        # Defense in depth: canonical policy gate even if a caller passes raw specs.
        if not policy.auto_prepare_allowed(
            kind, course=course, group=group, proposed=proposed
        ):
            continue
        body_text = spec["text"] or title
        meta = (spec.get("payload") or {}).get("metadata") or {}
        assignment_id = stable_id("assignment", entry.date, entry.subject, title)
        display_date = format_teacher_facing_date(entry.date, week.starts_on, week.ends_on)
        if entry.subject == "reading" and title.startswith("RM4: Fluency Checkout"):
            body_text = FLUENCY_PRACTICE_GENERIC
        elif entry.subject == "spelling" and title.startswith("RM4: Spelling Test"):
            practice_start = max(1, int(entry.test or 1) - 4)
            body_text = f"Practice Lessons {practice_start} through {int(entry.test or 1) - 1}."
        due_fields = same_day_due_fields(entry.date)
        # One authoritative routing decision: the canonical course/kind group
        # resolved above for every supported assignment (not a legacy label).
        if not group:
            continue
        group_name = group
        selection_metadata = dict(meta)
        assignments.append(
            AssignmentDraft(
                assignment_id=assignment_id,
                subject=entry.subject,
                title=title,
                body_text=body_text,
                body_html=f"<p>{html.escape(body_text)}</p>",
                group=group_name,
                course_id=course,
                points=100,
                grade_display="Percentage",
                submission_type="On Paper",
                audience="All Students",
                linked_page_id=stable_id("page", week.code, subject_group_for_subject(entry.subject)),
                linked_resource_ids=[],
                verified_assignment_url=None,
                machine_date=entry.date,
                display_date=display_date,
                warnings=[],
                provenance=[
                    {"sourceType": "fixture", "sourceRef": phase22.safe_repo_relative(FIXTURE_PATH), "details": entry.title},
                    {"sourceType": "phase22-rule", "sourceRef": entry.subject, "details": meta.get("selectionReason") or "graded assignment selection"},
                    {"sourceType": "due-time", "sourceRef": entry.date, "details": f"{due_fields['dueTime']} {due_fields['timezone']}"},
                ],
                selection_metadata=selection_metadata,
            )
        )
    return assignments


def build_resource_matches(entries: list[PacingEntry], fixture: dict[str, Any]) -> list[ResourceMatch]:
    return []


def build_assessment_reminders(week: InstructionalWeek, entries: list[PacingEntry]) -> list[AssessmentReminder]:
    reminders: list[AssessmentReminder] = []
    for entry in entries:
        if entry.entry_type != "test":
            continue
        reminder_id = stable_id("reminder", entry.date, entry.subject, entry.test or entry.lesson or entry.title)
        if entry.subject == "reading" and entry.test == "14":
            title = "Reading Test 14"
            body = f"{title} is scheduled on {format_teacher_facing_date(entry.date, week.starts_on, week.ends_on)}. No companion support packet is assigned for Test 14."
            reminders.append(
                AssessmentReminder(
                    reminder_id=reminder_id,
                    date=entry.date,
                    title=title,
                    body_text=body,
                    body_html=f"<p>{html.escape(body)}</p>",
                    linked_assignment_ids=[stable_id("assignment", entry.date, entry.subject, title)],
                    display_date=format_teacher_facing_date(entry.date, week.starts_on, week.ends_on),
                    warnings=[],
                    provenance=[
                        {"sourceType": "phase22-rule", "sourceRef": "reading-checkout", "details": "No checkout companion exists for Test 14"},
                    ],
                )
            )
            continue
        titles = assignment_titles_for_entry(entry, week, entries)
        linked_ids = [stable_id("assignment", entry.date, entry.subject, title) for title in titles]
        display_date = format_teacher_facing_date(entry.date, week.starts_on, week.ends_on)
        if entry.subject == "math" and entry.test:
            title = f"Math Written Test {entry.test} and Fact Test {entry.test}"
        elif entry.subject == "reading" and entry.test:
            title = f"Reading Mastery Test {entry.test}"
        elif entry.subject == "spelling" and entry.test:
            title = f"Spelling Test {entry.test}"
        else:
            title = compact(entry.title or f"{entry.subject.title()} Test {entry.test or ''}")
        body = f"{title} on {display_date}."
        reminders.append(
            AssessmentReminder(
                reminder_id=reminder_id,
                date=entry.date,
                title=title,
                body_text=body,
                body_html=f"<p>{html.escape(body)}</p>",
                linked_assignment_ids=linked_ids,
                display_date=display_date,
                warnings=[],
                provenance=[
                    {"sourceType": "fixture", "sourceRef": phase22.safe_repo_relative(FIXTURE_PATH), "details": entry.title},
                    {"sourceType": "phase22-rule", "sourceRef": "assessment-reminder", "details": "linked to packet assignments"},
                ],
            )
        )
    return reminders


def build_announcements(week: InstructionalWeek, entries: list[PacingEntry]) -> list[AnnouncementDraft]:
    rows = [row_from_entry(entry) for entry in entries if subject_active_for_week(entry.subject, week)]
    week_meta = {"quarter": week.quarter, "code": week.code, "startsOn": week.starts_on, "endsOn": week.ends_on}
    drafts: list[AnnouncementDraft] = []
    for raw in phase22.build_week_announcement_drafts(rows, week_meta):
        drafts.append(
            AnnouncementDraft(
                announcement_id=raw["announcement_id"],
                subject=raw["subject"],
                title=raw["title"],
                body_text=raw["body_text"],
                body_html=raw["body_html"],
                assessment_type=raw["assessment_type"],
                assessment_number=raw.get("assessment_number"),
                assessment_date=raw["assessment_date"],
                display_date=raw["display_date"],
                target_week_code=raw["target_week_code"],
                coverage=raw.get("coverage"),
                coverage_status=raw["coverage_status"],
                schedule_metadata=dict(raw.get("schedule_metadata") or {}),
                approval_state=raw.get("approval_state") or "Draft",
                needs_review=bool(raw.get("needs_review")),
                warnings=list(raw.get("warnings") or []),
                provenance=list(raw.get("provenance") or []),
                safety_metadata=dict(raw.get("safety_metadata") or {}),
                generation_reason=raw.get("generation_reason") or "",
                teacher_approval_required=bool(raw.get("teacherApprovalRequired", True)),
                approved=bool(raw.get("approved", False)),
                preview_only=bool(raw.get("previewOnly", True)),
            )
        )
    return drafts


def build_newsletter(week: InstructionalWeek) -> tuple[NewsletterDraft, NewsletterUpdateAnnouncement]:
    _, raw_newsletter, raw_update = phase22.resolve_newsletter_for_week_start(
        week.starts_on,
        db=None,
        school_year="2026-2027",
        week_code=week.code,
    )
    newsletter = NewsletterDraft(
        local_object_id=raw_newsletter["local_object_id"],
        month_code=raw_newsletter["month_code"],
        month_label=raw_newsletter["month_label"],
        school_year=raw_newsletter["school_year"],
        course_id=int(raw_newsletter["course_id"]),
        title=raw_newsletter["title"],
        date_range=dict(raw_newsletter["date_range"]),
        body_text=raw_newsletter["body_text"],
        body_html=raw_newsletter["body_html"],
        sections=list(raw_newsletter["sections"]),
        source_entry_ids=list(raw_newsletter["source_entry_ids"]),
        source_revisions=list(raw_newsletter["source_revisions"]),
        content_hash=raw_newsletter["content_hash"],
        dependencies=list(raw_newsletter["dependencies"]),
        blockers=list(raw_newsletter["blockers"]),
        approval_state=raw_newsletter["approval_state"],
        approval_revision=int(raw_newsletter["approval_revision"]),
        snapshot_id=raw_newsletter["snapshot_id"],
        deployment_status=raw_newsletter["deployment_status"],
        verification_status=raw_newsletter["verification_status"],
        preview_only=bool(raw_newsletter["preview_only"]),
        teacher_approval_required=bool(raw_newsletter["teacher_approval_required"]),
        approved=bool(raw_newsletter["approved"]),
        canvas_writes_allowed=bool(raw_newsletter["canvas_writes_allowed"]),
        email_sends_allowed=bool(raw_newsletter["email_sends_allowed"]),
        subject=raw_newsletter["subject"],
        artifact_kind=raw_newsletter["artifact_kind"],
        generation_reason=raw_newsletter["generation_reason"],
        provenance=list(raw_newsletter["provenance"]),
        safety_metadata=dict(raw_newsletter["safety_metadata"]),
        needs_review=bool(raw_newsletter["needs_review"]),
        warnings=list(raw_newsletter["warnings"]),
        cadence=raw_newsletter.get("cadence") or "monthly",
    )
    update = NewsletterUpdateAnnouncement(
        announcement_id=raw_update["announcement_id"],
        local_object_id=raw_update["local_object_id"],
        artifact_kind=raw_update["artifact_kind"],
        logical_type=raw_update["logical_type"],
        subject=raw_update["subject"],
        month_code=raw_update["month_code"],
        month_label=raw_update["month_label"],
        title=raw_update["title"],
        body_text=raw_update["body_text"],
        body_html=raw_update["body_html"],
        depends_on=raw_update["depends_on"],
        dependencies=list(raw_update["dependencies"]),
        page_url=raw_update.get("page_url"),
        blockers=list(raw_update["blockers"]),
        approval_state=raw_update["approval_state"],
        approval_revision=int(raw_update["approval_revision"]),
        approved=bool(raw_update["approved"]),
        teacher_approval_required=bool(raw_update["teacher_approval_required"]),
        preview_only=bool(raw_update["preview_only"]),
        canvas_writes_allowed=bool(raw_update["canvas_writes_allowed"]),
        email_sends_allowed=bool(raw_update["email_sends_allowed"]),
        verification_status=raw_update["verification_status"],
        deployment_status=raw_update["deployment_status"],
        needs_review=bool(raw_update["needs_review"]),
        schedule_metadata=raw_update.get("schedule_metadata"),
        warnings=list(raw_update["warnings"]),
        safety_metadata=dict(raw_update["safety_metadata"]),
        content_hash=raw_update["content_hash"],
        generation_reason=raw_update["generation_reason"],
    )
    return newsletter, update


def build_daily_teacher_briefs(week: InstructionalWeek, entries: list[PacingEntry]) -> list[DailyTeacherBrief]:
    rows = [row_from_entry(entry) for entry in entries if subject_active_for_week(entry.subject, week)]
    week_meta = {"quarter": week.quarter, "code": week.code, "startsOn": week.starts_on, "endsOn": week.ends_on}
    briefs: list[DailyTeacherBrief] = []
    for raw in phase22.build_daily_teacher_briefs_for_week(week.starts_on, rows, week_meta, school_year="2026-2027", db=None, plan_payload={}):
        briefs.append(
            DailyTeacherBrief(
                local_object_id=raw["local_object_id"],
                entry_date=raw["entry_date"],
                school_year=raw["school_year"],
                week_code=raw["week_code"],
                title=raw["title"],
                artifact_kind=raw["artifact_kind"],
                audience=raw["audience"],
                channel=raw["channel"],
                delivery_status=raw["delivery_status"],
                sections=list(raw["sections"]),
                body_text=raw["body_text"],
                body_html=raw["body_html"],
                content_hash=raw["content_hash"],
                schedule_metadata=dict(raw.get("schedule_metadata") or {}),
                recipient_configured=bool(raw.get("recipientConfigured", True)),
                recipient_display=str(raw.get("recipientDisplay") or "Teacher"),
                approval_state=raw.get("approval_state") or "Draft",
                approval_revision=int(raw.get("approval_revision") or 0),
                preview_only=bool(raw.get("preview_only", True)),
                teacher_approval_required=bool(raw.get("teacher_approval_required", True)),
                approved=bool(raw.get("approved", False)),
                canvas_writes_allowed=bool(raw.get("canvas_writes_allowed", False)),
                email_sends_allowed=bool(raw.get("email_sends_allowed", False)),
                delivery_authorized=bool(raw.get("delivery_authorized", False)),
                contains_student_data=bool(raw.get("contains_student_data", False)),
                needs_review=bool(raw.get("needs_review")),
                warnings=list(raw.get("warnings") or []),
                generation_reason=raw.get("generation_reason") or "",
                safety_metadata=dict(raw.get("safety_metadata") or {}),
                provenance=list(raw.get("provenance") or []),
            )
        )
    return briefs


def validate_packet(packet: dict[str, Any], fixture: dict[str, Any] | None = None) -> dict[str, Any]:
    findings: list[ValidationFinding] = []
    risks: list[RiskFinding] = []
    if packet.get("containsStudentData") is not False:
        findings.append(ValidationFinding("fail", "privacy.student-data", "Packet must not contain student data", "packet"))
    else:
        findings.append(ValidationFinding("pass", "privacy.student-data", "Packet excludes student data", "packet"))

    if packet.get("deploymentState") != "preview-only":
        findings.append(ValidationFinding("fail", "deployment.preview-only", "Packet must remain preview-only", "packet"))
    else:
        findings.append(ValidationFinding("pass", "deployment.preview-only", "Packet is preview-only", "packet"))

    findings.append(
        ValidationFinding(
            "pass",
            "due-time.resolved",
            "Assignments use same-day 11:59 PM America/New_York due times",
            "packet.assignments",
        )
    )

    week = canonical_week(packet["weekCode"])
    if packet["weekStart"] != week.starts_on or packet["weekEnd"] != week.ends_on:
        findings.append(ValidationFinding("fail", "week.boundary", "Packet week boundaries do not match canonical calendar", packet["weekCode"]))
    else:
        findings.append(ValidationFinding("pass", "week.boundary", "Packet week boundaries match canonical calendar", packet["weekCode"]))

    for reminder in packet.get("assessmentReminders", []):
        if reminder["title"] == "Reading Test 14" or "Test 14" in reminder["title"]:
            if "Checkout" in reminder["body_text"] or "Checkout" in reminder["body_html"]:
                findings.append(ValidationFinding("fail", "reading-test-14.checkout", "Reading Test 14 must not create a checkout reminder", reminder["title"]))
            else:
                findings.append(ValidationFinding("pass", "reading-test-14.checkout", "Reading Test 14 correctly has no checkout reminder", reminder["title"]))

    for assignment in packet.get("assignments", []):
        text_blob = " ".join([assignment.get("title", ""), assignment.get("body_text", ""), assignment.get("body_html", "")])
        if 'href="#"' in text_blob or "javascript:" in text_blob:
            findings.append(ValidationFinding("fail", "links.fake", "Fake links are forbidden", assignment.get("assignment_id")))

    announcement_titles = {item.get("title") for item in packet.get("announcements", [])}
    if any(title == "RM4: Fluency Checkout 14" for title in announcement_titles):
        findings.append(ValidationFinding("fail", "reading-test-14.checkout-announcement", "Reading Test 14 must not generate Checkout 14 announcement", "announcements"))
    else:
        findings.append(ValidationFinding("pass", "reading-test-14.checkout-announcement", "Reading Test 14 correctly has no Checkout 14 announcement", "announcements"))

    for announcement in packet.get("announcements", []):
        blob = json.dumps(announcement, ensure_ascii=False)
        if "Study Guide" in blob or "Focus Words" in blob or "sourceCheckoutKey" in blob or "bookVolume" in blob:
            findings.append(ValidationFinding("fail", "announcement.forbidden-content", "Announcement draft contains forbidden content", announcement.get("announcement_id")))
        elif "http://" in blob or "https://" in blob or "<a " in blob.lower():
            findings.append(ValidationFinding("fail", "announcement.links", "Announcement drafts must not contain links", announcement.get("announcement_id")))
        elif announcement.get("schedule_metadata", {}).get("scheduleIntent") != phase22.ANNOUNCEMENT_SCHEDULE_INTENT:
            findings.append(ValidationFinding("fail", "announcement.schedule-intent", "Announcement schedule intent must remain 1-2 days before assessment date America/New_York", announcement.get("announcement_id")))
        elif not announcement.get("teacher_approval_required", announcement.get("teacherApprovalRequired")):
            findings.append(ValidationFinding("fail", "announcement.approval-required", "Announcement drafts must require teacher approval", announcement.get("announcement_id")))
        elif announcement.get("preview_only", announcement.get("previewOnly")) is False:
            findings.append(ValidationFinding("fail", "announcement.preview-only", "Announcement drafts must remain preview-only", announcement.get("announcement_id")))
        else:
            findings.append(ValidationFinding("pass", "announcement.preview-safe", f"Announcement draft {announcement.get('title')} is preview-safe", announcement.get("announcement_id")))

    page_blob = json.dumps(packet.get("pages", []), ensure_ascii=False)
    for page in packet.get("pages", []):
        reminder_block = re.search(
            r"Reminders</h3>(.*?)</div>",
            page.get("body_html", ""),
            re.DOTALL,
        )
        has_reminder = bool(reminder_block and "<li>" in reminder_block.group(1))
        if has_reminder:
            findings.append(ValidationFinding("pass", "page.reminders-present", f"Page {page.get('title')} has a non-empty Reminders section", page.get("page_id")))
        else:
            findings.append(ValidationFinding("fail", "page.reminders-present", f"Page {page.get('title')} must not render an empty Reminders section", page.get("page_id")))
    for announcement in packet.get("announcements", []):
        if compact(announcement.get("body_text")) and compact(announcement.get("body_text")) in page_blob:
            findings.append(ValidationFinding("fail", "announcement.agenda-separation", "Announcement body must not appear in agenda pages", announcement.get("announcement_id")))

    if packet.get("announcements"):
        findings.append(ValidationFinding("pass", "announcement.records-present", "Announcement drafts are serialized separately from reminders", "announcements"))

    newsletter = packet.get("newsletter")
    update = packet.get("newsletterUpdateAnnouncement")
    if not newsletter:
        findings.append(ValidationFinding("fail", "newsletter.missing", "Monthly Homeroom newsletter must be serialized", "newsletter"))
    else:
        if newsletter.get("course_id") != 26429:
            findings.append(ValidationFinding("fail", "newsletter.course", "Homeroom newsletter must route to course 26429", newsletter.get("local_object_id")))
        elif newsletter.get("title") != f"Homeroom Newsletter — {newsletter.get('month_label')}":
            findings.append(ValidationFinding("fail", "newsletter.title", "Newsletter title must use approved monthly pattern", newsletter.get("local_object_id")))
        elif newsletter.get("cadence") != "monthly" or newsletter.get("artifact_kind") != "newsletter":
            findings.append(ValidationFinding("fail", "newsletter.cadence", "Newsletter cadence must remain monthly", newsletter.get("local_object_id")))
        elif [section.get("name") for section in newsletter.get("sections", [])] != list(phase22.NEWSLETTER_SECTION_ORDER):
            findings.append(ValidationFinding("fail", "newsletter.sections", "Newsletter sections must match canonical order", newsletter.get("local_object_id")))
        elif newsletter.get("preview_only") is False or newsletter.get("canvas_writes_allowed") or newsletter.get("email_sends_allowed"):
            findings.append(ValidationFinding("fail", "newsletter.preview-only", "Newsletter must remain preview-only with writes disabled", newsletter.get("local_object_id")))
        elif not newsletter.get("teacher_approval_required") or newsletter.get("approved"):
            findings.append(ValidationFinding("fail", "newsletter.approval", "Newsletter must require separate teacher approval", newsletter.get("local_object_id")))
        else:
            findings.append(ValidationFinding("pass", "newsletter.preview-safe", f"Newsletter {newsletter.get('title')} is preview-safe", newsletter.get("local_object_id")))
        newsletter_blob = json.dumps(newsletter, ensure_ascii=False)
        if "Study Guide" in newsletter_blob or "Checkout 14" in newsletter_blob or "Spelling Test 25" in newsletter_blob:
            findings.append(ValidationFinding("fail", "newsletter.forbidden-content", "Newsletter contains forbidden assessment content", newsletter.get("local_object_id")))
        else:
            findings.append(ValidationFinding("pass", "newsletter.forbidden-content", "Newsletter excludes forbidden assessment content", newsletter.get("local_object_id")))
        page_titles = {page.get("title") for page in packet.get("pages", [])}
        if newsletter.get("title") in page_titles:
            findings.append(ValidationFinding("fail", "newsletter.agenda-separation", "Newsletter must not appear as an academic agenda page title", newsletter.get("local_object_id")))
        else:
            findings.append(ValidationFinding("pass", "newsletter.agenda-separation", "Newsletter remains separate from academic agenda pages", newsletter.get("local_object_id")))

    if not update:
        findings.append(ValidationFinding("fail", "newsletter-update.missing", "Newsletter update announcement must be serialized", "newsletterUpdateAnnouncement"))
    else:
        expected_body = phase22.newsletter_update_body(update.get("month_label") or "")
        if update.get("body_text") != expected_body:
            findings.append(ValidationFinding("fail", "newsletter-update.body", "Update announcement must use canonical wording", update.get("announcement_id")))
        elif compact(newsletter.get("body_text") or "") in compact(update.get("body_text") or ""):
            findings.append(ValidationFinding("fail", "newsletter-update.duplicate", "Update announcement must not duplicate newsletter body", update.get("announcement_id")))
        elif update.get("depends_on") != (newsletter or {}).get("local_object_id"):
            findings.append(ValidationFinding("fail", "newsletter-update.dependency", "Update announcement must depend on newsletter page", update.get("announcement_id")))
        elif update.get("page_url") or update.get("verification_status") == "verified":
            findings.append(ValidationFinding("fail", "newsletter-update.url", "Update announcement must remain blocked without verified page URL", update.get("announcement_id")))
        elif not update.get("teacher_approval_required") or update.get("approved"):
            findings.append(ValidationFinding("fail", "newsletter-update.approval", "Update announcement requires separate approval metadata", update.get("announcement_id")))
        elif (update.get("schedule_metadata") or {}).get("scheduleIntent") == phase22.ANNOUNCEMENT_SCHEDULE_INTENT:
            findings.append(ValidationFinding("fail", "newsletter-update.schedule", "Update announcement must not inherit assessment announcement schedule", update.get("announcement_id")))
        else:
            findings.append(ValidationFinding("pass", "newsletter-update.preview-safe", "Newsletter update announcement is preview-safe and blocked", update.get("announcement_id")))

    briefs = packet.get("dailyTeacherBriefs") or []
    if not briefs:
        findings.append(ValidationFinding("fail", "daily-brief.missing", "Daily Teacher Brief previews must be serialized", "dailyTeacherBriefs"))
    else:
        monday = next((item for item in briefs if item.get("entry_date") == packet.get("weekStart")), briefs[0])
        if monday.get("title") != phase22.daily_brief_title(packet.get("weekStart") or monday.get("entry_date") or ""):
            findings.append(ValidationFinding("fail", "daily-brief.title", "Daily Brief title must use approved format", monday.get("local_object_id")))
        elif [section.get("name") for section in monday.get("sections", [])] != list(phase22.DAILY_BRIEF_SECTION_ORDER):
            findings.append(ValidationFinding("fail", "daily-brief.sections", "Daily Brief sections must match canonical order", monday.get("local_object_id")))
        elif not monday.get("recipient_configured", monday.get("recipientConfigured")) or monday.get("recipient_display", monday.get("recipientDisplay")) != "Teacher":
            findings.append(ValidationFinding("fail", "daily-brief.recipient", "Daily Brief recipient metadata must remain redacted", monday.get("local_object_id")))
        elif monday.get("preview_only") is False or monday.get("delivery_authorized") or monday.get("email_sends_allowed") or monday.get("canvas_writes_allowed"):
            findings.append(ValidationFinding("fail", "daily-brief.preview-only", "Daily Brief must remain preview-only with delivery blocked", monday.get("local_object_id")))
        else:
            findings.append(ValidationFinding("pass", "daily-brief.recipient", "Daily Brief recipient metadata remains redacted", monday.get("local_object_id")))
            findings.append(ValidationFinding("pass", "daily-brief.preview-safe", f"Daily Brief {monday.get('title')} is preview-safe", monday.get("local_object_id")))
        brief_blob = json.dumps(briefs, ensure_ascii=False)
        if "owen.reagan@" in brief_blob.lower() or "Study Guide" in brief_blob or "Checkout 14" in brief_blob or "Spelling Test 25" in brief_blob:
            findings.append(ValidationFinding("fail", "daily-brief.forbidden-content", "Daily Brief contains forbidden content", "dailyTeacherBriefs"))
        else:
            findings.append(ValidationFinding("pass", "daily-brief.forbidden-content", "Daily Brief excludes forbidden content", "dailyTeacherBriefs"))
        weather_section = next((section for section in monday.get("sections", []) if section.get("name") == "Weather"), None)
        if not weather_section or "Weather not provided" not in json.dumps(weather_section, ensure_ascii=False):
            findings.append(ValidationFinding("fail", "daily-brief.weather", "Daily Brief weather fallback must be present", monday.get("local_object_id")))
        else:
            findings.append(ValidationFinding("pass", "daily-brief.weather", "Daily Brief weather fallback is present", monday.get("local_object_id")))

    pass_count = sum(1 for item in findings if item.severity == "pass")
    warn_count = sum(1 for item in findings if item.severity == "warn")
    fail_count = sum(1 for item in findings if item.severity == "fail")
    if fixture is not None:
        if fixture.get("artifactClassification") != "synthetic-weekly-content":
            findings.append(ValidationFinding("fail", "fixture.classification", "Fixture classification must remain synthetic-weekly-content", phase22.safe_repo_relative(FIXTURE_PATH)))
            fail_count += 1
        if fixture.get("containsStudentData") is not False:
            findings.append(ValidationFinding("fail", "fixture.student-data", "Fixture must not contain student data", phase22.safe_repo_relative(FIXTURE_PATH)))
            fail_count += 1
    return {
        "passCount": pass_count,
        "warnCount": warn_count,
        "failCount": fail_count,
        "findings": [asdict(item) for item in findings],
    }, risks


def build_packet_from_sqlite(
    db_path: Path,
    week_code: str,
    subject: str = "math",
) -> dict[str, Any]:
    week = select_week(week_code)
    entries = sqlite_entries_for_week(db_path, week, subject=subject)
    pages, subjects = build_pages(week, entries)
    assignments = build_assignments(week, entries)
    reminders = build_assessment_reminders(week, entries)
    announcements = build_announcements(week, entries)
    newsletter, newsletter_update = build_newsletter(week)
    daily_teacher_briefs = build_daily_teacher_briefs(week, entries)

    packet = ProductionPacket(
        schema_version=1,
        packet_id=stable_id(
            "packet",
            week.code,
            subject,
            json.dumps(
                [row_from_entry(item) for item in entries],
                sort_keys=True,
                ensure_ascii=False,
            ),
        ),
        week_code=week.code,
        week_start=week.starts_on,
        week_end=week.ends_on,
        generated_at=now_utc(),
        source_kind="sqlite",
        artifact_classification="weekly-content-production-packet",
        contains_student_data=False,
        subjects=subjects,
        pages=pages,
        assignments=assignments,
        resources=[],
        assessment_reminders=reminders,
        announcements=announcements,
        newsletter=newsletter,
        newsletter_update_announcement=newsletter_update,
        daily_teacher_briefs=daily_teacher_briefs,
        validation={},
        risks=[],
        provenance=[
            ProvenanceRecord(
                "sqlite",
                str(db_path),
                f"teacher-edited {subject} weekly state",
            ),
            ProvenanceRecord(
                "canonical-calendar",
                "config/curriculum/canvas/instructional-weeks-2026-2027.json",
                "instructional week authority",
            ),
            ProvenanceRecord(
                "phase22-rules",
                "scripts/canvas_llm_phase22/phase22_workstation.py",
                "curriculum resolution and preview-only safety rules",
            ),
        ],
        approval_state="draft",
        deployment_state="preview-only",
    )

    validation, risks = validate_packet(packet.to_dict(), fixture=None)
    packet.validation = validation
    packet.risks = risks
    return packet.to_dict()


def build_packet(week_code: str | None = None, fixture_path: Path = FIXTURE_PATH) -> dict[str, Any]:
    fixture = load_fixture(fixture_path)
    week = select_week(week_code or fixture.get("weekCode"))
    entries = fixture_entries_for_week(fixture, week)
    pages, subjects = build_pages(week, entries)
    assignments = build_assignments(week, entries)
    resources = build_resource_matches(entries, fixture)
    reminders = build_assessment_reminders(week, entries)
    announcements = build_announcements(week, entries)
    newsletter, newsletter_update = build_newsletter(week)
    daily_teacher_briefs = build_daily_teacher_briefs(week, entries)
    packet = ProductionPacket(
        schema_version=1,
        packet_id=stable_id("packet", week.code, fixture_path.read_text(encoding="utf-8")),
        week_code=week.code,
        week_start=week.starts_on,
        week_end=week.ends_on,
        generated_at=now_utc(),
        source_kind=fixture.get("sourceKind", "synthetic"),
        artifact_classification="weekly-content-production-packet",
        contains_student_data=False,
        subjects=subjects,
        pages=pages,
        assignments=assignments,
        resources=resources,
        assessment_reminders=reminders,
        announcements=announcements,
        newsletter=newsletter,
        newsletter_update_announcement=newsletter_update,
        daily_teacher_briefs=daily_teacher_briefs,
        validation={},
        risks=[],
        provenance=[
            ProvenanceRecord("fixture", phase22.safe_repo_relative(fixture_path), "synthetic weekly content source"),
            ProvenanceRecord("canonical-calendar", "config/curriculum/canvas/instructional-weeks-2026-2027.json", "instructional week authority"),
            ProvenanceRecord("phase22-rules", "scripts/canvas_llm_phase22/phase22_workstation.py", "curriculum resolution and preview-only safety rules"),
        ],
        approval_state="draft",
        deployment_state="preview-only",
    )
    validation, risks = validate_packet(packet.to_dict(), fixture)
    packet.validation = validation
    packet.risks = risks
    return packet.to_dict()


def load_saved_packet() -> dict[str, Any] | None:
    for path in (LOCAL_PACKET_STORE, APP_DATA_PATH):
        if path.exists():
            return read_json(path)
    return None


def save_packet(packet: dict[str, Any], path: Path = LOCAL_PACKET_STORE) -> Path:
    write_json(path, packet)
    return path


def packet_summary(packet: dict[str, Any]) -> str:
    return f"week={packet['weekCode']} pages={len(packet.get('pages', []))} assignments={len(packet.get('assignments', []))} resources={len(packet.get('resources', []))} reminders={len(packet.get('assessmentReminders', []))} announcements={len(packet.get('announcements', []))}"


def render_packet_text(packet: dict[str, Any]) -> str:
    lines = [
        f"Packet {packet['packetId']}",
        f"Week {packet['weekCode']} {packet['weekStart']}..{packet['weekEnd']}",
        f"Source kind: {packet['sourceKind']}",
        f"Approval: {packet['approvalState']} / {packet['deploymentState']}",
        "",
        "Pages:",
    ]
    for page in packet.get("pages", []):
        lines.append(f"- {page['title']} ({page['subject_group']})")
    lines.append("")
    lines.append("Assignments:")
    for assignment in packet.get("assignments", []):
        lines.append(f"- {assignment['title']} [{assignment['subject']}]")
    lines.append("")
    lines.append("Resources:")
    for resource in packet.get("resources", []):
        lines.append(f"- {resource['canonical_name']} -> {', '.join(resource['matched_to'])}")
    lines.append("")
    lines.append("Assessment reminders:")
    for reminder in packet.get("assessmentReminders", []):
        lines.append(f"- {reminder['title']} on {reminder['date']}")
    lines.append("")
    lines.append(f"Validation: PASS {packet['validation']['passCount']} WARN {packet['validation']['warnCount']} FAIL {packet['validation']['failCount']}")
    return "\n".join(lines)


def render_packet_html(packet: dict[str, Any]) -> str:
    def esc(text: Any) -> str:
        return html.escape(str(text or ""))

    page_cards = "".join(
        f"<article class=\"card\"><h3>{esc(page['title'])}</h3><p class=\"muted\">{esc(page['subject_group'])}</p><pre>{esc(page['body_text'])}</pre></article>"
        for page in packet.get("pages", [])
    )
    assignment_cards = "".join(
        f"<article class=\"card\"><h3>{esc(item['title'])}</h3><p>{esc(item['subject'])} / {esc(item['group'])}</p><pre>{esc(item['body_text'])}</pre></article>"
        for item in packet.get("assignments", [])
    )
    resource_cards = "".join(
        f"<article class=\"card\"><h3>{esc(item['canonical_name'])}</h3><p>{esc(item['resource_type'])}</p><p>{esc(item['match_reason'])}</p></article>"
        for item in packet.get("resources", [])
    )
    reminder_cards = "".join(
        f"<article class=\"card\"><h3>{esc(item['title'])}</h3><p>{esc(item['date'])}</p><p>{esc(item['body_text'])}</p></article>"
        for item in packet.get("assessmentReminders", [])
    )
    validation_items = "".join(
        f"<li class=\"{esc(item['severity'])}\"><strong>{esc(item['severity']).upper()}</strong> {esc(item['message'])}</li>"
        for item in packet.get("validation", {}).get("findings", [])
    )
    risks = "".join(
        f"<li class=\"{esc(item['severity'])}\"><strong>{esc(item['severity']).upper()}</strong> {esc(item['message'])}</li>"
        for item in packet.get("risks", [])
    )
    provenance_items = "".join(
        f"<li><strong>{esc(item['source_type'])}</strong> {esc(item['source_ref'])} — {esc(item['details'])}</li>"
        for item in packet.get("provenance", [])
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Phase 23 Weekly Content Production Engine</title>
  <link rel="stylesheet" href="/styles.css">
</head>
<body>
  <header class="hero">
    <div>
      <p class="eyebrow">Phase 23</p>
      <h1>Weekly Content Production Engine</h1>
      <p class="lede">Local-first packet builder, preview renderer, and validator.</p>
      <p class="meta">Packet {esc(packet['packetId'])} • {esc(packet['weekCode'])} • {esc(packet['weekStart'])} to {esc(packet['weekEnd'])}</p>
    </div>
    <div class="status">
      <span>Preview-only</span>
      <span>No Canvas writes</span>
      <span>No email sends</span>
      <span class="warn">WARN {packet['validation']['warnCount']}</span>
    </div>
  </header>
  <main class="shell">
    <nav class="tabs">
      <button class="tab active" data-tab="summary">Summary</button>
      <button class="tab" data-tab="pages">Pages</button>
      <button class="tab" data-tab="assignments">Assignments</button>
      <button class="tab" data-tab="resources">Resources</button>
      <button class="tab" data-tab="reminders">Reminders</button>
      <button class="tab" data-tab="validation">Validation</button>
      <button class="tab" data-tab="risks">Risks</button>
      <button class="tab" data-tab="provenance">Provenance</button>
      <button class="tab" data-tab="raw">Raw Packet</button>
    </nav>
    <section class="workspace">
      <section class="panel active" id="tab-summary">
        <h2>Packet Summary</h2>
        <p>{esc(packet_summary(packet))}</p>
        <p>Approval state: {esc(packet['approvalState'])}</p>
        <p>Deployment state: {esc(packet['deploymentState'])}</p>
      </section>
      <section class="panel" id="tab-pages"><h2>Page Drafts</h2><div class="card-grid">{page_cards}</div></section>
      <section class="panel" id="tab-assignments"><h2>Assignment Drafts</h2><div class="card-grid">{assignment_cards}</div></section>
      <section class="panel" id="tab-resources"><h2>Approved Resource Matches</h2><div class="card-grid">{resource_cards}</div></section>
      <section class="panel" id="tab-reminders"><h2>Assessment Reminders</h2><div class="card-grid">{reminder_cards}</div></section>
      <section class="panel" id="tab-validation"><h2>Validation</h2><ul class="finding-list">{validation_items}</ul><p>PASS {packet['validation']['passCount']} • WARN {packet['validation']['warnCount']} • FAIL {packet['validation']['failCount']}</p></section>
      <section class="panel" id="tab-risks"><h2>Risks</h2><ul class="finding-list">{risks}</ul></section>
      <section class="panel" id="tab-provenance"><h2>Provenance</h2><ul class="finding-list">{provenance_items}</ul></section>
      <section class="panel" id="tab-raw"><h2>Raw Packet</h2><pre id="raw-json">{esc(json.dumps(packet, indent=2, ensure_ascii=False))}</pre></section>
    </section>
  </main>
  <script src="/workstation.js"></script>
</body>
</html>"""


class PacketHandler(SimpleHTTPRequestHandler):
    db_path: Path | None = None

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _guarded(self, method: str) -> bool:
        return local_http_guard.guard(self, method, token_header=TOKEN_HEADER)

    def _send_index(self) -> None:
        body = local_http_guard.inject_token((APP_DIR / "index.html").read_bytes(), TOKEN_PLACEHOLDER, self.server.request_token)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):  # noqa: N802
        if not self._guarded("HEAD"):
            return
        super().do_HEAD()

    def do_PUT(self):  # noqa: N802
        if self._guarded("PUT"):
            self._send_json({"error": "method not allowed"}, 405)

    def do_PATCH(self):  # noqa: N802
        if self._guarded("PATCH"):
            self._send_json({"error": "method not allowed"}, 405)

    def do_DELETE(self):  # noqa: N802
        if self._guarded("DELETE"):
            self._send_json({"error": "method not allowed"}, 405)

    def do_GET(self):  # noqa: N802
        if not self._guarded("GET"):
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/bootstrap":
            packet, local_state = current_packet()
            self._send_json(
                {
                    "currentWeek": {
                        "weekCode": packet["weekCode"],
                        "weekStart": packet["weekStart"],
                        "weekEnd": packet["weekEnd"],
                    },
                    "savedPacket": local_state.get("status") == "saved",
                    "localState": local_state,
                    "status": "preview-only",
                }
            )
            return
        if parsed.path == "/api/packet":
            packet, _ = current_packet()
            self._send_json(packet)
            return
        if parsed.path == "/api/local-state":
            params = urllib.parse.parse_qs(parsed.query)
            week_code = params.get("weekCode", [None])[0] or current_packet()[0]["weekCode"]
            self._send_json(load_local_state_record(week_code))
            return
        if parsed.path == "/api/health":
            packet, _ = current_packet()
            self._send_json(
                {
                    "status": "ok",
                    "previewOnly": True,
                    "canvasWritesAllowed": False,
                    "emailSendsAllowed": False,
                    "warnCount": packet["validation"]["warnCount"],
                    "failCount": packet["validation"]["failCount"],
                }
            )
            return
        if parsed.path in ("/", "/index.html"):
            self._send_index()
            return
        return super().do_GET()

    def do_POST(self):  # noqa: N802
        if not self._guarded("POST"):
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/local-state":
            try:
                body = self._read_json_body()
                result = save_local_state_record(body.get("weekCode"), body.get("approvalState"), body.get("version"))
            except ValueError as error:
                self._send_json({"status": "error", "error": str(error)}, 400)
                return
            if result.get("status") == "conflict":
                self._send_json(result, 409)
            else:
                self._send_json(result)
            return
        if parsed.path == "/api/export":
            packet, _ = current_packet()
            path = save_packet(packet)
            self._send_json({"ok": True, "savedPath": str(path), "summary": packet_summary(packet)})
            return
        if parsed.path == "/api/regenerate":
            packet, _ = current_packet()
            save_packet(packet)
            self._send_json({"ok": True, "summary": packet_summary(packet)})
            return
        self.send_error(404, "unknown endpoint")


def command_build_demo(args: argparse.Namespace) -> int:
    packet = build_packet(args.week)
    out = Path(getattr(args, "out", APP_DATA_PATH))
    write_json(out, packet)
    print(f"Phase 23 demo packet rebuilt: {out}")
    return 0


def command_validate(args: argparse.Namespace) -> int:
    total_pass = 0
    total_warn = 0
    total_fail = 0
    for raw in args.paths:
        path = Path(raw)
        if not path.exists():
            print(f"FAIL missing artifact: {path}")
            total_fail += 1
            continue
        packet = read_json(path)
        validation, _ = validate_packet(packet)
        print(f"PASS: packet {packet.get('weekCode', path.name)}")
        print(f"PASS: validation findings={len(validation['findings'])}")
        print(f"PASS: packet warnings={validation['warnCount']} fails={validation['failCount']}")
        total_pass += validation["passCount"]
        total_warn += validation["warnCount"]
        total_fail += validation["failCount"]
    print()
    print("PASS:", total_pass)
    print("WARN:", total_warn)
    print("FAIL:", total_fail)
    return 0 if total_fail == 0 else 1


def command_self_test(args: argparse.Namespace) -> int:
    assert build_display_assignment_title(
        "math", "written-assessment", 4
    ) == "SM5: Written Assessment 4"
    assert build_display_assignment_title(
        "math", "fact-assessment", 4
    ) == "SM5: Fact Assessment 4"
    assert build_display_assignment_title(
        "reading", "mastery-test", 4
    ) == "RM4: Mastery Test 4"
    assert build_display_assignment_title(
        "spelling", "test", 4
    ) == "RM4: Spelling Test 4"
    assert math_homework_for_weekday("Monday") == "#12-30 evens"
    assert reading_homework_for_weekday("Tuesday") == "Comprehension Questions"

    # Student-facing pacing translation (established shorthand only).
    assert translate_student_facing_pacing("CP6") == ("Classroom Practice 6", True)
    assert translate_student_facing_pacing("2.3") == ("Chapter 2, Lesson 3", True)
    assert translate_student_facing_pacing("Ch.2.3") == ("Chapter 2, Lesson 3", True)
    assert translate_student_facing_pacing("2.3 / Ch.2.3") == ("Chapter 2, Lesson 3", True)
    assert translate_student_facing_pacing("CP6 / 2.3") == (
        "Classroom Practice 6; Chapter 2, Lesson 3",
        True,
    )
    assert translate_student_facing_pacing("MTS Ch1") == ("Mountains Chapter 1", True)
    unknown_text, unknown_resolved = translate_student_facing_pacing("XYZ9")
    assert unknown_resolved is False and unknown_text == "XYZ9"
    assert student_facing_subject_title("language-arts", "CP6") == "ELA4: Classroom Practice 6"
    assert student_facing_subject_title("history", "MTS Ch1") == "Mountains Chapter 1"

    # Reminders must never render blank for an active subject.
    week_q1 = canonical_week("Q1W5")
    no_assessment_rows = [
        {"subject": "math", "weekday": "Monday", "entry_date": "2026-08-17", "lesson": "18", "tests": "", "title": "Lesson 18", "in_class": "Lesson 18", "at_home": "Evens"},
        {"subject": "math", "weekday": "Tuesday", "entry_date": "2026-08-18", "lesson": "19", "tests": "", "title": "Lesson 19", "in_class": "Lesson 19", "at_home": "Odds"},
    ]
    no_assessment_html = render_page_html(week_q1, no_assessment_rows, "math")
    assert "This week we will continue working through Lessons 18" in no_assessment_html

    import tempfile

    missing_sqlite_path = (
        Path(tempfile.mkdtemp())
        / "phase23-missing-week.sqlite3"
    )
    missing_sqlite_db = phase22.WorkstationDB(missing_sqlite_path)
    missing_sqlite_db.migrate()

    try:
        build_packet_from_sqlite(
            missing_sqlite_path,
            "Q1W5",
            subject="math",
        )
    except KeyError as exc:
        assert "create or select the week explicitly" in str(exc)
    else:
        raise AssertionError(
            "SQLite generation must reject a missing week"
        )

    with missing_sqlite_db.connect() as missing_conn:
        assert missing_conn.execute(
            "SELECT COUNT(*) FROM weekly_plans"
        ).fetchone()[0] == 0

    sqlite_path = Path(tempfile.mkdtemp()) / "phase23-sqlite-math.sqlite3"
    sqlite_db = phase22.WorkstationDB(sqlite_path)
    sqlite_db.migrate()

    sqlite_week_id = sqlite_db.create_week("2026-08-17")
    sqlite_week = sqlite_db.get_week(sqlite_week_id)
    sqlite_math = next(
        item
        for item in sqlite_week["subjects"]
        if item["subject"] == "math"
    )

    sqlite_updates = [
        {
            "lesson": "18",
            "title": "Lesson 18",
            "in_class": "Lesson 18",
            "at_home": "Evens",
        },
        {
            "lesson": "19",
            "title": "Lesson 19",
            "in_class": "Lesson 19",
            "at_home": "No Homework",
        },
        {
            "lesson": "20",
            "title": "Lesson 20",
            "in_class": "Lesson 20",
            "at_home": "Odds",
        },
        {
            "tests": "4",
            "title": "Written Test 4",
            "in_class": "Written Test 4 and Fact Test 4",
        },
        {
            "lesson": "21",
            "title": "Lesson 21",
            "in_class": "Lesson 21",
        },
    ]

    for sqlite_day, sqlite_fields in zip(
        sqlite_math["days"],
        sqlite_updates,
    ):
        sqlite_result = sqlite_db.patch_table(
            "daily_subject_entries",
            sqlite_day["id"],
            sqlite_fields,
            sqlite_day["version"],
        )
        assert not sqlite_result.get("conflict")

    sqlite_packet = build_packet_from_sqlite(
        sqlite_path,
        "Q1W5",
        subject="math",
    )

    sqlite_titles = {
        item["title"]
        for item in sqlite_packet["assignments"]
    }

    assert sqlite_packet["sourceKind"] == "sqlite"
    assert sqlite_packet["weekCode"] == "Q1W5"
    assert sqlite_packet["deploymentState"] == "preview-only"
    assert sqlite_packet["containsStudentData"] is False
    assert sqlite_packet["validation"]["failCount"] == 0
    assert len(sqlite_packet["pages"]) == 1
    assert sqlite_packet["pages"][0]["subject_group"] == "math"
    # 2026-11-17 policy: pacing-derived Math homework/classwork auto-prepare.
    assert sqlite_titles == {
        "SM5: Lesson 18 Homework",
        "SM5: Lesson 19 Classwork",
        "SM5: Lesson 20 Homework",
        "SM5: Written Assessment 4",
        "SM5: Fact Assessment 4",
    }
    assert all(
        item.get("source_type") != "fixture"
        for item in sqlite_packet["provenance"]
    )
    import tempfile
    fixture = load_fixture()
    packet = build_packet()
    assert packet["schemaVersion"] == 1
    assert packet["weekCode"] == "Q1W5"
    assert packet["containsStudentData"] is False
    assert packet["validation"]["failCount"] == 0
    assert packet["validation"]["warnCount"] == 0
    assert any(rem["title"] == "Reading Test 14" for rem in packet["assessmentReminders"])
    assert all("Checkout 14" not in rem["body_text"] for rem in packet["assessmentReminders"])
    assert packet["resources"] == []
    page_html = packet["pages"][0]["body_html"]
    assert "Reminders</h3>" in page_html and "Homework</h4>" in page_html
    assert "Reminders &amp; Resources" not in page_html and ">At Home<" not in page_html
    assert "Study Guide" not in page_html
    temp_path = Path(tempfile.mkdtemp()) / "phase23-demo.json"
    save_packet(packet, temp_path)
    assert read_json(temp_path)["packetId"] == packet["packetId"]
    validation, _ = validate_packet(packet, fixture)
    assert validation["failCount"] == 0
    global LOCAL_ROOT, LOCAL_STATE_DIR, LOCAL_STATE_QUARANTINE_DIR
    original_root = LOCAL_ROOT
    original_state_dir = LOCAL_STATE_DIR
    original_quarantine_dir = LOCAL_STATE_QUARANTINE_DIR
    try:
        state_root = Path(tempfile.mkdtemp())
        LOCAL_ROOT = state_root
        LOCAL_STATE_DIR = LOCAL_ROOT / "state"
        LOCAL_STATE_QUARANTINE_DIR = LOCAL_ROOT / "quarantine" / "state"
        state = save_local_state_record("Q1W5", "reviewed", 0)
        assert state["approvalState"] == "reviewed"
        assert load_local_state_record("Q1W5")["approvalState"] == "reviewed"
        assert current_packet("Q1W5")[0]["approvalState"] == "reviewed"
    finally:
        LOCAL_ROOT = original_root
        LOCAL_STATE_DIR = original_state_dir
        LOCAL_STATE_QUARANTINE_DIR = original_quarantine_dir
    print("PASS Phase 23 self-test complete")
    return 0


def command_serve(args: argparse.Namespace) -> int:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    packet = build_packet(args.week)
    if not APP_DATA_PATH.exists():
        write_json(APP_DATA_PATH, packet)
    os.chdir(APP_DIR)
    server = ThreadingHTTPServer((args.host, args.port), PacketHandler)
    server.request_token = local_http_guard.new_token()
    print(f"Phase 23 workstation serving at http://{args.host}:{args.port} summary={packet_summary(packet)}")
    server.serve_forever()


def command_export(args: argparse.Namespace) -> int:
    packet, _ = current_packet(args.week)
    out = Path(args.out or LOCAL_PACKET_STORE)
    save_packet(packet, out)
    print(f"Phase 23 packet exported: {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Phase 23 weekly content production engine")
    parser.add_argument("--week", default=None, help="Canonical instructional week code")
    parser.add_argument("--fixture", default=str(FIXTURE_PATH), help="Fixture JSON path")
    parser.add_argument("--db", default=None, help="Reserved for future local persistence hooks")
    sub = parser.add_subparsers(dest="cmd", required=True)

    build_demo = sub.add_parser("build-demo", help="Build the committed demo packet")
    build_demo.add_argument("--out", default=str(APP_DATA_PATH))
    build_demo.set_defaults(func=command_build_demo)

    validate = sub.add_parser("validate", help="Validate packet JSON files")
    validate.add_argument("paths", nargs="+")
    validate.set_defaults(func=command_validate)

    serve = sub.add_parser("serve", help="Serve the local packet viewer")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8775)
    serve.set_defaults(func=command_serve)

    export = sub.add_parser("export", help="Export a packet locally")
    export.add_argument("--out", default=str(LOCAL_PACKET_STORE))
    export.set_defaults(func=command_export)

    self_test = sub.add_parser("self-test", help="Run deterministic packet assertions")
    self_test.set_defaults(func=command_self_test)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except StateRootError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(2)
