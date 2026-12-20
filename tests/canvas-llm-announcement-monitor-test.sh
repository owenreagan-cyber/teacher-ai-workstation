#!/usr/bin/env bash
# Offline regression tests for the Chief of Staff announcement monitor.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

echo "Running announcement monitor tests..."
# Isolated test state: use the committed fixture and a temporary monitor root.
T="$(mktemp -d "${TMPDIR:-/tmp}/announcement-monitor.XXXXXX")"
trap 'rm -rf "$T"' EXIT
export TAW_CANVAS_ANNOUNCEMENT_PREVIEW_PKG="${REPO_ROOT}/tests/fixtures/canvas-llm/q2w6-deployment-preview"
export TAW_ANNOUNCEMENT_MONITOR_ROOT="${T}/monitor"
export TAW_Q2W6_MONITOR_SNAPSHOT="${T}/q2w6-monitor-latest.json"
RECORDS_FILE="${TAW_ANNOUNCEMENT_MONITOR_ROOT}/records.json"
PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile scripts/canvas_llm_intake/announcement_monitor.py
python3 -m scripts.canvas_llm_intake.announcement_monitor --self-test

python3 - <<'PY'
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path('.').resolve()))
from scripts.canvas_llm_intake import announcement_monitor as mon
from scripts.canvas_llm_intake import scheduling
from scripts.canvas_llm_intake.canvas_readonly import CanvasTransportError
from scripts.canvas_llm_phase3 import announcement_scheduling as asap

NOW = datetime(2026, 11, 15, 16, 0, tzinfo=timezone.utc)
records = mon.default_records()
assert len(records) == 2
ids = {r["announcement_id"] for r in records}
assert ids == {168496, 168497}
assert all(r["intended_delayed_post_at"] == "2026-11-15T21:00:00Z" for r in records)

reading = records[0]
local = Path(reading["content_path"]).read_text()

def inventory(rows):
    def _list(cid):
        return rows
    return _list

def target_row(rec=None, **overrides):
    base = rec or reading
    row = {"id": base["announcement_id"], "title": base["title"],
           "course_id": base["course_id"]}
    row.update(overrides)
    return row

def listing_for(records):
    by_course = {}
    for rec in records:
        by_course.setdefault(rec["course_id"], []).append(target_row(rec))
    return lambda cid: by_course.get(cid, [])

bound_evidence = {
    "authoritative": True,
    "source": "student_visibility_confirmed",
    "announcement_id": reading["announcement_id"],
    "course_id": reading["course_id"],
    "title": reading["title"],
}

def live_ok(cid, aid):
    return {"title": reading["title"], "message": local, "published": True,
            "delayed_post_at": reading["intended_delayed_post_at"],
            "posted_at": "2026-11-15T16:19:40Z",
            "created_at": "2026-11-15T16:19:40Z"}

# Upcoming detection and scheduled pending (requires verified identity).
snap = mon.run_monitor([reading], fetch=live_ok,
                       list_announcements=listing_for([reading]), now=NOW)
assert snap["get_count"] == 2
assert snap["records"][0]["lifecycle_state"] == scheduling.SCHEDULED_PENDING
assert snap["records"][0]["verification_outcome"] == "SCHEDULED_OK"
assert "UPCOMING" in mon.render_status(snap)
assert "CANVAS WRITES: 0" in mon.render_status(snap)

# GET accounting: the duplicate listing is a Canvas GET and must be counted.
# Regression: get_count reported 2 while 4 GETs were performed (Q2W6 2026-11-15).
listing_calls = {"n": 0}
def listing_ok(cid):
    listing_calls["n"] += 1
    return [{"id": reading["announcement_id"], "title": reading["title"],
             "course_id": reading["course_id"]}]
snap = mon.run_monitor([reading], fetch=live_ok,
                       list_announcements=listing_ok, now=NOW)
assert listing_calls["n"] == 1
assert snap["get_count"] == 2, snap["get_count"]

def live_matching_for(records):
    by_id = {r["announcement_id"]: r for r in records}
    def _fetch(cid, aid):
        rec = by_id[aid]
        return {"title": rec["title"],
                "message": Path(rec["content_path"]).read_text(), "published": True,
                "delayed_post_at": rec["intended_delayed_post_at"],
                "posted_at": rec["created_at"], "created_at": rec["created_at"]}
    return _fetch

all_records = mon.default_records()
snap = mon.run_monitor(all_records, fetch=live_matching_for(all_records),
                       list_announcements=listing_for(all_records), now=NOW)
assert snap["get_count"] == 4, snap["get_count"]

# No polling for distant future.
distant = dict(reading, intended_delayed_post_at="2026-12-15T21:00:00Z")
def forbidden(cid, aid):
    raise AssertionError("distant future must not be polled")
snap = mon.run_monitor([distant], fetch=forbidden, now=NOW)
assert snap["get_count"] == 0

# Release time passes: fresh GET, unverified without authoritative evidence.
LATER = datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc)
snap = mon.run_monitor([reading], fetch=live_ok,
                       list_announcements=inventory([target_row()]), now=LATER)
assert snap["records"][0]["lifecycle_state"] == scheduling.DELIVERY_UNVERIFIED
assert any("cannot conclusively establish" in x or "cannot establish" in x
           for x in snap["records"][0]["evidence_limitations"])
# posted_at still equals created_at: no release transition observed.
assert snap["records"][0]["lifecycle_evidence"]["release_observed"] is False

# Q2W6 post-release transition: release observed, visibility still unverified.
def released_fetch(cid, aid):
    return {"title": reading["title"], "message": local, "published": True,
            "delayed_post_at": reading["intended_delayed_post_at"],
            "posted_at": "2026-11-15T21:00:01Z",
            "created_at": reading["created_at"]}

snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([target_row()]))
checked = snap["records"][0]
assert checked["lifecycle_state"] == scheduling.DELIVERY_UNVERIFIED
assert checked["duplicate_check"]["identity_ok"] is True
assert checked["duplicate_check"]["count"] == 1
assert checked["duplicate_check"]["id_matches"] == 1
assert checked["lifecycle_evidence"]["release_observed"] is True
assert checked["lifecycle_evidence"]["delayed_post_at"] == \
    reading["intended_delayed_post_at"]
assert checked["publication_evidence"]["delta_seconds"] == 1.0
assert checked["publication_evidence"]["source"] == \
    scheduling.RELEASE_OBSERVATION_SOURCE
assert checked["lifecycle_evidence"]["student_visibility_verified"] is False
rendered = mon.render_status(snap)
for line in ("Canvas publication: CONFIRMED",
             "Release observed: YES",
             "Student visibility: NOT INDEPENDENTLY VERIFIED",
             "Content integrity: PASS",
             "Lifecycle: DELIVERY_UNVERIFIED",
             "CANVAS WRITES: 0"):
    assert line in rendered, line

# Identity: zero matches never verifies identity or release.
for rows in ([], [{"id": 999999, "title": "Unrelated", "course_id": reading["course_id"]}]):
    snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                           list_announcements=inventory(rows))
    checked = snap["records"][0]
    assert checked["duplicate_check"]["status"] == "OK"
    assert checked["duplicate_check"]["count"] == 0
    assert checked["duplicate_check"]["identity_ok"] is False
    assert checked["lifecycle_evidence"]["release_observed"] is False
    assert any("identity_unverified" in e for e in snap["errors"])

# Identity: exactly one title match but the wrong id does not verify.
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([target_row(id=111111)]))
checked = snap["records"][0]
assert checked["duplicate_check"]["count"] == 1
assert checked["duplicate_check"]["id_matches"] == 0
assert checked["duplicate_check"]["identity_ok"] is False
assert checked["lifecycle_evidence"]["release_observed"] is False

# Identity: course context mismatch does not verify.
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([target_row(course_id=26404)]))
checked = snap["records"][0]
assert checked["duplicate_check"]["course_ok"] is False
assert checked["duplicate_check"]["identity_ok"] is False

# Identity: multiple matches block release confirmation.
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([target_row(), target_row()]))
checked = snap["records"][0]
assert checked["lifecycle_state"] == scheduling.FAILED
assert "duplicate identity" in checked["alert"]
assert not (checked.get("lifecycle_evidence") or {}).get("release_observed")

# Duplicate-check transport failure is a verification error, never a PASS.
def broken_listing(cid):
    raise RuntimeError("HTTP 500 from listing")
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=broken_listing)
checked = snap["records"][0]
assert checked["duplicate_check"]["status"] == "UNAVAILABLE"
assert checked["duplicate_count"] is None
assert checked["lifecycle_evidence"]["release_observed"] is False
# durable failure is retried (unknown exceptions are retryable): 1 detail + 3 listings
assert snap["get_count"] == 4
assert any("duplicate_check_unavailable" in e for e in snap["errors"])
assert "Verification errors: none" not in mon.render_status(snap)
assert checked["lifecycle_state"] == scheduling.FAILED
assert checked["verification_outcome"] != "SCHEDULED_OK"

# Missing duplicate check before release is never SCHEDULED_OK.
snap = mon.run_monitor([reading], fetch=live_ok, now=NOW,
                       list_announcements=broken_listing)
checked = snap["records"][0]
assert checked["lifecycle_state"] == scheduling.FAILED
assert checked["verification_outcome"] != "SCHEDULED_OK"
assert checked["verification_errors"]

# Missing course context in the inventory is UNAVAILABLE, never verified identity.
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([
                           {"id": reading["announcement_id"], "title": reading["title"]}]))
checked = snap["records"][0]
assert checked["duplicate_check"]["status"] == "UNAVAILABLE"
assert checked["duplicate_check"]["identity_ok"] is False
assert checked["lifecycle_state"] == scheduling.FAILED
assert checked["lifecycle_evidence"]["release_observed"] is False

# Malformed live API payloads fail closed without crashing the monitor.
for bad_payload in (
    "not-an-object",
    ["not", "an", "object"],
    {"title": reading["title"], "message": 123, "published": True,
     "delayed_post_at": reading["intended_delayed_post_at"],
     "posted_at": "2026-11-15T21:00:01Z", "created_at": reading["created_at"]},
    {"title": reading["title"], "message": local, "published": True,
     "delayed_post_at": "2026-11-15T21:00:00",
     "posted_at": "2026-11-15T21:00:01Z", "created_at": reading["created_at"]},
    {"title": reading["title"], "message": local, "published": "true",
     "delayed_post_at": reading["intended_delayed_post_at"],
     "posted_at": "2026-11-15T21:00:01Z", "created_at": reading["created_at"]},
):
    snap = mon.run_monitor([reading], fetch=lambda cid, aid, p=bad_payload: p,
                           list_announcements=inventory([target_row()]), now=LATER)
    checked = snap["records"][0]
    assert checked["lifecycle_state"] == scheduling.FAILED, bad_payload
    assert checked["verification_outcome"] == "INVALID_API_PAYLOAD", checked
    assert "INVALID_API_PAYLOAD" in checked["verification_outcome"]

# Invalid record timestamps fail closed without a Canvas call.
bad_record = dict(reading, intended_delayed_post_at="2026-11-15T21:00:00")
snap = mon.run_monitor([bad_record], fetch=lambda cid, aid: (_ for _ in ()).throw(
    AssertionError("invalid record must not fetch")), now=LATER)
checked = snap["records"][0]
assert checked["lifecycle_state"] == scheduling.FAILED
assert checked["verification_outcome"] == "UNKNOWN"
assert "Invalid monitor record" in checked["alert"]
assert snap["get_count"] == 0

# Corrupt monitor state JSON returns an explicit state error, never a crash.
with tempfile.TemporaryDirectory() as tmp:
    original_records_path = mon.RECORDS_PATH
    try:
        corrupt = Path(tmp) / "records.json"
        mon.RECORDS_PATH = corrupt
        for content in ("{", "null", '{"not": "a list"}'):
            corrupt.write_text(content)
            loaded = mon.load_records()
            assert loaded and loaded[0]["verification_outcome"] == "STATE_CORRUPT"
            rendered = mon.render_status(mon.offline_status())
            assert "Monitor state error" in rendered
            failed_snap = mon.run_monitor(loaded, fetch=lambda cid, aid: None, now=LATER)
            assert failed_snap["records"][0]["lifecycle_state"] == scheduling.FAILED
            assert failed_snap["records"][0]["verification_outcome"] == "UNKNOWN"
            assert failed_snap["errors"]
        # Non-finite numeric IDs (1e999 / Infinity / NaN) fail closed, no crash.
        for numeric in ("1e999", "Infinity", "NaN"):
            corrupt.write_text(
                '[{"record_id":"x","course_id":%s,"announcement_id":1,"title":"t",'
                '"content_path":"/tmp/x","intended_delayed_post_at":"2026-11-15T21:00:00Z",'
                '"lifecycle_state":"SCHEDULED_PENDING"}]' % numeric
            )
            loaded = mon.load_records()
            assert loaded and loaded[0]["lifecycle_state"] == scheduling.FAILED
            assert loaded[0]["verification_outcome"] in ("UNKNOWN", "STATE_CORRUPT")
            rendered = mon.render_status(mon.offline_status())
            assert "Invalid monitor record" in rendered
            failed_snap = mon.run_monitor(
                loaded,
                fetch=lambda cid, aid: (_ for _ in ()).throw(
                    AssertionError("invalid numeric record must not GET")),
                now=LATER,
            )
            assert failed_snap["records"][0]["lifecycle_state"] == scheduling.FAILED
            assert failed_snap["get_count"] == 0
            assert "Student visibility: INDEPENDENTLY VERIFIED" not in rendered
        # Non-object record entries fail closed and render without crashing.
        corrupt.write_text("[1]")
        loaded = mon.load_records()
        assert loaded and loaded[0]["lifecycle_state"] == scheduling.FAILED
        assert loaded[0]["verification_outcome"] == "UNKNOWN"
        rendered = mon.render_status(mon.offline_status())
        assert "INVALID RECORD" in rendered or "Invalid monitor record" in rendered
        failed_snap = mon.run_monitor(loaded, fetch=lambda cid, aid: None, now=LATER)
        assert failed_snap["records"][0]["lifecycle_state"] == scheduling.FAILED
        assert failed_snap["get_count"] == 0
        # Malformed pending timestamp in a saved record must not crash rendering.
        invalid_pending = dict(reading, lifecycle_state=scheduling.SCHEDULED_PENDING,
                               intended_delayed_post_at="not-a-date")
        corrupt.write_text(json.dumps([invalid_pending]))
        loaded = mon.load_records()
        assert loaded[0]["lifecycle_state"] == scheduling.FAILED
        rendered = mon.render_status(mon.offline_status())
        assert "Invalid monitor record" in rendered
        rendered_direct = mon.render_status({"records": [invalid_pending],
                                              "get_count": 0, "errors": []})
        assert "Invalid monitor record" in rendered_direct
    finally:
        mon.RECORDS_PATH = original_records_path

# Missing local content fails closed without crashing.
missing_content = dict(reading, content_path=str(Path(reading["content_path"]).parent / "missing.html"))
snap = mon.run_monitor([missing_content], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([target_row()]))
checked = snap["records"][0]
assert checked["lifecycle_state"] == scheduling.FAILED
assert checked["verification_outcome"] == "CONTENT_UNREADABLE"

# Forged/stale POSTED_VERIFIED labels cannot claim independently verified visibility.
forged = dict(
    reading,
    lifecycle_state=scheduling.POSTED_VERIFIED,
    last_verified_at="2026-11-15T23:00:00Z",
    lifecycle_evidence={},
)
assert mon._normalize_record(forged)["lifecycle_state"] == scheduling.FAILED
assert "Student visibility: NOT INDEPENDENTLY VERIFIED" in mon.render_status(
    {"records": [forged], "get_count": 0, "errors": []}
)
forged_flag = dict(forged, lifecycle_evidence={"student_visibility_verified": True})
assert mon._normalize_record(forged_flag)["lifecycle_state"] == scheduling.FAILED
assert mon._visibility_status(mon._normalize_record(forged_flag)) == "NOT INDEPENDENTLY VERIFIED"
stale_evidence = {
    "student_visibility_verified": True,
    "release_evidence": dict(bound_evidence),
}
stale = dict(
    reading,
    lifecycle_state=scheduling.POSTED_VERIFIED,
    last_verified_at="2020-01-01T00:00:00Z",
    intended_delayed_post_at="2030-01-01T00:00:00Z",
    lifecycle_evidence=stale_evidence,
)
normalized_stale = mon._normalize_record(stale)
assert normalized_stale["lifecycle_state"] == scheduling.FAILED
assert normalized_stale["verification_outcome"] == "UNKNOWN"
assert "stale" in normalized_stale["alert"].lower() or "predates" in normalized_stale["alert"].lower()
stale_snap = mon.run_monitor([stale], fetch=lambda cid, aid: released_fetch(cid, aid), now=LATER)
assert stale_snap["records"][0]["lifecycle_state"] != scheduling.POSTED_VERIFIED
assert stale_snap["get_count"] == 0

# String ids are accepted; identity still requires exactly one intended row.
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([
                           target_row(id=str(reading["announcement_id"]))]))
assert snap["records"][0]["duplicate_check"]["identity_ok"] is True
assert snap["records"][0]["lifecycle_evidence"]["release_observed"] is True

# Historical derivation: missing identity evidence fails closed.
def historical(**overrides):
    record = dict(reading, publication_evidence=None,
                  last_verified_at="2026-11-15T21:06:35.823516+00:00",
                  duplicate_count=1,
                  lifecycle_evidence={
                      "fresh_readback": True, "exists": True, "published": True,
                      "delayed_post_at": reading["intended_delayed_post_at"],
                      "posted_at": "2026-11-15T21:00:01Z",
                      "created_at": reading["created_at"],
                      "intended_release_at": reading["intended_delayed_post_at"],
                      "content_matches": True, "duplicate_identity": False,
                  })
    record.update(overrides)
    return record

assert mon._release_observation(historical())["release_observed"] is True
no_identity = historical()
no_identity.pop("duplicate_count")
assert mon._release_observation(no_identity)["release_observed"] is False
missing_flag = historical()
missing_flag["lifecycle_evidence"] = dict(
    missing_flag["lifecycle_evidence"])
missing_flag["lifecycle_evidence"].pop("duplicate_identity")
assert mon._release_observation(missing_flag)["release_observed"] is False
zero_identity = historical(duplicate_count=0)
assert mon._release_observation(zero_identity)["release_observed"] is False
not_published = historical()
not_published["lifecycle_evidence"] = dict(not_published["lifecycle_evidence"],
                                           published=None)
assert mon._release_observation(not_published)["release_observed"] is False
no_readback = historical()
no_readback["lifecycle_evidence"] = dict(no_readback["lifecycle_evidence"],
                                         fresh_readback=False)
assert mon._release_observation(no_readback)["release_observed"] is False
missing_object = historical()
missing_object["lifecycle_evidence"] = dict(missing_object["lifecycle_evidence"],
                                            exists=False)
assert mon._release_observation(missing_object)["release_observed"] is False

# Malformed listings become UNAVAILABLE, never a crash or a PASS.
for bad_rows in ([None], [{"unexpected": True}], [{"id": reading["announcement_id"]}],
                 [{"id": 1, "title": None}], [{"id": "abc", "title": "t"}],
                 {"unexpected": "dict"}, "not-a-list"):
    snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                           list_announcements=inventory(bad_rows))
    checked = snap["records"][0]
    assert checked["duplicate_check"]["status"] == "UNAVAILABLE", bad_rows
    assert checked["duplicate_check"]["identity_ok"] is False
    assert checked["lifecycle_evidence"]["release_observed"] is False
    assert "Verification errors: none" not in mon.render_status(snap)

# Successful empty listing means zero duplicates but does NOT verify identity.
snap = mon.run_monitor([reading], fetch=released_fetch, now=LATER,
                       list_announcements=inventory([]))
checked = snap["records"][0]
assert checked["duplicate_count"] == 0
assert checked["duplicate_check"]["status"] == "OK"
assert checked["duplicate_check"]["identity_ok"] is False
assert checked["lifecycle_evidence"]["release_observed"] is False

# Authoritative evidence after release must be bound to the exact announcement.
snap = mon.run_monitor(
    [reading], fetch=released_fetch, now=LATER,
    list_announcements=inventory([target_row()]),
    authoritative_release_evidence=bound_evidence)
assert snap["records"][0]["lifecycle_state"] == scheduling.POSTED_VERIFIED
assert "Student visibility: INDEPENDENTLY VERIFIED as of " in mon.render_status(snap)

# Offline stale snapshot must identify freshness/history, never claim current verification.
stale_verified = dict(
    reading,
    lifecycle_state=scheduling.POSTED_VERIFIED,
    last_verified_at="2026-11-15T23:00:00Z",
    intended_delayed_post_at="2026-11-15T21:00:00Z",
    lifecycle_evidence={"student_visibility_verified": True,
                        "release_evidence": dict(bound_evidence)},
)
assert mon._normalize_record(stale_verified)["lifecycle_state"] == scheduling.POSTED_VERIFIED
stale_render = mon.render_status({
    "generated_at": "2026-12-20T12:00:00Z",
    "offline": True,
    "records": [stale_verified],
    "get_count": 0,
    "errors": [],
})
assert "Student visibility: INDEPENDENTLY VERIFIED as of 2026-11-15T23:00:00Z" in stale_render
assert "offline snapshot" in stale_render.lower()
assert "not freshly verified" in stale_render.lower()
assert "last verified" in stale_render.lower() and "days ago" in stale_render.lower()
with tempfile.TemporaryDirectory() as stale_tmp:
    original_stale_path = mon.RECORDS_PATH
    try:
        mon.RECORDS_PATH = Path(stale_tmp) / "records.json"
        mon.RECORDS_PATH.write_text(json.dumps([stale_verified]))
        offline_render = mon.render_status(mon.offline_status())
        assert "offline snapshot" in offline_render.lower()
        assert "not freshly verified" in offline_render.lower()
        assert "days ago" in offline_render.lower()
    finally:
        mon.RECORDS_PATH = original_stale_path
for bad_evidence in (
    {"authoritative": True, "source": "student_visibility_confirmed"},
    dict(bound_evidence, announcement_id=999999),
    dict(bound_evidence, course_id=26404),
    dict(bound_evidence, authoritative=False),
):
    snap = mon.run_monitor(
        [reading], fetch=released_fetch, now=LATER,
        list_announcements=inventory([target_row()]),
        authoritative_release_evidence=bad_evidence)
    assert snap["records"][0]["lifecycle_state"] == scheduling.DELIVERY_UNVERIFIED, bad_evidence
    assert "Student visibility: INDEPENDENTLY VERIFIED" not in mon.render_status(snap)

# Exact GET accounting: success, 404, non-retryable, retryable, listing.
def raising(exc):
    def _fetch(cid, aid):
        raise exc
    return _fetch

def raising_listing(exc):
    def _list(cid):
        raise exc
    return _list

cases = [
    ("success no listing", lambda cid, aid: released_fetch(cid, aid), None, 1),
    ("404 no listing", lambda cid, aid: None, None, 1),
    ("404 with listing", lambda cid, aid: None, inventory([]), 1),
    ("403 permanent", raising(CanvasTransportError("/x", status=403)),
     None, 1),
    ("500 server", raising(CanvasTransportError("/x", status=500)), None, 3),
    ("429 throttled", raising(CanvasTransportError("/x", status=429)), None, 3),
    ("network", raising(CanvasTransportError("/x", status=None)), None, 3),
    ("500 with listing",
     raising(CanvasTransportError("/x", status=500)), inventory([]), 3),
    ("success + valid listing",
     lambda cid, aid: released_fetch(cid, aid), inventory([target_row()]), 2),
    ("success + listing 403",
     lambda cid, aid: released_fetch(cid, aid),
     raising_listing(CanvasTransportError("/y", status=403)), 2),
    ("success + listing 429",
     lambda cid, aid: released_fetch(cid, aid),
     raising_listing(CanvasTransportError("/y", status=429)), 4),
    ("success + listing 500",
     lambda cid, aid: released_fetch(cid, aid),
     raising_listing(CanvasTransportError("/y", status=500)), 4),
]
for label, fetch_fn, listing_fn, expected in cases:
    snap = mon.run_monitor([reading], fetch=fetch_fn,
                           list_announcements=listing_fn, now=LATER)
    assert snap["get_count"] == expected, (label, snap["get_count"], expected)

# Explicit breakdown: successes, 404s, failures, retries, and listings.
snap = mon.run_monitor([reading], fetch=lambda cid, aid: released_fetch(cid, aid),
                       now=LATER)
assert snap["records"][0]["get_breakdown"] == {
    "detail_attempts": 1, "detail_successes": 1, "detail_not_found": 0,
    "detail_failures": 0, "duplicate_listing_attempts": 0}
snap = mon.run_monitor([reading], fetch=lambda cid, aid: None, now=LATER)
assert snap["records"][0]["get_breakdown"] == {
    "detail_attempts": 1, "detail_successes": 0, "detail_not_found": 1,
    "detail_failures": 0, "duplicate_listing_attempts": 0}
snap = mon.run_monitor([reading],
                       fetch=raising(CanvasTransportError("/x", status=403)),
                       now=LATER)
assert snap["records"][0]["get_breakdown"] == {
    "detail_attempts": 1, "detail_successes": 0, "detail_not_found": 0,
    "detail_failures": 1, "duplicate_listing_attempts": 0}
snap = mon.run_monitor([reading],
                       fetch=raising(CanvasTransportError("/x", status=500)),
                       now=LATER)
assert snap["records"][0]["get_breakdown"] == {
    "detail_attempts": 3, "detail_successes": 0, "detail_not_found": 0,
    "detail_failures": 3, "duplicate_listing_attempts": 0}
snap = mon.run_monitor([reading], fetch=lambda cid, aid: released_fetch(cid, aid),
                       list_announcements=raising_listing(
                           CanvasTransportError("/y", status=500)), now=LATER)
assert snap["records"][0]["get_breakdown"] == {
    "detail_attempts": 1, "detail_successes": 1, "detail_not_found": 0,
    "detail_failures": 0, "duplicate_listing_attempts": 3}

# Missing announcement.
snap = mon.run_monitor([reading], fetch=lambda cid, aid: None, now=NOW)
assert snap["records"][0]["lifecycle_state"] == scheduling.FAILED
assert "missing" in snap["records"][0]["alert"].lower()

# Content drift.
def drifted(cid, aid):
    obj = live_ok(cid, aid)
    obj["message"] = obj["message"].replace("Power Up D", "Power Up C")
    return obj
snap = mon.run_monitor(
    [mon.default_records()[1]], fetch=drifted, now=NOW)
assert snap["records"][0]["lifecycle_state"] == scheduling.FAILED
assert "content" in snap["records"][0]["alert"].lower()

# Timestamp drift.
def delayed_drift(cid, aid):
    obj = live_ok(cid, aid)
    obj["delayed_post_at"] = "2026-11-16T21:00:00Z"
    return obj
snap = mon.run_monitor([reading], fetch=delayed_drift, now=NOW)
assert snap["records"][0]["lifecycle_state"] == scheduling.FAILED
assert "scheduled timestamp drift" in snap["records"][0]["alert"]

# Bounded retries.
attempts = {"n": 0}
def broken(cid, aid):
    attempts["n"] += 1
    raise RuntimeError("boom")
snap = mon.run_monitor([reading], fetch=broken, now=NOW)
assert attempts["n"] == mon.MAX_RETRIES + 1
assert snap["get_count"] == mon.MAX_RETRIES + 1, snap["get_count"]
assert snap["records"][0]["lifecycle_state"] == scheduling.FAILED

# Source cannot write or leak tokens, and does not use the admin feed as proof.
source = Path("scripts/canvas_llm_intake/announcement_monitor.py").read_text()
for token in (".post(", ".put(", ".patch(", ".delete(",
              "method=\"POST\"", "method=\"PUT\"", "method=\"PATCH\"",
              "method=\"DELETE\"", "CANVAS_TOKEN",
              "list_active_announcements", "active_only"):
    assert token not in source, token

# Policy separation.
r = asap.resolve_asap_delivery(datetime(2026, 11, 15, 10, 0,
                                       tzinfo=asap.ZoneInfo(asap.TIMEZONE)))
assert r["action"] == asap.IMMEDIATE
assert asap.assessment_reminder_time(datetime(2026, 11, 16).date()).hour == 16

print("PASS upcoming and scheduled detection")
print("PASS no unnecessary future polling")
print("PASS release-time and unverified behavior")
print("PASS authoritative release evidence")
print("PASS missing/content/timestamp failures")
print("PASS retry limits")
print("PASS no write/token/admin-feed bypass")
print("PASS Q2W6 reminder records")
# Q2W6 records and docs sync. Seed the saved monitor state with the offline
# fake fetch (never live Canvas) so the test is self-contained.
def _historical_fetch(records):
    by_id = {r["announcement_id"]: r for r in records}
    def _fetch(cid, aid):
        rec = by_id[aid]
        return {"title": rec["title"],
                "message": Path(rec["content_path"]).read_text(),
                "published": True,
                "delayed_post_at": "2026-11-15T21:00:00Z",
                "posted_at": "2026-11-15T21:00:01Z",
                "created_at": rec["created_at"]}
    return _fetch
seed_records = mon.default_records()
seed_snap = mon.run_monitor(
    seed_records,
    fetch=_historical_fetch(seed_records),
    list_announcements=lambda cid: [
        {"id": r["announcement_id"], "title": r["title"],
         "course_id": r["course_id"]}
        for r in seed_records if r["course_id"] == cid
    ],
    now=datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc),
)
mon.save_records(seed_snap["records"])
records_file = mon.RECORDS_PATH
assert records_file.exists()
saved = json.loads(records_file.read_text())
assert {r['announcement_id'] for r in saved} == {168496, 168497}
by_id = {r['announcement_id']: r for r in saved}
for aid, cid in ((168496, 26442), (168497, 26404)):
    rec = by_id[aid]
    assert rec['course_id'] == cid
    assert rec['intended_delayed_post_at'] == '2026-11-15T21:00:00Z'
    assert rec['last_observed']['delayed_post_at'] == '2026-11-15T21:00:00Z'
    assert rec['last_observed']['posted_at'] == '2026-11-15T21:00:01Z'
    assert rec['last_observed']['created_at'] < rec['last_observed']['posted_at']

# Historical Q2W6 reconciliation renders as publication confirmed / visibility unverified.
offline = mon.render_status(mon.offline_status())
for line in ("Canvas publication: CONFIRMED",
             "Student visibility: NOT INDEPENDENTLY VERIFIED",
             "Lifecycle: DELIVERY_UNVERIFIED"):
    assert line in offline, line
SPEC = json.loads(Path('docs/programs/canvas-llm/'
                       'weekly-canvas-production-workflow-2026-2027.json').read_text())
MD = Path('docs/programs/canvas-llm/'
          'weekly-canvas-production-workflow-2026-2027.md').read_text()
handoff = Path('docs/chief-of-staff/FPK_CANVAS_PROJECT.md').read_text()
index = Path('docs/chief-of-staff-command-index-v1.md').read_text()
assert SPEC['announcementMonitor']['command'] == 'bin/chief-of-staff --announcement-status'
assert SPEC['announcementMonitor']['scheduledIntegration']['status'] == 'NOT APPLIED'
assert SPEC['announcementLifecycle']['releaseObservation']['informationalOnly'] is True
assert SPEC['announcementLifecycle']['releaseObservation']['neverPromotesState'] is True
assert SPEC['announcementMonitor']['publicationVsVisibility'][
    'studentVisibilityIsIndependent'] is True
hist = SPEC['announcementLifecycle']['q2w6HistoricalReconciliation']
for key, aid, cid in (('reading', 168496, 26442), ('math', 168497, 26404)):
    assert hist[key]['announcementId'] == aid
    assert hist[key]['courseId'] == cid
    assert hist[key]['intendedReleaseAt'] == '2026-11-15T21:00:00Z'
    assert hist[key]['actualPostedAt'] == '2026-11-15T21:00:01Z'
    assert hist[key]['canvasPublication'] == 'CONFIRMED'
    assert hist[key]['studentVisibility'] == 'UNVERIFIED'
    assert hist[key]['lifecycle'] == 'DELIVERY_UNVERIFIED'
for text in (MD, handoff, index):
    assert 'bin/chief-of-staff --announcement-status' in text
    assert 'DELIVERY_UNVERIFIED' in text
    assert 'release_observed' in text or 'release observation' in text.lower()

print("PASS Q2W6 monitor records")
print("PASS command and documentation sync")
print("PASS scheduling policy separation")
PY

out="$(bin/chief-of-staff --announcement-status --offline)"
grep -q "CANVAS ANNOUNCEMENT STATUS" <<<"$out"
grep -q "CANVAS WRITES: 0" <<<"$out"
grep -q "168496" "${RECORDS_FILE}"
grep -q "168497" "${RECORDS_FILE}"

echo "PASS announcement monitor tests complete"
