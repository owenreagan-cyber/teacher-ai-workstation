#!/usr/bin/env python3
"""NS3-K signed release authority and production executor tests.

Synthetic keys, synthetic candidate, fake writer. No network and no Canvas
writes.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3k-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
os.environ["NEWSLETTER_STUDIO_DEPLOYMENTS"] = str(WORK / "deployments")

from scripts.newsletter_studio.publishing import (  # noqa: E402
    approvals,
    audit,
    models,
    production_release,
    release_authority,
    replay_authority,
    scopes,
    transport,
    write_capability,
)

FAILURES: list[str] = []
WEEK = "Q2W9"
COURSE = 26429
PAGE_ID = "synthetic-page-q2w9"
SLUG = "q2w9-december-14-18-2026"
TITLE = "Q2W9 - December 14–18, 2026"
BEFORE = "<p>synthetic before-state agenda</p>"
HTML = '<div data-hn-section="hero-banner"><h1>Synthetic signed release candidate</h1></div>'
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def ok(condition: bool, message: str) -> None:
    # Raise immediately so pytest fails closed; main() catches and records it.
    if not condition:
        raise AssertionError(message)


def keypair(name: str) -> tuple[Path, Path]:
    directory = WORK / name
    directory.mkdir(parents=True, exist_ok=True)
    private = directory / "private.pem"
    public = directory / "public.pem"
    release_authority.generate_keypair(private, public)
    return private, public


def target(**overrides) -> dict:
    value = {
        "courseId": COURSE, "pageId": PAGE_ID, "pageSlug": SLUG, "pageTitle": TITLE,
        "published": True, "frontPage": False,
    }
    value.update(overrides)
    return value


def freeze(*, week: str = WEEK, html: str = HTML) -> dict:
    content_hash = models.sha_text(html)
    preview = {
        "html": html, "printPreview": "<html><body>print</body></html>",
        "fingerprint": {"contentHash": content_hash, "structureHash": "structure", "sectionCount": 18, "linkCount": 11},
        "printFingerprint": {"sourceFingerprint": content_hash},
        "summary": {"validationResult": "PASS", "quickLinks": 11, "contrastFailures": 0, "checks": [], "sections": {"missing": []}},
    }
    return models.freeze_candidate(
        week=week,
        plan={"theme": {"id": "christmas-evergreen"}},
        preview=preview,
        preparation={"events": [], "eventSummary": {"verified": 0, "needsVerification": 0, "conflicts": 0}, "sources": []},
        target=target(),
    )


def approve(candidate: dict):
    return approvals.approve_operation(
        candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_UPDATE_PAGE_BODY,
        approver="synthetic test approver",
        expected_before_state_sha256=models.sha_text(BEFORE),
    )


def issue(candidate: dict, private: Path, public: Path, *, ttl: int = 300, now: datetime | None = None) -> dict:
    return release_authority.issue_signed_authorization(
        candidate["candidateId"], before_state_sha256=models.sha_text(BEFORE), target=target(),
        confirmation=f"AUTHORIZE PAGE_BODY_UPDATE {candidate['candidateId']} {PAGE_ID}",
        private_key_path=private, public_key_path=public, ttl_seconds=ttl, now=now or NOW,
    )


class FakeWriter:
    transport = "fake-production"

    def __init__(self, *, mode: str = "ok"):
        self.page = {
            "page_id": PAGE_ID, "course_id": COURSE, "url": SLUG, "title": TITLE,
            "body": BEFORE, "published": True, "front_page": False,
        }
        self.mode = mode
        self.writes = 0

    def get_page(self, course_id, page_id):
        return dict(self.page)

    def update_page_body(self, course_id, page_id, body, *, expected_before_sha256=None, expected_published=None, expected_front_page=None):
        if self.mode == "race":
            self.page["body"] = "<p>teacher changed during release</p>"
        if self.mode == "unpublished-race":
            self.page["published"] = False
        if expected_before_sha256 and models.sha_text(self.page["body"] or "") != expected_before_sha256:
            raise production_release.BeforeStateChanged()
        if expected_published is not None and bool(self.page["published"]) is not bool(expected_published):
            raise production_release.BeforeStateChanged("published changed")
        if expected_front_page is not None and bool(self.page["front_page"]) is not bool(expected_front_page):
            raise production_release.BeforeStateChanged("front page changed")
        self.writes += 1
        if self.mode == "not_sent":
            raise production_release.WriteNotSent()
        self.page["body"] = body if self.mode != "drift" else body.replace("</h1>", " drift</h1>")
        if self.mode == "published":
            self.page["published"] = False
        if self.mode == "normalized":
            self.page["body"] = body.replace("<h1>", '<h1 style="box-shadow:0 0 0 #000">', 1)
        if self.mode == "malformed":
            self.page.pop("page_id", None)
        if self.mode == "lost":
            raise TimeoutError("simulated lost response")
        return dict(self.page)


def production_root(name: str) -> Path:
    path = WORK / "production" / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


TEST_REPLAY = replay_authority.FileReplayAuthority(WORK / "replay-authority")


def execute(auth, writer, private, public, *, root: Path, candidate: dict, replay_authority=None) -> dict:
    authority = replay_authority or replay_authority_file(root)
    with mock.patch.object(release_authority, "PUBLIC_KEY_PATH", public), \
         mock.patch.object(production_release, "PRODUCTION_ROOT", root), \
         mock.patch.object(production_release.replay_authority_module, "FileReplayAuthority", return_value=authority):
        return production_release.execute_page_body_release(
            auth, writer=writer, candidate_id=candidate["candidateId"], target=target(),
            before_state_sha256=models.sha_text(BEFORE),
        )


def replay_authority_file(root: Path):
    return replay_authority.FileReplayAuthority(root / "replay-authority-simulated")


def expect_blocked(func, label: str, code: str | None = None) -> None:
    try:
        func()
        ok(False, f"{label} should have failed")
    except models.PublishingError as exc:
        if code:
            ok(exc.code == code, f"{label} code {exc.code} (expected {code})")
        else:
            ok(True, label)
    except Exception as exc:  # noqa: BLE001
        ok(False, f"{label} raised {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- signed authority


def test_signed_authorization_binds_every_field() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-main")
    auth = issue(candidate, private, public)
    reasons = release_authority.validate_signed_authorization(
        auth, candidate_id=candidate["candidateId"], target=target(),
        before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public,
    )
    ok(not reasons, f"signed authorization valid: {reasons}")
    ok(auth["signature"] and auth["keyId"], "authorization carries signature and key id")
    ok(auth["operation"] == scopes.OPERATION_UPDATE_PAGE_BODY, "authorization operation is update page body")
    ok(auth["expectedPublished"] is True and auth["expectedFrontPage"] is False, "published/front bindings present")


def test_tampering_wrong_key_forgery_and_wrong_targets_fail() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-tamper")
    other_private, other_public = keypair("keys-other")
    auth = issue(candidate, private, public)

    tampered = dict(auth, pageId="page-other")
    ok(release_authority.validate_signed_authorization(tampered, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public), "tampered payload breaks signature")

    wrong_key = release_authority.validate_signed_authorization(auth, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=other_public)
    ok(wrong_key, "authorization does not verify with another public key")

    forged = dict(auth)
    forged["issuer"] = "attacker"
    ok(release_authority.validate_signed_authorization(forged, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public), "forged issuer breaks signature")

    for label, bad_target in (
        ("wrong course", target(courseId=1)),
        ("wrong page", target(pageId="page-other")),
        ("wrong slug", target(pageSlug="other-slug")),
        ("wrong title", target(pageTitle="Other title")),
        ("wrong published", target(published=False)),
        ("wrong front page", target(frontPage=True)),
    ):
        reasons = release_authority.validate_signed_authorization(auth, candidate_id=candidate["candidateId"], target=bad_target, before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public)
        ok(reasons, f"{label} is rejected")
    reasons = release_authority.validate_signed_authorization(auth, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text("changed live body"), now=NOW, public_key_path=public)
    ok(reasons, "changed live before-state is rejected")


def test_expiry_future_date_revocation_replay_and_cross_candidate() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-time")
    expired = issue(candidate, private, public, ttl=300, now=NOW - timedelta(minutes=10))
    ok(release_authority.validate_signed_authorization(expired, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public), "expired authorization is rejected")
    future = issue(candidate, private, public, now=NOW + timedelta(minutes=5))
    ok(release_authority.validate_signed_authorization(future, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public), "future-dated authorization is rejected")

    valid = issue(candidate, private, public)
    approvals.revoke_operation(candidate["candidateId"], scopes.PAGE_BODY_UPDATE)
    ok(release_authority.validate_signed_authorization(valid, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public), "revoked approval is rejected")

    approve(candidate)
    valid = issue(candidate, private, public)
    release_authority._consume_signed_authorization(valid, replay_authority=TEST_REPLAY)
    replay = release_authority.validate_signed_authorization(valid, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public)
    ok(any("consumed" in r for r in replay), "replayed authorization is rejected")

    other = freeze(week="Q2W10", html="<p>week ten</p>")
    cross = release_authority.validate_signed_authorization(valid, candidate_id=other["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public)
    ok(cross, "cross-candidate authorization is rejected")


# --------------------------------------------------------------------------- executor


def test_forged_approval_and_tampered_manifest_are_blocked() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-forged-approval")
    path = approvals.approval_path(candidate["candidateId"], scopes.PAGE_BODY_UPDATE)
    record = json.loads(path.read_text())
    record["pageId"] = "page-attacker"
    path.write_text(json.dumps(record))
    try:
        issue(candidate, private, public)
        ok(False, "forged approval should not be signable")
    except models.PublishingError as exc:
        ok(exc.code == "APPROVAL_INVALID", f"forged approval code: {exc.code}")

    # Fresh approval/auth for a manifest-tamper check.
    approve(candidate)
    auth = issue(candidate, private, public)
    manifest = models.candidate_dir(candidate["candidateId"]) / "manifest.json"
    data = json.loads(manifest.read_text())
    data["verificationHash"] = "0" * 64
    manifest.write_text(json.dumps(data))
    expect_blocked(lambda: execute(auth, FakeWriter(), private, public, root=production_root("manifest-tamper"), candidate=candidate), "tampered manifest", "CANDIDATE_TAMPERED")


def test_executor_updates_only_the_page_body_and_preserves_state() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-exec")
    auth = issue(candidate, private, public)
    writer = FakeWriter()
    root = production_root("ok")
    report = execute(auth, writer, private, public, root=root, candidate=candidate)
    ok(report["status"] == "SIMULATED_VERIFIED", f"simulated status: {report['status']}")
    ok(report["displayStatus"] == "SIMULATED VERIFIED — READBACK VERIFIED", "simulated display status")
    ok(report["simulated"] is True, "fake writer is marked simulated")
    ok(writer.writes == 1, "exactly one write")
    ok(writer.page["title"] == TITLE and writer.page["url"] == SLUG, "title and slug preserved")
    ok(writer.page["published"] is True and writer.page["front_page"] is False, "published and front-page state preserved")
    ok(writer.page["body"] == HTML, "body replaced with candidate")
    ok(report["backup"]["bodySha256"] == models.sha_text(BEFORE), "backup hash is the before-state")
    ok((root / "backups" / f"{auth['authorizationId']}.json").stat().st_mode & 0o777 == 0o600, "backup is owner-only")
    consumed = release_authority.AUTHORITY_ROOT / "consumed" / f"{auth['authorizationId']}.json"
    ok(consumed.exists() and stat.S_IMODE(consumed.stat().st_mode) == 0o600, "consumed authorization marker is owner-only")
    ok(write_capability.current_snapshot() is None, "write capability context leaked after execute")
    ok(audit.verify()["ok"], "audit chain verifies")


def test_executor_blocks_unauthorized_replay_and_existing_release() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-replay")
    auth = issue(candidate, private, public)
    writer = FakeWriter()
    root = production_root("replay")
    execute(auth, writer, private, public, root=root, candidate=candidate)
    ok(writer.writes == 1, "first release writes once")

    expect_blocked(lambda: execute(auth, writer, private, public, root=root, candidate=candidate), "replayed authorization", "RELEASE_NOT_AUTHORIZED")
    ok(writer.writes == 1, "replay performs no second write")

    approve(candidate)
    second = issue(candidate, private, public)
    expect_blocked(lambda: execute(second, writer, private, public, root=root, candidate=candidate), "second release for the same candidate", "RELEASE_ALREADY_EXISTS")
    ok(writer.writes == 1, "existing release performs no second write")


def test_executor_blocks_wrong_before_state_and_audit_corruption() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-before")
    auth = issue(candidate, private, public)
    writer = FakeWriter()
    writer.page["body"] = "<p>teacher edited this</p>"
    root = production_root("before")
    report = execute(auth, writer, private, public, root=root, candidate=candidate)
    ok(report["status"] == "FAILED", "changed live before-state is FAILED")
    ok(any("BEFORE_STATE_MISMATCH" in error for error in report["errors"]), "before-state mismatch is recorded")
    ok(writer.writes == 0, "before-state mismatch performs no write")

    writer = FakeWriter()
    auth = issue(candidate, private, public)
    ledger = audit.EVENTS_FILE
    original = ledger.read_bytes()
    try:
        lines = original.decode().splitlines()
        event = json.loads(lines[0])
        event["detail"] = "tampered"
        lines[0] = json.dumps(event)
        ledger.write_text("\n".join(lines) + "\n")
        expect_blocked(lambda: execute(auth, writer, private, public, root=production_root("audit"), candidate=candidate), "tampered audit ledger", "AUDIT_LEDGER_ERROR")
        ok(writer.writes == 0, "audit failure performs no write")
    finally:
        ledger.write_bytes(original)


def test_executor_backup_failure_and_front_page_isolation() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-backup")
    auth = issue(candidate, private, public)
    writer = FakeWriter()
    root = production_root("backup")
    (root / "backups").write_text("not a directory")
    report = execute(auth, writer, private, public, root=root, candidate=candidate)
    ok(report["status"] == "FAILED", "backup failure is FAILED")
    ok(any("BACKUP_FAILED" in error for error in report["errors"]), "backup failure is recorded")
    ok(writer.writes == 0, "backup failure performs no write")

    expect_blocked(lambda: scopes.assert_operation(scopes.PAGE_BODY_UPDATE, scopes.OPERATION_SET_FRONT_PAGE), "front-page operation under page-body scope", "WRONG_OPERATION_SCOPE")
    expect_blocked(lambda: scopes.assert_operation(scopes.PAGE_BODY_UPDATE, scopes.OPERATION_CREATE_ANNOUNCEMENT), "announcement operation under page-body scope", "WRONG_OPERATION_SCOPE")


def test_lost_response_is_partial_then_reconciles() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-lost")
    auth = issue(candidate, private, public)
    writer = FakeWriter(mode="lost")
    root = production_root("lost")
    report = execute(auth, writer, private, public, root=root, candidate=candidate)
    ok(report["status"] == "PARTIAL_UNKNOWN", f"lost response status: {report['status']}")
    ok(writer.writes == 1, "one attempted write")
    reconciled = production_release.reconcile_production_release(report["releaseId"], writer=writer, production_root=root)
    ok(reconciled["status"] == "SIMULATED_VERIFIED", "read-only reconciliation proves the simulated write")


def test_readback_mismatch_never_retries_and_write_not_sent_is_failed() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-drift")
    auth = issue(candidate, private, public)
    writer = FakeWriter(mode="drift")
    report = execute(auth, writer, private, public, root=production_root("drift"), candidate=candidate)
    ok(report["status"] == "PARTIAL_UNKNOWN", f"drift status: {report['status']}")
    ok(writer.writes == 1, "no retry after readback mismatch")

    writer = FakeWriter(mode="published")
    approve(candidate)
    auth = issue(candidate, private, public)
    report = execute(auth, writer, private, public, root=production_root("published"), candidate=candidate)
    ok(report["status"] == "PARTIAL_UNKNOWN", "published-state change is flagged")

    approve(candidate)
    writer = FakeWriter(mode="not_sent")
    auth = issue(candidate, private, public)
    report = execute(auth, writer, private, public, root=production_root("not-sent"), candidate=candidate)
    ok(report["status"] == "FAILED", "provably untransmitted write is FAILED")
    ok(writer.writes == 1, "writer was invoked once but reported not sent")


def test_transport_activation_remains_false_and_fake_clients_rejected() -> None:
    ok(transport.BUILD_SUPPORTS_LIVE_WRITES is False, "build flag remains false")
    expect_blocked(lambda: transport.build_transport(mode="production"), "production transport construction", "LIVE_WRITES_DISABLED")
    expect_blocked(lambda: production_release.TrustedLivePageBodyWriter(FakeWriter()), "trusted writer in disabled build", "LIVE_WRITES_DISABLED")
    status = release_authority.authority_status()
    ok(status["liveWritesEnabled"] is False, "authority status reports live writes disabled")
    ok(status["buildSupportsLiveWrites"] is False, "build activation flag remains disabled")
    ok(status["mode"] == "PRODUCTION-CAPABLE / NOT ACTIVATED", "authority mode is not activated")


def test_canvas_normalized_readback_is_verified() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-normalized")
    auth = issue(candidate, private, public)
    writer = FakeWriter(mode="normalized")
    report = execute(auth, writer, private, public, root=production_root("normalized"), candidate=candidate)
    ok(report["status"] == "SIMULATED_VERIFIED", f"normalized readback status: {report['status']}")
    ok(report["readback"]["exact"] is False, "normalized readback is not byte-exact")
    ok(report["readback"]["semantic"] is True, "normalized readback matches the semantic contract")
    ok(report["readback"]["canvasNormalized"] is True, "normalization is recorded")


def test_forged_or_missing_approval_cannot_be_signed() -> None:
    candidate = freeze()
    private, public = keypair("keys-no-approval")
    try:
        issue(candidate, private, public)
        ok(False, "authorization without an approval should fail")
    except models.PublishingError as exc:
        ok(exc.code == "APPROVAL_MISSING", f"missing approval code: {exc.code}")


def test_concurrent_lock_blocks_before_write() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-lock")
    auth = issue(candidate, private, public)
    root = production_root("lock")
    lock = root / "locks" / f"{auth['authorizationId']}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("busy")
    writer = FakeWriter()
    expect_blocked(lambda: execute(auth, writer, private, public, root=root, candidate=candidate), "concurrent release lock", "RELEASE_IN_PROGRESS")
    ok(writer.writes == 0, "lock block performs no write")


def test_tampered_candidate_and_wrong_operation_are_blocked() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-tampered-candidate")
    auth = issue(candidate, private, public)
    newsletter = models.candidate_dir(candidate["candidateId"]) / "newsletter.html"
    original = newsletter.read_text()
    newsletter.write_text(original + "<p>tampered after authorization</p>")
    writer = FakeWriter()
    expect_blocked(lambda: execute(auth, writer, private, public, root=production_root("tampered"), candidate=candidate), "tampered candidate", "CANDIDATE_TAMPERED")
    ok(writer.writes == 0, "tampered candidate performs no write")
    newsletter.write_text(original)

    approve(candidate)
    auth = issue(candidate, private, public)
    wrong = dict(auth)
    wrong["operation"] = scopes.OPERATION_SET_FRONT_PAGE
    wrong["signature"] = release_authority._sign(release_authority.payload_for_signature(wrong), private)
    expect_blocked(lambda: execute(wrong, FakeWriter(), private, public, root=production_root("wrong-op"), candidate=candidate), "signed front-page operation under page-body authority", "RELEASE_NOT_AUTHORIZED")

    approve(candidate)
    auth = issue(candidate, private, public)
    wrong_env = dict(auth)
    wrong_env["canvasEnvironment"] = "test"
    wrong_env["signature"] = release_authority._sign(release_authority.payload_for_signature(wrong_env), private)
    expect_blocked(lambda: execute(wrong_env, FakeWriter(), private, public, root=production_root("wrong-env"), candidate=candidate), "signed non-production environment", "RELEASE_NOT_AUTHORIZED")


def test_missing_public_key_and_malformed_readback() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-missing-key")
    auth = issue(candidate, private, public)
    reasons = release_authority.validate_signed_authorization(auth, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=WORK / "absent.pem")
    ok(reasons, "missing public key rejects the authorization")

    writer = FakeWriter(mode="malformed")
    report = execute(auth, writer, private, public, root=production_root("malformed"), candidate=candidate)
    ok(report["status"] == "PARTIAL_UNKNOWN", f"malformed readback status: {report['status']}")
    ok(writer.writes == 1, "malformed readback does not retry")

    approve(candidate)
    writer = FakeWriter(mode="race")
    auth = issue(candidate, private, public)
    report = execute(auth, writer, private, public, root=production_root("race"), candidate=candidate)
    ok(report["status"] == "FAILED", f"changed-before-transmission status: {report['status']}")
    ok(writer.writes == 0, "changed-before-transmission performs no write")


def test_private_key_permissions_and_fake_to_live_isolation() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-permissions")
    os.chmod(private, 0o644)
    try:
        issue(candidate, private, public)
        ok(False, "unsafe private-key permissions should be rejected")
    except models.PublishingError as exc:
        ok(exc.code == "PRIVATE_KEY_UNAVAILABLE", f"unsafe key code: {exc.code}")
    finally:
        os.chmod(private, 0o600)

    old = production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES
    production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES = True
    try:
        expect_blocked(lambda: production_release.TrustedLivePageBodyWriter(FakeWriter()), "fake client cannot become a live writer", "OPERATION_NOT_AUTHORIZED")
    finally:
        production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES = old


def test_fake_live_writer_is_rejected_not_labeled_live() -> None:
    class FakeLiving(FakeWriter):
        transport = "live"

    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-fake-live")
    auth = issue(candidate, private, public)
    writer = FakeLiving()
    expect_blocked(
        lambda: execute(auth, writer, private, public, root=production_root("fake-live"), candidate=candidate),
        "fake live transport in a disabled build", "LIVE_WRITES_DISABLED",
    )
    ok(writer.writes == 0, "fake live transport performs no write")
    ok(production_release.is_trusted_live_writer(writer) is False, "self-declared transport string is not trusted")


def test_ttl_and_front_page_target_are_bounded() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-bound")
    for ttl in (-1, 0, 901, 86400):
        try:
            issue(candidate, private, public, ttl=ttl)
            ok(False, f"ttl {ttl} should be rejected")
        except models.PublishingError as exc:
            ok(exc.code == "TTL_INVALID", f"ttl {ttl} code {exc.code}")
    for bad_target, label in (
        (target(frontPage=True), "front-page target"),
        (target(courseId=1), "candidate course mismatch"),
        (target(pageTitle="Different title"), "candidate title mismatch"),
    ):
        try:
            issue_with_target(candidate, private, public, bad_target)
            ok(False, f"{label} should be rejected")
        except models.PublishingError as exc:
            ok(exc.code in ("FRONT_PAGE_FORBIDDEN", "TARGET_MISMATCH"), f"{label} code {exc.code}")


def test_published_race_aborts_before_transmission() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-published-race")
    auth = issue(candidate, private, public)
    writer = FakeWriter(mode="unpublished-race")
    report = execute(auth, writer, private, public, root=production_root("published-race"), candidate=candidate)
    ok(report["status"] == "FAILED", f"published race status: {report['status']}")
    ok(writer.writes == 0, "published race performs no write")
    ok(any("BEFORE_STATE_CHANGED" in error for error in report["errors"]), "published race is recorded")


def issue_with_target(candidate: dict, private: Path, public: Path, override: dict) -> dict:
    return release_authority.issue_signed_authorization(
        candidate["candidateId"], before_state_sha256=models.sha_text(BEFORE), target=override,
        confirmation=f"AUTHORIZE PAGE_BODY_UPDATE {candidate['candidateId']} {override.get('pageId')}",
        private_key_path=private, public_key_path=public, ttl_seconds=300, now=NOW,
    )


def test_live_writer_never_guesses_published_state() -> None:
    class LiveClient:
        transport = "live"
        def get_page(self, course_id, page_id):
            return {"page_id": page_id, "url": SLUG, "title": TITLE, "body": BEFORE, "published": True, "front_page": False}
        def update_page(self, *args, **kwargs):
            raise AssertionError("live writer must not PUT without a published expectation")

    old = production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES
    production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES = True
    try:
        # The constructor now requires the canonical LiveDeployClient; this test
        # exercises the pre-PUT guard directly without constructing a live client.
        writer = object.__new__(production_release.TrustedLivePageBodyWriter)
        writer._client = LiveClient()
        write_capability._mint(
            {"authorizationId": "rel-auth-" + "9" * 32},
            operation="UPDATE_PAGE_BODY", course_id=COURSE, page_id=PAGE_ID,
            page_slug=SLUG, before_state_sha256=models.sha_text(BEFORE),
            html_sha256=models.sha_text(HTML),
            expected_published=True, expected_front_page=False,
            _token=write_capability._MINT_TOKEN,
        )
        try:
            writer.update_page_body(COURSE, PAGE_ID, HTML)
            ok(False, "live write without expected_published should fail")
        except production_release.BeforeStateChanged as exc:
            ok(exc.code == "BEFORE_STATE_CHANGED", "missing published expectation is blocked")
        finally:
            write_capability.clear()
    finally:
        production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES = old


def test_live_release_requires_the_macos_keychain_authority() -> None:
    from scripts.canvas_llm_deploy.client import LiveDeployClient

    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-live-authority")
    auth = issue(candidate, private, public)
    old = production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES
    production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES = True
    try:
        client = object.__new__(LiveDeployClient)
        writer = production_release.build_trusted_live_writer(client)
        file_authority = replay_authority.FileReplayAuthority(WORK / "live-file-authority")
        root = production_root("live-authority")
        with mock.patch.object(release_authority, "PUBLIC_KEY_PATH", public), \
             mock.patch.object(production_release, "PRODUCTION_ROOT", root), \
             mock.patch.object(production_release.replay_authority_module, "default_replay_authority", return_value=file_authority):
            expect_blocked(
                lambda: production_release.execute_page_body_release(
                    auth, writer=writer, candidate_id=candidate["candidateId"], target=target(),
                    before_state_sha256=models.sha_text(BEFORE),
                ),
                "live release with a test replay authority", "REPLAY_AUTHORITY_REQUIRED",
            )
    finally:
        production_release.transport_boundary.BUILD_SUPPORTS_LIVE_WRITES = old


def test_restored_local_state_cannot_release_a_prior_claim_without_consuming() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-claim-token")
    auth = issue(candidate, private, public)
    authority = replay_authority.FileReplayAuthority(WORK / "claim-token-authority")
    authority.consume(auth)  # prior live/ambiguous claim
    # A restored .local has no report/claim; the retry fails before consuming.
    writer = FakeWriter()
    writer.page["body"] = "<p>teacher changed the page after the prior attempt</p>"
    report = execute(auth, writer, private, public, root=production_root("claim-token-retry"), candidate=candidate, replay_authority=authority)
    ok(report["status"] == "FAILED", f"retry status: {report['status']}")
    ok(not report.get("replayClaimReleased"), "a failed retry released a claim it did not create")
    ok(authority._find(replay_authority.candidate_account(auth)) is not None, "the prior candidate claim was erased")
    approve(candidate)
    second = issue(candidate, private, public)
    reissue_writer = FakeWriter()
    reissue = execute(second, reissue_writer, private, public, root=production_root("claim-token-reissue"), candidate=candidate, replay_authority=authority)
    ok(reissue["status"] == "FAILED", f"candidate reissue status: {reissue['status']}")
    ok(any("RELEASE_ALREADY_EXISTS" in error for error in reissue["errors"]), "candidate reissue was not refused")
    ok(reissue_writer.writes == 0, "candidate reissue performed a write")
    ok(authority._find(replay_authority.candidate_account(auth)) is not None, "the prior candidate claim was erased by reissue")


def test_pre_consume_failure_releases_the_local_claim_and_allows_retry() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-preconsume")
    auth = issue(candidate, private, public)
    writer = FakeWriter()
    writer.page["body"] = "<p>page changed before the attempt</p>"
    root = production_root("preconsume-release")
    report = execute(auth, writer, private, public, root=root, candidate=candidate)
    ok(report["status"] == "FAILED", f"pre-consume failure status: {report['status']}")
    ok(not any((root / "claims").glob("*.json")), "local claim survived a pre-consume failure")
    retry_writer = FakeWriter()
    retry = execute(auth, retry_writer, private, public, root=root, candidate=candidate)
    ok(retry["status"] == "SIMULATED_VERIFIED", f"retry after pre-consume failure: {retry['status']}")
    ok(retry_writer.writes == 1, "retry after pre-consume failure did not perform exactly one write")


def test_simulated_release_uses_local_test_authority_by_default() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-sim-default-authority")
    auth = issue(candidate, private, public)
    report = execute(auth, FakeWriter(), private, public, root=production_root("sim-default-authority"), candidate=candidate)
    ok(report["status"] == "SIMULATED_VERIFIED", f"simulated status: {report['status']}")
    ok(report["replayAuthority"] == "file-test", f"simulated default authority: {report['replayAuthority']}")


def test_authorization_survives_process_restart() -> None:
    candidate = freeze(); approve(candidate)
    private, public = keypair("keys-restart")
    auth = issue(candidate, private, public)
    reloaded = release_authority.load_signed_authorization(auth["authorizationId"])
    ok(reloaded is not None, "authorization persists")
    reasons = release_authority.validate_signed_authorization(reloaded, candidate_id=candidate["candidateId"], target=target(), before_state_sha256=models.sha_text(BEFORE), now=NOW, public_key_path=public)
    ok(not reasons, f"persisted authorization verifies: {reasons}")


def main() -> int:
    if not release_authority._openssl():
        print("FAIL: openssl is required to run the signed-release security suite")
        return 1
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
    print(f"PASS {len(tests)} NS3-K signed-release tests")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
