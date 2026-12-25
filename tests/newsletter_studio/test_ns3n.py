#!/usr/bin/env python3
"""NS3-N replay-authority tests.

macOS Keychain tests run only on Darwin with the `security` CLI and use an
isolated temporary keychain. They never touch the owner's login Keychain.
On other platforms they report NOT RUN. The test-only file authority always
runs.
"""
from __future__ import annotations

import contextlib
import json
import os
import platform
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.newsletter_studio.publishing import models, release_authority, replay_authority  # noqa: E402

FAILURES: list[str] = []
NOT_RUN: list[str] = []
KEYCHAIN_AVAILABLE = platform.system() == "Darwin" and bool(shutil.which("security"))
AUTH_ID = "rel-auth-" + "c" * 32
NEW_AUTH_ID = "rel-auth-" + "d" * 32
CANDIDATE = "ns3d-q2w9-r5-synthetic-ns3n"
TOKEN = "synthetic-canvas-token-must-not-be-stored"


def ok(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def keychain_test(func):
    def wrapper():
        import os
        if os.environ.get("NS3N_RUN_LIVE_KEYCHAIN_TESTS") != "1":
            raise unittest.SkipTest("Live Keychain test disabled")
        if not KEYCHAIN_AVAILABLE:
            raise unittest.SkipTest("macOS Keychain unavailable")
        func()
    wrapper.__name__ = func.__name__
    return wrapper


def record(authorization_id: str = AUTH_ID, **overrides):
    value = {
        "authorizationId": authorization_id,
        "candidateId": CANDIDATE,
        "manifestHash": "1" * 64,
        "htmlSha256": "2" * 64,
        "contentHash": "3" * 64,
        "verificationHash": "4" * 64,
        "canvasEnvironment": "production",
        "courseId": 26429,
        "pageId": "798104",
        "pageSlug": "q2w9-december-14-18-2026",
        "pageTitle": "Q2W9 - December 14-18, 2026",
        "scope": "PAGE_BODY_UPDATE",
        "operation": "UPDATE_PAGE_BODY",
        "beforeStateSha256": "5" * 64,
        "expectedPublished": True,
        "expectedFrontPage": False,
        "issuedAt": "2026-12-07T00:00:00+00:00",
        "expiresAt": "2026-12-07T00:05:00+00:00",
        "nonce": "6" * 64,
        "issuer": "owner-release-authority",
        "keyId": "7" * 64,
        "approvalId": "appr-synthetic-ns3n",
        "approvalNonceSha256": "8" * 64,
        "signatureAlgorithm": "ed25519",
    }
    value.update(overrides)
    return value


@contextlib.contextmanager
def isolated_keychain():
    import os
    if os.environ.get("NS3N_RUN_LIVE_KEYCHAIN_TESTS") != "1":
        raise unittest.SkipTest("Live Keychain fixture disabled")
    tmp = Path(tempfile.mkdtemp(prefix="ns3n-keychain-"))
    keychain = tmp / "ns3n-test.keychain-db"
    password = secrets.token_hex(16)
    security = shutil.which("security")
    try:
        subprocess.run([security, "create-keychain", "-p", password, str(keychain)], check=True, capture_output=True)
        subprocess.run([security, "unlock-keychain", "-p", password, str(keychain)], check=True, capture_output=True)
        yield keychain, tmp / "authority.lock"
    finally:
        subprocess.run([security, "delete-keychain", str(keychain)], check=False, capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


TEST_SERVICE = replay_authority.SERVICE + ".test"


def keychain_authority(keychain: Path, lock: Path) -> replay_authority.KeychainReplayAuthority:
    return replay_authority.KeychainReplayAuthority(
        keychain_path=keychain, lock_path=lock, timeout_seconds=5, service=TEST_SERVICE,
    )


def test_file_authority_is_test_only_and_not_the_default() -> None:
    default = replay_authority.default_replay_authority()
    ok(default.kind in ("macos-keychain", "unavailable"), f"unexpected default authority: {default.kind}")
    with tempfile.TemporaryDirectory(prefix="ns3n-file-") as tmp:
        authority = replay_authority.FileReplayAuthority(Path(tmp) / "authority")
        ok(authority.status()["testOnly"] is True, "file authority does not identify itself as test-only")
        first = authority.consume(record())
        ok(first["authority"] == "file-test", "file authority did not record consumption")
        try:
            authority.consume(record())
            ok(False, "file authority allowed duplicate consumption")
        except models.PublishingError as exc:
            ok(exc.code == "AUTHORIZATION_REPLAY", f"duplicate file consumption code: {exc.code}")


@keychain_test
def test_keychain_first_consumption_and_duplicate() -> None:
    with isolated_keychain() as (keychain, lock):
        authority = keychain_authority(keychain, lock)
        status = authority.status()
        ok(status["available"] is True, f"isolated Keychain is not available: {status}")
        ok(status["rollbackResistant"] is True, "available Keychain is not rollback-resistant")
        first = authority.consume(record())
        ok(first["authority"] == "macos-keychain", "Keychain authority did not record consumption")
        try:
            authority.consume(record())
            ok(False, "Keychain authority allowed duplicate consumption")
        except models.PublishingError as exc:
            ok(exc.code == "AUTHORIZATION_REPLAY", f"duplicate Keychain code: {exc.code}")


@keychain_test
def test_keychain_candidate_claim_blocks_a_new_authorization() -> None:
    with isolated_keychain() as (keychain, lock):
        authority = keychain_authority(keychain, lock)
        authority.consume(record())
        try:
            authority.consume(record(NEW_AUTH_ID))
            ok(False, "a new authorization claimed the same candidate")
        except models.PublishingError as exc:
            ok(exc.code == "RELEASE_ALREADY_EXISTS", f"candidate claim code: {exc.code}")


@keychain_test
def test_keychain_item_mismatch_fails_closed() -> None:
    with isolated_keychain() as (keychain, lock):
        authority = keychain_authority(keychain, lock)
        authorization = replay_authority.authorization_account(record())
        authority._add(authorization, {"schemaVersion": 1, "authorizationId": AUTH_ID, "bindingSha256": "0" * 64})
        try:
            authority.consume(record())
            ok(False, "a mismatched Keychain item was accepted")
        except models.PublishingError as exc:
            ok(exc.code == "REPLAY_AUTHORITY_CORRUPT", f"mismatch code: {exc.code}")


@keychain_test
def test_keychain_unavailable_fails_closed() -> None:
    with isolated_keychain() as (keychain, lock):
        authority = keychain_authority(keychain, lock)
        subprocess.run([shutil.which("security"), "lock-keychain", str(keychain)], check=True, capture_output=True)
        try:
            authority.consume(record())
            ok(False, "locked Keychain was accepted")
        except models.PublishingError as exc:
            ok(exc.code == "REPLAY_AUTHORITY_UNAVAILABLE", f"locked Keychain code: {exc.code}")


@keychain_test
def test_local_snapshot_restore_cannot_replay_through_keychain() -> None:
    with isolated_keychain() as (keychain, lock), tempfile.TemporaryDirectory(prefix="ns3n-local-") as local:
        authority = keychain_authority(keychain, lock)
        local_root = Path(local) / "release-authority"
        with mock.patch.object(release_authority, "AUTHORITY_ROOT", local_root):
            first = release_authority._consume_signed_authorization(record(), replay_authority=authority)
            local_marker = Path(first["path"])
            ok(local_marker.exists(), "local evidence marker was not written")
            local_marker.unlink()  # simulate restoring .local to before consumption
            try:
                release_authority._consume_signed_authorization(record(), replay_authority=authority)
                ok(False, "restored .local state allowed a Keychain replay")
            except models.PublishingError as exc:
                ok(exc.code == "AUTHORIZATION_REPLAY", f"restored-state replay code: {exc.code}")


@keychain_test
def test_keychain_add_is_atomic_without_a_shared_lock() -> None:
    with isolated_keychain() as (keychain, lock):
        # Independent lock files prove the Keychain create-if-absent operation is
        # the single-winner gate, not merely the process lock.
        authorities = [
            replay_authority.KeychainReplayAuthority(
                keychain_path=keychain, lock_path=lock.parent / f"lock-{index}", timeout_seconds=5, service=TEST_SERVICE,
            )
            for index in range(4)
        ]
        results: list[str] = []
        barrier = threading.Barrier(len(authorities))

        def worker(authority) -> None:
            barrier.wait()
            try:
                authority.consume(record(), actor="independent-lock")
                results.append("ok")
            except models.PublishingError as exc:
                results.append(exc.code)

        threads = [threading.Thread(target=worker, args=(authority,)) for authority in authorities]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        ok(results.count("ok") == 1, f"expected one Keychain add winner without a shared lock, got {results}")


@keychain_test
def test_keychain_cross_process_has_one_winner() -> None:
    with isolated_keychain() as (keychain, lock):
        script = (
            "import json, sys;"
            "from scripts.newsletter_studio.publishing import replay_authority as rpa;"
            f"a = rpa.KeychainReplayAuthority(keychain_path={str(keychain)!r}, lock_path={str(lock)!r}, timeout_seconds=5, service={TEST_SERVICE!r});"
            f"r = {record()!r}\n"
            "try:\n"
            " a.consume(r, actor='cross-process'); print('ok')\n"
            "except Exception as e:\n"
            " print(getattr(e, 'code', type(e).__name__))"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        processes = [subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) for _ in range(2)]
        outputs = [process.communicate(timeout=20)[0].strip() for process in processes]
        ok(outputs.count("ok") == 1, f"expected one cross-process winner, got {outputs}")
        ok(all(value in ("ok", "AUTHORIZATION_REPLAY", "RELEASE_ALREADY_EXISTS", "REPLAY_AUTHORITY_BUSY") for value in outputs), f"unexpected cross-process result: {outputs}")


@keychain_test
def test_keychain_release_candidate_only_clears_matching_claim() -> None:
    with isolated_keychain() as (keychain, lock):
        authority = keychain_authority(keychain, lock)
        consumed = authority.consume(record())
        try:
            authority.release_candidate(record(), proof="FAILED_NO_WRITE", claim_token="0" * 64)
            ok(False, "a wrong claim token released the candidate claim")
        except models.PublishingError as exc:
            ok(exc.code == "REPLAY_AUTHORITY_CLAIM_MISMATCH", f"wrong token code: {exc.code}")
        ok(authority._find(replay_authority.candidate_account(record())) is not None, "wrong token deleted the claim")
        ok(authority.release_candidate(record(), proof="FAILED_NO_WRITE", claim_token=consumed["claimToken"]) is True, "matching candidate claim was not released")
        ok(authority._find(replay_authority.candidate_account(record())) is None, "candidate claim survived release")
        ok(authority._find(replay_authority.authorization_account(record())) is not None, "consumed authorization was deleted")
        try:
            authority.consume(record(NEW_AUTH_ID))
        except models.PublishingError as exc:
            ok(False, f"released candidate could not be reclaimed: {exc.code}")


@keychain_test
def test_keychain_payload_has_no_canvas_token_or_private_key() -> None:
    with isolated_keychain() as (keychain, lock):
        authority = keychain_authority(keychain, lock)
        rec = record()
        rec["canvasToken"] = TOKEN
        authority.consume(rec)
        payload = authority._find(replay_authority.authorization_account(rec))
        text = json.dumps(payload)
        ok(TOKEN not in text, "Canvas token appeared in the replay payload")
        ok("PRIVATE KEY" not in text, "private-key material appeared in the replay payload")


def test_authority_status_reports_replay_certification_honestly() -> None:
    from unittest.mock import patch

    scenarios = (
        (False, False),
        (True, False),
        (True, True),
    )

    for available, write_proven in scenarios:
        class FakeReplayAuthority:
            def status(self):
                return {
                    "kind": "macos-keychain" if available else "unavailable",
                    "available": available,
                    "writePathProven": write_proven,
                    "rollbackResistant": available,
                    "certificationSource": "synthetic-test",
                    "productionActivationBlocked": True,
                    "detail": "synthetic noninteractive test",
                }

        with patch.object(
            replay_authority,
            "default_replay_authority",
            return_value=FakeReplayAuthority(),
        ):
            status = release_authority.authority_status()

        ok(status["productionActivationBlocked"] is True, "production activation is not blocked")
        ok(status["liveReleaseAuthorized"] is False, "live release is claimed authorized")
        authority = status["replayRegistry"]["authority"]
        if authority.get("available"):
            expected_resolved = bool(status["replayWritePathProven"])
            ok(status["replayBlockerResolved"] is expected_resolved, "replay blocker resolution does not match write-path proof")
            display = status["displayStatus"]
            ok(
                "REPLAY AUTHORITY CERTIFIED" in display or "WRITE PATH UNPROVEN" in display or "KEY SETUP INCOMPLETE" in display,
                "available replay authority is not displayed honestly",
            )
        else:
            ok(status["replayBlockerResolved"] is False, "unavailable replay authority is reported resolved")
            # On a machine without the owner key, the display correctly prioritizes
            # KEY SETUP INCOMPLETE; both are honest non-certified states.
            display = status["displayStatus"]
            ok(
                "REPLAY AUTHORITY UNAVAILABLE" in display or "KEY SETUP INCOMPLETE" in display,
                "unavailable replay authority or key setup is not displayed",
            )


@keychain_test
def test_default_keychain_status_is_read_only() -> None:
    authority = replay_authority.default_replay_authority()
    if authority.kind != "macos-keychain":
        NOT_RUN.append("default Keychain status (authority unavailable)")
        return
    with mock.patch.object(authority, "_find") as find:
        status = authority.status()
    ok(not find.called, "login-Keychain status probe executed a Keychain search")
    ok(status["available"] is True, f"owner Keychain status is unavailable: {status}")
    ok(status["kind"] == "macos-keychain", "default authority is not the Keychain")
    ok(status.get("loginProbe") == "not_run", "login Keychain was probed by status")
    ok(status["rollbackResistant"] is True, "owner Keychain authority is not rollback-resistant")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except unittest.SkipTest as exc:
            NOT_RUN.append(f"{test.__name__} ({exc})")
        except Exception as exc:  # noqa: BLE001
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    for item in NOT_RUN:
        print(f"NOT RUN: {item}")
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    if KEYCHAIN_AVAILABLE and not NOT_RUN:
        evidence_dir = REPO_ROOT / ".local" / "ns3n"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        try:
            evidence_dir.chmod(0o700)
        except OSError:
            pass
        evidence = {
            "schemaVersion": 1,
            "phase": "NS3-N",
            "status": "CERTIFIED",
            "keychain": "isolated-temp-keychain",
            "executedAt": models._now(),
            "tests": len(tests),
            "liveCanvasMutationCount": 0,
        }
        path = evidence_dir / "keychain-certification.json"
        path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        path.chmod(0o600)
        print(f"EVIDENCE {path}")
    print(f"PASS {len(tests)} NS3-N replay-authority tests ({len(NOT_RUN)} NOT RUN)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
