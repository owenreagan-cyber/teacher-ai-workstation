#!/usr/bin/env python3
"""NS3-E production-readiness tests.

Offline and deterministic. Fake transport and local fixtures only. Live Canvas
writes must remain at zero; every live entry point is asserted to fail closed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3e-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
os.environ["NEWSLETTER_STUDIO_DEPLOYMENTS"] = str(WORK / "deployments")

from scripts.canvas_llm_deploy.client import DeployClientError, FakeDeployClient  # noqa: E402
from scripts.newsletter_studio import automation  # noqa: E402
from scripts.newsletter_studio.publishing import (  # noqa: E402
    announcements,
    approvals,
    audit,
    front_page,
    models,
    preflight,
    release,
    scopes,
    targets,
    transport as transport_boundary,
    verification,
)

FAILURES: list[str] = []
WEEK = "Q2W9"
COURSE = 26429
PAGE_ID = "page-26429-weekly"
PAGE_TITLE = "Q2W9 - December 14–18, 2026"
BASELINE_BODY = "<h1>Previous newsletter</h1><p>Baseline content.</p>"
HTML = "<h1>Q2W9 Homeroom Newsletter</h1><p>New content.</p>"
PRINT_HTML = "<html><body>print edition</body></html>"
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


def target(body: str = BASELINE_BODY, **overrides) -> dict:
    value = {
        "course": {"courseId": COURSE, "courseName": "Homeroom", "subjectId": "homeroom", "canonicalPrefix": "NEWSLETTER"},
        "courseId": COURSE, "pageId": PAGE_ID, "pageSlug": slug(), "pageTitle": PAGE_TITLE,
        "published": True, "frontPage": False, "evidenceSource": "test-fixture",
        "liveVerified": True, "status": "LIVE_VERIFIED", "baselineBodySha256": models.sha_text(body),
    }
    value.update(overrides)
    return value


def preview(html: str = HTML) -> dict:
    content_hash = models.sha_text(html)
    return {
        "html": html, "printPreview": PRINT_HTML,
        "fingerprint": {"contentHash": content_hash, "structureHash": "structure-hash", "sectionCount": 8, "linkCount": 24},
        "printFingerprint": {"sourceFingerprint": content_hash},
        "summary": {
            "validationResult": "PASS", "quickLinks": 11, "contrastFailures": 0,
            "checks": [], "sections": {"missing": []},
        },
    }


def freeze(*, html: str = HTML, body: str = BASELINE_BODY) -> dict:
    return models.freeze_candidate(
        week=WEEK, plan={"theme": {"id": "christmas-evergreen"}, "layout": "classic", "design": {}},
        preview=preview(html), preparation={"events": [], "eventSummary": {"verified": 0, "needsVerification": 0, "conflicts": 0}, "sources": []},
        target=target(body),
    )


def expect_error(func, code: str, label: str) -> None:
    try:
        func()
        ok(False, f"{label} should have failed")
    except models.PublishingError as exc:
        ok(exc.code == code, f"{label} error code: {exc.code} (expected {code})")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"{label} raised {type(exc).__name__}: {exc}")


def ready_page(*, html: str = HTML) -> tuple[dict, FakeDeployClient, dict]:
    candidate = freeze(html=html)
    transport = seed_transport()
    approvals.approve_operation(
        candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_UPDATE_PAGE_BODY,
        expected_before_state_sha256=target()["baselineBodySha256"],
    )
    report = preflight.run_preflight(candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE, transport=transport, now=NOW)
    ok(report["ready"], f"operation page preflight ready: {[c['id'] for c in report['failures']]}")
    return candidate, transport, report


# --------------------------------------------------------------------------- scopes


def test_scope_model_is_explicit_and_distinct() -> None:
    expected = {
        scopes.PAGE_BODY_UPDATE: scopes.OPERATION_UPDATE_PAGE_BODY,
        scopes.FRONT_PAGE_SELECTION: scopes.OPERATION_SET_FRONT_PAGE,
        scopes.ANNOUNCEMENT_CREATE: scopes.OPERATION_CREATE_ANNOUNCEMENT,
        scopes.ANNOUNCEMENT_UPDATE: scopes.OPERATION_UPDATE_ANNOUNCEMENT,
        scopes.ANNOUNCEMENT_SCHEDULE: scopes.OPERATION_SCHEDULE_ANNOUNCEMENT,
        scopes.ROLLBACK_EXECUTE: scopes.OPERATION_RESTORE_PAGE,
    }
    for scope, operation in expected.items():
        ok(scopes.definition(scope)["operation"] == operation, f"{scope} maps to {operation}")
        scopes.assert_operation(scope, operation)
    operations = set(expected.values())
    ok(len(operations) == 6, "all six operations are distinct")
    ok(scopes.normalize_scope("page") == scopes.PAGE_BODY_UPDATE, "legacy page scope normalizes")
    ok(scopes.normalize_scope("announcement") == scopes.ANNOUNCEMENT_CREATE, "legacy announcement scope normalizes")
    for wrong in (
        (scopes.PAGE_BODY_UPDATE, scopes.OPERATION_SET_FRONT_PAGE),
        (scopes.FRONT_PAGE_SELECTION, scopes.OPERATION_UPDATE_PAGE_BODY),
        (scopes.ANNOUNCEMENT_CREATE, scopes.OPERATION_UPDATE_ANNOUNCEMENT),
        (scopes.ANNOUNCEMENT_UPDATE, scopes.OPERATION_CREATE_ANNOUNCEMENT),
        (scopes.PAGE_BODY_UPDATE, scopes.OPERATION_RESTORE_PAGE),
    ):
        expect_error(lambda w=wrong: scopes.assert_operation(*w), "WRONG_OPERATION_SCOPE", f"{wrong[0]} cannot do {wrong[1]}")


def test_approvals_are_not_interchangeable() -> None:
    candidate = freeze()
    approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    fps = approvals.validate_operation_approval(
        candidate, scopes.FRONT_PAGE_SELECTION, operation=scopes.OPERATION_SET_FRONT_PAGE,
        now=NOW, target={**target(), "currentFrontPageId": None},
    )
    ok(not fps["valid"], "page-body approval does not authorize front-page selection")
    rollback = approvals.validate_operation_approval(
        candidate, scopes.ROLLBACK_EXECUTE, operation=scopes.OPERATION_RESTORE_PAGE,
        now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"],
    )
    ok(not rollback["valid"], "page-body approval does not authorize rollback")


# --------------------------------------------------------------------------- approval binding


def test_approval_expiry_and_revocation() -> None:
    candidate = freeze()
    approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    valid = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(valid["valid"], f"page-body approval valid: {valid['reasons']}")
    expired = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW + timedelta(hours=9), target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(not expired["valid"] and any("expired" in reason for reason in expired["reasons"]), "approval expires")
    approvals.revoke_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE)
    revoked = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(not revoked["valid"], "revoked approval is invalid")


def test_approval_rejects_changed_candidate_target_and_source() -> None:
    candidate = freeze()
    approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    moved = target(pageId="page-other")
    changed_target = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=moved, before_state_sha256=moved["baselineBodySha256"])
    ok(not changed_target["valid"] and any("page" in reason for reason in changed_target["reasons"]), "approval rejects a changed page")

    wrong_course = target(courseId=100, course={"courseId": 100})
    cross_course = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=wrong_course, before_state_sha256=wrong_course["baselineBodySha256"])
    ok(not cross_course["valid"], "approval rejects a cross-course replay")

    drifted = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=models.sha_text("different live body"))
    ok(not drifted["valid"] and any("before-state" in reason for reason in drifted["reasons"]), "approval rejects a changed live before-state")

    tampered = dict(candidate, htmlSha256="0" * 64)
    changed_html = approvals.validate_operation_approval(tampered, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(not changed_html["valid"], "approval rejects changed candidate HTML")

    reverified = dict(candidate, verificationHash="1" * 64)
    changed_verification = approvals.validate_operation_approval(reverified, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(not changed_verification["valid"] and any("verification" in reason for reason in changed_verification["reasons"]), "approval rejects changed editorial verification")


def test_approval_rejects_forgery_and_replay() -> None:
    candidate = freeze()
    record = approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                         operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                         expected_before_state_sha256=target()["baselineBodySha256"])
    forged = json.loads(json.dumps(record))
    forged["pageId"] = "page-attacker"
    forged_result = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), approval=forged, before_state_sha256=target()["baselineBodySha256"])
    ok(not forged_result["valid"], "forged approval target is rejected")

    stale = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(stale["valid"], "fresh approval valid before consumption")
    approvals.consume_nonce(record)
    replayed = approvals.validate_operation_approval(candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(not replayed["valid"] and any("already been used" in reason for reason in replayed["reasons"]), "approval nonce replay is rejected")
    expect_error(lambda: approvals.consume_nonce(record), "APPROVAL_REPLAY", "double consumption")


def test_new_revision_supersedes_approval() -> None:
    first = freeze(html="<p>scope revision one</p>")
    approvals.approve_operation(first["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    second = freeze(html="<p>scope revision two</p>")
    stale = approvals.validate_operation_approval(second, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"])
    ok(not stale["valid"], "prior revision approval does not apply to a new candidate")


def test_cross_week_approval_replay_is_rejected() -> None:
    candidate = freeze()
    approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    other = models.freeze_candidate(
        week="Q2W10",
        plan={"theme": {"id": "christmas-evergreen"}, "layout": "classic", "design": {}},
        preview=preview("<p>week ten candidate</p>"),
        preparation={"events": [], "eventSummary": {"verified": 0, "needsVerification": 0, "conflicts": 0}, "sources": []},
        target=target(),
    )
    ok(other["week"] == "Q2W10" and other["candidateId"] != candidate["candidateId"], "second week candidate exists")
    record = approvals.load_approval(candidate["candidateId"], scopes.PAGE_BODY_UPDATE)
    replay = approvals.validate_operation_approval(
        other, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY,
        now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"], approval=record,
    )
    ok(not replay["valid"], "approval cannot be replayed on another week's candidate")
    ok(any("different candidate" in reason or "not stored" in reason for reason in replay["reasons"]), "cross-week replay is explained")


# --------------------------------------------------------------------------- transport boundary


def test_live_transport_is_unconditionally_unavailable() -> None:
    ok(transport_boundary.BUILD_SUPPORTS_LIVE_WRITES is False, "build constant disables live writes")
    signals = {
        "NEWSLETTER_STUDIO_LIVE": "1", "NEWSLETTER_STUDIO_LIVE_WRITES": "true",
        "CANVAS_LLM_LIVE_WRITES": "yes", "CANVAS_LLM_DEPLOYMENT_MODE": "live", "LIVE": "on",
    }
    old = {key: os.environ.get(key) for key in signals}
    try:
        os.environ.update(signals)
        expect_error(lambda: transport_boundary.build_transport(mode="production"), "LIVE_WRITES_DISABLED", "production transport with local flags")
        expect_error(lambda: transport_boundary.build_transport(mode="live", fake=seed_transport()), "LIVE_WRITES_DISABLED", "live mode with injected fake")
        expect_error(lambda: transport_boundary.GuardedProductionTransport(authorization=None), "LIVE_WRITES_DISABLED", "guarded production constructor")
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    fake = transport_boundary.build_transport(mode="fake")
    ok(fake.transport == "fake", "fake transport remains available for simulation")
    ok(transport_boundary.describe_activation()["liveWritesEnabled"] is False, "activation report is disabled")


def test_authorization_binds_every_dimension_and_is_single_use() -> None:
    candidate = freeze()
    approval = approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                           operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                           expected_before_state_sha256=target()["baselineBodySha256"])
    authorization = transport_boundary.issue_authorization(
        candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE, approval=approval,
        object_id=PAGE_ID, object_slug=slug(), before_state_sha256=target()["baselineBodySha256"],
    )
    reasons = transport_boundary.validate_authorization(
        authorization, candidate_id=candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_UPDATE_PAGE_BODY, course_id=COURSE, object_id=PAGE_ID,
        before_state_sha256=target()["baselineBodySha256"], now=datetime.now(timezone.utc),
    )
    ok(any("not issued by a live-write-enabled build" in reason for reason in reasons), "authorization cannot enable a live build")
    wrong_object = transport_boundary.validate_authorization(
        authorization, candidate_id=candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_UPDATE_PAGE_BODY, course_id=COURSE, object_id="page-other",
        before_state_sha256=target()["baselineBodySha256"],
    )
    ok(any("object" in reason for reason in wrong_object), "authorization rejects another object")
    wrong_operation = transport_boundary.validate_authorization(
        authorization, candidate_id=candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_SET_FRONT_PAGE, course_id=COURSE, object_id=PAGE_ID,
        before_state_sha256=target()["baselineBodySha256"],
    )
    ok(any("operation" in reason for reason in wrong_operation), "authorization rejects another operation")
    transport_boundary.consume_authorization(authorization)
    replayed = transport_boundary.validate_authorization(
        authorization, candidate_id=candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_UPDATE_PAGE_BODY, course_id=COURSE, object_id=PAGE_ID,
        before_state_sha256=target()["baselineBodySha256"],
    )
    ok(any("already been consumed" in reason for reason in replayed), "authorization replay is rejected")
    allowlist = transport_boundary.TransportAllowlist.for_authorization(authorization)
    expect_error(lambda: allowlist.assert_allowed(course_id=1, object_id=PAGE_ID, operation=scopes.OPERATION_UPDATE_PAGE_BODY), "OPERATION_NOT_AUTHORIZED", "allowlist rejects another course")
    expect_error(lambda: allowlist.assert_allowed(course_id=COURSE, object_id=PAGE_ID, operation=scopes.OPERATION_SET_FRONT_PAGE), "OPERATION_NOT_AUTHORIZED", "allowlist rejects another operation")


def test_every_release_entry_point_rejects_live() -> None:
    candidate, transport, report = ready_page()
    expect_error(lambda: release.execute_page_release(candidate["candidateId"], preflight_id=report["preflightId"], confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW, live=True), "LIVE_WRITES_DISABLED", "live page release")
    expect_error(lambda: release.execute_announcement_release(candidate["candidateId"], preflight_id=report["preflightId"], confirmation=f"PUBLISH {WEEK} ANNOUNCEMENT", transport=transport, now=NOW, live=True), "LIVE_WRITES_DISABLED", "live announcement release")
    expect_error(lambda: front_page.execute_front_page_release(candidate["candidateId"], preflight_id=report["preflightId"], confirmation=f"SET {WEEK} FRONT PAGE", transport=transport, now=NOW, live=True), "LIVE_WRITES_DISABLED", "live front-page release")
    expect_error(lambda: release.execute_announcement_operation_release(candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, preflight_id=report["preflightId"], confirmation=f"UPDATE {WEEK} ANNOUNCEMENT", transport=transport, now=NOW, live=True), "LIVE_WRITES_DISABLED", "live announcement update")
    expect_error(lambda: release.simulate_rollback(candidate["candidateId"], release_id="rel-x", approval={}, transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW, live=True), "LIVE_WRITES_DISABLED", "live rollback")


# --------------------------------------------------------------------------- read-only verification


class ReadOnlyFixture(FakeDeployClient):
    transport = "fixture-read-only"

    @classmethod
    def from_client(cls, client: FakeDeployClient) -> "ReadOnlyFixture":
        fixture = cls(courses=client.courses)
        fixture.pages = dict(client.pages)
        return fixture


def test_verification_reports_fixture_as_not_live() -> None:
    client = seed_transport()
    report = verification.verify_target(WEEK, client=ReadOnlyFixture.from_client(client), evidence="fixture", cache=False)
    implicit = verification.verify_target(WEEK, client=ReadOnlyFixture.from_client(client), cache=False)
    ok(implicit["evidence"] == "fixture" and implicit["liveVerified"] is False, "a client alone never implies live evidence")
    ok(report["page"]["status"] == verification.STATUS_PAGE_VERIFIED, f"fixture page verified: {report['page']}")
    ok(report["liveVerified"] is False, "a fixture is never reported as live verified")
    ok(report["verificationClass"] == "FIXTURE", "verification class is FIXTURE")
    ok(report["canvasWrites"] == 0, "verification performs no Canvas write")
    ok(report["frontPage"]["status"] == verification.STATUS_FRONT_PAGE_VERIFIED, "front page state is read")
    ok(report["announcement"]["status"] == verification.STATUS_ANNOUNCEMENT_VERIFIED, "announcement metadata is read")


def test_verification_reports_missing_and_ambiguous_sources() -> None:
    unavailable = verification.verify_target(WEEK, client=None, evidence="none", cache=False)
    ok(unavailable["targetStatus"] == verification.STATUS_SOURCE_UNAVAILABLE, "no client reports source unavailable")
    ok(unavailable["liveVerified"] is False, "unavailable source is not live verified")

    empty = ReadOnlyFixture(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    missing = verification.verify_target(WEEK, client=empty, evidence="fixture", cache=False)
    ok(missing["targetStatus"] == verification.STATUS_TARGET_MISMATCH, "missing page reports target mismatch")

    duplicate = seed_transport()
    duplicate.pages[(COURSE, slug() + "-dup")] = dict(duplicate.pages[(COURSE, slug())], page_id="page-dup")
    duplicate.pages[(COURSE, slug() + "-dup")]["url"] = slug()
    ambiguous = verification.verify_target(WEEK, client=duplicate, evidence="fixture", cache=False)
    ok(ambiguous["targetStatus"] == verification.STATUS_AMBIGUOUS_TARGET, "duplicate slug reports ambiguous target")

    class Broken(ReadOnlyFixture):
        def get_course(self, course_id):
            raise RuntimeError("unauthorized")

    broken = verification.verify_target(WEEK, client=Broken(courses={COURSE: {"id": COURSE}}), evidence="live", cache=False)
    ok(broken["targetStatus"] == verification.STATUS_SOURCE_UNAVAILABLE, "failed authentication reports source unavailable")
    ok(broken["liveVerified"] is False, "failed live read is never marked verified")


def test_read_only_view_blocks_mutations() -> None:
    view = verification.ReadOnlyCanvasView(seed_transport())
    ok(callable(view.list_pages), "read methods pass the guard")
    for method in ("update_page", "set_front_page", "create_announcement", "update_announcement", "request"):
        expect_error(lambda m=method: getattr(view, m), "READ_ONLY_VIOLATION", f"guard blocks {method}")
    ok(view.issued() == ["list_pages"], "guard records only issued read methods")


def test_concurrent_release_is_blocked_by_the_lock() -> None:
    candidate, transport, report = ready_page(html="<p>lock probe</p>")
    lock = preflight.lock_path(candidate["candidateId"], scopes.PAGE_BODY_UPDATE)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("busy", encoding="utf-8")
    try:
        expect_error(
            lambda: release.execute_page_release(
                candidate["candidateId"], preflight_id=report["preflightId"],
                confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
                scope=scopes.PAGE_BODY_UPDATE,
            ),
            "RELEASE_IN_PROGRESS", "concurrent release",
        )
    finally:
        lock.unlink(missing_ok=True)
    ok(transport._write_counts["PUT"] == 0, "a blocked concurrent release performs no write")


def test_service_rejects_live_requests() -> None:
    from scripts.newsletter_studio import service

    ensure_week_ready()
    try:
        service.execute_scope_release(
            WEEK, scopes.PAGE_BODY_UPDATE, preflight_id="pf-anything",
            confirmation=f"PUBLISH {WEEK} PAGE", live=True,
        )
        ok(False, "service live release should have failed")
    except service.StudioError as exc:
        ok(exc.code == "LIVE_WRITES_DISABLED", f"service live release code: {exc.code}")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"service live release raised {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- front page


def front_page_ready() -> tuple[dict, FakeDeployClient, dict]:
    candidate = freeze(html="<p>front page candidate</p>")
    transport = seed_transport()
    approvals.approve_operation(candidate["candidateId"], scopes.FRONT_PAGE_SELECTION,
                                operation=scopes.OPERATION_SET_FRONT_PAGE,
                                front_page_request=True, current_front_page_id=None)
    report = front_page.run_front_page_preflight(candidate["candidateId"], transport=transport, now=NOW)
    ok(report["ready"], f"front-page preflight ready: {[c['label'] for c in report['failures']]}")
    return candidate, transport, report


def test_front_page_selection_is_an_independent_verified_operation() -> None:
    candidate, transport, report = front_page_ready()
    result = front_page.execute_front_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"SET {WEEK} FRONT PAGE", transport=transport, now=NOW,
    )
    ok(result["status"] == "FRONT_PAGE_VERIFIED", f"front-page release status: {result['status']}")
    ok(result["canvasWrites"] == 1, "exactly one front-page write")
    ok(transport.pages[(COURSE, slug())]["front_page"] is True, "fake front page updated")
    ok(transport.pages[(COURSE, slug())]["body"] == BASELINE_BODY, "front-page selection did not change the page body")


def test_front_page_already_selected_produces_no_write() -> None:
    candidate, transport, report = front_page_ready()
    transport.pages[(COURSE, slug())]["front_page"] = True
    # A fresh approval is required because the current front page changed.
    approvals.approve_operation(candidate["candidateId"], scopes.FRONT_PAGE_SELECTION,
                                operation=scopes.OPERATION_SET_FRONT_PAGE,
                                front_page_request=True, current_front_page_id=PAGE_ID)
    report = front_page.run_front_page_preflight(candidate["candidateId"], transport=transport, now=NOW)
    result = front_page.execute_front_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"SET {WEEK} FRONT PAGE", transport=transport, now=NOW,
    )
    ok(result["status"] == "ALREADY_FRONT_PAGE", "already-selected front page is a no-op")
    ok(transport._write_counts["PUT"] == 0, "no write when the page is already the front page")


def test_front_page_rejects_wrong_scope_and_stale_approval() -> None:
    candidate = freeze(html="<p>front page scope checks</p>")
    transport = seed_transport()
    approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    blocked = front_page.run_front_page_preflight(candidate["candidateId"], transport=transport, now=NOW)
    ok(not blocked["ready"], "page-body approval cannot preflight a front-page change")
    ok(any(item["id"] == "scope-approval" for item in blocked["failures"]), "scope approval failure is reported")


def test_front_page_rejects_concurrent_change_and_bad_readback() -> None:
    candidate, transport, report = front_page_ready()
    approvals.revoke_operation(candidate["candidateId"], scopes.FRONT_PAGE_SELECTION)
    approvals.approve_operation(candidate["candidateId"], scopes.FRONT_PAGE_SELECTION,
                                operation=scopes.OPERATION_SET_FRONT_PAGE,
                                front_page_request=True, current_front_page_id=None)
    transport.pages[(COURSE, "other-page")] = {
        "page_id": "page-other", "url": "other-page", "course_id": COURSE,
        "title": "Other", "body": "x", "published": True, "front_page": True,
    }
    stale = front_page.run_front_page_preflight(candidate["candidateId"], transport=transport, now=NOW)
    ok(not stale["ready"], "concurrent front-page change invalidates the approval")

    class LyingTransport(FakeDeployClient):
        def set_front_page(self, course_id, page_id):
            self._write_counts["PUT"] += 1
            for (cid, _slug), page in self.pages.items():
                page["front_page"] = str(page.get("page_id")) == "page-someone-else"
            return None

    candidate2 = freeze(html="<p>front page readback</p>")
    lying = LyingTransport(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    lying.pages[(COURSE, slug())] = {
        "page_id": PAGE_ID, "url": slug(), "course_id": COURSE, "title": PAGE_TITLE,
        "body": BASELINE_BODY, "published": True, "front_page": False,
    }
    approvals.approve_operation(candidate2["candidateId"], scopes.FRONT_PAGE_SELECTION,
                                operation=scopes.OPERATION_SET_FRONT_PAGE,
                                front_page_request=True, current_front_page_id=None)
    report2 = front_page.run_front_page_preflight(candidate2["candidateId"], transport=lying, now=NOW)
    result = front_page.execute_front_page_release(
        candidate2["candidateId"], preflight_id=report2["preflightId"],
        confirmation=f"SET {WEEK} FRONT PAGE", transport=lying, now=NOW,
    )
    ok(result["status"] == "PARTIAL_UNKNOWN", f"front-page readback mismatch is flagged: {result['status']}")
    ok(result["reconciliationRequired"] is True, "front-page mismatch requires reconciliation")


# --------------------------------------------------------------------------- announcements


def announcement_candidate() -> tuple[dict, FakeDeployClient, dict]:
    candidate = freeze(html="<p>announcement candidate</p>")
    transport = seed_transport()
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Homeroom Newsletter", body="Hello families.\n\nWinter track-out begins soon.")
    return candidate, transport, draft


def test_reconciliation_decision_model() -> None:
    candidate, transport, draft = announcement_candidate()
    new = announcements.reconcile(candidate["candidateId"], transport=transport)
    ok(new["classification"] == "NEW" and new["decision"] == "CREATE_NEW", "0 matches → create")
    transport.announcements["topic-same"] = {
        "id": "topic-same", "course_id": COURSE, "title": draft["title"], "message": draft["messageHtml"],
        "published": True, "delayed_post_at": None, "posted_at": "now",
    }
    exact = announcements.reconcile(candidate["candidateId"], transport=transport)
    ok(exact["classification"] == "EXACT_MATCH" and exact["decision"] == "REUSE_EXISTING", "1 identical match → reuse")
    transport.announcements["topic-same"]["message"] = "<p>Different body</p>"
    changed = announcements.reconcile(candidate["candidateId"], transport=transport)
    ok(changed["classification"] == "TITLE_CHANGED_BODY" and changed["decision"] == "REQUIRE_UPDATE", "1 changed match → explicit update")
    transport.announcements["topic-second"] = dict(transport.announcements["topic-same"], id="topic-second")
    ambiguous = announcements.reconcile(candidate["candidateId"], transport=transport)
    ok(ambiguous["classification"] == "AMBIGUOUS" and ambiguous["decision"] == "BLOCK_RESOLVE", "2+ matches → block")


def test_update_requires_update_scope_and_never_overwrites_silently() -> None:
    candidate, transport, draft = announcement_candidate()
    transport.announcements["topic-prev"] = {
        "id": "topic-prev", "course_id": COURSE, "title": draft["title"],
        "message": "<p>Earlier body</p>", "published": True, "delayed_post_at": None, "posted_at": "now",
    }
    resolution = announcements.reconcile(candidate["candidateId"], transport=transport)
    announcements.bind_existing(candidate["candidateId"], resolution=resolution)
    draft = announcements.load(candidate["candidateId"])

    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_CREATE,
                                operation=scopes.OPERATION_CREATE_ANNOUNCEMENT, announcement=draft)
    create_approval = approvals.validate_operation_approval(
        candidate, scopes.ANNOUNCEMENT_CREATE, operation=scopes.OPERATION_CREATE_ANNOUNCEMENT,
        now=NOW, announcement=draft,
    )
    ok(create_approval["valid"], "create approval valid for create scope")
    update_with_create = approvals.validate_operation_approval(
        candidate, scopes.ANNOUNCEMENT_UPDATE, operation=scopes.OPERATION_UPDATE_ANNOUNCEMENT,
        now=NOW, announcement=draft,
    )
    ok(not update_with_create["valid"], "create approval does not authorize an update")

    changed = dict(draft, body="Changed after approval.", messageHtml=announcements.message_html("Changed after approval."))
    stale = approvals.validate_operation_approval(
        candidate, scopes.ANNOUNCEMENT_CREATE, operation=scopes.OPERATION_CREATE_ANNOUNCEMENT,
        now=NOW, announcement=changed,
    )
    ok(not stale["valid"], "changed announcement body invalidates approval")


def test_schedule_scope_and_dst_handling() -> None:
    spring = announcements.dst_info("2027-03-14T09:00")
    ok(spring["utc"] == "2027-03-14T13:00:00Z", "spring-forward day uses EDT")
    autumn = announcements.dst_info("2027-11-07T09:00")
    ok(autumn["utc"] == "2027-11-07T14:00:00Z", "fall-back day uses EST")
    ok(autumn["utcOffsetSeconds"] == -18000, "EST offset is -5h after fall back")
    ok(spring["utcOffsetSeconds"] == -14400, "EDT offset is -4h after spring forward")
    ambiguous = announcements.dst_info("2027-11-07T01:30")
    ok(ambiguous["ambiguous"] is True and ambiguous["alternateUtc"], "fall-back ambiguous hour is reported")
    expect_error(lambda: announcements.dst_info("2027-03-14T02:30"), "NONEXISTENT_LOCAL_TIME", "spring-forward nonexistent hour")

    candidate = freeze(html="<p>schedule scope</p>")
    draft = announcements.prepare(candidate["candidateId"], title="Q2W9 Schedule", body="Body.", scheduled_local=FUTURE_SCHEDULE)
    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_CREATE,
                                operation=scopes.OPERATION_CREATE_ANNOUNCEMENT, announcement=draft)
    schedule_missing = approvals.validate_operation_approval(
        candidate, scopes.ANNOUNCEMENT_SCHEDULE, operation=scopes.OPERATION_SCHEDULE_ANNOUNCEMENT,
        now=NOW, announcement=draft,
    )
    ok(not schedule_missing["valid"], "create approval does not authorize scheduling")

    scheduled = dict(draft, existingAnnouncementId="topic-x", beforeMessageSha256="0" * 64)
    approved = approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_SCHEDULE,
                                           operation=scopes.OPERATION_SCHEDULE_ANNOUNCEMENT, announcement=scheduled)
    valid = approvals.validate_operation_approval(candidate, scopes.ANNOUNCEMENT_SCHEDULE, operation=scopes.OPERATION_SCHEDULE_ANNOUNCEMENT, now=NOW, announcement=scheduled)
    ok(valid["valid"], f"schedule approval valid: {valid['reasons']}")
    changed_time = dict(scheduled, scheduledUtc="2030-01-05T21:00:00Z")
    stale = approvals.validate_operation_approval(candidate, scopes.ANNOUNCEMENT_SCHEDULE, operation=scopes.OPERATION_SCHEDULE_ANNOUNCEMENT, now=NOW, announcement=changed_time)
    ok(not stale["valid"], "changed delivery time invalidates schedule approval")


def test_simulated_update_and_reschedule_release() -> None:
    candidate, transport, draft = announcement_candidate()
    previous = announcements.message_html("Earlier body")
    transport.announcements["topic-prev"] = {
        "id": "topic-prev", "course_id": COURSE, "title": draft["title"], "message": previous,
        "published": True, "delayed_post_at": None, "posted_at": "now",
    }
    resolution = announcements.reconcile(candidate["candidateId"], transport=transport)
    announcements.bind_existing(candidate["candidateId"], resolution=resolution)
    draft = announcements.load(candidate["candidateId"])
    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_UPDATE,
                                operation=scopes.OPERATION_UPDATE_ANNOUNCEMENT, announcement=draft)
    report = preflight.run_operation_preflight(candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, transport=transport, now=NOW)
    ok(report["ready"], f"update preflight ready: {[c['id'] for c in report['failures']]}")
    result = release.execute_announcement_operation_release(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, preflight_id=report["preflightId"],
        confirmation=f"UPDATE {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] == "UPDATED_VERIFIED", f"update release status: {result['status']}")
    ok(transport.announcements["topic-prev"]["message"] == draft["messageHtml"], "live announcement body updated")
    ok(transport._write_counts["PUT"] == 1, "one announcement edit")
    ok(result["backup"]["messageSha256"] == models.sha_text(previous), "original announcement backed up")

    scheduled_draft = announcements.prepare(candidate["candidateId"], title=draft["title"], body=draft["body"], scheduled_local=FUTURE_SCHEDULE)
    announcements.bind_existing(candidate["candidateId"], resolution=announcements.reconcile(candidate["candidateId"], transport=transport))
    scheduled_draft = announcements.load(candidate["candidateId"])
    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_SCHEDULE,
                                operation=scopes.OPERATION_SCHEDULE_ANNOUNCEMENT, announcement=scheduled_draft)
    report2 = preflight.run_operation_preflight(candidate["candidateId"], scope=scopes.ANNOUNCEMENT_SCHEDULE, transport=transport, now=NOW)
    ok(report2["ready"], f"schedule preflight ready: {[c['id'] for c in report2['failures']]}")
    result2 = release.execute_announcement_operation_release(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_SCHEDULE, preflight_id=report2["preflightId"],
        confirmation=f"RESCHEDULE {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result2["status"] == "SCHEDULED_VERIFIED", f"reschedule status: {result2['status']}")
    ok(transport.announcements["topic-prev"]["delayed_post_at"] == scheduled_draft["scheduledUtc"], "delayed_post_at set from ET conversion")


def test_exact_match_reload_creates_nothing() -> None:
    candidate, transport, draft = announcement_candidate()
    transport.announcements["topic-exact"] = {
        "id": "topic-exact", "course_id": COURSE, "title": draft["title"], "message": draft["messageHtml"],
        "published": True, "delayed_post_at": None, "posted_at": "now",
    }
    resolution = announcements.reconcile(candidate["candidateId"], transport=transport)
    announcements.bind_existing(candidate["candidateId"], resolution=resolution)
    draft = announcements.load(candidate["candidateId"])
    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_UPDATE,
                                operation=scopes.OPERATION_UPDATE_ANNOUNCEMENT, announcement=draft)
    report = preflight.run_operation_preflight(candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, transport=transport, now=NOW)
    # Exact match is acceptable for the update path only as a no-op.
    result = release.execute_announcement_operation_release(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, preflight_id=report["preflightId"],
        confirmation=f"UPDATE {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] in ("ALREADY_EXISTS",), f"reload is a no-op: {result['status']}")
    ok(transport._write_counts["PUT"] == 0, "reload produced no write")


def test_announcement_html_is_rejected() -> None:
    candidate = freeze(html="<p>html guard</p>")
    expect_error(lambda: announcements.prepare(candidate["candidateId"], title="T", body="<script>alert(1)</script>"), "HTML_REJECTED", "raw HTML announcement")


# --------------------------------------------------------------------------- audit ledger


def test_audit_chain_appends_and_verifies() -> None:
    before = audit.verify()
    first = audit.record("TARGET_VERIFIED", week=WEEK, candidate_id="cand-audit", scope=scopes.PAGE_BODY_UPDATE,
                         operation=scopes.OPERATION_UPDATE_PAGE_BODY, target={"courseId": COURSE, "pageId": PAGE_ID},
                         transport="fake", result="VERIFIED", detail="read-only verification",
                         metadata={"bearerToken": "should-not-appear"})
    second = audit.record("PREFLIGHT_PASSED", week=WEEK, candidate_id="cand-audit", result="PASS")
    audit.record("PREFLIGHT_STARTED", week=WEEK, candidate_id="cand-audit", result="RECORDED")
    audit.record("READBACK_MATCHED", week=WEEK, candidate_id="cand-audit", result="MATCHED")
    ok(second["sequence"] == first["sequence"] + 1, "audit sequence increments")
    ok(second["prevHash"] == first["eventHash"], "audit events hash-chain")
    ok(first["metadata"]["bearerToken"] == "[redacted]", "sensitive metadata is redacted")
    health = audit.verify()
    ok(health["ok"] and health["events"] >= before["events"] + 2, f"ledger verifies: {health['detail']}")


def test_audit_detects_tampering_and_deletion() -> None:
    path = audit.EVENTS_FILE
    original = path.read_bytes()
    try:
        lines = original.decode("utf-8").splitlines()
        ok(len(lines) >= 3, "enough events for tamper test")
        tampered = list(lines)
        event = json.loads(tampered[1])
        event["detail"] = "silently edited"
        tampered[1] = json.dumps(event, sort_keys=True, separators=(",", ":"))
        path.write_text("\n".join(tampered) + "\n", encoding="utf-8")
        broken = audit.verify()
        ok(not broken["ok"], "edited event breaks verification")
        ok(broken["status"] == "TAMPERED_OR_CORRUPT", "tamper status is explicit")
        expect_error(lambda: audit.require_healthy(), "AUDIT_LEDGER_ERROR", "publication blocked on broken ledger")

        deleted = list(lines)
        del deleted[1]
        path.write_text("\n".join(deleted) + "\n", encoding="utf-8")
        gap = audit.verify()
        ok(not gap["ok"], "deleted event breaks the chain")
        expect_error(lambda: audit.record("PREFLIGHT_STARTED", week=WEEK, result="RECORDED"), "AUDIT_LEDGER_ERROR", "append onto a broken chain")

        path.write_bytes(original)
        tail_removed = original.decode("utf-8").splitlines()[:-1]
        path.write_text("\n".join(tail_removed) + "\n", encoding="utf-8")
        tail = audit.verify()
        ok(not tail["ok"], "deleting the newest event breaks the head anchor")
        ok(any("head" in item.get("reason", "") for item in tail["failures"]), "tail truncation is explained as a head mismatch")
        expect_error(lambda: audit.record("PREFLIGHT_STARTED", week=WEEK, result="RECORDED"), "AUDIT_LEDGER_ERROR", "tail truncation cannot be healed by appending")

        path.write_bytes(original)
        head_path = audit.HEAD_FILE
        head_backup = head_path.read_bytes()
        head_path.unlink()
        missing_head = audit.verify()
        ok(not missing_head["ok"], "a missing head anchor fails verification")
        ok(missing_head.get("headAnchored") is False, "missing head is surfaced explicitly")
        head_path.write_bytes(head_backup)
    finally:
        path.write_bytes(original)
    ok(audit.verify()["ok"], "ledger verifies again after restoration")


def test_audit_supports_concurrency_and_process_restart() -> None:
    errors: list[str] = []

    def writer(index: int) -> None:
        try:
            audit.record("PREFLIGHT_STARTED", week=WEEK, candidate_id=f"conc-{index}", result="RECORDED")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{index}: {type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=writer, args=(index,)) for index in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    ok(not errors, f"concurrent audit writes succeed: {errors[:3]}")
    ok(audit.verify()["ok"], "ledger verifies after concurrent writes")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    script = (
        "import sys;"
        "from scripts.newsletter_studio.publishing import audit;"
        "audit.record('RELEASE_FINALIZED', week='Q2W9', result='RESTART');"
        "h=audit.verify();"
        "print('OK' if h['ok'] else 'FAIL')"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=60)
    ok(result.stdout.strip().endswith("OK"), f"ledger survives process restart: {result.stdout.strip()[:80]} {result.stderr[-160:]}")


def test_audit_rotation_preserves_the_chain() -> None:
    for index in range(6):
        audit.record("PREFLIGHT_STARTED", week=WEEK, candidate_id=f"rotate-{index}", result="RECORDED")
    rotation = audit.rotate(keep=4)
    ok(rotation.get("rotated") is True, "rotation archived older events")
    ok(rotation.get("healthy") is True, "chain verifies across the rotation")
    health = audit.verify()
    ok(health["ok"], f"rotated ledger verifies: {health['detail']}")
    report = audit.export_report(limit=5)
    ok("cannot prevent deletion" in report["caveat"], "assurance caveat is stated honestly")


def test_release_is_blocked_by_a_tampered_ledger() -> None:
    candidate, transport, report = ready_page(html="<p>ledger gate</p>")
    path = audit.EVENTS_FILE
    original = path.read_bytes()
    try:
        lines = original.decode("utf-8").splitlines()
        if lines:
            event = json.loads(lines[0])
            event["detail"] = "tampered before release"
            lines[0] = json.dumps(event, sort_keys=True, separators=(",", ":"))
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        expect_error(
            lambda: release.execute_page_release(
                candidate["candidateId"], preflight_id=report["preflightId"],
                confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
                scope=scopes.PAGE_BODY_UPDATE,
            ),
            "AUDIT_LEDGER_ERROR", "tampered ledger blocks publication authorization",
        )
        ok(transport._write_counts["PUT"] == 0, "a blocked release performs no write")
    finally:
        path.write_bytes(original)


def test_used_approvals_are_consumed_and_legacy_aliases_share_dedupe() -> None:
    candidate, transport, report = ready_page(html="<p>nonce consumption</p>")
    result = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
        scope=scopes.PAGE_BODY_UPDATE,
    )
    ok(result["status"] == "PUBLISHED_VERIFIED", "page release recorded")
    consumed = approvals.validate_operation_approval(
        candidate, scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY,
        now=NOW, target=target(), before_state_sha256=target()["baselineBodySha256"],
    )
    ok(not consumed["valid"] and any("already been used" in reason for reason in consumed["reasons"]),
       "a used page-body approval is invalid")
    ok(release._latest_release(candidate["candidateId"], "PAGE_BODY_UPDATE") is not None, "canonical lookup finds the release")
    ok(release._latest_release(candidate["candidateId"], "page") is not None, "legacy alias lookup finds the same release")


def test_page_release_rejects_a_preflight_from_another_scope() -> None:
    candidate = freeze(html="<p>preflight scope</p>")
    transport = seed_transport()
    approvals.approve_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                                expected_before_state_sha256=target()["baselineBodySha256"])
    page_preflight = preflight.run_preflight(candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE, transport=transport, now=NOW)
    approvals.approve_operation(candidate["candidateId"], scopes.FRONT_PAGE_SELECTION,
                                operation=scopes.OPERATION_SET_FRONT_PAGE,
                                front_page_request=True, current_front_page_id=None)
    fp_preflight = front_page.run_front_page_preflight(candidate["candidateId"], transport=transport, now=NOW)
    expect_error(
        lambda: release.execute_page_release(
            candidate["candidateId"], preflight_id=fp_preflight["preflightId"],
            confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
            scope=scopes.PAGE_BODY_UPDATE,
        ),
        "WRONG_PREFLIGHT_SCOPE", "page release with a front-page preflight",
    )


def test_front_page_preflight_requires_an_explicit_request() -> None:
    candidate = freeze(html="<p>explicit front page</p>")
    transport = seed_transport()
    approvals.approve_operation(candidate["candidateId"], scopes.FRONT_PAGE_SELECTION,
                                operation=scopes.OPERATION_SET_FRONT_PAGE,
                                front_page_request=True, current_front_page_id=None)
    report = front_page.run_front_page_preflight(candidate["candidateId"], transport=transport, now=NOW, explicit_request=False)
    ok(not report["ready"], "front-page preflight fails without an explicit request")
    ok(any(item["id"] == "explicit-request" for item in report["failures"]), "explicit-request failure is reported")


class AnnouncementWriteError(FakeDeployClient):
    def update_announcement(self, course_id, announcement_id, **kwargs):
        self._write_counts["PUT"] += 1
        raise DeployClientError("simulated transport failure after the request")


def test_announcement_update_transport_failure_keeps_a_release_record() -> None:
    candidate, _transport, draft = announcement_candidate()
    transport = AnnouncementWriteError(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    for key, page in seed_transport().pages.items():
        transport.pages[key] = dict(page)
    previous = announcements.message_html("Earlier body")
    transport.announcements["topic-prev"] = {
        "id": "topic-prev", "course_id": COURSE, "title": draft["title"], "message": previous,
        "published": True, "delayed_post_at": None, "posted_at": "now",
    }
    resolution = announcements.reconcile(candidate["candidateId"], transport=transport)
    announcements.bind_existing(candidate["candidateId"], resolution=resolution)
    draft = announcements.load(candidate["candidateId"])
    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_UPDATE,
                                operation=scopes.OPERATION_UPDATE_ANNOUNCEMENT, announcement=draft)
    report = preflight.run_operation_preflight(candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, transport=transport, now=NOW)
    result = release.execute_announcement_operation_release(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, preflight_id=report["preflightId"],
        confirmation=f"UPDATE {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] == "PARTIAL_UNKNOWN", f"transport failure after write is PARTIAL: {result['status']}")
    ok(release._latest_release(candidate["candidateId"], scopes.ANNOUNCEMENT_UPDATE) is not None, "a failed update still writes a release record")


def test_rollback_restores_published_state() -> None:
    candidate, transport, report = ready_page(html="<p>published state rollback</p>")
    transport.pages[(COURSE, slug())]["published"] = False
    result = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
        scope=scopes.PAGE_BODY_UPDATE,
    )
    ok(result["status"] == "PUBLISHED_VERIFIED", "release published the page for the rollback test")
    approval = approvals.approve_operation(
        candidate["candidateId"], scopes.ROLLBACK_EXECUTE,
        operation=scopes.OPERATION_RESTORE_PAGE, release_id=result["releaseId"],
        backup_sha256=result["backup"]["bodySha256"],
    )
    rollback = release.simulate_rollback(
        candidate["candidateId"], release_id=result["releaseId"], approval=approval,
        transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW,
    )
    ok(rollback["status"] == "RECOVERED_VERIFIED", f"rollback verified: {rollback['status']}")
    ok(rollback.get("displayStatus") == "RECOVERED VERIFIED", "rollback exposes a recovery display status")
    ok(transport.pages[(COURSE, slug())]["published"] is False, "rollback restored the unpublished state")
    ok(rollback["readback"]["publishedRestored"] is True, "rollback readback verified published state")


def test_body_only_update_keeps_an_existing_schedule() -> None:
    candidate, _transport, draft = announcement_candidate()
    scheduled_utc = "2030-01-04T21:00:00Z"
    transport = seed_transport()
    transport.announcements["topic-scheduled"] = {
        "id": "topic-scheduled", "course_id": COURSE, "title": draft["title"],
        "message": announcements.message_html("Earlier body"),
        "published": True, "delayed_post_at": scheduled_utc, "posted_at": None,
    }
    resolution = announcements.reconcile(candidate["candidateId"], transport=transport)
    announcements.bind_existing(candidate["candidateId"], resolution=resolution)
    draft = announcements.load(candidate["candidateId"])
    approvals.approve_operation(candidate["candidateId"], scopes.ANNOUNCEMENT_UPDATE,
                                operation=scopes.OPERATION_UPDATE_ANNOUNCEMENT, announcement=draft)
    report = preflight.run_operation_preflight(candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, transport=transport, now=NOW)
    result = release.execute_announcement_operation_release(
        candidate["candidateId"], scope=scopes.ANNOUNCEMENT_UPDATE, preflight_id=report["preflightId"],
        confirmation=f"UPDATE {WEEK} ANNOUNCEMENT", transport=transport, now=NOW,
    )
    ok(result["status"] == "UPDATED_VERIFIED", f"body-only update of a scheduled announcement: {result['status']} {result['errors']}")
    ok(transport.announcements["topic-scheduled"]["delayed_post_at"] == scheduled_utc, "the existing schedule was left untouched")


# --------------------------------------------------------------------------- recovery


def published_page() -> tuple[dict, FakeDeployClient, dict]:
    candidate, transport, report = ready_page(html="<p>release for recovery</p>")
    result = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
        scope=scopes.PAGE_BODY_UPDATE,
    )
    ok(result["status"] == "PUBLISHED_VERIFIED", f"page release for recovery: {result['status']}")
    return candidate, transport, result


def test_rollback_is_separately_approved_and_verified() -> None:
    candidate, transport, result = published_page()
    evaluation = release.evaluate_release_state(result["releaseId"], transport=transport)
    ok(evaluation["status"] == "RECOVERED_VERIFIED", "release state is verified after readback")
    plan = release.prepare_recovery(candidate["candidateId"], release_id=result["releaseId"])
    ok(plan["liveWriteAuthorized"] is False, "recovery plan is not live-authorized")
    approval = approvals.approve_operation(
        candidate["candidateId"], scopes.ROLLBACK_EXECUTE,
        operation=scopes.OPERATION_RESTORE_PAGE, release_id=result["releaseId"],
        backup_sha256=result["backup"]["bodySha256"],
    )
    rollback = release.simulate_rollback(
        candidate["candidateId"], release_id=result["releaseId"], approval=approval,
        transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW,
    )
    ok(rollback["status"] == "RECOVERED_VERIFIED", f"rollback verified: {rollback['status']}")
    ok(rollback.get("displayStatus") == "RECOVERED VERIFIED", "rollback exposes a recovery display status")
    ok(rollback["readback"]["matchesBackup"] is True, "rollback readback matches the backup")
    ok(transport.pages[(COURSE, slug())]["body"] == BASELINE_BODY, "page restored to the backup body")


def test_rollback_refuses_unsafe_conditions() -> None:
    candidate, transport, result = published_page()
    backup_path = Path(result["backup"]["path"])

    # Missing backup.
    original = backup_path.read_bytes()
    backup_path.unlink()
    approval = approvals.approve_operation(
        candidate["candidateId"], scopes.ROLLBACK_EXECUTE,
        operation=scopes.OPERATION_RESTORE_PAGE, release_id=result["releaseId"],
        backup_sha256=result["backup"]["bodySha256"],
    )
    expect_error(lambda: release.simulate_rollback(candidate["candidateId"], release_id=result["releaseId"], approval=approval, transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW), "BACKUP_MISSING", "missing backup")
    backup_path.write_bytes(original)

    # Corrupt backup.
    data = json.loads(backup_path.read_text(encoding="utf-8"))
    data["body"] = "tampered"
    backup_path.write_text(json.dumps(data), encoding="utf-8")
    expect_error(lambda: release.simulate_rollback(candidate["candidateId"], release_id=result["releaseId"], approval=approval, transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW), "BACKUP_TAMPERED", "corrupt backup")
    backup_path.write_bytes(original)

    # Approval bound to a different release.
    wrong = approvals.approve_operation(
        candidate["candidateId"], scopes.ROLLBACK_EXECUTE,
        operation=scopes.OPERATION_RESTORE_PAGE, release_id="rel-some-other",
        backup_sha256=result["backup"]["bodySha256"],
    )
    expect_error(lambda: release.simulate_rollback(candidate["candidateId"], release_id=result["releaseId"], approval=wrong, transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW), "APPROVAL_INVALID", "wrong release binding")

    # Another user changed the page after the release.
    transport.pages[(COURSE, slug())]["body"] = "<p>someone else edited this</p>"
    good = approvals.approve_operation(
        candidate["candidateId"], scopes.ROLLBACK_EXECUTE,
        operation=scopes.OPERATION_RESTORE_PAGE, release_id=result["releaseId"],
        backup_sha256=result["backup"]["bodySha256"],
    )
    expect_error(lambda: release.simulate_rollback(candidate["candidateId"], release_id=result["releaseId"], approval=good, transport=transport, confirmation=f"ROLLBACK {WEEK} PAGE", now=NOW), "RECOVERY_CONFLICT", "conflicting live change")


def test_recovery_reports_unknown_and_failed_states() -> None:
    candidate, transport, result = ready_page(html="<p>states</p>")[0], seed_transport(), None
    # Reuse the page release machinery for a clean record.
    candidate, transport, report = ready_page(html="<p>states two</p>")
    result = release.execute_page_release(candidate["candidateId"], preflight_id=report["preflightId"], confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW, scope=scopes.PAGE_BODY_UPDATE)
    missing = FakeDeployClient(courses={COURSE: {"id": COURSE, "name": "Homeroom"}})
    unknown = release.evaluate_release_state(result["releaseId"], transport=missing)
    ok(unknown["status"] == "UNKNOWN", "unreadable live state is UNKNOWN")

    failed_transport = seed_transport()
    failed = release.evaluate_release_state(result["releaseId"], transport=failed_transport)
    ok(failed["status"] == "FAILED", "state equal to the backup is FAILED")


def ensure_week_ready() -> None:
    from scripts.newsletter_studio import service

    baseline = targets.OUTBOX_ROOT / WEEK.lower() / "baseline" / "Homeroom.json"
    if not baseline.exists():
        baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline.write_text(json.dumps({
            "url": slug(), "page_id": PAGE_ID, "title": PAGE_TITLE,
            "body": BASELINE_BODY, "published": True, "front_page": False,
        }), encoding="utf-8")
    draft = {
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome back."]},
        "importantDates": [{"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny accessories."}],
        "birthdays": {"include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
        "holidayTrackOut": {"lead": "Winter track-out is near.", "items": ["Track Out runs December 21 through January 8."], "closing": ""},
    }
    service.save_draft(WEEK, draft)


# --------------------------------------------------------------------------- automation


def test_weekly_automation_is_idempotent_and_prepares_only() -> None:
    ensure_week_ready()
    candidates_before = len(models.list_candidates(WEEK))
    first = automation.prepare_week(WEEK)
    second = automation.prepare_week(WEEK)
    ok(first.get("fileWritten") is True, "first preparation writes one report")
    ok(second.get("fileWritten") is False and second.get("reused") is True, "repeated preparation is idempotent")
    ok(len(models.list_candidates(WEEK)) == candidates_before, "automation does not create candidates")
    ok(first["liveWritesEnabled"] is False and first["mode"] == "SIMULATION / LIVE DISABLED", "automation has no publication authority")
    ok(all(item["status"] != "FAIL" for item in first["checks"]) or first["readiness"] == "BLOCKED", "automation reports its blocking state")
    ok(first["nextTeacherAction"], "automation surfaces the next teacher action")

    status = automation.automation_status()
    ok(status["schedule"]["enabled"] is False, "automation scheduling is opt-in")
    automation.enable_schedule(weeks_ahead=1)
    ok(automation.schedule_state()["enabled"] is True, "schedule can be enabled explicitly")
    run = automation.run_scheduled()
    ok(run["ran"] is True and run["report"]["week"], "scheduled tick only prepares")
    automation.disable_schedule()
    ok(automation.schedule_state()["enabled"] is False, "schedule can be disabled")
    ok(automation.run_scheduled()["ran"] is False, "disabled schedule does nothing")


# --------------------------------------------------------------------------- service integration


def test_service_readiness_and_scope_flow() -> None:
    from scripts.newsletter_studio import service

    ensure_week_ready()
    state = service.readiness_state(WEEK)
    ok(state["liveWritesEnabled"] is False, "readiness reports live writes disabled")
    ok(state["mode"] == "SIMULATION / LIVE DISABLED", "readiness names the simulation mode")
    for key in ("weeklyPreparation", "designCertification", "canvasTarget", "approval", "release", "audit"):
        ok(key in state, f"readiness includes {key}")
    ok(state["audit"]["health"]["ok"], "audit health is reported")
    ok(len(state["approval"]["scopes"]) == 7, "all seven scopes are exposed")
    ok(
        any(scope.get("scope") == scopes.FRONT_PAGE_BODY_UPDATE for scope in state["approval"]["scopes"]),
        "dedicated Front Page body-update scope is exposed",
    )

    frozen = service.freeze_publication_candidate(WEEK)
    candidate_id = frozen["candidate"]["candidateId"]
    approved = service.approve_scope(WEEK, scopes.PAGE_BODY_UPDATE)
    ok(approved["approval"]["operation"] == scopes.OPERATION_UPDATE_PAGE_BODY, "service records an operation approval")
    report = service.run_scope_preflight(WEEK, scopes.PAGE_BODY_UPDATE)["preflight"]
    ok(report["ready"], f"service preflight ready: {[c['id'] for c in report['failures']]}")
    released = service.execute_scope_release(
        WEEK, scopes.PAGE_BODY_UPDATE, preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE",
    )["release"]
    ok(released["status"] == "PUBLISHED_VERIFIED", f"service operation release: {released['status']}")
    ok(released["transport"] == "fake", "service release used the fake transport")
    audit_state = service.audit_state()
    ok(audit_state["health"]["ok"], "service audit state verifies")
    ok(candidate_id, "candidate id recorded")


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
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-E production-readiness tests")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
