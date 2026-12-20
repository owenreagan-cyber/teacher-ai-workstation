#!/usr/bin/env python3
"""Canonical gradebook-assignment policy gate (OWNER_APPROVED_POLICY).

Source of truth:
``docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.json``

Owner policy (2026-11-17, superseding the 2026-11-14 tests-only restriction):
  * automatically prepare gradebook assignments for tests/assessments that the
    approved pacing and teacher-reviewed WeeklyPlan explicitly identify;
  * also automatically prepare legitimate pacing-derived Math homework, Math
    classwork, Reading workbook classwork, and Reading comprehension work;
  * every eligible assignment is 100 points, percent grading, on-paper
    submission, same instructional day 11:59 PM America/New_York, with the
    established ``omit_from_final_grade`` setting;
  * quizzes, chapter activities, worksheets, investigations, projects,
    ordinary practice, and every other subject remain agenda-only unless a
    complete structured owner approval matches the exact object;
  * preparation is not publication; teacher approval and live readback remain
    mandatory;
  * spelling keeps its fixed dual-course target set;
  * unknown or ambiguous objects fail closed.

Generic ``homework`` and ``classwork`` are still forbidden. Only the four
subject-scoped policy kinds (``math_homework``, ``math_classwork``,
``reading_homework``, ``reading_classwork``) may auto-prepare, and only in
their verified course/group.

This module never calls Canvas and performs no writes.
"""
from __future__ import annotations

import contextvars
import json
import re
import sys
from contextlib import contextmanager
from datetime import date, datetime, time as dtime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
WORKFLOW_PATH = (REPO_ROOT / "docs" / "programs" / "canvas-llm"
                 / "weekly-canvas-production-workflow-2026-2027.json")
ROUTING_CONTRACT_PATH = (REPO_ROOT / "config" / "curriculum" / "canvas"
                         / "assignment-routing-contract-2026-2027.json")

AUTHORITY = "OWNER_APPROVED_POLICY"
OWNER_IDENTITY = "Owen Reagan"
POLICY_TIMEZONE = "America/New_York"
POLICY_DUE_TIME = dtime(23, 59, 0)
_DUE_AT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?"
    r"(?:Z|z|[+-]\d{2}:\d{2})$"
)
_TITLE_COURSE_PREFIXES = (
    ("SM5:", 26404),
    ("RM4:", 26442),
    ("ELA4A", 28171),
    ("ELA4:", 28171),
    ("HIST4:", 28165),
    ("SCI4:", 28166),
)

# Canonical kind aliases -> policy kind.
_ALIASES = {
    "written_assessment": "written_assessment",
    "written assessment": "written_assessment",
    "writtenassessment": "written_assessment",
    "math_test": "written_assessment",
    "math test": "written_assessment",
    "fact_assessment": "fact_assessment",
    "fact assessment": "fact_assessment",
    "factassessment": "fact_assessment",
    "mastery_test": "mastery_test",
    "mastery test": "mastery_test",
    "masterytest": "mastery_test",
    "fluency_checkout": "fluency_checkout",
    "fluency checkout": "fluency_checkout",
    "fluencycheckout": "fluency_checkout",
    "spelling_test": "spelling_test",
    "spelling test": "spelling_test",
    "spellingtest": "spelling_test",
    "chapter_test": "chapter_test",
    "chapter test": "chapter_test",
    "chaptertest": "chapter_test",
    "unit_test": "unit_test",
    "unit test": "unit_test",
    "unittest": "unit_test",
    "quiz": "quiz",
    "chapter_activity": "chapter_activity",
    "chapter activity": "chapter_activity",
    "activity": "chapter_activity",
    "worksheet": "worksheet",
    "classwork": "classwork",
    "classroompractice": "classwork",
    "homework": "homework",
    "practice": "practice",
    "ordinary_practice": "practice",
    "investigation": "investigation",
    "project": "project",
    "review": "review",
    "checkup": "checkup",
    "worksheet_packet": "worksheet",
    # Internal generator kinds -> subject-scoped policy kinds.
    "homework_accuracy_grade": "math_homework",
    "math_homework": "math_homework",
    "math homework": "math_homework",
    "classwork_accuracy_grade": "math_classwork",
    "math_classwork": "math_classwork",
    "math classwork": "math_classwork",
    "reading_homework": "reading_homework",
    "reading homework": "reading_homework",
    "reading_classwork": "reading_classwork",
    "reading classwork": "reading_classwork",
}

_SCOPED_KINDS = ("math_homework", "math_classwork",
                 "reading_homework", "reading_classwork")

APPROVAL_FIELDS = (
    "owner_identity",
    "request_id",
    "course",
    "assignment_type",
    "assignment_title",
    "approval_status",
    "timestamp",
)


def normalize_kind(kind: str) -> str:
    if not isinstance(kind, str):
        return ""
    key = kind.strip().lower().replace("-", "_")
    return _ALIASES.get(key, key)


def load_workflow() -> dict[str, Any]:
    return json.loads(WORKFLOW_PATH.read_text(encoding="utf-8"))


def auto_prepare_policy() -> dict[str, Any]:
    return load_workflow()["assignmentStandard"]["autoPrepare"]


@lru_cache(maxsize=1)
def approved_course_ids() -> frozenset[int]:
    """Return the owner-approved production course IDs from the workflow contract."""
    workflow = load_workflow()
    ids = set()
    for course in workflow.get("courses") or []:
        try:
            ids.add(int(course["courseId"]))
        except (KeyError, TypeError, ValueError):
            continue
    return frozenset(ids)


@lru_cache(maxsize=1)
def routing_contract() -> dict[str, Any]:
    """Load the canonical owner-approved assignment routing contract."""
    return json.loads(ROUTING_CONTRACT_PATH.read_text(encoding="utf-8"))


_ISOLATED_TEST_CLOCK: contextvars.ContextVar[datetime | None] = contextvars.ContextVar(
    "taw_canvas_assignment_isolated_test_clock", default=None
)
_ISOLATED_CLOCK_ERROR = (
    "validation clock injection is only permitted in isolated test execution"
)


@contextmanager
def isolated_test_clock(now: datetime):
    """Explicit test-only clock seam for deterministic assignment fixtures.

    Production validation never accepts a caller-supplied clock. A historical
    clock is honored only when an isolated test context is active AND the
    caller explicitly opts into ``test_mode=True`` on the write/validation
    boundary. Entering this context alone never authorizes a production write.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("isolated test clock must be a timezone-aware datetime")
    token = _ISOLATED_TEST_CLOCK.set(now)
    try:
        yield now
    finally:
        _ISOLATED_TEST_CLOCK.reset(token)


def resolve_validation_clock(
    now: Any = None, *, test_mode: bool = False
) -> tuple[datetime | None, list[str]]:
    """Resolve the trusted validation clock.

    With no injected ``now`` the real UTC clock is always used. Injected clocks
    fail closed unless the call is explicitly isolated test execution: both an
    active :func:`isolated_test_clock` context and ``test_mode=True`` are
    required. A fake client by itself never authorizes a historical clock.
    """
    if now is None:
        return datetime.now(timezone.utc), []
    if not isinstance(now, datetime) or now.tzinfo is None:
        return None, ["validation clock must be a timezone-aware datetime"]
    if test_mode is not True:
        return None, [_ISOLATED_CLOCK_ERROR]
    isolated = _ISOLATED_TEST_CLOCK.get()
    if isolated is None:
        return None, [
            "validation clock injection requires an active isolated_test_clock context"
        ]
    if now.astimezone(timezone.utc) != isolated.astimezone(timezone.utc):
        return None, ["validation clock does not match the active isolated test clock"]
    return now, []


def _course_contract_entry(course_id: Any) -> dict[str, Any] | None:
    if isinstance(course_id, bool):
        return None
    try:
        cid = int(course_id)
    except (TypeError, ValueError, OverflowError):
        return None
    for course in (routing_contract().get("courses") or {}).values():
        if not isinstance(course, dict):
            continue
        raw_id = course.get("courseId")
        if isinstance(raw_id, bool):
            continue
        try:
            if int(raw_id) == cid:
                return course
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def _dual_course_ela_spelling_group() -> str:
    policy = auto_prepare_policy()["spellingDualCourse"]["languageArts"]
    return str(policy["assessmentGroup"])


def _is_dual_course_ela_spelling(
    course_id: Any, kind: str, title: str | None = None
) -> bool:
    if isinstance(course_id, bool) or normalize_kind(kind) != "spelling_test":
        return False
    try:
        cid = int(course_id)
    except (TypeError, ValueError, OverflowError):
        return False
    la = auto_prepare_policy()["spellingDualCourse"]["languageArts"]
    if cid != int(la["courseId"]):
        return False
    if not isinstance(title, str) or not title.strip():
        return False
    return title.strip().upper().startswith("ELA4A SPELLING TEST")


def course_routing_group(
    course_id: Any, kind: str, *, title: str | None = None
) -> str | None:
    """Return the canonical contract group for an exact course/kind or None.

    The routing contract is authoritative for the actual target course. A
    missing route, a forbidden ``autoCreateOnlyFor`` kind, or a mismatched
    course fails closed (``None``). The established owner-policy dual-course
    ELA4A spelling exception remains explicitly scoped to course 28171.
    """
    normalized = normalize_kind(kind)
    course = _course_contract_entry(course_id)
    if course is None:
        return None
    if _is_dual_course_ela_spelling(course_id, normalized, title):
        return _dual_course_ela_spelling_group()
    only = course.get("autoCreateOnlyFor")
    if only is not None and normalized not in set(only):
        return None
    routing = course.get("routing")
    if not isinstance(routing, dict):
        return None
    entry = routing.get(normalized)
    if isinstance(entry, dict) and entry.get("group"):
        return str(entry["group"])
    return None


@lru_cache(maxsize=1)
def approved_instructional_dates() -> frozenset[str]:
    """Return the ISO dates inside the owner-approved instructional weeks.

    The canonical calendar gives Monday-Friday week ranges. Weekends and dates
    outside those weeks are not approved assignment due dates.
    """
    from scripts.instructional_weeks import load_weeks

    approved: set[str] = set()
    for week in load_weeks():
        starts_on = week.get("startsOn")
        ends_on = week.get("endsOn")
        if not starts_on or not ends_on:
            continue
        start = date.fromisoformat(starts_on)
        end = date.fromisoformat(ends_on)
        cursor = start
        from datetime import timedelta as _timedelta
        while cursor <= end:
            if cursor.weekday() < 5:
                approved.add(cursor.isoformat())
            cursor += _timedelta(days=1)
    return frozenset(approved)


def normalize_due_at(
    due_at: Any, *, now: datetime | None = None, test_mode: bool = False
) -> tuple[str | None, list[str]]:
    """Validate and normalize an actual Canvas due_at timestamp.

    Returns ``(canonical_et_local_iso, errors)``. The timestamp must be an
    explicit ISO-8601 datetime with a timezone, resolve to 23:59:00 in
    America/New_York on an approved instructional date, not rely on an
    unresolvable DST fold, and not be in the past relative to the trusted
    write clock. Production always uses the real current time; an injected
    historical clock is rejected unless it is explicit isolated test
    execution. Canonical output is explicit America/New_York offset
    (``-04:00`` or ``-05:00``).
    """
    now, clock_errors = resolve_validation_clock(now, test_mode=test_mode)
    if clock_errors:
        return None, clock_errors
    if not isinstance(due_at, str) or not due_at.strip():
        return None, ["due_at is required and must be a non-empty ISO timestamp"]
    text = due_at.strip()
    if not _DUE_AT_RE.match(text):
        return None, [
            "due_at must be ISO-8601 with an explicit timezone "
            "(YYYY-MM-DDTHH:MM:SS-05:00 or Z)"
        ]
    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00").replace("z", "+00:00")
        )
    except ValueError:
        return None, ["due_at is not a valid ISO-8601 timestamp"]
    if parsed.tzinfo is None:
        return None, ["due_at is missing an explicit timezone"]

    tz = ZoneInfo(POLICY_TIMEZONE)
    local = parsed.astimezone(tz)
    local_naive = local.replace(tzinfo=None)
    fold0 = local_naive.replace(tzinfo=tz, fold=0)
    fold1 = local_naive.replace(tzinfo=tz, fold=1)

    # A wall time in the spring-forward gap does not exist in America/New_York.
    if (
        fold0.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != local_naive
        or fold1.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != local_naive
    ):
        return None, ["due_at is a nonexistent DST local time"]

    # A fall-back wall time is ambiguous unless the input provides an explicit
    # offset (or UTC instant) that resolves the fold.
    if fold0.utcoffset() != fold1.utcoffset():
        explicit_offsets = {fold0.utcoffset(), fold1.utcoffset(), timezone.utc.utcoffset(None)}
        if parsed.utcoffset() not in explicit_offsets:
            return None, ["due_at is an ambiguous DST timestamp without a resolving offset"]

    allowed_et_offsets = {fold0.utcoffset(), fold1.utcoffset()}
    if parsed.utcoffset() != timezone.utc.utcoffset(None) and parsed.utcoffset() not in allowed_et_offsets:
        return None, [
            "due_at timezone offset does not match America/New_York for this date"
        ]

    if (
        local.time().replace(microsecond=0) != POLICY_DUE_TIME
        or local.second != 0
        or local.microsecond != 0
    ):
        return None, [
            "due_at must resolve to 23:59:00 America/New_York (same instructional day)"
        ]
    if local.date().isoformat() not in approved_instructional_dates():
        return None, [
            "due_at date is outside the owner-approved 2026-2027 instructional calendar"
        ]
    canonical = local.replace(microsecond=0)
    if canonical <= now.astimezone(tz):
        return None, ["due_at is in the past relative to the write time"]
    return canonical.isoformat(), []


def assignment_course_binding_errors(
    *,
    title: str,
    group: str,
    course_id: Any,
    kind: str | None = None,
) -> list[str]:
    """Reject cross-course or wrong-group assignment identity drift."""
    errors: list[str] = []
    if not isinstance(course_id, int) or isinstance(course_id, bool):
        return ["course_id must be an integer"]
    if course_id not in approved_course_ids():
        return [f"course_id {course_id} is not an owner-approved Canvas course"]
    upper_title = (title or "").strip().upper()
    for prefix, required_course in _TITLE_COURSE_PREFIXES:
        if upper_title.startswith(prefix):
            if course_id != required_course:
                errors.append(
                    f"course_id mismatch for title prefix {prefix}: "
                    f"expected {required_course}, got {course_id}"
                )
            break
    canonical_kind = normalize_kind(kind) if kind else classify_assignment(
        title=title, group=group
    )
    expected_group = default_group(
        canonical_kind, course_id=course_id, title=title
    )
    if expected_group is not None and str(group or "") != str(expected_group):
        errors.append(
            f"assignment_group mismatch for {canonical_kind}: "
            f"expected {expected_group!r}, got {group!r}"
        )
    if canonical_kind == "spelling_test":
        if upper_title.startswith("ELA4A SPELLING TEST") and course_id != 28171:
            errors.append("ELA4A spelling assessment must target course 28171")
        if upper_title.startswith("RM4: SPELLING TEST") and course_id != 26442:
            errors.append("RM4 spelling assessment must target course 26442")
        if course_id == 28171 and not upper_title.startswith("ELA4A SPELLING TEST"):
            errors.append(
                "Language Arts spelling assessment must be an ELA4A Spelling Test"
            )
    return errors


def validate_live_assignment_payload(
    payload: dict[str, Any],
    *,
    assignment_kind: str | None = None,
    owner_approval: dict[str, Any] | None = None,
    now: datetime | None = None,
    test_mode: bool = False,
) -> dict[str, Any]:
    """Validate the exact assignment payload destined for Canvas.

    Returns ``{"ok": bool, "blockers": [...], "normalized_payload": {...}}``.
    The caller must transmit the normalized payload unchanged after success.
    """
    blockers: list[str] = []
    if not isinstance(payload, dict):
        return {"ok": False, "blockers": ["payload must be an object"], "normalized_payload": None}

    title = payload.get("title")
    description = payload.get("description")
    group = payload.get("assignment_group")
    course_id = payload.get("course_id")
    points = payload.get("points_possible")
    grading_type = payload.get("grading_type")
    submission_type = payload.get("submission_type")
    due_at = payload.get("due_at")
    counts = payload.get("counts_toward_final_grade")
    published = payload.get("published")

    if not isinstance(title, str) or not title.strip():
        blockers.append("settings:title is required")
    if not isinstance(description, str):
        blockers.append("settings:description must be a string")
    if not isinstance(group, str) or not group.strip():
        blockers.append("settings:assignment_group is required")
    if not isinstance(points, (int, float)) or isinstance(points, bool) or float(points) != 100.0:
        blockers.append("settings:points_possible must be 100")
    if not isinstance(grading_type, str) or grading_type.strip().lower() != "percent":
        blockers.append("settings:grading_type must be percent")
    if submission_type != "on_paper":
        blockers.append("settings:submission_type must be on_paper")
    if not isinstance(counts, bool) or counts is not True:
        blockers.append("settings:omit_from_final_grade must be false")
    if not isinstance(published, bool):
        blockers.append("settings:published must be a boolean")

    title_is_str = isinstance(title, str)
    group_is_str = isinstance(group, str)
    canonical_kind = (
        classify_assignment(title=title, group=group)
        if title_is_str or group_is_str else "unknown"
    )
    if assignment_kind is not None:
        supplied = normalize_kind(assignment_kind)
        if supplied != canonical_kind:
            blockers.append(
                f"assignment_kind conflict: supplied {supplied!r}, "
                f"canonical title/group classification is {canonical_kind!r}"
            )
    proposed = {
        "course": course_id,
        "kind": canonical_kind,
        "title": title if title_is_str else "",
        "assignment_group": group if group_is_str else "",
    }
    if not auto_prepare_allowed(
        canonical_kind,
        course=course_id,
        group=group if group_is_str else None,
        approval=owner_approval,
        proposed=proposed,
    ):
        blockers.append("assignment_policy")
    if title_is_str and group_is_str:
        for error in assignment_course_binding_errors(
            title=title,
            group=group,
            course_id=course_id,
            kind=canonical_kind,
        ):
            blockers.append(f"course_binding:{error}")

    canonical_due, due_errors = normalize_due_at(
        due_at, now=now, test_mode=test_mode
    )
    blockers.extend(f"settings:{e}" for e in due_errors)

    settings = {
        "points_possible": points,
        "grading_type": grading_type,
        "submission_types": [submission_type],
        "omit_from_final_grade": False if counts is True else (not bool(counts)),
        "due_time": "23:59",
        "timezone": POLICY_TIMEZONE,
    }
    if canonical_due:
        settings["due_date"] = canonical_due[:10]
    blockers.extend(f"settings:{e}" for e in validate_assignment_settings(settings))

    normalized = {
        "course_id": course_id,
        "title": title,
        "description": description,
        "assignment_group": group,
        "points_possible": 100,
        "grading_type": "percent",
        "submission_type": "on_paper",
        "due_at": canonical_due,
        "counts_toward_final_grade": True,
        "published": published,
    }
    # Preserve exact values only when canonical types matched; blockers still
    # fail closed for callers when any check failed.
    return {
        "ok": not blockers,
        "blockers": list(dict.fromkeys(blockers)),
        "normalized_payload": normalized,
        "kind": canonical_kind,
    }


def allowed_kinds() -> list[str]:
    return list(auto_prepare_policy()["allowedKinds"])


def forbidden_kinds() -> list[str]:
    return list(auto_prepare_policy()["forbiddenKinds"])


def scoped_kinds() -> dict[str, Any]:
    return dict(auto_prepare_policy().get("scopedKinds") or {})


def scoped_kind_spec(kind: str) -> dict[str, Any] | None:
    """Return the verified course/group/archetype for a scoped kind."""
    return scoped_kinds().get(normalize_kind(kind))


def is_scoped_kind(kind: str) -> bool:
    return normalize_kind(kind) in _SCOPED_KINDS


def default_group(
    kind: str, *, course_id: int | None = None, title: str | None = None
) -> str | None:
    """Canonical assignment group for a policy kind, when unambiguous.

    When ``course_id`` is supplied, the authoritative routing contract is the
    only source of truth: an unrouted or forbidden course/kind combination
    returns ``None`` (fail closed). Without a course, the policy's legacy
    subject-agnostic mapping is preserved for planning helpers.
    """
    normalized = normalize_kind(kind)
    if course_id is not None:
        return course_routing_group(course_id, normalized, title=title)
    spec = scoped_kind_spec(normalized)
    if spec:
        return spec.get("group")
    return {
        "written_assessment": "Written Assessments",
        "fact_assessment": "Fact Assessments",
        "mastery_test": "Assessments",
        "fluency_checkout": "Check Out",
        "spelling_test": "Assessments",
        "chapter_test": "Assessments",
        "unit_test": "Assignments",
    }.get(normalized)


def default_course(kind: str) -> int | None:
    spec = scoped_kind_spec(kind)
    return spec.get("courseId") if spec else None


def classify_assignment(
    *,
    kind: str | None = None,
    title: str | None = None,
    group: str | None = None,
    source_rule: str | None = None,
) -> str:
    """Classify an assignment-like object into a policy kind.

    Explicit ``kind`` wins. Otherwise the title/source rule is inspected.
    Generic homework/classwork stays generic (and therefore forbidden). Only a
    canonical subject prefix (SM5/RM4) upgrades work to a scoped kind.
    Anything unrecognized returns ``unknown`` and fails closed.
    """
    if kind:
        normalized = normalize_kind(kind)
        if normalized and normalized != "assignment":
            return normalized

    raw_title = title.strip() if isinstance(title, str) else ""
    title_l = raw_title.lower()
    blob = " ".join(
        x for x in (
            title if isinstance(title, str) else "",
            source_rule if isinstance(source_rule, str) else "",
        ) if x
    ).lower()

    # Tests and assessments always classify first.
    if "written assessment" in blob or "math test" in blob:
        return "written_assessment"
    if "fact assessment" in blob or "power up test" in blob:
        return "fact_assessment"
    if "mastery test" in blob or "reading test" in blob:
        return "mastery_test"
    if "fluency checkout" in blob or "fluency check" in blob or "check out" in blob:
        return "fluency_checkout"
    if "spelling test" in blob:
        return "spelling_test"
    if "unit test" in blob:
        return "unit_test"
    if "chapter" in blob and "test" in blob:
        return "chapter_test"
    if "quiz" in blob:
        return "quiz"
    if "investigation" in blob:
        return "investigation"
    if "project" in blob:
        return "project"

    # Subject-scoped pacing work requires the canonical course prefix.
    if re.match(r"^sm5\s*:", title_l):
        if "classwork" in title_l:
            return "math_classwork"
        if "homework" in title_l:
            return "math_homework"
    if re.match(r"^rm4\s*:", title_l):
        if "comprehension" in title_l:
            return "reading_homework"
        if "workbook" in title_l:
            return "reading_classwork"

    # Generic work stays generic and remains forbidden.
    if "worksheet" in blob:
        return "worksheet"
    if "classwork" in blob or "workbook" in blob or "comprehension" in blob \
            or "classroom practice" in blob or "practice" in blob:
        return "classwork"
    group_l = group.lower() if isinstance(group, str) else ""
    if "homework" in blob or group_l in {"homework", "homework/class work"}:
        return "homework"
    if "review" in blob:
        return "review"
    if "checkup" in blob:
        return "checkup"
    if "activity" in blob:
        return "chapter_activity"
    return "unknown"


_READING_LESSON_RE = re.compile(
    r"^rm4:\s*(?:(?P<weekday>monday|tuesday|wednesday|thursday|friday)\s+)?"
    r"(?P<role>workbook classwork|workbook and comprehension|workbook|comprehension questions)"
    r"(?:\s*[-\u2014]\s*lesson\s+(?P<n1>\d+)|\s+lesson\s+(?P<n2>\d+))?$",
    re.IGNORECASE,
)
_READING_LEGACY_LESSON_RE = re.compile(
    r"^rm4:\s*lesson\s+(?P<n>\d+)\s+(?P<role>workbook and comprehension|workbook)$",
    re.IGNORECASE,
)
_MATH_LESSON_RE = re.compile(
    r"^sm5:\s*(?:(?P<weekday>monday|tuesday|wednesday|thursday|friday)\s+)?"
    r"(?P<role>homework|classwork)"
    r"(?:\s*[-\u2014]\s*lesson\s+(?P<n1>\d+)|\s+lesson\s+(?P<n2>\d+))?$",
    re.IGNORECASE,
)
_MATH_CANONICAL_LESSON_RE = re.compile(
    r"^sm5:\s*lesson\s+(?P<n>\d+)\s+(?P<role>homework|classwork)$",
    re.IGNORECASE,
)
_MATH_WRITTEN_RE = re.compile(
    r"^sm5:\s*(?:written assessment|math test)\s+(?P<n>\d+)$", re.IGNORECASE)
_MATH_FACT_RE = re.compile(
    r"^sm5:\s*fact assessment\s+(?P<n>\d+)$", re.IGNORECASE)
_READING_MASTERY_RE = re.compile(
    r"^rm4:\s*(?:reading\s+)?mastery test\s+(?P<n>\d+)$", re.IGNORECASE)
_READING_CHECKOUT_RE = re.compile(
    r"^rm4:\s*(?:fluency\s+)?(?:checkout|check out)\s+(?P<n>\d+)$", re.IGNORECASE)
_SPELLING_RE = re.compile(
    r"^(?P<prefix>rm4|ela4a):\s*spelling test\s+(?P<n>\d+)"
    r"(?:\s*[-\u2014]\s*(?P<suffix>assessment|announcement))?$",
    re.IGNORECASE,
)


def semantic_identity(title: str | None) -> tuple[str, int] | None:
    """Return ``(family, number)`` for safe duplicate-candidate matching.

    The family deliberately groups legacy and canonical title forms of the same
    assignment so reconciliation can surface a semantic duplicate instead of
    silently POSTing a second object or renaming an existing one.
    """
    text = " ".join((title or "").strip().split())
    match = _READING_LEGACY_LESSON_RE.match(text)
    if match:
        role = match.group("role").lower()
        family = "reading_homework" if "comprehension" in role else "reading_classwork"
        return family, int(match.group("n"))
    match = _READING_LESSON_RE.match(text)
    if match and (match.group("n1") or match.group("n2")):
        role = match.group("role").lower()
        family = "reading_homework" if "comprehension" in role else "reading_classwork"
        return family, int(match.group("n1") or match.group("n2"))
    match = _MATH_CANONICAL_LESSON_RE.match(text) or _MATH_LESSON_RE.match(text)
    if match and (match.groupdict().get("n1") or match.groupdict().get("n2")
                  or match.groupdict().get("n")):
        family = ("math_classwork" if match.group("role").lower() == "classwork"
                  else "math_homework")
        number = (match.groupdict().get("n") or match.groupdict().get("n1")
                  or match.groupdict().get("n2"))
        return family, int(number)
    for pattern, family in (
        (_MATH_WRITTEN_RE, "written_assessment"),
        (_MATH_FACT_RE, "fact_assessment"),
        (_READING_MASTERY_RE, "mastery_test"),
        (_READING_CHECKOUT_RE, "fluency_checkout"),
    ):
        match = pattern.match(text)
        if match:
            return family, int(match.group("n"))
    match = _SPELLING_RE.match(text)
    if match:
        suffix = (match.group("suffix") or "assessment").lower()
        family = ("spelling_announcement" if suffix == "announcement"
                  else "spelling_test")
        return family, int(match.group("n"))
    return None


def semantic_match(
    proposed_title: str | None,
    existing_titles: Iterable[str],
) -> list[str]:
    """Return existing titles that share a semantic identity with the proposal."""
    identity = semantic_identity(proposed_title)
    if identity is None:
        return []
    return [title for title in existing_titles if semantic_identity(title) == identity]


def _norm_course(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _parse_timestamp(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def validate_owner_override(
    approval: dict[str, Any] | None,
    proposed: dict[str, Any] | None,
) -> tuple[bool, list[str]]:
    """Validate a structured owner approval against the proposed assignment.

    Fails closed on missing fields, wrong owner, wrong course, wrong title or
    type, revoked status, and expiry.
    """
    errors: list[str] = []
    if not isinstance(approval, dict):
        return False, ["approval record missing"]
    for field in APPROVAL_FIELDS:
        if not str(approval.get(field) or "").strip():
            errors.append(f"missing field: {field}")

    if str(approval.get("approval_status") or "").strip().upper() != "APPROVED":
        errors.append("approval_status is not APPROVED")
    if str(approval.get("owner_identity") or "").strip() != OWNER_IDENTITY:
        errors.append("owner_identity mismatch")

    proposed = proposed or {}
    if _norm_course(approval.get("course")) != _norm_course(proposed.get("course")):
        errors.append("course mismatch")
    if str(approval.get("assignment_title") or "").strip() != str(proposed.get("title") or "").strip():
        errors.append("assignment_title mismatch")

    proposed_kind = normalize_kind(proposed.get("kind") or "")
    approval_type = normalize_kind(approval.get("assignment_type") or "")
    if proposed_kind and approval_type != proposed_kind:
        errors.append("assignment_type mismatch")

    approved_at = _parse_timestamp(approval.get("timestamp"))
    if approved_at is None:
        errors.append("timestamp is not a valid ISO timestamp")
    elif approved_at > datetime.now(timezone.utc):
        errors.append("timestamp is in the future")

    revoked_at = _parse_timestamp(approval.get("revoked_at"))
    if approval.get("revoked_at") and revoked_at is None:
        errors.append("revoked_at is not a valid ISO timestamp")
    if revoked_at is not None:
        errors.append("approval revoked")

    expires_at = _parse_timestamp(approval.get("expires_at"))
    if approval.get("expires_at") and expires_at is None:
        errors.append("expires_at is not a valid ISO timestamp")
    if expires_at is not None and expires_at <= datetime.now(timezone.utc):
        errors.append("approval expired")

    return (not errors), errors


def auto_prepare_allowed(
    kind: str,
    *,
    course: Any = None,
    group: str | None = None,
    approval: dict[str, Any] | None = None,
    proposed: dict[str, Any] | None = None,
) -> bool:
    """Return True for an auto-prepare kind or a valid owner override.

    Scoped kinds are verified against the canonical course and assignment
    group when the caller supplies them. For every course-scoped check the
    canonical routing contract controls permitted kinds/groups, including
    History/Science ``autoCreateOnlyFor``. Unrouted course/kind combinations
    fail closed unless a complete structured owner approval matches the exact
    object. A mismatched course or group fails closed even when the kind name
    is allowed.
    """
    normalized = normalize_kind(kind)
    proposed_dict = proposed if isinstance(proposed, dict) else {}
    proposed_title = proposed_dict.get("title")
    if not isinstance(proposed_title, str):
        proposed_title = None
    if normalized in _SCOPED_KINDS:
        spec = scoped_kind_spec(normalized)
        if not spec:
            return False
        if course is not None:
            if _norm_course(course) != _norm_course(spec.get("courseId")):
                return False
            routed = course_routing_group(
                course, normalized, title=proposed_title
            )
            if routed is None or str(routed) != str(spec.get("group")):
                return False
        if group not in (None, "") and str(group) != str(spec.get("group")):
            return False
        return True
    if normalized in allowed_kinds():
        if course is not None:
            routed = course_routing_group(
                course, normalized, title=proposed_title
            )
            if routed is not None:
                if group not in (None, "") and str(group) != str(routed):
                    return False
                return True
            # Unrouted subject/kind combination: fall through to the
            # structured owner-approval exception only.
        else:
            if group not in (None, ""):
                fallback = default_group(normalized)
                if fallback is not None and str(group) != str(fallback):
                    return False
            return True
    if approval is None:
        return False
    ok, _errors = validate_owner_override(approval, proposed_dict or {"kind": normalized})
    return ok


def _submission_types(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    return list(value or [])


def validate_assignment_settings(item: dict[str, Any]) -> list[str]:
    """Return violations of the universal assignment invariants.

    Missing optional fields are tolerated for planning objects, but every
    present field must match the owner policy exactly. Malformed values and
    non-instructional dates fail closed.
    """
    if not isinstance(item, dict):
        return ["assignment settings must be an object"]
    violations: list[str] = []
    if "points_possible" in item:
        value = item.get("points_possible")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) != 100.0:
            violations.append("points_possible must be 100")
    if "grading_type" in item and str(item.get("grading_type") or "").lower() != "percent":
        violations.append("grading_type must be percent")
    if "submission_types" in item:
        submission = _submission_types(item.get("submission_types"))
        if submission != ["on_paper"]:
            violations.append("submission_types must be exactly on_paper")
    if "omit_from_final_grade" in item and item.get("omit_from_final_grade") is not False:
        violations.append("omit_from_final_grade must be false")
    if "due_time" in item and str(item.get("due_time") or "") not in ("23:59", "11:59 PM"):
        violations.append("due_time must be 23:59 / 11:59 PM")
    if "timezone" in item and str(item.get("timezone") or "") != POLICY_TIMEZONE:
        violations.append("timezone must be America/New_York")
    if "due_date" in item:
        raw_date = str(item.get("due_date") or "").strip()
        if not raw_date:
            violations.append("due_date is required")
        else:
            try:
                parsed_date = date.fromisoformat(raw_date)
            except ValueError:
                violations.append("due_date must be a valid ISO date")
            else:
                if parsed_date.isoformat() not in approved_instructional_dates():
                    violations.append("due_date is outside the approved instructional calendar")
    return violations


def plan_gradebook_assignments(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter WeeklyPlan items down to the gradebook objects policy permits.

    Each item may carry ``kind``/``assignment_type``, a ``title``, and its
    verified ``course``/``course_id`` + ``assignment_group``/``group``. A
    forbidden or unknown item is kept only when a complete matching approval
    record is present under ``approval``. Fully specified items must also pass
    the universal 100-point/percent/on-paper invariants.
    """
    planned: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = (item.get("kind") or item.get("assignment_type")
                or classify_assignment(title=item.get("title"), group=item.get("group")))
        course = item.get("course") if item.get("course") is not None else item.get("course_id")
        group = item.get("assignment_group") or item.get("group")
        if not auto_prepare_allowed(kind, course=course, group=group,
                                    approval=item.get("approval"), proposed=item):
            continue
        if validate_assignment_settings(item):
            continue
        planned.append(item)
    return planned


def spelling_targets(n: int) -> dict[str, Any]:
    """Return the canonical dual-course Spelling Test object set."""
    if not isinstance(n, int) or n <= 0:
        raise ValueError("spelling test number must be a positive integer")
    policy = auto_prepare_policy()["spellingDualCourse"]
    rs = policy["readingSpelling"]
    la = policy["languageArts"]
    return {
        "readingSpelling": {
            "courseId": rs["courseId"],
            "assessment": {
                "title": rs["assessmentTitle"].format(N=n),
                "group": rs["assessmentGroup"],
                "gradebook": True,
            },
            "announcement": {
                "title": rs["announcementTitle"].format(N=n),
                "gradebook": False,
            },
        },
        "languageArts": {
            "courseId": la["courseId"],
            "assessment": {
                "title": la["assessmentTitle"].format(N=n),
                "group": la["assessmentGroup"],
                "gradebook": True,
            },
            "announcement": None,
        },
        "authority": AUTHORITY,
    }


def _self_test_approval(**overrides: Any) -> dict[str, Any]:
    base = {
        "owner_identity": OWNER_IDENTITY,
        "request_id": "REQ-TEST-1",
        "course": 26404,
        "assignment_type": "project",
        "assignment_title": "SM5: Lesson 99 Project",
        "approval_status": "APPROVED",
        "timestamp": "2026-11-17T12:00:00Z",
    }
    base.update(overrides)
    return base


def command_self_test() -> int:
    policy = auto_prepare_policy()
    assert policy["authority"] == AUTHORITY
    assert policy["decidedAt"] == "2026-11-17"
    for kind in allowed_kinds():
        assert auto_prepare_allowed(kind) is True, kind
    for kind in forbidden_kinds():
        assert auto_prepare_allowed(kind) is False, kind
    assert auto_prepare_allowed("bogus_kind") is False

    # Scoped kinds verify course and group when supplied.
    assert auto_prepare_allowed("math_homework", course=26404, group="Homework/Class Work") is True
    assert auto_prepare_allowed("math_homework", course=26442, group="Homework/Class Work") is False
    assert auto_prepare_allowed("math_homework", course=26404, group="Homework") is False
    assert auto_prepare_allowed("reading_classwork", course=26442, group="Homework") is True
    assert auto_prepare_allowed("reading_classwork", course=26404, group="Homework") is False
    assert auto_prepare_allowed("homework", course=26404, group="Homework/Class Work") is False
    assert auto_prepare_allowed("classwork", course=26442, group="Homework") is False

    # Classification of canonical and internal kinds.
    assert classify_assignment(title="SM5: Lesson 49 Homework") == "math_homework"
    assert classify_assignment(title="SM5: Lesson 50 Classwork") == "math_classwork"
    assert classify_assignment(kind="homework_accuracy_grade") == "math_homework"
    assert classify_assignment(kind="classwork_accuracy_grade") == "math_classwork"
    assert classify_assignment(title="RM4: Monday Workbook Classwork — Lesson 59") == "reading_classwork"
    assert classify_assignment(title="RM4: Tuesday Comprehension Questions — Lesson 60") == "reading_homework"
    assert classify_assignment(kind="reading_homework") == "reading_homework"
    assert classify_assignment(kind="reading_classwork") == "reading_classwork"
    assert classify_assignment(title="Classroom Practice 27") == "classwork"
    assert classify_assignment(title="SCI4: Chapter 4 Quiz") == "quiz"
    assert classify_assignment(title="Investigation 5") == "investigation"
    assert classify_assignment(title="MATH THNK") == "unknown"

    # Semantic identity groups weekday variants without guessing meaning.
    assert semantic_identity("RM4: Tuesday Comprehension Questions — Lesson 60") == \
        ("reading_homework", 60)
    assert semantic_identity("RM4: Thursday Comprehension Questions — Lesson 60") == \
        ("reading_homework", 60)
    assert semantic_identity("RM4: Lesson 60 Workbook and Comprehension") == \
        ("reading_homework", 60)
    assert semantic_identity("RM4: Mastery Test 6") == ("mastery_test", 6)
    assert semantic_identity("MATH THNK") is None
    assert semantic_match("RM4: Tuesday Comprehension Questions — Lesson 60",
                          ["RM4: Thursday Comprehension Questions — Lesson 60"]) == \
        ["RM4: Thursday Comprehension Questions — Lesson 60"]

    proposed = {"course": 26404, "kind": "project",
                "title": "SM5: Lesson 99 Project"}
    assert auto_prepare_allowed("project") is False
    assert auto_prepare_allowed("project", approval=_self_test_approval(), proposed=proposed) is True
    assert auto_prepare_allowed("project", approval=_self_test_approval(course=99999),
                                proposed=proposed) is False
    assert auto_prepare_allowed("project", approval=_self_test_approval(assignment_title="Other"),
                                proposed=proposed) is False
    assert auto_prepare_allowed("project", approval=_self_test_approval(approval_status="PENDING"),
                                proposed=proposed) is False
    assert auto_prepare_allowed("project", approval=_self_test_approval(revoked_at="2026-11-17T13:00:00Z"),
                                proposed=proposed) is False
    assert auto_prepare_allowed("project", approval=_self_test_approval(expires_at="2020-01-01T00:00:00Z"),
                                proposed=proposed) is False

    planned = plan_gradebook_assignments([
        {"kind": "homework"},
        {"kind": "classwork"},
        {"kind": "quiz"},
        {"kind": "investigation"},
        {"kind": "project"},
        {"kind": "worksheet"},
        {"kind": "chapter_activity"},
        {"kind": "written_assessment"},
        {"kind": "mastery_test"},
        {"kind": "math_homework"},
        {"kind": "math_classwork"},
        {"kind": "reading_homework"},
        {"kind": "reading_classwork"},
    ])
    assert [p["kind"] for p in planned] == [
        "written_assessment", "mastery_test", "math_homework", "math_classwork",
        "reading_homework", "reading_classwork",
    ]

    # Settings invariants fail closed when specified.
    assert validate_assignment_settings({"points_possible": 100, "grading_type": "percent",
                                        "submission_types": "on_paper",
                                        "omit_from_final_grade": False,
                                        "due_time": "23:59",
                                        "timezone": "America/New_York",
                                        "due_date": "2026-11-16"}) == []
    assert validate_assignment_settings({"points_possible": 50})
    assert validate_assignment_settings({"grading_type": "pass_fail"})
    assert validate_assignment_settings({"submission_types": ["none"]})
    assert validate_assignment_settings({"omit_from_final_grade": True})

    targets = spelling_targets(9)
    assert targets["readingSpelling"]["assessment"]["title"] == \
        "RM4: Spelling Test 9 - Assessment"
    assert targets["readingSpelling"]["announcement"]["title"] == \
        "RM4: Spelling Test 9 - Announcement"
    assert targets["languageArts"]["assessment"]["title"] == \
        "ELA4A Spelling Test 9 - Assessment"
    assert targets["languageArts"]["announcement"] is None

    print("PASS assignment policy gate self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
