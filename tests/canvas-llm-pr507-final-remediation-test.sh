#!/usr/bin/env bash
# PR #507 final remediation regressions:
#   NEW-F1 exact spelling numbers + authorized dual-course only
#   NEW-F2 Phase 23 canonical routing + Phase 26 complete retention
#   NEW-A7 historical clock + production transport isolation
#   Committed Phase 23 / Phase 26 artifacts match fresh generation
# Fake/in-memory transports and temporary state only; zero network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

T="$(mktemp -d "${TMPDIR:-/tmp}/pr507-final-remediation.XXXXXX")"
trap 'rm -rf "$T"' EXIT
export PHASE26_LOCAL_ROOT="${T}/phase26"
export PHASE23_LOCAL_ROOT="${T}/phase23"
export TAW_STATE_ROOT="${T}/state"
export PYTHONDONTWRITEBYTECODE=1

PYTHONPYCACHEPREFIX="${T}/pycache" python3 -m py_compile \
  scripts/canvas_llm_phase22/phase22_workstation.py \
  scripts/canvas_llm_phase22/canvas_writer.py \
  scripts/canvas_llm_phase22/canvas_connection_manager.py \
  scripts/canvas_llm_phase22/live_q1w2_deployment.py \
  scripts/canvas_llm_phase23/phase23_content_engine.py \
  scripts/canvas_llm_phase3/assignment_policy.py \
  scripts/canvas_llm_intake/scheduling.py \
  scripts/canvas_llm_intake/announcement_monitor.py

echo "Running PR #507 final remediation regressions..."
PYTHONPYCACHEPREFIX="${T}/pycache" python3 - <<'PY'
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path('.').resolve()))

from scripts.canvas_llm_phase3 import assignment_policy as policy
from scripts.canvas_llm_phase22 import canvas_writer as writer
from scripts.canvas_llm_phase22 import canvas_connection_manager as transport
from scripts.canvas_llm_phase22 import live_q1w2_deployment as live
from scripts.canvas_llm_phase23 import phase23_content_engine as p23
from scripts.canvas_llm_phase26 import phase26_workstation as p26_workstation
from scripts.canvas_llm_phase26 import readiness as p26_readiness
from scripts.canvas_llm_phase26 import export_package as p26_export
from scripts.canvas_llm_phase26 import deployment_manifest as p26_manifest
from scripts.canvas_llm_intake import scheduling

UTC = timezone.utc
HIST_NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
HIST_DUE = "2026-11-16T23:59:00-05:00"


# ===========================================================================
# NEW-F1 / NEW-F2 — authoritative Q1W5 assignment derivation + pipeline
# ===========================================================================
fixture_path = Path("fixtures/canvas-llm/phase-23/synthetic-weekly-content.json")
fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
q1w5_entries = [
    entry for entry in fixture["entries"]
    if "2026-08-17" <= entry["date"] <= "2026-08-21"
]


def derive_expected_assignments(entries):
    """Derive the expected assignment objects from the authoritative fixture.

    Uses only fixture rows + the owner-approved routing rules; does not call
    the generator under test.
    """
    expected = []
    unexplained = []
    for entry in entries:
        subject = entry["subject"]
        weekday = entry["weekday"]
        entry_type = entry.get("entryType")
        if subject == "math" and entry_type == "lesson":
            lesson = int(entry["lesson"])
            # Owner homework schedule: Monday/Wednesday homework; designated
            # default classwork day (Thursday in this fixture context).
            role = "Homework" if weekday in {"Monday", "Wednesday"} else "Classwork"
            expected.append((f"SM5: Lesson {lesson} {role}", "math", 26404,
                             "Homework/Class Work",
                             "math_homework" if role == "Homework" else "math_classwork"))
        elif subject == "math" and entry_type == "test":
            test = int(entry["test"])
            expected.append((f"SM5: Written Assessment {test}", "math", 26404,
                             "Written Assessments", "written_assessment"))
            expected.append((f"SM5: Fact Assessment {test}", "math", 26404,
                             "Fact Assessments", "fact_assessment"))
        elif subject == "reading" and entry_type == "lesson":
            lesson = int(entry["lesson"])
            if "Comprehension" in (entry.get("atHome") or ""):
                expected.append((f"RM4: {weekday} Comprehension Questions \u2014 Lesson {lesson}",
                                 "reading", 26442, "Homework", "reading_homework"))
            else:
                expected.append((f"RM4: {weekday} Workbook Classwork \u2014 Lesson {lesson}",
                                 "reading", 26442, "Homework", "reading_classwork"))
        elif subject == "reading" and entry_type == "test":
            test = int(entry["test"])
            expected.append((f"RM4: Mastery Test {test}", "reading", 26442,
                             "Assessments", "mastery_test"))
            if test <= 13:
                expected.append((f"RM4: Fluency Checkout {test}", "reading", 26442,
                                 "Check Out", "fluency_checkout"))
        elif subject == "spelling" and entry_type == "test":
            test = int(entry["test"])
            expected.append((f"RM4: Spelling Test {test} - Assessment", "reading",
                             26442, "Assessments", "spelling_test"))
            expected.append((f"ELA4A Spelling Test {test} - Assessment", "language-arts",
                             28171, "Assessments", "spelling_test"))
        elif subject in {"history", "science", "language-arts"} and entry_type == "test":
            # Explicit policy omission: only the canonical chapter/unit test
            # kinds route for these courses. Generic "Assessment 1" titles
            # classify as unknown and fail closed with an explicit reason.
            kind = policy.classify_assignment(title=entry.get("title", ""))
            allowed = policy.auto_prepare_allowed(
                kind,
                course={"history": 28165, "science": 28166,
                        "language-arts": 28171}[subject],
                group=None,
            )
            if allowed:
                unexplained.append((entry, kind))
    return expected, unexplained


expected_q1w5, unexplained_q1w5 = derive_expected_assignments(q1w5_entries)
assert unexplained_q1w5 == [], unexplained_q1w5
assert len(expected_q1w5) == 13, expected_q1w5  # audited Q1W5 set
expected_titles = {item[0] for item in expected_q1w5}

packet = p23.build_packet("Q1W5")
assignments = packet["assignments"]
actual = []
by_title = {}
for item in assignments:
    kind = policy.classify_assignment(title=item["title"], group=item["group"])
    actual.append((item["title"], item["subject"], item["course_id"],
                   item["group"], kind))
    by_title[item["title"]] = item
    assert policy.course_routing_group(
        item["course_id"], kind, title=item["title"]
    ) == item["group"], item
    assert policy.auto_prepare_allowed(
        kind, course=item["course_id"], group=item["group"],
        proposed={"course": item["course_id"], "kind": kind,
                  "title": item["title"], "assignment_group": item["group"]},
    ) is True, item

assert sorted(actual) == sorted(expected_q1w5), (
    sorted(set(actual) - set(expected_q1w5)),
    sorted(set(expected_q1w5) - set(actual)),
)
assert {item["title"] for item in assignments} == expected_titles
assert not any(item["group"] == "Tests/Assessments" for item in assignments)
assert not any("Spelling Test 4" in item["title"] for item in assignments)
for title, subject, course_id, group in (
    ("RM4: Spelling Test 6 - Assessment", "reading", 26442, "Assessments"),
    ("ELA4A Spelling Test 6 - Assessment", "language-arts", 28171, "Assessments"),
    ("SM5: Written Assessment 18", "math", 26404, "Written Assessments"),
    ("SM5: Fact Assessment 18", "math", 26404, "Fact Assessments"),
    ("RM4: Mastery Test 13", "reading", 26442, "Assessments"),
    ("RM4: Fluency Checkout 13", "reading", 26442, "Check Out"),
):
    assert title in by_title, title
    assert by_title[title]["subject"] == subject
    assert by_title[title]["course_id"] == course_id
    assert by_title[title]["group"] == group
print("PASS Q1W5 canonical assignment set derived from fixture (13/13 retained)")

# Phase 26 consumes the actual Phase 23 packet directly: readiness, export,
# and deployment manifest must retain every valid assignment with no omissions.
workspace = p26_workstation.build_demo_packet("Q1W5")
p26_readiness_result = p26_readiness.calculate_readiness(
    workspace["subjectWorkspaces"], workspace["resourceResolution"],
    packet, workspace["approvalPanel"],
)
assert p26_readiness_result["assignmentsPreviewed"] == len(expected_q1w5)
assert workspace["readiness"]["assignmentsPreviewed"] == len(expected_q1w5)
manifest = p26_manifest.build_deployment_manifest(
    "Q1W5", packet, workspace["subjectWorkspaces"]
)
assert manifest["policyOperations"] == [], manifest["policyOperations"]
workspace_production_assignments = workspace["productionPacket"]["assignments"]
assert len(workspace_production_assignments) == len(expected_q1w5)
assert sorted(a["title"] for a in workspace_production_assignments) == sorted(expected_titles)
assert all(a.get("course_id") in {26404, 26442, 28171}
           for a in workspace_production_assignments)

with tempfile.TemporaryDirectory() as export_tmp:
    export_root = Path(export_tmp)
    export_manifest = p26_export.build_export_package(
        {**workspace, "productionPacket": packet}, export_root
    )
    exported_files = sorted(
        (export_root / "Q1W5" / "assignments").glob("assignment-*.txt")
    )
    assert len(exported_files) == len(expected_q1w5), [f.name for f in exported_files]
    exported_titles = {f.read_text(encoding="utf-8").splitlines()[0] for f in exported_files}
    assert exported_titles == expected_titles
    assert export_manifest["weekCode"] == "Q1W5"
print("PASS Phase 26 readiness/export/manifest retain all 13 valid assignments")

# Fresh generation equals committed artifacts (never hand-edited).
phase23_committed = json.loads(
    Path("apps/weekly-content-production/data/phase23-demo.json").read_text(encoding="utf-8")
)
phase23_fresh = json.loads(json.dumps(packet))
phase23_fresh["generatedAt"] = "__normalized__"
phase23_committed["generatedAt"] = "__normalized__"
assert phase23_fresh == phase23_committed, "committed phase23-demo.json is stale"
assert not any(a["group"] == "Tests/Assessments"
               for a in phase23_committed["assignments"])

phase26_committed = json.loads(
    Path("apps/unified-weekly-production/data/phase26-demo.json").read_text(encoding="utf-8")
)
phase26_fresh = json.loads(json.dumps(workspace))


def normalize_phase26(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if key in {"generatedAt", "createdAt", "updated_at",
                       "selected_at", "last_generated_at"}:
                cleaned[key] = "__timestamp__"
            elif key in {"packetId", "packetHash", "packet_hash", "packageHash"}:
                cleaned[key] = "__hash__"
            elif key == "savedPath":
                cleaned[key] = "__export_path__"
            elif (key == "sourceRef" and isinstance(item, str)
                  and "/phase26-phase25-" in item):
                cleaned[key] = "__temp_phase25__/" + item.rsplit("/", 1)[-1]
            elif (key == "sourceRef" and isinstance(item, str)
                  and "/fixtures/" in item):
                cleaned[key] = "fixtures/" + item.split("/fixtures/", 1)[1]
            else:
                cleaned[key] = normalize_phase26(item)
        return cleaned
    if isinstance(value, list):
        return [normalize_phase26(item) for item in value]
    return value


assert normalize_phase26(phase26_fresh) == normalize_phase26(phase26_committed), (
    "committed phase26-demo.json is stale"
)
print("PASS Phase 23 and Phase 26 committed artifacts match fresh generation")


# ===========================================================================
# Generic spelling number preservation / forbidden subject rejection
# ===========================================================================
for source_test in (5, 6, 35, 56):
    entries = [p23.PacingEntry(
        date="2026-08-19", weekday="Wednesday", subject="spelling",
        title=f"RM4: Spelling Test {source_test}", entry_type="test",
        test=str(source_test),
    )]
    drafts = p23.build_assignments(p23.canonical_week("Q1W5"), entries)
    assert len(drafts) == 2, (source_test, drafts)
    titles = sorted(d.title for d in drafts)
    assert titles == [
        f"ELA4A Spelling Test {source_test} - Assessment",
        f"RM4: Spelling Test {source_test} - Assessment",
    ], (source_test, titles)
    assert {d.course_id for d in drafts} == {26442, 28171}
    assert {d.group for d in drafts} == {"Assessments"}
for forbidden_subject, prefix, week_code, date in (
    ("history", "HIST4:", "Q3W1", "2027-01-12"),
    ("science", "SCI4:", "Q2W4", "2026-11-03"),
):
    entries = [p23.PacingEntry(
        date=date, weekday="Tuesday", subject=forbidden_subject,
        title=f"{prefix} Spelling Test 5 - Assessment", entry_type="test",
        test="5",
    )]
    assert p23.build_assignments(p23.canonical_week(week_code), entries) == []
# Language Arts chapter assessment routes to course 28171 / Assessments.
ela_entries = [p23.PacingEntry(
    date="2026-10-15", weekday="Thursday", subject="language-arts",
    title="ELA4: Chapter 7 Test", entry_type="test", test="7",
)]
ela_drafts = p23.build_assignments(p23.canonical_week("Q2W1"), ela_entries)
assert len(ela_drafts) == 1, ela_drafts
assert ela_drafts[0].title == "ELA4: Chapter 7 Test"
assert ela_drafts[0].course_id == 28171 and ela_drafts[0].group == "Assessments"
# Phase 26 retains that Language Arts assessment through the same policy gate.
assert policy.auto_prepare_allowed(
    policy.classify_assignment(title=ela_drafts[0].title, group=ela_drafts[0].group),
    course=ela_drafts[0].course_id, group=ela_drafts[0].group,
    proposed={"course": ela_drafts[0].course_id,
              "kind": policy.classify_assignment(title=ela_drafts[0].title,
                                                 group=ela_drafts[0].group),
              "title": ela_drafts[0].title,
              "assignment_group": ela_drafts[0].group},
) is True
print("PASS spelling numbers exact; forbidden cross-subject spellings rejected; ELA chapter routed")


# ===========================================================================
# NEW-A7 — historical clock + production transport isolation
# ===========================================================================
class RecordingLiveClient(transport.Phase22LiveCanvasClient):
    """Production transport class that records any attempted request."""

    def __init__(self):
        super().__init__("https://canvas.invalid", "dummy-test-token")
        self.requests = []

    def request(self, method, path, data=None):
        self.requests.append((method, path))
        raise AssertionError("production transport request must never occur")


class RecordingMockClient(transport.MockPhase22CanvasClient):
    def __init__(self):
        super().__init__()
        self.calls = []

    def create_assignment(self, course_id, **kwargs):
        self.calls.append((course_id, dict(kwargs)))
        return super().create_assignment(course_id, **kwargs)


class DuckMockClient:
    """Untrusted duck-typed fake label; must not authorize clock injection."""
    transport = "mock"
    is_mock = True

    def __init__(self):
        self.calls = 0

    def create_assignment(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("duck fake must not be called")


def clear_stores():
    transport.MOCK_LIVE_STORE["pages"].clear()
    transport.MOCK_LIVE_STORE["assignments"].clear()
    transport.MOCK_LIVE_STORE["announcements"].clear()
    live.LIVE_CANVAS_STORE["pages"].clear()
    live.LIVE_CANVAS_STORE["assignments"].clear()
    live.LIVE_CANVAS_STORE["announcements"].clear()


# Case A — direct writer: historical clock + test_mode + live client => BLOCKED.
clear_stores()
live_client = RecordingLiveClient()
with policy.isolated_test_clock(HIST_NOW):
    direct = writer.create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at=HIST_DUE,
        approved=True, client=live_client, test_mode=True, now=HIST_NOW,
    )
assert direct.write_status == "BLOCKED", direct.to_dict()
assert any("isolated mock transport" in b for b in direct.blockers), direct.blockers
assert direct.gate_state == "BLOCKED"
assert live_client.requests == []
assert transport.MOCK_LIVE_STORE["assignments"] == {}
print("PASS A7 case A: direct writer blocks historical clock on live transport, zero calls")

# Case B — full deployment: same combination through execute_live_deployment.
clear_stores()
deploy_live_client = RecordingLiveClient()
spec = live.LiveAssignmentSpec(
    "SM5: Lesson 49 Homework", 26404, "math", "Homework/Class Work",
    "x", due_at=HIST_DUE, counts_toward_final_grade=True,
)
with policy.isolated_test_clock(HIST_NOW):
    report = live.execute_live_deployment(
        approved=True, test_mode=True, assignment_specs=[spec],
        client=deploy_live_client, now=HIST_NOW,
    )
assert report.page_status == "PENDING", report.to_dict()
assert report.assignments_created == 0
assert report.records == []
assert any("isolated mock transport" in b for b in report.blockers), report.blockers
assert deploy_live_client.requests == []
assert transport.MOCK_LIVE_STORE["pages"] == {}
assert transport.MOCK_LIVE_STORE["assignments"] == {}
assert live.LIVE_CANVAS_STORE["pages"] == {}
assert live.LIVE_CANVAS_STORE["assignments"] == {}
assert live.LIVE_CANVAS_STORE["announcements"] == {}
print("PASS A7 case B: deployment blocks historical clock on live transport, zero calls")

# Duck-typed fake label / is_mock property cannot authorize historical clock.
clear_stores()
duck = DuckMockClient()
with policy.isolated_test_clock(HIST_NOW):
    duck_result = writer.create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at=HIST_DUE,
        approved=True, client=duck, test_mode=True, now=HIST_NOW,
    )
assert duck_result.write_status == "BLOCKED" and duck.calls == 0
print("PASS A7: untrusted duck-typed mock label rejected")

# Case C — authorized isolated mock transport + clock + test_mode succeeds.
clear_stores()
mock_client = RecordingMockClient()
with policy.isolated_test_clock(HIST_NOW):
    authorized = writer.create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at=HIST_DUE,
        approved=True, client=mock_client, test_mode=True, now=HIST_NOW,
    )
assert authorized.write_status == "WRITTEN", authorized.to_dict()
assert len(mock_client.calls) == 1
assert mock_client.calls[0][0] == 26404
assert mock_client.calls[0][1]["due_at"] == HIST_DUE
print("PASS A7 case C: isolated mock transport still authorized in test mode")

# Case D — production default real clock + valid future assignment works.
clear_stores()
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
production_client = RecordingMockClient()
production = writer.create_assignment_live(
    course_id=26404, title="SM5: Lesson 49 Homework", description="x",
    assignment_group="Homework/Class Work", due_at=future_due,
    approved=True, client=production_client, test_mode=False,
)
assert production.write_status == "WRITTEN", production.to_dict()
assert len(production_client.calls) == 1
assert production_client.calls[0][1]["due_at"] == future_due
print("PASS A7 case D: normal real-clock production path preserved")


# ===========================================================================
# R2/R3 closure checks
# ===========================================================================
r3_evidence = {
    "authoritative": True, "source": "student_visibility_confirmed",
    "announcement_id": 1, "course_id": 26404,
}
now_check = datetime(2026, 11, 15, 16, 0, tzinfo=UTC)
past = "2026-11-15T12:00:00Z"
assert scheduling.evaluate_announcement_lifecycle(
    now=now_check, published=True, delayed_post_at=past, fresh_readback=True,
    authoritative_release_evidence=r3_evidence,
    announcement_id=1, course_id=26404)["state"] == scheduling.POSTED_VERIFIED
assert scheduling.evaluate_announcement_lifecycle(
    now=now_check, published=True, delayed_post_at=past, fresh_readback=True,
    authoritative_release_evidence=r3_evidence)["state"] == scheduling.DELIVERY_UNVERIFIED
assert scheduling.evaluate_announcement_lifecycle(
    now=now_check, published=True, delayed_post_at=past, fresh_readback=True,
    authoritative_release_evidence=r3_evidence,
    announcement_id=2, course_id=26404)["state"] == scheduling.DELIVERY_UNVERIFIED
assert scheduling.evaluate_announcement_lifecycle(
    now=now_check, published=True, delayed_post_at=past, fresh_readback=True,
    authoritative_release_evidence=r3_evidence,
    announcement_id=1, course_id=26442)["state"] == scheduling.DELIVERY_UNVERIFIED
print("PASS R3 lifecycle evidence requires expected announcement/course IDs")

from scripts.canvas_llm_intake import announcement_monitor as mon
stale_record = {
    "record_id": "stale", "course_id": 26404, "announcement_id": 1,
    "title": "t", "content_path": "/tmp/x",
    "intended_delayed_post_at": "2026-11-15T21:00:00Z",
    "last_verified_at": "2026-11-15T23:00:00Z",
    "lifecycle_state": scheduling.POSTED_VERIFIED,
    "lifecycle_evidence": {"student_visibility_verified": True,
                           "release_evidence": r3_evidence},
}
stale_render = mon.render_status({
    "generated_at": "2026-12-20T12:00:00Z", "offline": True,
    "records": [stale_record], "get_count": 0, "errors": [],
})
assert "INDEPENDENTLY VERIFIED as of 2026-11-15T23:00:00Z" in stale_render
assert "offline snapshot" in stale_render.lower()
assert "not freshly verified" in stale_render.lower()
assert "days ago" in stale_render.lower()
print("PASS R2 stale offline visibility is explicitly qualified")
PY

echo "PASS PR #507 final remediation regressions complete"
