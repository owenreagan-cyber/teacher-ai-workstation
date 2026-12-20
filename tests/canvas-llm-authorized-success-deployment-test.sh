#!/usr/bin/env bash
# Independent authorized-success deployment fixture (fake Canvas only).
# Covers approved canonical assignments, exact transmitted settings, readback,
# verification, audit, rollback, partial failure, interrupted-write
# reconciliation, idempotent rerun, and no unauthorized mutations.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile \
  scripts/canvas_llm_phase22/live_q1w2_deployment.py \
  scripts/canvas_llm_phase22/canvas_writer.py \
  scripts/canvas_llm_phase3/assignment_policy.py

python3 - <<'PY'
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path('.').resolve()))

from scripts.canvas_llm_phase22 import live_q1w2_deployment as live
from scripts.canvas_llm_phase22 import canvas_connection_manager as transport
from scripts.canvas_llm_phase3 import assignment_policy as policy
from scripts.canvas_llm_intake import assignment_reconciliation as ar

DUE = "2026-11-16T23:59:00-05:00"
FIXTURE_NOW = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)
TEST_CLOCK = policy.isolated_test_clock(FIXTURE_NOW)
TEST_CLOCK.__enter__()
AUTHORIZED_SPECS = [
    live.LiveAssignmentSpec(
        "SM5: Lesson 49 Homework", 26404, "math", "Homework/Class Work",
        "Classwork: #1-10\nHomework: #12-30 evens", due_at="2026-11-16T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "SM5: Lesson 50 Classwork", 26404, "math", "Homework/Class Work",
        "Classwork: Problems 1-10. Complete them in class; if unfinished, finish at home.",
        due_at="2026-11-17T23:59:00-05:00", counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "SM5: Written Assessment 9", 26404, "math", "Written Assessments",
        "Written Assessment 9", due_at="2026-11-19T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "SM5: Fact Assessment 9", 26404, "math", "Fact Assessments",
        "Fact Assessment 9", due_at="2026-11-20T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "RM4: Lesson 59 Workbook", 26442, "reading", "Homework",
        "Reading Workbook - front and back", due_at="2026-11-16T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "RM4: Lesson 60 Workbook and Comprehension", 26442, "reading", "Homework",
        "Workbook and comprehension questions", due_at="2026-11-17T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "RM4: Mastery Test 6", 26442, "reading", "Assessments",
        "Reading Mastery Test 6", due_at="2026-11-18T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "RM4: Spelling Test 56 - Assessment", 26442, "spelling", "Assessments",
        "Spelling Test 56", due_at="2026-11-20T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
    live.LiveAssignmentSpec(
        "ELA4A Spelling Test 56 - Assessment", 28171, "language-arts", "Assessments",
        "Spelling Test 56", due_at="2026-11-20T23:59:00-05:00",
        counts_toward_final_grade=True,
    ),
]
assert len(AUTHORIZED_SPECS) == 9
COURSE_LABEL = {26404: "math", 26442: "reading_spelling", 28171: "language_arts"}
GROUP_DEFAULTS = {
    26404: ["Homework/Class Work", "Written Assessments", "Fact Assessments"],
    26442: ["Homework", "Assessments", "Check Out"],
    28171: ["Assessments", "Classwork"],
}
GROUP_IDS = {
    cid: {name: str(index + 1) for index, name in enumerate(names)}
    for cid, names in GROUP_DEFAULTS.items()
}
GROUP_NAMES = {
    cid: {str(index + 1): name for index, name in enumerate(names)}
    for cid, names in GROUP_DEFAULTS.items()
}


class RecordingClient(transport.MockPhase22CanvasClient):
    """Known isolated mock Canvas client that records every write-bearing call."""
    transport = "mock"

    def __init__(self, fail_title=None):
        super().__init__()
        self.delegate = transport.MockPhase22CanvasClient()
        self.calls = []
        self.fail_title = fail_title

    def create_page(self, course_id, **kwargs):
        self.calls.append(("create_page", course_id, dict(kwargs)))
        return self.delegate.create_page(course_id, **kwargs)

    def create_assignment(self, course_id, **kwargs):
        self.calls.append(("create_assignment", course_id, dict(kwargs)))
        if self.fail_title == kwargs.get("title"):
            raise transport.CanvasTransportError(
                "POST", f"/api/v1/courses/{course_id}/assignments", 500,
                "simulated interrupted assignment write",
            )
        return self.delegate.create_assignment(course_id, **kwargs)

    def get_page(self, course_id, page_ref):
        return self.delegate.get_page(course_id, page_ref)

    def get_assignment(self, course_id, assignment_id):
        return self.delegate.get_assignment(course_id, assignment_id)

    def get_announcement(self, course_id, topic_id):
        return self.delegate.get_announcement(course_id, topic_id)


def reset_stores():
    transport.MOCK_LIVE_STORE["pages"].clear()
    transport.MOCK_LIVE_STORE["assignments"].clear()
    transport.MOCK_LIVE_STORE["announcements"].clear()
    live.LIVE_CANVAS_STORE["pages"].clear()
    live.LIVE_CANVAS_STORE["assignments"].clear()
    live.LIVE_CANVAS_STORE["announcements"].clear()


def expected_payload(spec):
    payload = {
        "course_id": spec.course_id,
        "title": spec.title,
        "description": spec.description,
        "assignment_group": spec.assignment_group,
        "points_possible": spec.points,
        "grading_type": spec.grading_type,
        "submission_type": spec.submission_type,
        "due_at": spec.due_at,
        "counts_toward_final_grade": spec.counts_toward_final_grade,
        "published": True,
    }
    validation = policy.validate_live_assignment_payload(
        payload, now=FIXTURE_NOW, test_mode=True)
    assert validation["ok"], (spec.title, validation["blockers"])
    return validation["normalized_payload"]


def read_adapter():
    class ReadOnlyAdapter:
        def get_course(self, course_id):
            assert int(course_id) in COURSE_LABEL
            return {"id": int(course_id), "name": COURSE_LABEL[int(course_id)]}

        def list_assignment_groups(self, course_id):
            cid = int(course_id)
            return [{"id": gid, "name": GROUPS[cid][gid]}
                    for gid in GROUP_IDS[cid].values()]

        def list_assignments(self, course_id):
            cid = int(course_id)
            rows = []
            for item in transport.MOCK_LIVE_STORE["assignments"].values():
                if int(item["course_id"]) != cid:
                    continue
                group_name = item.get("assignment_group")
                rows.append({
                    "id": item["id"],
                    "course_id": item["course_id"],
                    "name": item["name"],
                    "assignment_group_id": GROUP_IDS[cid].get(group_name),
                    "due_at": item["due_at"],
                    "points_possible": item["points_possible"],
                    "grading_type": item["grading_type"],
                    "submission_types": item["submission_types"],
                    "omit_from_final_grade": item["omit_from_final_grade"],
                    "published": item["published"],
                })
            return rows
    return ReadOnlyAdapter()


GROUPS = GROUP_NAMES


def build_proposals(specs=None):
    specs = specs or AUTHORIZED_SPECS
    proposals = []
    for spec in specs:
        proposals.append({
            "course": COURSE_LABEL[spec.course_id],
            "course_id": spec.course_id,
            "title": spec.title,
            "assignment_group": spec.assignment_group,
            "due_date": spec.due_at[:10],
            "points_possible": 100,
            "grading_type": "percent",
            "submission_types": ["on_paper"],
            "omit_from_final_grade": False,
        })
    return proposals


# --- 1-8. Authorized canonical success path -------------------------------
reset_stores()
client = RecordingClient()
report = live.execute_live_deployment(
    approved=True, test_mode=True, assignment_specs=AUTHORIZED_SPECS,
    client=client, now=FIXTURE_NOW,
)
assert report.page_status == "CREATED", report.to_dict()
assert report.assignments_created == len(AUTHORIZED_SPECS) == 9
assert report.announcement_status == "DRAFT", report.to_dict()
assert report.verification == "PASS", report.to_dict()
assert report.audit == "PASS", report.to_dict()
assert report.writes == "CONTROLLED", report.to_dict()
assert report.blockers == [], report.blockers
assert len(report.rollback_plans) == 10, report.rollback_plans
assert len(report.records) == 11, len(report.records)

# Exact transmitted settings, courses, and assignment groups.
expected_by_title = {spec.title: expected_payload(spec) for spec in AUTHORIZED_SPECS}
assignment_calls = [call for call in client.calls if call[0] == "create_assignment"]
page_calls = [call for call in client.calls if call[0] == "create_page"]
assert len(page_calls) == 1
assert len(assignment_calls) == 9
assert {name for name, _cid, _kw in client.calls} <= {"create_page", "create_assignment"}
for call_name, course_id, kwargs in assignment_calls:
    assert call_name == "create_assignment"
    expected = expected_by_title[kwargs["title"]]
    assert course_id == expected["course_id"], (kwargs["title"], course_id)
    assert kwargs["title"] == expected["title"]
    assert kwargs["description"] == expected["description"]
    assert kwargs["assignment_group"] == expected["assignment_group"]
    assert kwargs["points"] == expected["points_possible"] == 100
    assert kwargs["grading_type"] == expected["grading_type"] == "percent"
    assert kwargs["submission_type"] == expected["submission_type"] == "on_paper"
    assert kwargs["due_at"] == expected["due_at"]
    assert kwargs["counts_toward_final_grade"] is expected["counts_toward_final_grade"] is True
    assert kwargs["published"] is True

# Independent readback through the fake client store.
stored_assignments = list(transport.MOCK_LIVE_STORE["assignments"].values())
assert len(stored_assignments) == 9
for spec in AUTHORIZED_SPECS:
    live_obj = next(a for a in stored_assignments if a["name"] == spec.title)
    expected = expected_payload(spec)
    assert live_obj["course_id"] == expected["course_id"]
    assert live_obj["assignment_group"] == expected["assignment_group"]
    assert live_obj["points_possible"] == 100
    assert live_obj["grading_type"] == "percent"
    assert live_obj["submission_types"] == ["on_paper"]
    assert live_obj["due_at"] == expected["due_at"]
    assert live_obj["omit_from_final_grade"] is False
    assert live_obj["counts_toward_final_grade"] is True
    assert live_obj["published"] is True
    assert client.get_assignment(spec.course_id, live_obj["id"]) == live_obj

page_objects = list(transport.MOCK_LIVE_STORE["pages"].values())
assert len(page_objects) == 1
assert page_objects[0]["front_page"] is True
assert page_objects[0]["published"] is True
assert client.get_page(26429, page_objects[0]["url"]) == page_objects[0]

# Verification records, audit receipts, and rollback plans.
page_record = next(r for r in report.records if r.object_type == "page")
assert page_record.metadata.get("front_page") is True
assert page_record.verification == "PASS"
for record in report.records:
    assert record.audit_id, record
    assert record.verification == "PASS", record
audit_ids = [r.audit_id for r in report.records]
assert len(audit_ids) == len(set(audit_ids)) == 11
rollback_ops = [plan["operation"] for plan in report.rollback_plans]
assert rollback_ops.count("update_page") == 1
assert rollback_ops.count("create_assignment") == 9
assert all(plan["rollback_id"] and plan["verification_steps"] for plan in report.rollback_plans)

# No unauthorized mutation or extra course targeting.
assert {
    int(a["course_id"]) for a in stored_assignments
} == {26404, 26442, 28171}
assert transport.MOCK_LIVE_STORE["announcements"] == {}
assert len(live.LIVE_CANVAS_STORE["announcements"]) == 1
announcement = next(iter(live.LIVE_CANVAS_STORE["announcements"].values()))
assert announcement["published"] is False
assert announcement["notifications_sent"] is False
assert announcement["course_id"] == 26442
assert "create_announcement" not in {name for name, _cid, _kw in client.calls}
assert {name for name, _cid, _kw in client.calls} <= {"create_page", "create_assignment"}
print("PASS authorized canonical success path (9 assignments, verification, audit, rollback)")

# --- Invalid payload reproduction blocks with zero writes ------------------
class NoWriteClient:
    transport = "mock"
    def __init__(self):
        self.calls = 0
    def create_assignment(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("invalid payload must not reach Canvas")

no_write = NoWriteClient()
for invalid_due in ("", "not-a-date", "2020-01-01T23:59:00-05:00",
                    "2026-11-17T23:59:00-08:00", "2026-11-22T23:59:00-05:00"):
    result = __import__(
        "scripts.canvas_llm_phase22.canvas_writer", fromlist=["create_assignment_live"]
    ).create_assignment_live(
        course_id=26404, title="SM5: Lesson 49 Homework", description="x",
        assignment_group="Homework/Class Work", due_at=invalid_due,
        approved=True, client=no_write, test_mode=True, now=FIXTURE_NOW,
    )
    assert result.write_status == "BLOCKED", (invalid_due, result.to_dict())
assert no_write.calls == 0
# A past date relative to the injected write clock blocks with zero writes.
past_clock = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
past_no_write = NoWriteClient()
past_result = __import__(
    "scripts.canvas_llm_phase22.canvas_writer", fromlist=["create_assignment_live"]
).create_assignment_live(
    course_id=26404, title="SM5: Lesson 49 Homework", description="x",
    assignment_group="Homework/Class Work",
    due_at="2026-11-16T23:59:00-05:00",
    approved=True, client=past_no_write, test_mode=True, now=past_clock,
)
assert past_result.write_status == "BLOCKED", past_result.to_dict()
assert past_no_write.calls == 0
print("PASS invalid/past due-time payload blocks with zero Canvas write attempts")

# --- 9. Partial failure -----------------------------------------------------
reset_stores()
partial_client = RecordingClient(fail_title="RM4: Mastery Test 6")
partial = live.execute_live_deployment(
    approved=True, test_mode=True, assignment_specs=AUTHORIZED_SPECS,
    client=partial_client, now=FIXTURE_NOW,
)
assert partial.page_status == "CREATED"
assert partial.assignments_created == 6, partial.assignments_created
assert any("canvas_transport_error" in b for b in partial.blockers), partial.blockers
assert partial.verification == "PENDING" and partial.audit == "PENDING"
assert partial.writes == "CONTROLLED"  # transport mode; blockers/verification show failure
assert len(transport.MOCK_LIVE_STORE["assignments"]) == 6
assert len(transport.MOCK_LIVE_STORE["pages"]) == 1
assert len(live.LIVE_CANVAS_STORE["announcements"]) == 0
partial_calls = [kw.get("title") for name, _cid, kw in partial_client.calls
                 if name == "create_assignment"]
assert partial_calls == [spec.title for spec in AUTHORIZED_SPECS[:7]], partial_calls
assert "RM4: Mastery Test 6" == partial_calls[-1]
assert not any(name in {"create_announcement", "delete_assignment", "update_assignment"}
               for name, _cid, _kw in partial_client.calls)
print("PASS partial failure stops cleanly with no later/unauthorized mutations")

# --- 10. Interrupted-write reconciliation ----------------------------------
adapter = read_adapter()
report_after_failure = ar.reconcile(
    2, 6, client=adapter, proposals=build_proposals(),
    source_hash="fixture-src",
)
counts = report_after_failure["counts"]
assert counts["MATCH"] == 6, counts
assert counts["CREATE_REQUIRED"] == 3, counts
assert counts["UPDATE_REQUIRED"] == 0 and counts["DUPLICATE"] == 0, counts
assert counts["UNVERIFIED"] == 0, counts
assert report_after_failure["canvas_writes"] == 0
assert len(report_after_failure["pending_actions"]) == 3
assert all(action.startswith("CREATE ") for action in report_after_failure["pending_actions"])
assert not any(action.startswith("UPDATE ") for action in report_after_failure["pending_actions"])
print("PASS interrupted-write reconciliation identifies 6 matches and 3 safe creates")

# --- 11. Idempotent rerun ---------------------------------------------------
reset_stores()
full_client = RecordingClient()
full = live.execute_live_deployment(
    approved=True, test_mode=True, assignment_specs=AUTHORIZED_SPECS,
    client=full_client, now=FIXTURE_NOW,
)
assert full.verification == "PASS" and full.assignments_created == 9
before_ids = sorted(transport.MOCK_LIVE_STORE["assignments"].keys())
rerun_report = ar.reconcile(2, 6, client=read_adapter(), proposals=build_proposals(),
                             source_hash="fixture-src")
assert rerun_report["counts"]["MATCH"] == 9, rerun_report["counts"]
assert rerun_report["counts"]["CREATE_REQUIRED"] == 0
assert rerun_report["counts"]["UPDATE_REQUIRED"] == 0
assert rerun_report["pending_actions"] == []
assert rerun_report["execution_ready"] is True
assert rerun_report["canvas_writes"] == 0
assert sorted(transport.MOCK_LIVE_STORE["assignments"].keys()) == before_ids
assert len(transport.MOCK_LIVE_STORE["assignments"]) == 9
# An explicit UPDATE_REQUIRED never mutates: differing live due_at is reported only.
mutated_due = "2026-11-19T04:59:00Z"
first_key = before_ids[0]
transport.MOCK_LIVE_STORE["assignments"][first_key]["due_at"] = mutated_due
update_report = ar.reconcile(2, 6, client=read_adapter(), proposals=build_proposals(),
                             source_hash="fixture-src")
assert update_report["counts"]["UPDATE_REQUIRED"] == 1, update_report["counts"]
assert update_report["counts"]["CREATE_REQUIRED"] == 0, update_report["counts"]
assert update_report["canvas_writes"] == 0
assert transport.MOCK_LIVE_STORE["assignments"][first_key]["due_at"] == mutated_due
assert any(action.startswith("UPDATE ") for action in update_report["pending_actions"])
print("PASS idempotent rerun has zero creates/updates and UPDATE_REQUIRED is read-only")

# --- 12. Preflight atomicity: malformed/empty specs cause zero page writes ---
reset_stores()
empty_client = RecordingClient()
empty_report = live.execute_live_deployment(
    approved=True, test_mode=True, assignment_specs=[], client=empty_client,
    now=FIXTURE_NOW,
)
assert empty_report.page_status == "PENDING"
assert empty_report.assignments_created == 0
assert "no_assignment_specs" in empty_report.blockers
assert empty_client.calls == []
assert transport.MOCK_LIVE_STORE["pages"] == {}
assert transport.MOCK_LIVE_STORE["assignments"] == {}
print("PASS empty assignment specs are rejected before any write")

reset_stores()
bad_spec_client = RecordingClient()
bad_spec = live.LiveAssignmentSpec(
    "SM5: Lesson 49 Homework", 26442, "math", "Homework/Class Work",
    "wrong course", due_at="2026-11-16T23:59:00-05:00",
    counts_toward_final_grade=True,
)
bad_spec_report = live.execute_live_deployment(
    approved=True, test_mode=True, assignment_specs=[AUTHORIZED_SPECS[0], bad_spec],
    client=bad_spec_client, now=FIXTURE_NOW,
)
assert bad_spec_report.page_status == "PENDING"
assert bad_spec_report.assignments_created == 0
assert bad_spec_report.verification == "PENDING"
assert bad_spec_report.blockers
assert bad_spec_client.calls == []
assert transport.MOCK_LIVE_STORE["pages"] == {}
assert transport.MOCK_LIVE_STORE["assignments"] == {}
print("PASS malformed assignment spec blocks before page creation (no partial writes)")

reset_stores()
past_spec_client = RecordingClient()
past_spec = live.LiveAssignmentSpec(
    "SM5: Lesson 49 Homework", 26404, "math", "Homework/Class Work",
    "past due", due_at="2026-09-08T23:59:00-04:00",
    counts_toward_final_grade=True,
)
past_spec_report = live.execute_live_deployment(
    approved=True, test_mode=True, assignment_specs=[past_spec],
    client=past_spec_client, now=FIXTURE_NOW,
)
assert past_spec_report.page_status == "PENDING"
assert past_spec_report.blockers
assert past_spec_client.calls == []
assert transport.MOCK_LIVE_STORE["pages"] == {}
assert transport.MOCK_LIVE_STORE["assignments"] == {}
print("PASS malformed/past-due spec blocks before page creation (no partial writes)")
TEST_CLOCK.__exit__(None, None, None)

print("PASS authorized-success deployment fixture complete")
PY
