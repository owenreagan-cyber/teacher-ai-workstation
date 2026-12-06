#!/usr/bin/env python3
"""Newsletter Studio 3.0 NS3-C backend tests.

Covers calendar intelligence, local event sources, conflict detection,
editorial approvals, weekly preparation merge/replace safety, compact print
fingerprints, and baseline/privacy boundaries.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3c-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
(WORK / "studio").mkdir(parents=True, exist_ok=True)
(WORK / "outbox" / "q2w9" / "premium-candidate-gold").mkdir(parents=True, exist_ok=True)

from scripts.newsletter_studio import calendar, events, integrity, prepare, print_edition, service  # noqa: E402

FAILURES: list[str] = []
COUNTER = 0


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def _plan(title: str = "Track Out", date_label: str = "DECEMBER 21 – JANUARY 8", time_label: str = "") -> dict:
    return {
        "schemaVersion": 1,
        "status": "DRAFT",
        "week": "Q2W9",
        "quarter": "Q2",
        "weekNumber": 9,
        "title": "Q2W9 - December 14–18, 2026",
        "slug": "q2w9-december-14-18-2026",
        "dates": {"start": "2026-12-14", "end": "2026-12-18", "display": "December 14–18, 2026"},
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {
            "salutation": "Hound Families,",
            "paragraphs": ["Imported greeting from the verified local plan."],
        },
        "importantDates": [
            {"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny accessories.", "verificationRequired": True},
            {"dateLabel": date_label, "event": title, "time": time_label, "note": "No school.", "verificationRequired": True},
            {"dateLabel": "DECEMBER 10", "event": "Winter Performance", "time": "6:00–7:00 PM", "verificationRequired": True},
        ],
        "birthdays": {"source": "private-roster", "include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["Imported closing."]},
        "holidayTrackOut": {
            "lead": "Winter track-out follows this week.",
            "items": ["Track Out runs December 21 through January 8."],
            "closing": "",
        },
        "verification": [],
        "sourceNotes": ["synthetic NS3-C fixture"],
    }


def _write_candidate(plan: dict | None = None) -> Path:
    global COUNTER
    COUNTER += 1
    path = Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]) / "q2w9" / "premium-candidate-gold" / "weekly-plan.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan or _plan(), indent=2), encoding="utf-8")
    # Ensure a deterministic, current source timestamp.
    os.utime(path, None)
    return path


def _draft_payload(*, greeting: str = "My own teacher-authored greeting.", dates: list | None = None) -> dict:
    return {
        "theme": {"id": "christmas-evergreen"},
        "layout": "classic-editorial",
        "design": {},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": [greeting]},
        "importantDates": dates or [
            {"dateLabel": "TUESDAY, DECEMBER 15", "event": "My own date", "note": "", "verificationRequired": True},
        ],
        "birthdays": {"include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["My own closing."]},
        "holidayTrackOut": {"lead": "My own holiday lead.", "items": [], "closing": ""},
    }


def test_calendar_intelligence() -> None:
    cal = calendar.load_calendar()
    ok(cal["schoolYear"] == "2026-2027", "calendar school year")
    ok(calendar.classify_date(cal, date(2026, 12, 15)) == calendar.STATUS_INSTRUCTIONAL, "instructional date")
    ok(calendar.classify_date(cal, date(2026, 12, 21)) == calendar.STATUS_TRACK_OUT, "track-out date")
    ok(calendar.classify_date(cal, date(2026, 11, 25)) == calendar.STATUS_NO_SCHOOL, "Thanksgiving closure")
    ok(calendar.classify_date(cal, date(2026, 9, 7)) == calendar.STATUS_HOLIDAY, "Labor Day holiday")
    context = calendar.week_context(cal, {"code": "Q2W9", "start": "2026-12-14", "end": "2026-12-18"})
    ok(len(context["instructionalDays"]) == 5, "Q2W9 five instructional days")
    ok(context["previousInstructionalDay"] == "2026-12-11", "previous instructional day")
    ok(context["nextInstructionalDay"] == "2027-01-11", "next instructional day skips track-out")
    ok(calendar.monthly_theme({"startMonth": 12}) == "christmas-evergreen", "December monthly theme")


def test_event_sources_and_conflicts() -> None:
    _write_candidate()
    record = service.find_week("Q2W9")
    bundle = events.load_events(record, outbox_root=Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]))
    ok(len(bundle["events"]) >= 4, "local plan events normalize")
    ok(any(source["id"] == events.SOURCE_SCHOOL_CALENDAR and source["status"] == "AVAILABLE" for source in bundle["sources"]), "calendar source available")
    ok(any(source["id"] == events.SOURCE_LOCAL_CANDIDATE and source["status"] == "AVAILABLE" for source in bundle["sources"]), "local candidate source available")
    ok(any(source["id"] == events.SOURCE_CANVAS and source["status"] == "SOURCE_UNAVAILABLE" for source in bundle["sources"]), "Canvas source reports unavailable")
    conflict_titles = [event for event in bundle["events"] if event["verification"] == "CONFLICT"]
    ok(conflict_titles and conflict_titles[0]["title"] == "Track Out", "trusted calendar vs local Track Out conflict detected")
    ok(bundle["summary"]["readiness"] == "FAIL", "conflict makes event readiness FAIL")
    outside = [event for event in bundle["events"] if any(w["code"] == "outside-selected-week" for w in event["warnings"])]
    ok(outside, "outside-week event warning detected")
    ok(all(event["versionHash"] and len(event["versionHash"]) == 64 for event in bundle["events"]), "event version hashes")
    ok(all(event["sourceFingerprint"] for event in bundle["events"] if event["source"] != events.SOURCE_CANVAS), "event source fingerprints")


def test_approval_lifecycle_and_invalidation() -> None:
    _write_candidate()
    record = service.find_week("Q2W9")
    bundle = events.load_events(record, outbox_root=Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]))
    twinkle = next(event for event in bundle["events"] if event["title"] == "Twinkle Tuesday")
    reviewed = service.review_event("Q2W9", twinkle["eventId"], "approve", note="Confirmed with the school office.")
    approved = next(event for event in reviewed["events"] if event["eventId"] == twinkle["eventId"])
    ok(approved["verification"] == "VERIFIED", "teacher approval marks event verified")
    ok(approved["approval"]["status"] == "APPROVED", "approval stores decision")

    changed = _plan()
    changed["importantDates"][0]["time"] = "8:00–9:00 AM"
    _write_candidate(changed)
    stale_bundle = service.event_bundle("Q2W9")
    stale = next(event for event in stale_bundle["events"] if event["eventId"] == twinkle["eventId"])
    ok(stale["verification"] == "NEEDS_VERIFICATION", "changed event invalidates old approval")
    ok(stale["approval"]["stale"] is True, "stale approval flagged")

    excluded = service.review_event("Q2W9", twinkle["eventId"], "exclude")
    excluded_event = next(event for event in excluded["events"] if event["eventId"] == twinkle["eventId"])
    ok(excluded_event["verification"] == "NOT_APPLICABLE", "exclude marks event not applicable")

    corrected = service.review_event("Q2W9", twinkle["eventId"], "request-correction", note="Please confirm the time.")
    corrected_event = next(event for event in corrected["events"] if event["eventId"] == twinkle["eventId"])
    ok(corrected_event["verification"] == "NEEDS_VERIFICATION", "correction request reopens verification")
    ok(corrected_event.get("requestedCorrection") == "Please confirm the time.", "correction note recorded")

    reopened = service.review_event("Q2W9", twinkle["eventId"], "reopen")
    reopened_event = next(event for event in reopened["events"] if event["eventId"] == twinkle["eventId"])
    ok(reopened_event["verification"] == "NEEDS_VERIFICATION", "reopen returns event to review")


def test_conflict_resolution_group() -> None:
    _write_candidate()
    bundle = events.load_events(service.find_week("Q2W9"), outbox_root=Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]))
    conflict = next(event for event in bundle["events"] if event["verification"] == "CONFLICT")
    resolved = service.review_event(
        "Q2W9", conflict["eventId"], "resolve",
        note="School calendar contract is authoritative.",
        resolution={"start": "2026-12-19", "end": "2027-01-10", "time": "", "note": "Track Out per canonical calendar"},
    )
    ok(resolved["summary"]["failConflicts"] == 0, "group resolution clears fail conflict")
    track_out = [event for event in resolved["events"] if event["title"] == "Track Out"]
    ok(track_out and all(event["verification"] == "VERIFIED" for event in track_out), "all Track Out group events resolve together")
    ok(all(event["approval"] and event["approval"]["resolution"] for event in track_out), "resolution is recorded on every group event")


def test_preparation_merge_and_replace() -> None:
    _write_candidate()
    service.save_draft("Q2W9", _draft_payload())
    proposal = service.preparation("Q2W9")
    ok(proposal["hasStoredDraft"] is True, "preparation sees stored draft")
    greeting = next(item for item in proposal["comparison"] if item["field"] == "teacherGreeting")
    ok(greeting["currentPopulated"] is True and greeting["wouldReplace"] is True, "comparison flags populated greeting")
    ok(proposal["themeSuggestion"]["source"] in ("last-week", "monthly-default", "current-draft"), "theme suggestion has a deterministic source")

    merged = service.apply_preparation("Q2W9", {"decision": "merge"})
    ok(merged["applied"] is True, "merge applies")
    state = service.state("Q2W9")
    ok(state["draft"]["teacherGreeting"]["paragraphs"][0] == "My own teacher-authored greeting.", "merge keeps teacher wording")
    ok(any(item.get("preparation") for item in [state["draft"]]), "preparation metadata persists")

    try:
        service.apply_preparation("Q2W9", {"decision": "replace"})
        ok(False, "replace requires confirmation")
    except service.StudioError as exc:
        ok(exc.code == "REPLACE_NOT_CONFIRMED", f"replace refusal: {exc.code}")
    replaced = service.apply_preparation("Q2W9", {"decision": "replace", "confirmReplace": True})
    ok(replaced["applied"] is True, "confirmed replace applies")
    state = service.state("Q2W9")
    ok(state["draft"]["teacherGreeting"]["paragraphs"][0].startswith("Imported greeting"), "confirmed replace imports source wording")


def test_source_unavailable_and_unsafe_input() -> None:
    empty = WORK / "empty-outbox"
    empty.mkdir(parents=True, exist_ok=True)
    bundle = events.load_events(service.find_week("Q2W9"), outbox_root=empty)
    ok(any(source["id"] == events.SOURCE_LOCAL_PLAN and source["status"] == "SOURCE_UNAVAILABLE" for source in bundle["sources"]), "missing local source reports SOURCE UNAVAILABLE")
    ok(bundle["summary"]["unavailableSources"] >= 1, "unavailable sources counted")
    try:
        events._event_record(
            source=events.SOURCE_LOCAL_PLAN,
            source_event_id="x",
            title="<script>alert(1)</script>",
            start=date(2026, 12, 15),
            end=date(2026, 12, 15),
        )
        ok(False, "unsafe event title rejected")
    except events.EventError as exc:
        ok(exc.code == "HTML_REJECTED", f"event HTML refusal: {exc.code}")
    _write_candidate()
    bundle = events.load_events(service.find_week("Q2W9"), outbox_root=Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]))
    target = bundle["events"][0]
    try:
        service.review_event("Q2W9", target["eventId"], "approve", note="<script>alert(1)</script>")
        ok(False, "unsafe review note rejected")
    except service.StudioError as exc:
        ok(exc.code == "HTML_REJECTED", f"review note HTML refusal: {exc.code}")


def test_missing_timestamp_and_exact_duplicate_are_advisory() -> None:
    record = service.find_week("Q2W9")
    event = events._event_record(
        source=events.SOURCE_LOCAL_PLAN,
        source_event_id="missing-time",
        title="Synthetic Missing Timestamp",
        start=date(2026, 12, 15),
        end=date(2026, 12, 15),
        source_timestamp=None,
        verification=events.NEEDS_VERIFICATION,
    )
    events._detect_conflicts([event], record, calendar.load_calendar())
    ok(any(w["code"] == "missing-source-timestamp" for w in event["warnings"]), "missing source timestamp warned")
    duplicate_plan = _plan()
    duplicate_plan["importantDates"].append(dict(duplicate_plan["importantDates"][0]))
    _write_candidate(duplicate_plan)
    bundle = events.load_events(record, outbox_root=Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]))
    twinkle = [event for event in bundle["events"] if event["title"] == "Twinkle Tuesday"]
    ok(len(twinkle) == 2, "exact duplicate retained for evidence")
    ok(any(w["code"] == "duplicate-event" and w["severity"] in ("INFO", "WARN") for event in twinkle for w in event["warnings"]), "exact duplicate is explained")
    _write_candidate()


def test_week_calendar_and_theme_reuse() -> None:
    _write_candidate()
    proposal = service.preparation("Q2W9")
    ok(proposal["calendar"]["sourceFingerprint"], "calendar fingerprint included")
    ok(len(proposal["calendar"]["instructionalDays"]) == 5, "calendar week days included")
    options = proposal["themeOptions"]
    ok(any(option["source"] == "monthly-default" for option in options), "monthly theme option present")
    ok(any(option["source"] == "last-week" for option in options) or proposal["themeSuggestion"]["source"] != "last-week", "last-week theme option surfaced when available")
    custom_proposal = prepare.build_proposal(
        service.find_week("Q2W9"),
        existing=service._plan_from_week(service.find_week("Q2W9")),
        has_stored_draft=False,
        bundle={"events": [], "sources": [], "calendar": {}, "summary": {"readiness": "PASS"}},
        source_plans=[],
        previous_theme={"id": "custom", "customId": "custom-room-4a-1234", "overrides": {"background": "#123456"}, "source": "last-week"},
        monthly_theme="christmas-evergreen",
    )
    ok(custom_proposal["proposed"]["theme"]["id"] == "custom", "custom last-week theme is retained")
    ok(custom_proposal["proposed"]["theme"]["overrides"]["background"] == "#123456", "custom last-week theme tokens are retained")


def test_print_fingerprint_and_document() -> None:
    service.save_draft("Q2W9", _draft_payload())
    preview = service.preview("Q2W9")
    ok(preview["fingerprint"]["contentHash"] == preview["printFingerprint"]["sourceFingerprint"], "print fingerprint equals digital fingerprint")
    ok(preview["html"] in preview["printPreview"], "print edition embeds the same canonical fragment")
    ok("data-hn-section=\"behavior-tracker\"" in preview["printPreview"], "print edition retains Behavior Tracker")
    ok("data-hn-section=\"family-quick-links\"" in preview["printPreview"], "print edition retains Family Quick Links")
    ok("data-hn-section=\"important-dates\"" in preview["printPreview"], "print edition retains Important Dates")
    ok("<style>" in preview["printPreview"], "print edition has print stylesheet")
    ok(preview["timings"].get("totalMs") is not None, "preview reports render timing")


def test_baseline_and_privacy() -> None:
    state = service.state("Q2W8")
    ok(state["readOnly"] is True, "Q2W8 remains read-only")
    for call in (
        lambda: service.save_draft("Q2W8", _draft_payload()),
        lambda: service.export_candidate("Q2W8"),
        lambda: service.apply_preparation("Q2W8", {"decision": "merge"}),
    ):
        try:
            call()
            ok(False, "Q2W8 write refused")
        except service.StudioError as exc:
            ok(exc.code == "PROTECTED_WEEK", f"Q2W8 refusal: {exc.code}")
    bundle = service.event_bundle("Q2W9")
    serialized = json.dumps(bundle)
    ok("studentName" not in serialized and "studentNames" not in serialized, "event bundle contains no student identity fields")
    for module_name in ("calendar.py", "events.py", "prepare.py", "print_edition.py"):
        source = (REPO_ROOT / "scripts" / "newsletter_studio" / module_name).read_text(encoding="utf-8")
        for token in ("urllib", "requests", "http.client", "canvas_connection", "Phase22Live", "create_announcement", "update_page"):
            ok(token not in source, f"{module_name} must not reference {token}")


def main() -> int:
    tests = [
        test_calendar_intelligence,
        test_event_sources_and_conflicts,
        test_approval_lifecycle_and_invalidation,
        test_conflict_resolution_group,
        test_preparation_merge_and_replace,
        test_source_unavailable_and_unsafe_input,
        test_missing_timestamp_and_exact_duplicate_are_advisory,
        test_week_calendar_and_theme_reuse,
        test_print_fingerprint_and_document,
        test_baseline_and_privacy,
    ]
    try:
        for test in tests:
            try:
                test()
                print(f"PASS {test.__name__}")
            except Exception as exc:  # noqa: BLE001
                FAILURES.append(f"{test.__name__}: {type(exc).__name__}: {exc}")
                print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    for failure in FAILURES:
        print(f"FAIL {failure}")
    print(f"RESULT: {len(tests) - len([f for f in FAILURES if ':' in f])} passed, {len(FAILURES)} failed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
