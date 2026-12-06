#!/usr/bin/env python3
"""NS3-H release-preflight accuracy tests.

Synthetic candidate only; no network and no Canvas writes.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3h-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
os.environ["NEWSLETTER_STUDIO_DEPLOYMENTS"] = str(WORK / "deployments")

from scripts.canvas_llm_deploy.client import FakeDeployClient  # noqa: E402
from scripts.newsletter_studio.publishing import announcements, approvals, models, preflight, scopes, targets  # noqa: E402

FAILURES: list[str] = []
WEEK = "Q2W9"
COURSE = 26429
PAGE_ID = "synthetic-page-q2w9"
SLUG = "q2w9-december-14-18-2026"
TITLE = "Q2W9 - December 14–18, 2026"
BASELINE = "<p>agenda placeholder</p>"
HTML = "<h1>Synthetic release candidate</h1>"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def fake_transport() -> FakeDeployClient:
    transport = FakeDeployClient(courses={COURSE: {"id": COURSE, "name": "Homeroom - 4th Grade", "workflow_state": "available"}})
    transport.pages[(COURSE, SLUG)] = {
        "page_id": PAGE_ID, "url": SLUG, "course_id": COURSE, "title": TITLE,
        "body": BASELINE, "published": True, "front_page": False,
    }
    return transport


def freeze_candidate(*, print_status: str = "PASS", course: int = COURSE) -> dict:
    content_hash = models.sha_text(HTML)
    target = {
        "course": {"courseId": course, "courseName": "Homeroom", "subjectId": "homeroom", "canonicalPrefix": "NEWSLETTER"},
        "courseId": course, "pageId": PAGE_ID, "pageSlug": SLUG, "pageTitle": TITLE,
        "published": True, "frontPage": False, "evidenceSource": "test-fixture",
        "liveVerified": True, "status": "LIVE_VERIFIED", "baselineBodySha256": models.sha_text(BASELINE),
    }
    preview = {
        "html": HTML, "printPreview": "<html><body>print</body></html>",
        "fingerprint": {"contentHash": content_hash, "structureHash": "structure", "sectionCount": 18, "linkCount": 11},
        "printFingerprint": {"sourceFingerprint": content_hash},
        "summary": {"validationResult": "PASS", "quickLinks": 11, "contrastFailures": 0, "checks": [], "sections": {"missing": []}},
    }
    return models.freeze_candidate(
        week=WEEK, plan={"theme": {"id": "christmas-evergreen"}}, preview=preview,
        preparation={"events": [], "eventSummary": {"verified": 0, "needsVerification": 0, "conflicts": 0}, "sources": []},
        target=target,
        print_certification={"status": print_status, "pages": 4, "pageSize": {"width": 612, "height": 792}, "findings": []},
    )


class LiveLikeReadOnly(FakeDeployClient):
    """Fake store that declares the canonical read-only transport kind."""

    transport = "read-only"


def test_target_resolution_distinguishes_live_from_fake() -> None:
    fake = targets.resolve_target(WEEK, client=fake_transport())
    ok(fake["status"] == "SIMULATED_READ_ONLY" and fake["liveVerified"] is False, "fake target resolution is simulated")
    live_client = LiveLikeReadOnly(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    live_client.pages[(COURSE, SLUG)] = dict(fake_transport().pages[(COURSE, SLUG)])
    live = targets.resolve_target(WEEK, client=live_client)
    ok(live["status"] == "LIVE_VERIFIED" and live["liveVerified"] is True, "read-only client target resolution is live")


def test_preflight_is_ready_except_for_owner_approval() -> None:
    candidate = freeze_candidate()
    transport = fake_transport()
    report = preflight.run_preflight(
        candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE, transport=transport,
        now=NOW, current_verification_hash=candidate["verificationHash"],
    )
    checks = {item["id"]: item for item in report["checks"]}
    ok(checks["print-document"]["status"] == "PASS", "print certification status satisfies the document check")
    ok(checks["print-pdf"]["status"] == "PASS", "print PDF certification is PASS")
    ok(checks["source-verification"]["status"] == "PASS", "verification evidence matches the frozen candidate")
    ok(checks["live-baseline"]["status"] == "PASS", "before-state matches the candidate baseline")
    ok(checks["target-identity"]["status"] == "PASS", "target identity matches")
    ok(report["canvasWrites"] == 0, "preflight performs no write")
    ok([item["id"] for item in report["failures"]] == ["teacher-approval"], f"only the owner approval gate fails: {[i['id'] for i in report['failures']]}")


def test_announcement_preflight_ignores_page_body_and_front_page_state() -> None:
    candidate = freeze_candidate()
    transport = fake_transport()
    # Simulate the page having already been released and selected as front page.
    transport.pages[(COURSE, SLUG)]["body"] = HTML
    transport.pages[(COURSE, SLUG)]["front_page"] = True
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Homeroom Newsletter", body="Hello families.")
    approvals.approve_operation(
        candidate["candidateId"], scopes.ANNOUNCEMENT_CREATE,
        operation=scopes.OPERATION_CREATE_ANNOUNCEMENT, announcement=draft, approver="test",
    )
    report = preflight.run_preflight(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_CREATE, transport=transport,
        now=NOW, current_verification_hash=candidate["verificationHash"],
    )
    checks = {item["id"]: item for item in report["checks"]}
    ok(checks["target-resolution"]["status"] == "PASS", "announcement target check does not reject a front-page page")
    ok("live-baseline" not in checks, "announcement preflight does not compare the page before-state")
    ok(report["ready"], f"announcement preflight is ready after page/front-page changes: {[i['id'] for i in report['failures']]}")


def test_print_failure_is_not_reported_as_a_document_pass() -> None:
    candidate = freeze_candidate(print_status="FAIL")
    report = preflight.run_preflight(
        candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE, transport=fake_transport(),
        now=NOW, current_verification_hash=candidate["verificationHash"],
    )
    checks = {item["id"]: item for item in report["checks"]}
    ok(checks["print-document"]["status"] != "PASS", "failed print certification is not a document PASS")
    ok(checks["print-pdf"]["status"] != "PASS", "failed print certification is not a PDF PASS")


def test_announcement_course_must_be_the_homeroom_course() -> None:
    candidate = freeze_candidate(course=99999)
    draft = announcements.prepare(candidate["candidateId"], title="Wrong course announcement", body="Body.")
    approvals.approve_operation(
        candidate["candidateId"], scopes.ANNOUNCEMENT_CREATE,
        operation=scopes.OPERATION_CREATE_ANNOUNCEMENT, announcement=draft, approver="test",
    )
    report = preflight.run_preflight(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_CREATE, transport=fake_transport(),
        now=NOW, current_verification_hash=candidate["verificationHash"],
    )
    checks = {item["id"]: item for item in report["checks"]}
    ok(checks["target-resolution"]["status"] == "FAIL", "announcement preflight rejects a non-Homeroom course")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-H release-preflight tests")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
