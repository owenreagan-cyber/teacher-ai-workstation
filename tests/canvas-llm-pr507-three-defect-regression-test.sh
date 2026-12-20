#!/usr/bin/env bash
# PR #507 final three-defect regression suite (fake clients only, zero network).
#   1. Historical test clock cannot bypass production past-due authorization.
#   2. Writer/intake enforce canonical per-course routing + autoCreateOnlyFor.
#   3. Announcement monitor fails closed on non-finite / corrupt numeric state.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

T="$(mktemp -d "${TMPDIR:-/tmp}/pr507-three-defect.XXXXXX")"
trap 'rm -rf "$T"' EXIT
export TAW_CANVAS_ANNOUNCEMENT_PREVIEW_PKG="${REPO_ROOT}/tests/fixtures/canvas-llm/q2w6-deployment-preview"
export TAW_ANNOUNCEMENT_MONITOR_ROOT="${T}/monitor"
export TAW_Q2W6_MONITOR_SNAPSHOT="${T}/q2w6-monitor-latest.json"

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile \
  scripts/canvas_llm_phase3/assignment_policy.py \
  scripts/canvas_llm_phase22/canvas_writer.py \
  scripts/canvas_llm_phase22/live_q1w2_deployment.py \
  scripts/canvas_llm_intake/announcement_monitor.py

echo "Running PR #507 three-defect regressions..."
python3 - <<'PY'
import json
import sys
import tempfile
import types
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path('.').resolve()))

from scripts.canvas_llm_phase3 import assignment_policy as policy
from scripts.canvas_llm_phase3 import pacing_routing
from scripts.canvas_llm_phase22 import canvas_writer
from scripts.canvas_llm_phase22 import canvas_connection_manager as transport
from scripts.canvas_llm_phase22 import live_q1w2_deployment as live
from scripts.canvas_llm_intake import announcement_monitor as mon
from scripts.canvas_llm_intake import intake as intake_mod
from scripts.canvas_llm_intake import scheduling

UTC = timezone.utc
FIXTURE_NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
DUE = "2026-11-16T23:59:00-05:00"


class NoWriteClient:
    transport = "mock"

    def __init__(self):
        self.calls = 0
        self.page_calls = 0

    def create_assignment(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("unauthorized assignment write attempted")

    def create_page(self, *args, **kwargs):
        self.page_calls += 1
        raise AssertionError("unauthorized page write attempted")


class RecordingClient(transport.MockPhase22CanvasClient):
    def __init__(self):
        super().__init__()
        self.calls = []

    def create_assignment(self, course_id, **kwargs):
        self.calls.append((course_id, dict(kwargs)))
        return super().create_assignment(course_id, **kwargs)


def clear_stores():
    transport.MOCK_LIVE_STORE["pages"].clear()
    transport.MOCK_LIVE_STORE["assignments"].clear()
    transport.MOCK_LIVE_STORE["announcements"].clear()
    live.LIVE_CANVAS_STORE["pages"].clear()
    live.LIVE_CANVAS_STORE["assignments"].clear()
    live.LIVE_CANVAS_STORE["announcements"].clear()


def payload(title, course_id, group, due):
    return {
        "course_id": course_id,
        "title": title,
        "description": "x",
        "assignment_group": group,
        "points_possible": 100,
        "grading_type": "percent",
        "submission_type": "on_paper",
        "due_at": due,
        "counts_toward_final_grade": True,
        "published": True,
    }


# ===========================================================================
# BLOCKER 1 — historical clock injection cannot bypass production validation.
# ===========================================================================
HIST_NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
past_due = "2026-11-16T23:59:00-05:00"

# Direct validation: injected clock without authorization fails closed.
v = policy.validate_live_assignment_payload(
    payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work", past_due),
    now=HIST_NOW,
)
assert not v["ok"] and any("isolated test execution" in b for b in v["blockers"]), v
v = policy.validate_live_assignment_payload(
    payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work", past_due),
    now=HIST_NOW, test_mode=True,
)
assert not v["ok"] and any("isolated_test_clock" in b for b in v["blockers"]), v
with policy.isolated_test_clock(HIST_NOW):
    v = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work", past_due),
        now=HIST_NOW, test_mode=False,
    )
    assert not v["ok"] and any("isolated test execution" in b for b in v["blockers"]), v
    # Isolated context + test_mode + fake client is deterministic fixture behavior.
    v = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work", past_due),
        now=HIST_NOW, test_mode=True,
    )
    assert v["ok"], v
    assert v["normalized_payload"]["due_at"] == past_due

# Writer: historical now + test_mode=False => BLOCKED, zero writes.
c = NoWriteClient()
r = canvas_writer.create_assignment_live(
    course_id=26404, title="SM5: Lesson 49 Homework", description="x",
    assignment_group="Homework/Class Work", due_at=past_due, approved=True,
    client=c, test_mode=False, now=HIST_NOW,
)
assert r.write_status == "BLOCKED", r.to_dict()
assert any("isolated test execution" in b for b in r.blockers), r.blockers
assert c.calls == 0 and c.page_calls == 0

# Fake client alone (test_mode=True without isolated context) grants nothing.
c = NoWriteClient()
r = canvas_writer.create_assignment_live(
    course_id=26404, title="SM5: Lesson 49 Homework", description="x",
    assignment_group="Homework/Class Work", due_at=past_due, approved=True,
    client=c, test_mode=True, now=HIST_NOW,
)
assert r.write_status == "BLOCKED", r.to_dict()
assert any("isolated_test_clock" in b for b in r.blockers), r.blockers
assert c.calls == 0

# Isolated context alone (test_mode=False) still grants nothing.
with policy.isolated_test_clock(HIST_NOW):
    c = NoWriteClient()
    r = canvas_writer.create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at=past_due, approved=True,
        client=c, test_mode=False, now=HIST_NOW,
    )
    assert r.write_status == "BLOCKED", r.to_dict()
    assert c.calls == 0
    # Isolated test mode + fake client deterministically writes the fixture.
    clear_stores()
    rec = RecordingClient()
    r = canvas_writer.create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at=past_due, approved=True,
        client=rec, test_mode=True, now=HIST_NOW,
    )
    assert r.write_status == "WRITTEN", r.to_dict()
    assert len(rec.calls) == 1
    assert rec.calls[0][0] == 26404
    assert rec.calls[0][1]["due_at"] == past_due
    expected = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work", past_due),
        now=HIST_NOW, test_mode=True,
    )["normalized_payload"]
    assert rec.calls[0][1]["title"] == expected["title"]
    assert rec.calls[0][1]["assignment_group"] == expected["assignment_group"]
    assert rec.calls[0][1]["points"] == expected["points_possible"] == 100
    assert rec.calls[0][1]["grading_type"] == expected["grading_type"] == "percent"
    assert rec.calls[0][1]["submission_type"] == expected["submission_type"] == "on_paper"
    assert rec.calls[0][1]["counts_toward_final_grade"] is expected["counts_toward_final_grade"]
    assert rec.calls[0][1]["published"] is expected["published"]

# Real-clock past date => BLOCKED, zero writes (no injected clock).
for mode in (False, True):
    c = NoWriteClient()
    r = canvas_writer.create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at="2026-09-08T23:59:00-04:00",
        approved=True, client=c, test_mode=mode,
    )
    assert r.write_status == "BLOCKED", (mode, r.to_dict())
    assert any("past" in b for b in r.blockers), r.blockers
    assert c.calls == 0

# Future valid date on the trusted real clock => authorized fake-client success.
tz_et = ZoneInfo("America/New_York")
now_real = datetime.now(UTC)
future_due = None
for iso_date in sorted(policy.approved_instructional_dates()):
    y, m, d = (int(part) for part in iso_date.split("-"))
    candidate = datetime(y, m, d, 23, 59, tzinfo=tz_et).replace(microsecond=0)
    if candidate > now_real:
        future_due = candidate.isoformat()
        break
assert future_due is not None
v = policy.validate_live_assignment_payload(
    payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work", future_due)
)
assert v["ok"], v
clear_stores()
rec = RecordingClient()
r = canvas_writer.create_assignment_live(
    course_id=26404, title="SM5: Lesson 49 Homework", description="x",
    assignment_group="Homework/Class Work", due_at=future_due, approved=True,
    client=rec, test_mode=True,
)
assert r.write_status == "WRITTEN", r.to_dict()
assert len(rec.calls) == 1 and rec.calls[0][1]["due_at"] == future_due

# Timezone / DST validation preserved.
v = policy.validate_live_assignment_payload(
    payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work",
            "2027-01-11T23:59:00-04:00"))
assert not v["ok"] and any("timezone offset" in b for b in v["blockers"]), v
with policy.isolated_test_clock(datetime(2027, 4, 5, 12, 0, tzinfo=UTC)):
    v = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work",
                "2027-04-05T23:59:00-04:00"),
        now=datetime(2027, 4, 5, 12, 0, tzinfo=UTC), test_mode=True)
    assert v["ok"], v
    v = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work",
                "2027-04-05T23:59:00-05:00"),
        now=datetime(2027, 4, 5, 12, 0, tzinfo=UTC), test_mode=True)
    assert not v["ok"], v
with policy.isolated_test_clock(datetime(2026, 11, 2, 12, 0, tzinfo=UTC)):
    v = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work",
                "2026-11-02T23:59:00-05:00"),
        now=datetime(2026, 11, 2, 12, 0, tzinfo=UTC), test_mode=True)
    assert v["ok"], v
    v = policy.validate_live_assignment_payload(
        payload("SM5: Lesson 49 Homework", 26404, "Homework/Class Work",
                "2026-11-02T23:59:00-04:00"),
        now=datetime(2026, 11, 2, 12, 0, tzinfo=UTC), test_mode=True)
    assert not v["ok"], v

# Full deployment path: unauthorized historical clock cannot write page/assignment.
# Simulated production auth (in-memory, no credentials, no network) + fake client.
clear_stores()
original_check_connection = live.check_connection
live.check_connection = lambda **kwargs: types.SimpleNamespace(
    ready_for_live=True, writes="CONTROLLED", authentication="PASS"
)
try:
    spec = live.LiveAssignmentSpec(
        "SM5: Lesson 49 Homework", 26404, "math", "Homework/Class Work",
        "x", due_at=past_due, counts_toward_final_grade=True,
    )
    dep_client = NoWriteClient()
    report = live.execute_live_deployment(
        approved=True, test_mode=False, assignment_specs=[spec],
        client=dep_client, now=HIST_NOW,
    )
    assert report.page_status == "PENDING", report.to_dict()
    assert report.assignments_created == 0
    assert report.records == []
    assert report.blockers and any("validation clock injection" in b for b in report.blockers), report.blockers
    assert dep_client.calls == 0 and dep_client.page_calls == 0
    assert transport.MOCK_LIVE_STORE["pages"] == {}
    assert transport.MOCK_LIVE_STORE["assignments"] == {}
    assert live.LIVE_CANVAS_STORE["pages"] == {}
    assert live.LIVE_CANVAS_STORE["assignments"] == {}
    assert live.LIVE_CANVAS_STORE["announcements"] == {}
finally:
    live.check_connection = original_check_connection
    clear_stores()

print("PASS historical clock blocked with zero writes and isolated test mode deterministic")
print("PASS real-clock past blocked, future valid authorized, DST/timezone preserved")
print("PASS full deployment preflight blocks unauthorized clock before page/assignment writes")


# ===========================================================================
# BLOCKER 2 — canonical course/kind routing contract enforcement.
# ===========================================================================
ALLOWED_ROUTES = [
    ("math", 26404, "written_assessment", "SM5: Written Assessment 9", "Written Assessments"),
    ("math", 26404, "fact_assessment", "SM5: Fact Assessment 9", "Fact Assessments"),
    ("math", 26404, "math_homework", "SM5: Lesson 49 Homework", "Homework/Class Work"),
    ("math", 26404, "math_classwork", "SM5: Lesson 50 Classwork", "Homework/Class Work"),
    ("reading_spelling", 26442, "reading_classwork", "RM4: Lesson 59 Workbook", "Homework"),
    ("reading_spelling", 26442, "reading_homework", "RM4: Lesson 60 Workbook and Comprehension", "Homework"),
    ("reading_spelling", 26442, "mastery_test", "RM4: Mastery Test 6", "Assessments"),
    ("reading_spelling", 26442, "fluency_checkout", "RM4: Fluency Checkout 6", "Check Out"),
    ("reading_spelling", 26442, "spelling_test", "RM4: Spelling Test 56 - Assessment", "Assessments"),
    ("language_arts", 28171, "chapter_test", "ELA4: Chapter 7 Test", "Assessments"),
    ("language_arts", 28171, "spelling_test", "ELA4A Spelling Test 56 - Assessment", "Assessments"),
    ("history", 28165, "chapter_test", "HIST4: Chapter 3 Test", "Assignments"),
    ("history", 28165, "unit_test", "HIST4: Unit Test 2", "Assignments"),
    ("science", 28166, "chapter_test", "SCI4: Chapter 1 Test", "Assignments"),
    ("science", 28166, "unit_test", "SCI4: Unit Test 1", "Assignments"),
]

with policy.isolated_test_clock(FIXTURE_NOW):
    for subject, course_id, kind, title, group in ALLOWED_ROUTES:
        assert policy.classify_assignment(title=title, group=group) == kind, (title, kind)
        assert policy.course_routing_group(course_id, kind, title=title) == group, (title, group)
        assert policy.default_group(kind, course_id=course_id, title=title) == group
        assert policy.auto_prepare_allowed(
            kind, course=course_id, group=group,
            proposed={"course": course_id, "kind": kind, "title": title,
                      "assignment_group": group},
        ) is True, (subject, course_id, kind, group)
        validated = policy.validate_live_assignment_payload(
            payload(title, course_id, group, DUE), now=FIXTURE_NOW, test_mode=True)
        assert validated["ok"], (title, validated)
        # Exact target course/group/kind through a fake-client writer write.
        clear_stores()
        rec = RecordingClient()
        result = canvas_writer.create_assignment_live(
            course_id=course_id, title=title, description="x",
            assignment_group=group, due_at=DUE, approved=True,
            client=rec, test_mode=True, now=FIXTURE_NOW,
        )
        assert result.write_status == "WRITTEN", (title, result.to_dict())
        assert len(rec.calls) == 1, (title, len(rec.calls))
        call_course, call_kwargs = rec.calls[0]
        assert call_course == course_id, (title, call_course)
        assert call_kwargs["title"] == title
        assert call_kwargs["assignment_group"] == group, (title, call_kwargs)
        # Intake defense-in-depth accepts the same exact route.
        normalized = intake_mod._normalize_assignment(subject, {
            "course": course_id, "title": title, "assignment_group": group,
            "due_date": "2026-11-16", "points_possible": 100,
            "grading_type": "percent", "submission_types": "on_paper",
            "omit_from_final_grade": False,
        })
        assert normalized["course_id"] == course_id, (title, normalized)
        assert intake_mod._assignment_policy_allows(subject, normalized), (title, normalized)
    print("PASS all canonical allowed routes exact course/group/kind (policy + writer + intake)")

# Auditor reproductions: forbidden routing combinations fail closed, zero writes.
FORBIDDEN_ROUTES = [
    # exact auditor reproductions
    ("HIST4: Written Assessment 1", 28165, "Written Assessments", "written_assessment"),
    ("HIST4: Spelling Test 5 - Assessment", 28165, "Assessments", "spelling_test"),
    ("HIST4: Mastery Test 5", 28165, "Assessments", "mastery_test"),
    ("SCI4: Written Assessment 1", 28166, "Written Assessments", "written_assessment"),
    ("SCI4: Spelling Test 5 - Assessment", 28166, "Assessments", "spelling_test"),
    ("SCI4: Mastery Test 5", 28166, "Assessments", "mastery_test"),
    ("SM5: Mastery Test 5", 26404, "Assessments", "mastery_test"),
    ("SM5: Spelling Test 5 - Assessment", 26404, "Assessments", "spelling_test"),
    # other unrouted/forbidden subject-kind combinations
    ("HIST4: Chapter 3 Quiz", 28165, "Assignments", "quiz"),
    ("SCI4: Chapter 4 Quiz", 28166, "Assignments", "quiz"),
    ("HIST4: Review 1", 28165, "Assignments", "review"),
    ("ELA4: Classroom Practice 27", 28171, "Classwork", "classwork"),
    ("SM5: Chapter 3 Test", 26404, "Assessments", "chapter_test"),
    ("RM4: Written Assessment 1", 26442, "Written Assessments", "written_assessment"),
    ("ELA4: Written Assessment 1", 28171, "Written Assessments", "written_assessment"),
    ("HIST4: Mastery Test 5", 26404, "Assessments", "mastery_test"),
    ("RM4: Spelling Test 5 - Assessment", 28171, "Assessments", "spelling_test"),
    ("ELA4A Spelling Test 5 - Assessment", 26442, "Assessments", "spelling_test"),
    # routed kind with wrong group
    ("HIST4: Chapter 3 Test", 28165, "Assessments", "chapter_test"),
    ("HIST4: Unit Test 2", 28165, "Assessments", "unit_test"),
    ("SCI4: Chapter 1 Test", 28166, "Assessments", "chapter_test"),
    ("SCI4: Unit Test 1", 28166, "Assessments", "unit_test"),
    ("ELA4: Chapter 7 Test", 28171, "Assignments", "chapter_test"),
    ("SM5: Written Assessment 9", 26404, "Fact Assessments", "written_assessment"),
    ("SM5: Fact Assessment 9", 26404, "Written Assessments", "fact_assessment"),
    ("SM5: Lesson 49 Homework", 26404, "Homework", "math_homework"),
    ("RM4: Mastery Test 6", 26442, "Homework", "mastery_test"),
    ("RM4: Fluency Checkout 6", 26442, "Assessments", "fluency_checkout"),
    ("RM4: Spelling Test 56 - Assessment", 26442, "Homework", "spelling_test"),
    ("ELA4A Spelling Test 56 - Assessment", 28171, "Homework", "spelling_test"),
    ("RM4: Lesson 59 Workbook", 26442, "Homework/Class Work", "reading_classwork"),
]

with policy.isolated_test_clock(FIXTURE_NOW):
    for title, course_id, group, kind in FORBIDDEN_ROUTES:
        canonical = policy.classify_assignment(title=title, group=group)
        assert canonical == kind, (title, canonical, kind)
        # Writer must block with zero fake-Canvas write attempts.
        c = NoWriteClient()
        result = canvas_writer.create_assignment_live(
            course_id=course_id, title=title, description="x",
            assignment_group=group, due_at=DUE, approved=True,
            client=c, test_mode=True, now=FIXTURE_NOW,
        )
        assert result.write_status == "BLOCKED", (title, result.to_dict())
        assert result.blockers, title
        assert any(b == "assignment_policy" or b.startswith("course_binding:")
                   or b.startswith("settings:") for b in result.blockers), (title, result.blockers)
        assert c.calls == 0 and c.page_calls == 0, (title, c.calls)
        # Unrouted/forbidden policy combinations are rejected by the canonical gate.
        if not (title == "ELA4A Spelling Test 5 - Assessment" and course_id == 26442):
            assert policy.auto_prepare_allowed(
                kind, course=course_id, group=group) is False, (title, course_id, group)

# Caller-supplied assignment_kind cannot override classification.
for title, course_id, group, supplied_kind in (
    ("HIST4: Spelling Test 5 - Assessment", 28165, "Assessments", "written_assessment"),
    ("HIST4: Chapter 3 Test", 28165, "Assignments", "written_assessment"),
    ("SM5: Mastery Test 5", 26404, "Assessments", "mastery_test"),
    ("SCI4: Written Assessment 1", 28166, "Written Assessments", "mastery_test"),
):
    c = NoWriteClient()
    with policy.isolated_test_clock(FIXTURE_NOW):
        result = canvas_writer.create_assignment_live(
            course_id=course_id, title=title, description="x",
            assignment_group=group, due_at=DUE, approved=True,
            client=c, test_mode=True, now=FIXTURE_NOW,
            assignment_kind=supplied_kind,
        )
    assert result.write_status == "BLOCKED", (title, result.to_dict())
    assert c.calls == 0, title

# Intake rejects the same forbidden combinations.
for subject, course_id, title, group in (
    ("history", 28165, "HIST4: Written Assessment 1", "Written Assessments"),
    ("science", 28166, "SCI4: Spelling Test 5 - Assessment", "Assessments"),
    ("math", 26404, "SM5: Mastery Test 5", "Assessments"),
    ("math", 26404, "SM5: Spelling Test 5 - Assessment", "Assessments"),
    ("history", 28165, "HIST4: Chapter 3 Test", "Assessments"),
    ("reading_spelling", 26442, "RM4: Mastery Test 6", "Homework"),
):
    normalized = intake_mod._normalize_assignment(subject, {
        "course": course_id, "title": title, "assignment_group": group,
        "due_date": "2026-11-16", "points_possible": 100,
        "grading_type": "percent", "submission_types": "on_paper",
        "omit_from_final_grade": False,
    })
    assert not intake_mod._assignment_policy_allows(subject, normalized), (subject, title, group)

# Explicit owner approval retains established scope; wrong course identity fails.
GOOD_APPROVAL = {
    "owner_identity": "Owen Reagan",
    "request_id": "REQ-2026-11-17-001",
    "course": 26404,
    "assignment_type": "project",
    "assignment_title": "SM5: Lesson 99 Project",
    "approval_status": "APPROVED",
    "timestamp": "2026-11-17T12:00:00Z",
}
v = policy.validate_live_assignment_payload(
    payload("SM5: Lesson 99 Project", 26404, "Homework/Class Work", future_due),
    owner_approval=GOOD_APPROVAL, test_mode=True,
)
assert v["ok"], v
wrong_course = dict(GOOD_APPROVAL, course=26442)
wrong_course_payload = payload("SM5: Lesson 99 Project", 26442, "Homework/Class Work", future_due)
v = policy.validate_live_assignment_payload(
    wrong_course_payload, owner_approval=wrong_course, test_mode=True)
assert not v["ok"], v
self_course = dict(GOOD_APPROVAL, course=26442, assignment_type="written_assessment",
                   assignment_title="SM5: Written Assessment 9")
v = policy.validate_live_assignment_payload(
    payload("SM5: Written Assessment 9", 26442, "Written Assessments", future_due),
    owner_approval=self_course, test_mode=True)
assert not v["ok"] and any("course_binding" in b for b in v["blockers"]), v
print("PASS forbidden routing combinations blocked with zero fake-Canvas writes")
print("PASS caller-supplied kind cannot override classification")
print("PASS owner-approval exception preserves scope and course identity checks")


# ===========================================================================
# BLOCKER 3 — monitor fails closed on non-finite/corrupt numeric records.
# ===========================================================================
now_mon = datetime(2026, 11, 15, 16, 0, tzinfo=UTC)
base_record = {
    "record_id": "x",
    "course_id": 26442,
    "announcement_id": 168496,
    "title": "t",
    "content_path": "/tmp/x",
    "intended_delayed_post_at": "2026-11-15T21:00:00Z",
    "lifecycle_state": "SCHEDULED_PENDING",
}
assert mon._record_validation_error(base_record) is None


def raw_record(**overrides):
    rec = dict(base_record)
    rec.update(overrides)
    return rec


corrupt_texts = []
for raw_id in ("1e999", "Infinity", "NaN", "-Infinity"):
    corrupt_texts.append(
        '[{"record_id":"x","course_id":%s,"announcement_id":1,"title":"t",'
        '"content_path":"/tmp/x","intended_delayed_post_at":"2026-11-15T21:00:00Z",'
        '"lifecycle_state":"SCHEDULED_PENDING"}]' % raw_id
    )
    corrupt_texts.append(
        '[{"record_id":"x","course_id":26442,"announcement_id":%s,"title":"t",'
        '"content_path":"/tmp/x","intended_delayed_post_at":"2026-11-15T21:00:00Z",'
        '"lifecycle_state":"SCHEDULED_PENDING"}]' % raw_id
    )
for bad_course in ("abc", "12abc", True, False, 0, -5, None, {}, []):
    corrupt_texts.append(json.dumps([raw_record(course_id=bad_course)]))
for bad_announcement in ("abc", "12abc", True, False, 0, -5, None, {}, []):
    corrupt_texts.append(json.dumps([raw_record(announcement_id=bad_announcement)]))
corrupt_texts.append(json.dumps([1, "x", None, [], {}]))
for bad_ts in ("not-a-date", "2026-11-15T21:00:00", "2026-02-30T21:00:00Z",
               "2026-11-15T21:00:00+99:00", 123):
    corrupt_texts.append(json.dumps([raw_record(intended_delayed_post_at=bad_ts)]))
corrupt_texts.append(json.dumps([raw_record(last_verified_at="not-a-date")]))
corrupt_texts.append("{")
corrupt_texts.append("null")


def forbidden_fetch(cid, aid):
    raise AssertionError("invalid record must make zero Canvas GETs")


def forbidden_listing(cid):
    raise AssertionError("invalid record must make zero Canvas listing GETs")


with tempfile.TemporaryDirectory() as tmp:
    original_path = mon.RECORDS_PATH
    try:
        records_file = Path(tmp) / "records.json"
        mon.RECORDS_PATH = records_file
        for text in corrupt_texts:
            records_file.write_text(text)
            loaded = mon.load_records()
            assert loaded, text
            # Preserve safe original evidence where present.
            if '"record_id":"x"' in text:
                assert any(r.get("record_id") == "x" for r in loaded), (text, loaded)
            for record in loaded:
                assert isinstance(record, dict)
                assert record["lifecycle_state"] == scheduling.FAILED, (text, record)
                assert record["verification_outcome"] in {"UNKNOWN", "STATE_CORRUPT"}, (text, record)
                assert record.get("alert") or record.get("error"), (text, record)
                assert record.get("publication_evidence") is None
                assert record["lifecycle_state"] != scheduling.POSTED_VERIFIED
            snap = mon.run_monitor(
                loaded, fetch=forbidden_fetch, list_announcements=forbidden_listing,
                now=now_mon,
            )
            assert snap["get_count"] == 0, (text, snap["get_count"])
            assert snap["errors"], text
            assert all(r["lifecycle_state"] == scheduling.FAILED for r in snap["records"]), text
            assert all(r["verification_outcome"] != scheduling.POSTED_VERIFIED
                       for r in snap["records"]), text
            rendered = mon.render_status(mon.offline_status())
            assert "CANVAS ANNOUNCEMENT STATUS" in rendered, text
            assert "CANVAS WRITES: 0" in rendered, text
            assert "Student visibility: INDEPENDENTLY VERIFIED" not in rendered, text
            assert "FAILED" in rendered or "Monitor state error" in rendered, text
    finally:
        mon.RECORDS_PATH = original_path

print("PASS monitor rejects non-finite/corrupt IDs, timestamps, and non-objects")
print("PASS monitor zero GETs, explicit FAILED/UNKNOWN, offline render safe")
PY

# Offline CLI rendering of corrupt 1e999 monitor state must not crash.
mkdir -p "${TAW_ANNOUNCEMENT_MONITOR_ROOT}"
printf '[{"record_id":"x","course_id":1e999,"announcement_id":1,"title":"t","content_path":"/tmp/x","intended_delayed_post_at":"2026-11-15T21:00:00Z","lifecycle_state":"SCHEDULED_PENDING"}]\n' \
  > "${TAW_ANNOUNCEMENT_MONITOR_ROOT}/records.json"
out="$(bin/chief-of-staff --announcement-status --offline)"
grep -q "CANVAS ANNOUNCEMENT STATUS" <<<"$out"
grep -q "CANVAS WRITES: 0" <<<"$out"
grep -q "FAILED" <<<"$out"
if grep -q "Student visibility: INDEPENDENTLY VERIFIED" <<<"$out"; then
  echo "FAIL: corrupt monitor state claimed independently verified" >&2
  exit 1
fi

echo "PASS PR #507 three-defect regressions complete"
