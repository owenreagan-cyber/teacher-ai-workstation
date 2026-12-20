#!/usr/bin/env bash
# Offline regression tests for announcement lifecycle, delivery verification,
# HTML normalization, and write-ledger accounting.
set -euo pipefail

echo "Running announcement lifecycle hardening tests..."
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile \
  scripts/canvas_llm_intake/scheduling.py \
  scripts/canvas_llm_intake/announcement_verification.py \
  scripts/canvas_llm_intake/write_ledger.py

python3 -m scripts.canvas_llm_intake.scheduling
python3 -m scripts.canvas_llm_intake.announcement_verification
python3 -m scripts.canvas_llm_intake.write_ledger

python3 - <<'PY'
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path('.').resolve()))
from scripts.canvas_llm_intake import scheduling as sched
from scripts.canvas_llm_intake import announcement_verification as verify
from scripts.canvas_llm_intake import write_ledger

NOW = datetime(2026, 11, 15, 16, 0, tzinfo=timezone.utc)
FUTURE = "2026-11-15T21:00:00Z"
PAST = "2026-11-15T12:00:00Z"

def state(**kw):
    return sched.evaluate_announcement_lifecycle(now=NOW, **kw)["state"]

# Scheduled pending: future delayed, posted_at == created_at, admin feed true.
s = sched.evaluate_announcement_lifecycle(
    now=NOW, published=True, delayed_post_at=FUTURE,
    posted_at="2026-11-15T11:00:00Z", created_at="2026-11-15T11:00:00Z",
    in_admin_active_feed=True)
assert s["state"] == sched.SCHEDULED_PENDING
assert s["evidence"]["admin_feed_is_visibility_proof"] is False

# Release elapsed requires fresh readback.
assert state(published=True, delayed_post_at=PAST, fresh_readback=False) == sched.RELEASE_TIME_ELAPSED
# Fresh readback with insufficient evidence.
assert state(published=True, delayed_post_at=PAST, fresh_readback=True) == sched.DELIVERY_UNVERIFIED
# Authoritative evidence must be bound to the announcement/course.
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence={"authoritative": True,
                                             "source": "student_visibility_confirmed"}) == sched.DELIVERY_UNVERIFIED
bound_evidence = {"authoritative": True,
                  "source": "student_visibility_confirmed",
                  "announcement_id": 1,
                  "course_id": 26404}
# Correct expected identity binds the evidence and promotes POSTED_VERIFIED.
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence=bound_evidence,
             announcement_id=1, course_id=26404) == sched.POSTED_VERIFIED
# Missing expected identity fails closed (never POSTED_VERIFIED).
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence=bound_evidence,
             announcement_id=None, course_id=26404) == sched.DELIVERY_UNVERIFIED
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence=bound_evidence,
             announcement_id=1, course_id=None) == sched.DELIVERY_UNVERIFIED
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence=bound_evidence) == sched.DELIVERY_UNVERIFIED
# Wrong expected announcement or course identity rejects the evidence.
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence=bound_evidence,
             announcement_id=2, course_id=26404) == sched.DELIVERY_UNVERIFIED
assert state(published=True, delayed_post_at=PAST, fresh_readback=True,
             authoritative_release_evidence=bound_evidence,
             announcement_id=1, course_id=26442) == sched.DELIVERY_UNVERIFIED
# Missing / drift / duplicate.
assert state(exists=False) == sched.FAILED
assert state(content_matches=False) == sched.FAILED
assert state(duplicate_identity=True) == sched.FAILED
assert state(cancelled=True) == sched.CANCELLED
# Draft / approved.
assert state(published=False) == sched.DRAFT
assert state(published=False, teacher_approved=True) == sched.TEACHER_APPROVED
# Announcements cannot be toggled back to draft.
assert sched.can_transition_to_draft(is_announcement=True, published=True) is False

# HTML normalization: course-scoped rewrite and Canvas attrs are equivalent.
local = ('<p><a href="https://canvas.instructure.com/files/6120828/download?verifier=v">Power Up D.pdf</a></p>'
         '<p>40 division problems</p>')
live = ('<p><a href="https://canvas.instructure.com/courses/26404/files/6120828/download?verifier=v" '
        'data-api-endpoint="https://canvas.instructure.com/api/v1/courses/26404/files/6120828" '
        'data-api-returntype="File">Power Up D.pdf</a></p><p>40 division problems</p>')
cmp = verify.compare_announcement_html(local, live, course_id=26404,
                                       required_file_ids=["6120828"])
assert cmp["ok"], cmp
assert cmp["local_file_ids"] == ["6120828"]
assert not verify.compare_announcement_html(local, live.replace("6120828", "999"),
                                            course_id=26404)["ok"]
assert not verify.compare_announcement_html(local, live.replace("26404", "28171"),
                                            course_id=26404)["ok"]
assert not verify.compare_announcement_html(local, live.replace("40 division", "20 division"),
                                            course_id=26404)["ok"]
for spoof in (
    "https://evil.example/files/6120828/download?verifier=v",
    "https://evil.example/courses/26404/files/6120828/download?verifier=v",
):
    spoofed = re.sub(r'href="[^"]+"', f'href="{spoof}"', live)
    assert not verify.compare_announcement_html(
        local, spoofed, course_id=26404, required_file_ids=["6120828"]
    )["ok"], spoof

# Post-release verification: insufficient evidence stays unverified.
record = verify.build_status_record(
    course_id=26404, announcement_id=168497,
    title="Math Assessment Reminder — November 19",
    content_hash="x", created_at="2026-11-15T11:00:00Z",
    intended_delayed_post_at=FUTURE)
live_obj = {"title": record["title"], "message": local, "published": True,
            "delayed_post_at": FUTURE, "posted_at": "2026-11-15T11:00:00Z",
            "created_at": "2026-11-15T11:00:00Z"}
after = verify.verify_scheduled_announcement(
    record, fetch=lambda cid, aid: live_obj, local_html=local, now=NOW)
assert after["lifecycle_state"] == sched.SCHEDULED_PENDING
assert after["checks"]["scheduled_successfully"] is True

released = dict(live_obj, delayed_post_at=PAST)
after = verify.verify_scheduled_announcement(
    record, fetch=lambda cid, aid: released, local_html=local,
    now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc))
assert after["lifecycle_state"] == sched.DELIVERY_UNVERIFIED
after = verify.verify_scheduled_announcement(
    record, fetch=lambda cid, aid: released, local_html=local,
    now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc),
    authoritative_release_evidence={"authoritative": True,
                                    "source": "student_visibility_confirmed"})
assert after["lifecycle_state"] == sched.DELIVERY_UNVERIFIED
assert after["checks"]["student_visibility_independently_confirmed"] is False
for bad_evidence in (
    {"authoritative": True, "source": "student_visibility_confirmed",
     "announcement_id": 999999, "course_id": record["course_id"]},
    {"authoritative": True, "source": "student_visibility_confirmed",
     "announcement_id": record["announcement_id"], "course_id": 26442},
    {"authoritative": False, "source": "student_visibility_confirmed",
     "announcement_id": record["announcement_id"], "course_id": record["course_id"]},
    {"authoritative": True, "source": "made_up_source",
     "announcement_id": record["announcement_id"], "course_id": record["course_id"]},
):
    failed = verify.verify_scheduled_announcement(
        record, fetch=lambda cid, aid: released, local_html=local,
        now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc),
        authoritative_release_evidence=bad_evidence)
    assert failed["lifecycle_state"] == sched.DELIVERY_UNVERIFIED, bad_evidence
    assert failed["checks"]["student_visibility_independently_confirmed"] is False
after = verify.verify_scheduled_announcement(
    record, fetch=lambda cid, aid: released, local_html=local,
    now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc),
    authoritative_release_evidence={"authoritative": True,
                                    "source": "student_visibility_confirmed",
                                    "announcement_id": record["announcement_id"],
                                    "course_id": record["course_id"],
                                    "title": record["title"]})
assert after["lifecycle_state"] == sched.POSTED_VERIFIED
assert after["checks"]["student_visibility_independently_confirmed"] is True

# Malformed live payloads fail closed in scheduled verification (no crash/success).
for bad_live in (
    "oops",
    ["x"],
    {"title": record["title"], "message": 123, "published": True,
     "delayed_post_at": FUTURE, "posted_at": "2026-11-15T11:00:00Z",
     "created_at": "2026-11-15T11:00:00Z"},
    {"title": record["title"], "message": local, "published": "true",
     "delayed_post_at": FUTURE, "posted_at": "2026-11-15T11:00:00Z",
     "created_at": "2026-11-15T11:00:00Z"},
    {"title": record["title"], "message": local, "published": True,
     "delayed_post_at": "2026-11-15T21:00:00",
     "posted_at": "2026-11-15T21:00:01Z", "created_at": "2026-11-15T16:00:00Z"},
):
    failed = verify.verify_scheduled_announcement(
        record, fetch=lambda cid, aid, payload=bad_live: payload,
        local_html=local, now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc))
    assert failed["lifecycle_state"] == sched.FAILED, bad_live
    assert failed["checks"]["canvas_release_confirmed"] is False
    assert failed["checks"]["student_visibility_independently_confirmed"] is False

# Malformed lifecycle timestamps fail closed without raising.
for bad_ts in (
    {"delayed_post_at": "2026-11-15T21:00:00"},
    {"delayed_post_at": FUTURE, "posted_at": "2026-11-15T21:00:01",
     "created_at": "2026-11-15T16:00:00Z"},
    {"delayed_post_at": "not-a-timestamp"},
):
    result = sched.evaluate_announcement_lifecycle(
        now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc),
        published=True, fresh_readback=True, content_matches=True, **bad_ts)
    assert result["state"] == sched.FAILED, (bad_ts, result)

# Release observation: Canvas's posted_at transition is publication evidence.
CREATED = "2026-11-15T16:19:40Z"
POSTED = "2026-11-15T21:00:01Z"
LATE = datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc)

# Identity must be explicit: omitting it fails closed.
obs = sched.observe_release(
    fresh_readback=True, exists=True, published=True, delayed_post_at=FUTURE,
    posted_at=POSTED, created_at=CREATED, intended_release_at=FUTURE,
    content_matches=True, now=LATE)
assert obs["release_observed"] is False
assert any("identity" in r for r in obs["reasons"])

obs = sched.observe_release(
    fresh_readback=True, exists=True, published=True, delayed_post_at=FUTURE,
    posted_at=POSTED, created_at=CREATED, intended_release_at=FUTURE,
    content_matches=True, identity_verified=True, now=LATE)
assert obs["release_observed"] is True, obs
assert obs["intended_release_at"] == "2026-11-15T21:00:00+00:00"
assert obs["actual_posted_at"] == POSTED
assert obs["delta_seconds"] == 1.0
assert obs["source"] == sched.RELEASE_OBSERVATION_SOURCE
assert obs["student_visibility_confirmed"] is False

# Before release posted_at equals created_at: not observed.
obs = sched.observe_release(
    fresh_readback=True, exists=True, published=True, delayed_post_at=FUTURE,
    posted_at=CREATED, created_at=CREATED, intended_release_at=FUTURE,
    content_matches=True, now=LATE)
assert obs["release_observed"] is False
assert "posted_at equals created_at" in " ".join(obs["reasons"])

# Immediate publication (no delayed time) is not a delayed release.
obs = sched.observe_release(
    fresh_readback=True, exists=True, published=True, delayed_post_at=None,
    posted_at=CREATED, created_at=CREATED, intended_release_at=None,
    content_matches=True, now=LATE)
assert obs["release_observed"] is False

# Content or identity failure blocks release observation.
for overrides in ({"content_matches": False}, {"identity_verified": False}):
    kwargs = {"content_matches": True, "identity_verified": True, **overrides}
    obs = sched.observe_release(
        fresh_readback=True, exists=True, published=True,
        delayed_post_at=FUTURE, posted_at=POSTED, created_at=CREATED,
        intended_release_at=FUTURE, now=LATE, **kwargs)
    assert obs["release_observed"] is False, overrides

# Published must be explicitly true and posted_at must not be in the future.
for overrides in ({"published": None}, {"published": False}):
    obs = sched.observe_release(
        fresh_readback=True, exists=True, delayed_post_at=FUTURE,
        posted_at=POSTED, created_at=CREATED, intended_release_at=FUTURE,
        content_matches=True, now=LATE, **overrides)
    assert obs["release_observed"] is False, overrides

obs = sched.observe_release(
    fresh_readback=True, exists=True, published=True, delayed_post_at=FUTURE,
    posted_at=POSTED, created_at=CREATED, intended_release_at=FUTURE,
    content_matches=True, now=datetime(2026, 11, 15, 21, 0, 0,
                                     tzinfo=timezone.utc))
assert obs["release_observed"] is False
assert any("future" in r for r in obs["reasons"])

# Release observed keeps delayed_post_at populated and never upgrades state.
rel = sched.evaluate_announcement_lifecycle(
    now=LATE, published=True, delayed_post_at=FUTURE, posted_at=POSTED,
    created_at=CREATED, intended_release_at=FUTURE, fresh_readback=True,
    content_matches=True, identity_verified=True)
assert rel["state"] == sched.DELIVERY_UNVERIFIED
assert rel["evidence"]["release_observed"] is True
assert rel["evidence"]["delayed_post_at"] == FUTURE
assert rel["evidence"]["student_visibility_verified"] is False

# Omitting identity in the lifecycle evaluator also fails closed.
rel_unverified = sched.evaluate_announcement_lifecycle(
    now=LATE, published=True, delayed_post_at=FUTURE, posted_at=POSTED,
    created_at=CREATED, intended_release_at=FUTURE, fresh_readback=True,
    content_matches=True)
assert rel_unverified["state"] == sched.DELIVERY_UNVERIFIED
assert rel_unverified["evidence"]["release_observed"] is False

check = verify.verify_scheduled_announcement(
    record, fetch=lambda cid, aid: dict(released, posted_at=POSTED),
    local_html=local, now=LATE)
assert check["lifecycle_state"] == sched.DELIVERY_UNVERIFIED
assert check["evidence"]["release_observed"] is True
assert check["checks"]["student_visibility_independently_confirmed"] is False

# Write ledger: Q2W6-style 15 success, 2 rejected, 1 unknown.
writes = ([{"method": "PUT", "status": 200}] * 5
          + [{"method": "POST", "status": 201}] * 4
          + [{"method": "POST", "status": 200}] * 6
          + [{"method": "PUT", "status": 400}] * 2
          + [{"method": "PUT", "status": None}])
summary = write_ledger.reconcile(writes, expected_success=15, expected_rejected=2,
                                 expected_unknown=1, get_count=77)
assert summary["reconciled"], summary
assert summary["total_attempts"] == 18
assert summary["unknown"] == 1 and summary["accounting_complete"] is False

# Historical Q2W6 ledger reconciles to 18 attempts (15/2/1).
q2 = Path('.local/canvas-llm/q2w6-deployment')
if (q2 / 'writes.json').exists():
    actual = json.loads((q2 / 'writes.json').read_text())
    real = write_ledger.summarize_writes(actual['writes'], get_count=74)
    assert real['attempts'] == 18 and real['successful'] == 15
    assert real['rejected'] == 2 and real['unknown'] == 1
    assert (q2 / 'lifecycle-audit.md').exists()

# Scheduling policies remain separate.
from scripts.canvas_llm_phase3 import announcement_scheduling as asap
from datetime import date, time
r = asap.resolve_asap_delivery(datetime(2026, 11, 15, 10, 0,
                                       tzinfo=asap.ZoneInfo(asap.TIMEZONE)))
assert r["action"] == asap.IMMEDIATE
assert r["execution_requires_deployment_authorization"] is True
assert asap.assessment_reminder_time(date(2026, 11, 16)).time() == time(16, 0)

# Workflow contract sync.
SPEC = json.loads(Path('docs/programs/canvas-llm/'
                       'weekly-canvas-production-workflow-2026-2027.json').read_text())
MD = Path('docs/programs/canvas-llm/'
          'weekly-canvas-production-workflow-2026-2027.md').read_text()
life = SPEC["announcementLifecycle"]
for state_name in ("DRAFT", "TEACHER_APPROVED", "SCHEDULED_PENDING",
                   "RELEASE_TIME_ELAPSED", "POSTED_VERIFIED",
                   "DELIVERY_UNVERIFIED", "FAILED", "CANCELLED"):
    assert state_name in life["states"]
assert life["postReleaseVerification"]["defaultWhenStudentVisibilityUnproven"] == "DELIVERY_UNVERIFIED"
assert life["htmlNormalization"]["verifyExactFileId"] is True
for phrase in ("Announcement lifecycle and delivery verification",
               "SCHEDULED_PENDING", "DELIVERY_UNVERIFIED",
               "admin active-feed membership is **not** student-visibility proof",
               "`/files/ID/...` to `/courses/COURSE/files/ID/...`"):
    assert phrase in MD, phrase

print("PASS lifecycle states")
print("PASS Canvas scheduling semantics")
print("PASS admin/student visibility distinction")
print("PASS post-release verification")
print("PASS release observation (publication vs visibility)")
print("PASS write ledger reconciliation")
print("PASS HTML semantic normalization")
print("PASS scheduling policy separation")
PY

echo "PASS announcement lifecycle hardening tests complete"
