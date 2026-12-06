#!/usr/bin/env python3
"""NS3-D approval and controlled-publication tests.

Offline, deterministic, fake transport only. Live Canvas writes stay at zero.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3d-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
os.environ["NEWSLETTER_STUDIO_DEPLOYMENTS"] = str(WORK / "deployments")

from scripts.canvas_llm_deploy.client import FakeDeployClient  # noqa: E402
from scripts.newsletter_studio.publishing import announcements, approvals, models, preflight, release, targets  # noqa: E402

FAILURES: list[str] = []
WEEK = "Q2W9"
COURSE = 26429
PAGE_ID = "page-26429-weekly"
PAGE_TITLE = "Q2W9 - December 14–18, 2026"
BASELINE_BODY = "<h1>Previous newsletter</h1><p>Baseline content.</p>"
HTML = "<h1>Q2W9 Homeroom Newsletter</h1><p>New content.</p>"
PRINT_HTML = "<html><body>print edition</body></html>"
# Approvals are valid for 24 hours from the moment they are recorded, so the test clock
# must sit inside that window rather than at a fixed calendar date.
NOW = datetime.now(timezone.utc).replace(microsecond=0)
FUTURE_SCHEDULE = "2030-01-04T16:00"


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def slug() -> str:
    return targets.expected_page_slug(WEEK)


def seed_transport(body: str = BASELINE_BODY) -> FakeDeployClient:
    transport = FakeDeployClient(courses={COURSE: {"id": COURSE, "name": "Homeroom", "workflow_state": "available"}})
    transport.pages[(COURSE, slug())] = {
        "page_id": PAGE_ID, "url": slug(), "course_id": COURSE, "title": PAGE_TITLE,
        "body": body, "published": True, "front_page": False,
    }
    return transport


def target(body: str = BASELINE_BODY) -> dict:
    return {
        "course": {"courseId": COURSE, "courseName": "Homeroom", "subjectId": "homeroom", "canonicalPrefix": "NEWSLETTER"},
        "courseId": COURSE, "pageId": PAGE_ID, "pageSlug": slug(), "pageTitle": PAGE_TITLE,
        "published": True, "frontPage": False, "evidenceSource": "test-fixture",
        "liveVerified": True, "status": "LIVE_VERIFIED", "baselineBodySha256": models.sha_text(body),
    }


def preview(html: str = HTML, *, validation: str = "PASS", print_source: str | None = None) -> dict:
    content_hash = models.sha_text(html)
    return {
        "html": html, "printPreview": PRINT_HTML,
        "fingerprint": {"contentHash": content_hash, "structureHash": "structure-hash", "sectionCount": 8, "linkCount": 24},
        "printFingerprint": {"sourceFingerprint": print_source or content_hash},
        "summary": {
            "validationResult": validation, "quickLinks": 11, "contrastFailures": 0,
            "checks": [], "sections": {"missing": [] if validation == "PASS" else ["birthdays"]},
        },
    }


def preparation() -> dict:
    return {"events": [], "eventSummary": {"verified": 0, "needsVerification": 0, "conflicts": 0}, "sources": []}


def plan() -> dict:
    return {"theme": {"id": "christmas-evergreen"}, "layout": "classic", "design": {"density": "comfortable"}}


def freeze(*, html: str = HTML, validation: str = "PASS", print_source: str | None = None, body: str = BASELINE_BODY) -> dict:
    return models.freeze_candidate(
        week=WEEK, plan=plan(), preview=preview(html, validation=validation, print_source=print_source),
        preparation=preparation(), target=target(body),
    )


def ready_candidate(*, html: str = HTML) -> tuple[dict, FakeDeployClient]:
    candidate = freeze(html=html)
    transport = seed_transport()
    approvals.approve_page(candidate["candidateId"], approver="teacher")
    report = preflight.run_preflight(candidate["candidateId"], scope="page", transport=transport, now=NOW)
    ok(report["ready"], f"preflight ready for page release: {[c['id'] for c in report['failures']]}")
    return candidate, transport


def expect_error(func, code: str, label: str) -> None:
    try:
        func()
        ok(False, f"{label} should have failed")
    except models.PublishingError as exc:
        ok(exc.code == code, f"{label} error code: {exc.code} (expected {code})")


# --------------------------------------------------------------------------- candidate freeze


def test_freeze_is_immutable_and_verifiable() -> None:
    candidate = freeze()
    ok(candidate["status"] == "FROZEN", "candidate frozen")
    ok(candidate["htmlSha256"] == models.sha_text(HTML), "html hash recorded")
    directory = models.candidate_dir(candidate["candidateId"])
    ok((directory / "newsletter.html").exists(), "html artifact written")
    ok((directory / "manifest.json").exists(), "manifest written")
    loaded, _ = models.load_candidate(candidate["candidateId"])
    ok(loaded["manifestHash"] == candidate["manifestHash"], "manifest reloads and verifies")

    (directory / "newsletter.html").write_text(HTML + "tampered", encoding="utf-8")
    expect_error(lambda: models.load_candidate(candidate["candidateId"]), "CANDIDATE_TAMPERED", "tampered artifact")


def test_freeze_blocks_failed_validation_and_mismatched_print() -> None:
    expect_error(lambda: freeze(validation="FAIL"), "VALIDATION_FAILED", "failed validation")
    expect_error(lambda: freeze(print_source="different"), "PRINT_FINGERPRINT_MISMATCH", "print fingerprint mismatch")


# --------------------------------------------------------------------------- approvals


def test_page_approval_bound_to_candidate_and_target() -> None:
    candidate = freeze()
    record = approvals.approve_page(candidate["candidateId"])
    ok(record["operation"] == "UPDATE_PAGE", "page approval operation")
    valid = approvals.validate_approval(candidate, "page", now=NOW, current_target=target())
    ok(valid["valid"], f"page approval valid: {valid['reasons']}")

    moved = target()
    moved["pageId"] = "page-other"
    invalid = approvals.validate_approval(candidate, "page", now=NOW, current_target=moved)
    ok(not invalid["valid"], "page approval rejects a different page")

    expired = approvals.validate_approval(
        candidate, "page", now=NOW + timedelta(days=2), current_target=target(),
    )
    ok(not expired["valid"] and any("expired" in reason for reason in expired["reasons"]), "approval expires")


def test_announcement_approval_is_independent() -> None:
    candidate = freeze()
    approvals.approve_page(candidate["candidateId"])
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Newsletter", body="Hello families.")
    missing = approvals.validate_approval(candidate, "announcement", now=NOW, current_announcement=draft)
    ok(not missing["valid"], "page approval does not authorize an announcement")

    approvals.approve_announcement(candidate["candidateId"], draft)
    valid = approvals.validate_approval(candidate, "announcement", now=NOW, current_announcement=draft)
    ok(valid["valid"], f"announcement approval valid: {valid['reasons']}")

    changed = dict(draft)
    changed["body"] = "Changed after approval."
    stale = approvals.validate_approval(candidate, "announcement", now=NOW, current_announcement=changed)
    ok(not stale["valid"], "changed announcement draft invalidates approval")


def test_new_revision_supersedes_prior_approval() -> None:
    first = freeze(html="<p>revision one</p>")
    approvals.approve_page(first["candidateId"])
    second = freeze(html="<p>revision two</p>")
    ok(second["revision"] == first["revision"] + 1, "revision increments")
    stale = approvals.validate_approval(second, "page", now=NOW, current_target=target())
    ok(not stale["valid"], "prior approval does not apply to the new revision")


# --------------------------------------------------------------------------- preflight


def test_preflight_is_read_only_and_detects_baseline_change() -> None:
    candidate = freeze()
    transport = seed_transport()
    approvals.approve_page(candidate["candidateId"])
    report = preflight.run_preflight(candidate["candidateId"], scope="page", transport=transport, now=NOW)
    ok(report["canvasWrites"] == 0, "preflight reports zero Canvas writes")
    ok(all(transport._write_counts[verb] == 0 for verb in ("POST", "PUT", "PATCH", "DELETE")), "preflight performs no write")
    ok(report["ready"], "preflight ready on matching baseline")

    drifted = seed_transport(body="<p>Teacher edited the live page.</p>")
    broken = preflight.run_preflight(candidate["candidateId"], scope="page", transport=drifted, now=NOW)
    ok(not broken["ready"], "preflight blocks a changed live baseline")
    ok(any(item["id"] == "live-baseline" for item in broken["failures"]), "baseline drift reported")


def test_preflight_blocks_missing_target_and_missing_approval() -> None:
    candidate = freeze()
    empty = FakeDeployClient(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    report = preflight.run_preflight(candidate["candidateId"], scope="page", transport=empty, now=NOW)
    ok(not report["ready"], "preflight blocks missing target")
    ok(any(item["id"] == "target-resolution" for item in report["failures"]), "target failure reported")

    with_transport = seed_transport()
    no_approval = preflight.run_preflight(candidate["candidateId"], scope="page", transport=with_transport, now=NOW)
    ok(not no_approval["ready"], "preflight blocks missing approval")


# --------------------------------------------------------------------------- page release


def test_page_release_verifies_readback() -> None:
    candidate, transport = ready_candidate()
    report = preflight.list_preflights(candidate["candidateId"])[0]
    result = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
    )
    ok(result["status"] == "PUBLISHED_VERIFIED", f"page release status: {result['status']}")
    ok(
        result["displayStatus"].startswith("SIMULATED VERIFIED")
        and "PUBLISHED" in result["displayStatus"]
        and "READBACK VERIFIED" in result["displayStatus"],
        "verified display status identifies a simulation, not a live publication",
    )
    ok(result["readback"]["checks"]["bodySha256"], "readback body hash matches")
    ok(transport.pages[(COURSE, slug())]["body"] == HTML, "fake page updated")
    ok(transport._write_counts["PUT"] == 1, "exactly one PUT on the fake transport")
    ok(result["canvasWrites"] == 1, "release records one write")


def test_page_release_requires_confirmation_and_preflight() -> None:
    candidate, transport = ready_candidate()
    report = preflight.list_preflights(candidate["candidateId"])[0]
    expect_error(
        lambda: release.execute_page_release(candidate["candidateId"], preflight_id=report["preflightId"], confirmation="wrong", transport=transport, now=NOW),
        "CONFIRMATION_REQUIRED", "wrong confirmation",
    )
    expect_error(
        lambda: release.execute_page_release(candidate["candidateId"], preflight_id="pf-missing", confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW),
        "PREFLIGHT_NOT_FOUND", "missing preflight",
    )


def test_live_release_is_hard_disabled() -> None:
    candidate, transport = ready_candidate()
    report = preflight.list_preflights(candidate["candidateId"])[0]
    expect_error(
        lambda: release.execute_page_release(
            candidate["candidateId"], preflight_id=report["preflightId"],
            confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW, live=True,
        ),
        "LIVE_WRITES_DISABLED", "live page release",
    )
    expect_error(
        lambda: release.execute_announcement_release(
            candidate["candidateId"], preflight_id=report["preflightId"],
            confirmation=f"PUBLISH {WEEK} ANNOUNCEMENT", transport=transport, now=NOW, live=True,
        ),
        "LIVE_WRITES_DISABLED", "live announcement release",
    )


def test_page_release_is_single_and_reconcilable() -> None:
    candidate, transport = ready_candidate()
    report = preflight.list_preflights(candidate["candidateId"])[0]
    first = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
    )
    expect_error(
        lambda: release.execute_page_release(
            candidate["candidateId"], preflight_id=report["preflightId"],
            confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
        ),
        "RELEASE_ALREADY_EXISTS", "duplicate release",
    )
    reconciled = release.reconcile(first["releaseId"], transport=transport)
    ok(reconciled["status"] == "PUBLISHED_VERIFIED", "reconciliation verifies readback")


class TamperingTransport(FakeDeployClient):
    """Writes a body that does not match the candidate to simulate partial success."""

    def update_page(self, course_id, page_ref, *, body, published=True, front_page=False):  # noqa: D401
        return super().update_page(course_id, page_ref, body=body + "<p>drift</p>", published=published, front_page=front_page)


def test_partial_write_is_flagged_and_recoverable() -> None:
    candidate = freeze()
    transport = TamperingTransport(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    transport.pages[(COURSE, slug())] = {
        "page_id": PAGE_ID, "url": slug(), "course_id": COURSE, "title": PAGE_TITLE,
        "body": BASELINE_BODY, "published": True, "front_page": False,
    }
    approvals.approve_page(candidate["candidateId"])
    report = preflight.run_preflight(candidate["candidateId"], scope="page", transport=transport, now=NOW)
    result = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
    )
    ok(result["status"] == "PARTIAL_UNKNOWN", f"partial status: {result['status']}")
    ok(result["reconciliationRequired"] is True, "partial write requires reconciliation")

    recovery = release.prepare_recovery(candidate["candidateId"], release_id=result["releaseId"])
    ok(recovery["liveWriteAuthorized"] is False, "recovery is prepared but not authorized")
    ok(recovery["status"] == "PREPARED_NOT_AUTHORIZED", "recovery status")
    ok(recovery["restoreBodySha256"] == models.sha_text(BASELINE_BODY), "recovery restores the backup body")


# --------------------------------------------------------------------------- announcements


def announcement_ready(*, policy: str = "create_if_new", scheduled: str | None = None, seed: list[dict] | None = None) -> tuple[dict, FakeDeployClient, dict]:
    candidate = freeze()
    transport = seed_transport()
    for item in seed or []:
        transport.announcements[item["id"]] = item
    draft = announcements.prepare(
        candidate["candidateId"], title="Q2W9 Homeroom Newsletter",
        body="Hello families.\n\nWinter track-out begins soon.", scheduled_local=scheduled, policy=policy,
    )
    approvals.approve_announcement(candidate["candidateId"], draft)
    report = preflight.run_preflight(candidate["candidateId"], scope="announcement", transport=transport, now=NOW)
    ok(report["ready"], f"announcement preflight ready: {[c['id'] for c in report['failures']]}")
    return candidate, transport, report


def test_announcement_release_posts_and_verifies() -> None:
    candidate, transport, report = announcement_ready()
    result = release.execute_announcement_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] == "PUBLISHED_VERIFIED", f"announcement status: {result['status']}")
    ok(result["readback"]["contentOk"], "announcement content verified")
    ok(transport._write_counts["POST"] == 1, "one announcement POST")


def test_scheduled_announcement_is_held() -> None:
    candidate, transport, report = announcement_ready(scheduled=FUTURE_SCHEDULE)
    result = release.execute_announcement_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] == "SCHEDULED_VERIFIED", f"scheduled status: {result['status']}")
    ok(result["readback"]["state"] == "HELD_SCHEDULED", "scheduled announcement is held from the active feed")


def test_exact_duplicate_announcement_reuses_without_write() -> None:
    candidate = freeze()
    transport = seed_transport()
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Homeroom Newsletter", body="Hello families.\n\nWinter track-out begins soon.")
    transport.announcements["topic-existing"] = {
        "id": "topic-existing", "course_id": COURSE, "title": draft["title"],
        "message": draft["messageHtml"], "published": True,
        "delayed_post_at": None, "posted_at": "now",
    }
    approvals.approve_announcement(candidate["candidateId"], draft)
    report = preflight.run_preflight(candidate["candidateId"], scope="announcement", transport=transport, now=NOW)
    result = release.execute_announcement_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] == "ALREADY_EXISTS", f"duplicate status: {result['status']}")
    ok(result["displayStatus"] == "ALREADY EXISTS — NO WRITE", "duplicate display status")
    ok(transport._write_counts["POST"] == 0, "duplicate produced no write")


def test_ambiguous_announcement_is_blocked() -> None:
    candidate = freeze()
    transport = seed_transport()
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Homeroom Newsletter", body="Hello families.")
    for index, message in enumerate(("<p>one</p>", "<p>two</p>"), start=1):
        transport.announcements[f"topic-{index}"] = {
            "id": f"topic-{index}", "course_id": COURSE, "title": draft["title"],
            "message": message, "published": True, "delayed_post_at": None, "posted_at": "now",
        }
    approvals.approve_announcement(candidate["candidateId"], draft)
    report = preflight.run_preflight(candidate["candidateId"], scope="announcement", transport=transport, now=NOW)
    ok(not report["ready"], "ambiguous duplicates block preflight")
    expect_error(
        lambda: release.execute_announcement_release(
            candidate["candidateId"], preflight_id=report["preflightId"],
            confirmation=f"PUBLISH {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
        ),
        "PREFLIGHT_INVALID", "ambiguous release",
    )
    ok(transport._write_counts["POST"] == 0, "ambiguous release produced no write")


def test_same_title_changed_body_requires_reuse_policy() -> None:
    candidate = freeze()
    transport = seed_transport()
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Homeroom Newsletter", body="Hello families.")
    transport.announcements["topic-old"] = {
        "id": "topic-old", "course_id": COURSE, "title": draft["title"],
        "message": "<p>Different body</p>", "published": True, "delayed_post_at": None, "posted_at": "now",
    }
    approvals.approve_announcement(candidate["candidateId"], draft)
    report = preflight.run_preflight(candidate["candidateId"], scope="announcement", transport=transport, now=NOW)
    ok(not report["ready"], "same-title different body blocks create policy")
    ok(transport._write_counts["POST"] == 0, "no write on title/body conflict")


# --------------------------------------------------------------------------- targets & output


def test_target_resolution_and_duplicate_detection() -> None:
    transport = seed_transport()
    resolved = targets.resolve_target(WEEK, client=transport)
    ok(resolved["status"] == "SIMULATED_READ_ONLY" and resolved["liveVerified"] is False, "a fake target resolution is explicitly simulated")
    ok(resolved["pageId"] == PAGE_ID, "resolved page id")

    transport.pages[(COURSE, slug() + "-duplicate")] = dict(transport.pages[(COURSE, slug())], page_id="page-dup")
    # Force a second match by exposing the same url under another key.
    transport.pages[(COURSE, slug() + "-duplicate")]["url"] = slug()
    duplicate = targets.resolve_target(WEEK, client=transport)
    ok(duplicate["status"] == "TARGET_DUPLICATE", f"duplicate target status: {duplicate['status']}")


def test_service_integration_freezes_and_supersedes() -> None:
    from scripts.newsletter_studio import service

    baseline_dir = targets.OUTBOX_ROOT / WEEK.lower() / "baseline"
    baseline_dir.mkdir(parents=True, exist_ok=True)
    (baseline_dir / "Homeroom.json").write_text(
        __import__("json").dumps({
            "url": slug(), "page_id": PAGE_ID, "title": PAGE_TITLE,
            "body": BASELINE_BODY, "published": True, "front_page": False,
        }),
        encoding="utf-8",
    )
    draft = {
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome back."]},
        "importantDates": [{"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny accessories."}],
        "birthdays": {"include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
        "holidayTrackOut": {"lead": "Winter track-out is near.", "items": ["Track Out runs December 21 through January 8."], "closing": ""},
    }
    service.save_draft(WEEK, draft)
    first = service.freeze_publication_candidate(WEEK)
    candidate = first["candidate"]
    ok(candidate["target"]["pageId"] == PAGE_ID, "service froze the baseline target")
    ok(first["state"]["liveWritesEnabled"] is False, "service reports live writes disabled")

    service.approve_publication(WEEK, "page")
    state = service.publishing_state(WEEK)
    ok(state["pageApprovalState"]["valid"], f"service page approval valid: {state['pageApprovalState']['reasons']}")

    draft["teacherGreeting"]["paragraphs"] = ["A revised welcome back."]
    service.save_draft(WEEK, draft)
    second = service.freeze_publication_candidate(WEEK)
    ok(second["candidate"]["revision"] == candidate["revision"] + 1, "service froze a new revision")
    prior = approvals.load_approval(candidate["candidateId"], "page")
    ok(prior and prior["status"] == "REVOKED", "new revision revoked the prior approval")

    # Full service dry-run: preflight, release, and default reconciliation must
    # audit the released body, not the pre-write baseline.
    service.approve_publication(WEEK, "page")
    preflight_report = service.run_publication_preflight(WEEK, scope="page")["preflight"]
    ok(preflight_report["transport"] == "fake", "service preflight used the fake transport")
    release_report = service.execute_publication(
        WEEK, scope="page", preflight_id=preflight_report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE",
    )["release"]
    ok(release_report["status"] == "PUBLISHED_VERIFIED", f"service page release: {release_report['status']}")
    reconciled = service.reconcile_publication(WEEK, release_report["releaseId"])["release"]
    ok(reconciled["status"] == "PUBLISHED_VERIFIED", f"default dry-run reconciliation: {reconciled['status']}")


def test_no_temp_files_or_stray_locks() -> None:
    locks = list((models.RELEASE_ROOT / "locks").glob("*.lock")) if (models.RELEASE_ROOT / "locks").exists() else []
    ok(not locks, f"no stray release locks: {[p.name for p in locks]}")
    leftovers = list(models.PUBLISH_ROOT.rglob(".tmp-*")) if models.PUBLISH_ROOT.exists() else []
    ok(not leftovers, f"no temp files left behind: {[p.name for p in leftovers]}")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-D publishing tests")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
