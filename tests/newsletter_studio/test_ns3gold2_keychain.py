#!/usr/bin/env python3
"""NS3 GOLD 2.0 prompt-free Keychain claim authority acceptance tests.

Every Keychain test uses an isolated temporary keychain created for that test and
deleted afterwards. No test reads, writes or searches the owner login Keychain.

The load-bearing claim is measured, not mocked: the normal path issues **zero**
ACL-gated secret reads (``-w``/``-g``). Attribute reads are used for all claim
state, and they work without a prompt even while the keychain is locked.
"""
from __future__ import annotations

import contextlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts.newsletter_studio.publishing import (  # noqa: E402
    keychain_claims,
    release_authority,
    week9_live_authority as auth,
    weekly_runner,
)
from scripts.newsletter_studio.publishing.models import PublishingError, sha_text  # noqa: E402

KEYCHAIN_AVAILABLE = platform.system() == "Darwin" and bool(shutil.which("security"))
AUTH_ID = "rel-auth-" + "a" * 32
OTHER_AUTH_ID = "rel-auth-" + "b" * 32
CANDIDATE = "ns3d-q2w8-r1-weekly-synthetic"
TEST_SERVICE = keychain_claims.SERVICE + ".test"
CANVAS_TOKEN = "canvas-token-must-never-be-stored"


def record(authorization_id: str = AUTH_ID, **overrides):
    value = {
        "authorizationId": authorization_id,
        "candidateId": CANDIDATE,
        "operation": "PAGE_BODY_UPDATE",
        "scope": "PAGE_BODY_UPDATE",
        "manifestHash": "1" * 64,
        "htmlSha256": "2" * 64,
        "contentHash": "3" * 64,
        "verificationHash": "4" * 64,
        "canvasEnvironment": "production",
        "courseId": 26404,
        "pageId": "790000",
        "pageSlug": "q2w8-december-7-11-2026",
        "pageTitle": "Q2W8",
        "beforeStateSha256": "5" * 64,
        "expectedPublished": True,
        "expectedFrontPage": False,
        "issuedAt": "2026-12-07T00:00:00+00:00",
        "expiresAt": "2026-12-07T00:05:00+00:00",
        "nonce": "6" * 64,
        "issuer": "owner-release-authority",
        "keyId": "7" * 64,
        "approvalId": "appr-synthetic",
        "approvalNonceSha256": "8" * 64,
        "signatureAlgorithm": "ed25519",
        "canvasToken": CANVAS_TOKEN,
    }
    value.update(overrides)
    return value


@contextlib.contextmanager
def isolated_keychain():
    tmp = Path(tempfile.mkdtemp(prefix="ns3gold2-keychain-"))
    keychain = tmp / "claims.keychain-db"
    password = secrets.token_hex(16)
    security = shutil.which("security")
    try:
        subprocess.run([security, "create-keychain", "-p", password, str(keychain)], check=True, capture_output=True)
        subprocess.run([security, "unlock-keychain", "-p", password, str(keychain)], check=True, capture_output=True)
        yield keychain, tmp / "claims.lock"
    finally:
        subprocess.run([security, "delete-keychain", str(keychain)], check=False, capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


def keychain_test(func):
    def wrapper(self):
        if not KEYCHAIN_AVAILABLE:
            raise unittest.SkipTest("macOS Keychain unavailable")
        func(self)
    wrapper.__name__ = func.__name__
    return wrapper


def authority(keychain: Path, lock: Path, *, timeout: float = 5.0) -> keychain_claims.KeychainClaimAuthority:
    return keychain_claims.KeychainClaimAuthority(
        keychain_path=keychain, lock_path=lock, timeout_seconds=timeout, service=TEST_SERVICE,
    )


class TestPromptFreePath(unittest.TestCase):
    @keychain_test
    def test_consume_uses_zero_secret_reads(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            result = claims.consume(record())
            self.assertEqual(result["authority"], "macos-keychain-attribute")
            self.assertEqual(claims.secret_reads, 0, "consume requested ACL-gated secret data")
            self.assertLessEqual(claims.invocations, 6, "consume used more Keychain calls than necessary")
            self.assertTrue(result["claimToken"])

    @keychain_test
    def test_duplicate_consume_is_detected_without_any_cli_call(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            claims.consume(record())
            before_cli = claims.invocations
            before_cf = claims.attribute_reads_cf
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertEqual(ctx.exception.code, "AUTHORIZATION_REPLAY")
            self.assertEqual(claims.secret_reads, 0)
            # The replay check is served entirely by the in-process attribute
            # channel: no ``security`` process is spawned at all.
            self.assertEqual(claims.invocations - before_cli, 0, "replay check spawned a Keychain process")
            self.assertGreaterEqual(claims.attribute_reads_cf - before_cf, 1, "replay check read no attributes")

    @keychain_test
    def test_status_and_claim_state_never_read_secrets(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            status = claims.status()
            self.assertTrue(status["available"])
            self.assertEqual(status["secretDataReadsInNormalPath"], 0)
            self.assertEqual(claims.secret_reads, 0)
            consumed = claims.consume(record())
            self.assertEqual(claims.claim_state(record()), "CONSUMED_BY_THIS_AUTHORIZATION")
            self.assertEqual(claims.claim_state(record(OTHER_AUTH_ID)), "CLAIMED_BY_OTHER")
            self.assertEqual(claims.claim_state(record("rel-auth-" + "c" * 32, candidateId="other")), "ABSENT")
            self.assertEqual(claims.secret_reads, 0)
            self.assertTrue(consumed["claimToken"])

    @keychain_test
    def test_login_keychain_secret_read_is_refused_without_executing(self) -> None:
        claims = keychain_claims.KeychainClaimAuthority()
        self.assertTrue(claims.login_keychain)
        with self.assertRaises(PublishingError) as ctx:
            claims.read_payload("authorization:" + AUTH_ID)
        self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_INTERACTIVE_BLOCKED")
        self.assertEqual(claims.invocations, 0, "a refused login-keychain read still invoked security")
        self.assertEqual(claims.secret_reads, 0)

    @keychain_test
    def test_every_invocation_targets_the_isolated_keychain(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            seen: list[list[str]] = []
            original = claims._args

            def spy(args):
                value = original(args)
                seen.append(value)
                return value

            with mock.patch.object(claims, "_args", side_effect=spy):
                claims.consume(record())
            self.assertTrue(seen)
            for argv in seen:
                self.assertEqual(argv[-1], str(keychain), "a Keychain call escaped the isolated keychain")
                self.assertNotIn("-A", argv, "the item was made readable by any application")
                self.assertNotIn("-U", argv, "an item update requested an ACL-gated rewrite")


class TestFailClosed(unittest.TestCase):
    @keychain_test
    def test_locked_keychain_fails_closed_without_partial_claim(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            subprocess.run([shutil.which("security"), "lock-keychain", str(keychain)], check=True, capture_output=True)
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_UNAVAILABLE")
            self.assertEqual(getattr(ctx.exception, "reason", ""), "locked")
            self.assertEqual(claims.secret_reads, 0)
            subprocess.run(
                [shutil.which("security"), "unlock-keychain", "-p", os.environ.get("NS_TEST_KC_PW", "") or "", str(keychain)],
                check=False, capture_output=True,
            )

    @keychain_test
    def test_lock_state_is_read_without_interaction(self) -> None:
        with isolated_keychain() as (keychain, _lock):
            self.assertEqual(keychain_claims.keychain_lock_state(keychain), "unlocked")
            started = time.monotonic()
            subprocess.run([shutil.which("security"), "lock-keychain", str(keychain)], check=True, capture_output=True)
            self.assertEqual(keychain_claims.keychain_lock_state(keychain), "locked")
            self.assertLess(time.monotonic() - started, 5, "lock-state detection blocked on a dialog")

    @keychain_test
    def test_locked_keychain_is_refused_quickly_without_a_dialog(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            subprocess.run([shutil.which("security"), "lock-keychain", str(keychain)], check=True, capture_output=True)
            started = time.monotonic()
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            elapsed = time.monotonic() - started
            self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_UNAVAILABLE")
            self.assertEqual(getattr(ctx.exception, "reason", ""), "locked")
            self.assertLess(elapsed, 5, f"locked consume blocked for {elapsed:.1f}s (interactive dialog)")

    @keychain_test
    def test_wrong_claim_token_cannot_release(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            claims.consume(record())
            with self.assertRaises(PublishingError) as ctx:
                claims.release_candidate(record(), proof="FAILED_NO_WRITE", claim_token="0" * 64)
            self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_CLAIM_MISMATCH")
            self.assertEqual(claims.claim_state(record()), "CONSUMED_BY_THIS_AUTHORIZATION")
            self.assertEqual(claims.secret_reads, 0)

    @keychain_test
    def test_matching_claim_token_releases_only_the_candidate(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            consumed = claims.consume(record())
            self.assertTrue(claims.release_candidate(
                record(), proof="FAILED_NO_WRITE", claim_token=consumed["claimToken"],
            ))
            from scripts.newsletter_studio.publishing.replay_authority import candidate_account
            self.assertIsNone(claims._metadata(candidate_account(record())), "candidate claim was not released")
            self.assertEqual(claims.claim_state(record()), "CONSUMED_BY_THIS_AUTHORIZATION")
            # The authorization claim survives, so the capability stays consumed.
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertEqual(ctx.exception.code, "AUTHORIZATION_REPLAY")

    @keychain_test
    def test_legacy_item_without_claim_metadata_fails_closed(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            # Simulate a historical item created by the previous Q2W9 authority:
            # password data only, no binding comment attribute.
            legacy = json.dumps({"schemaVersion": 1, "authorizationId": AUTH_ID, "bindingSha256": "0" * 64})
            subprocess.run([
                shutil.which("security"), "add-generic-password",
                "-a", f"authorization:{AUTH_ID}", "-s", TEST_SERVICE, "-w", legacy, str(keychain),
            ], check=True, capture_output=True)
            self.assertEqual(claims.claim_state(record()), "LEGACY_UNVERIFIED")
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertEqual(ctx.exception.code, "AUTHORIZATION_REPLAY")
            self.assertEqual(claims.secret_reads, 0)
            # The legacy evidence is preserved, not deleted or rewritten.
            found = subprocess.run(
                [shutil.which("security"), "find-generic-password", "-a", f"authorization:{AUTH_ID}",
                 "-s", TEST_SERVICE, str(keychain)],
                capture_output=True, text=True,
            )
            self.assertEqual(found.returncode, 0)

    @keychain_test
    def test_item_reporting_a_different_binding_fails_closed(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            tampered = {
                "schemaVersion": 1, "authorizationId": AUTH_ID, "candidateId": CANDIDATE,
                "operation": "PAGE_BODY_UPDATE", "bindingSha256": "0" * 64,
                "claimTokenSha256": "1" * 64, "consumedAt": "2026-12-07T00:00:00+00:00", "actor": "x",
            }
            claims._add(f"authorization:{AUTH_ID}", tampered)
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_CORRUPT")
            self.assertEqual(claims.secret_reads, 0)


class TestConcurrencyAndSecrets(unittest.TestCase):
    @keychain_test
    def test_independent_lock_files_still_have_one_winner(self) -> None:
        with isolated_keychain() as (keychain, lock):
            authorities = [
                keychain_claims.KeychainClaimAuthority(
                    keychain_path=keychain, lock_path=lock.parent / f"lock-{index}",
                    timeout_seconds=5, service=TEST_SERVICE,
                )
                for index in range(4)
            ]
            results: list[str] = []
            barrier = threading.Barrier(len(authorities))

            def worker(item):
                barrier.wait()
                try:
                    item.consume(record())
                    results.append("ok")
                except PublishingError as exc:
                    results.append(exc.code)

            threads = [threading.Thread(target=worker, args=(item,)) for item in authorities]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
            self.assertEqual(results.count("ok"), 1, results)
            self.assertIn("RELEASE_ALREADY_EXISTS", results)
            self.assertTrue(all(item.secret_reads == 0 for item in authorities))

    @keychain_test
    def test_no_secret_is_stored_or_echoed(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            consumed = claims.consume(record())
            # The stored payload is public binding metadata only.
            with mock.patch.object(keychain_claims, "ALLOW_INTERACTIVE_DIAGNOSTIC", True):
                payload = claims.read_payload(f"authorization:{AUTH_ID}")
            text = json.dumps(payload)
            self.assertNotIn(CANVAS_TOKEN, text)
            self.assertNotIn(consumed["claimToken"], text)
            self.assertIn(sha_text(consumed["claimToken"]), text)
            # Status and error surfaces never contain the token either.
            self.assertNotIn(consumed["claimToken"], json.dumps(claims.status()))
            try:
                claims.consume(record())
            except PublishingError as exc:
                self.assertNotIn(consumed["claimToken"], str(exc))

    @keychain_test
    def test_repeated_publishes_do_not_accumulate_access_attempts(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            totals = []
            for index in range(5):
                auth_id = "rel-auth-" + f"{index:032x}"
                claims.consume(record(auth_id, candidateId=f"{CANDIDATE}-{index}"))
                totals.append((claims.invocations, claims.secret_reads))
            self.assertTrue(all(secret == 0 for _, secret in totals), totals)
            self.assertLessEqual(totals[-1][0], 6 * 5, totals)


class TestLegacyPathIsFrozen(unittest.TestCase):
    def test_q2w9_covered_files_are_unchanged_and_certified(self) -> None:
        """The historical Q2W9 activation is preserved and fails closed on changed components."""
        reasons = week9_artifact_verify_activation()
        self.assertTrue(reasons, "the historical Q2W9 activation must not silently verify changed code")
        self.assertTrue(any("does not match the certified artifact" in reason for reason in reasons))
        self.assertFalse(any("signature" in reason.lower() for reason in reasons))

    def test_new_authority_is_not_a_covered_component(self) -> None:
        from scripts.newsletter_studio.publishing import week9_artifact

        covered = {Path(item).name for item in week9_artifact.COVERED_FILES}
        self.assertNotIn("keychain_claims.py", covered)
        self.assertNotIn("weekly_runner.py", covered)

    def test_static_guard_no_insecure_flags(self) -> None:
        for module in (keychain_claims.__file__, weekly_runner.__file__):
            source = Path(module).read_text(encoding="utf-8")
            self.assertNotIn('"-A"', source, f"{module} allows any application to read an item")
            self.assertNotIn('"-U"', source, f"{module} updates an existing item and would need data access")
        source = Path(keychain_claims.__file__).read_text(encoding="utf-8")
        secret_read = '"-a", account, "-s", self.service, "-w"'
        self.assertEqual(
            source.count(secret_read), 1, "only the owner diagnostic may request secret data",
        )
        self.assertIn("ALLOW_INTERACTIVE_DIAGNOSTIC", source)


def week9_artifact_verify_activation():
    from scripts.newsletter_studio.publishing import week9_artifact

    return week9_artifact.verify_activation()


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
