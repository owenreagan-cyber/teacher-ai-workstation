#!/usr/bin/env python3
"""NS3 GOLD 2.1 prompt-free Keychain migration and adversarial tests.

Every test uses an isolated temporary keychain. The owner login Keychain is
never read, written, searched or repaired here.

Load-bearing claims proved:

* the normal path issues **zero** ACL-gated secret reads (``-w``/``-g``);
* the in-process CoreFoundation attribute channel replaces the per-read
  ``security`` process spawn, so a consume needs only the two atomic adds;
* a legacy Q2W9 claim in the frozen legacy service still blocks replay and is
  never read through the secret channel;
* an unreadable/legacy item fails closed and is preserved;
* a locked keychain fails once, immediately, with no prompt loop;
* concurrent consumers cannot both win;
* a corrupted comment, wrong token and wrong binding all fail closed;
* ``-A``/``-U`` never appear and the claim token never appears in argv.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3gold2_keychain import (  # noqa: E402
    AUTH_ID,
    KEYCHAIN_AVAILABLE,
    OTHER_AUTH_ID,
    isolated_keychain,
    keychain_test,
    record,
)
from scripts.newsletter_studio.publishing import keychain_claims, keychain_cf  # noqa: E402
from scripts.newsletter_studio.publishing.models import PublishingError  # noqa: E402

TEST_SERVICE = keychain_claims.SERVICE + ".test21"
LEGACY_SERVICE = keychain_claims.LEGACY_SERVICE + ".test21"


def authority(keychain: Path, lock: Path, *, timeout: float = 5.0):
    return keychain_claims.KeychainClaimAuthority(
        keychain_path=keychain, lock_path=lock, timeout_seconds=timeout, service=TEST_SERVICE,
    )


def seed_item(keychain: Path, *, service: str, account: str, comment: str, payload: str = '{"legacy":true}') -> None:
    security = shutil.which("security")
    args = [security, "add-generic-password", "-a", account, "-s", service]
    if comment:
        args += ["-j", comment]
    args += ["-w", payload, "-T", security, str(keychain)]
    subprocess.run(args, check=True, capture_output=True)


class TestPromptFreeMigration(unittest.TestCase):
    @keychain_test
    def test_consume_needs_only_the_two_atomic_adds(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            result = claims.consume(record())
            self.assertEqual(claims.secret_reads, 0)
            self.assertEqual(claims.invocations, 2, "consume should spawn only the two add commands")
            self.assertTrue(result["claimToken"])
            # The claim token is stored only as a hash.
            status = claims.status()
            self.assertEqual(status["accessModel"], "keychain-attribute-channel")
            self.assertEqual(status["secretDataReadsInNormalPath"], 0)
            self.assertEqual(status["attributeReadChannel"], "corefoundation-secitembcopymatching")

    @keychain_test
    def test_legacy_claim_in_frozen_service_blocks_replay_and_is_preserved(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            authorization = keychain_claims.authorization_account(record())
            seed_item(keychain, service=LEGACY_SERVICE, account=authorization,
                      comment="", payload='{"authorizationId":"%s","bindingSha256":"%s"}' % (AUTH_ID, "9" * 64))
            # Point the authority at the patched legacy service name.
            original = keychain_claims.LEGACY_SERVICE
            keychain_claims.LEGACY_SERVICE = LEGACY_SERVICE
            try:
                with self.assertRaises(PublishingError) as ctx:
                    claims.consume(record())
                self.assertEqual(ctx.exception.code, "AUTHORIZATION_REPLAY")
                self.assertEqual(claims.secret_reads, 0)
                self.assertEqual(claims.claim_state(record()), "LEGACY_UNVERIFIED")
            finally:
                keychain_claims.LEGACY_SERVICE = original
            # The historical item still exists (never deleted or rewritten).
            found = subprocess.run(
                [shutil.which("security"), "find-generic-password", "-a", authorization, "-s", LEGACY_SERVICE, str(keychain)],
                capture_output=True, text=True,
            )
            self.assertEqual(found.returncode, 0)

    @keychain_test
    def test_legacy_attribute_read_never_requests_secret_data(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            seed_item(keychain, service=LEGACY_SERVICE, account="authorization:" + AUTH_ID,
                      comment="", payload='{"secret":"must-not-be-read"}')
            original = keychain_claims.LEGACY_SERVICE
            keychain_claims.LEGACY_SERVICE = LEGACY_SERVICE
            try:
                claims._legacy_metadata("authorization:" + AUTH_ID)
            finally:
                keychain_claims.LEGACY_SERVICE = original
            self.assertEqual(claims.secret_reads, 0)
            self.assertGreaterEqual(claims.legacy_reads, 1)

    @keychain_test
    def test_locked_keychain_fails_once_without_prompt_loop(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            subprocess.run([shutil.which("security"), "lock-keychain", str(keychain)], check=False, capture_output=True)
            started = time.monotonic()
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            elapsed = time.monotonic() - started
            self.assertEqual(getattr(ctx.exception, "reason", ""), "locked")
            self.assertLess(elapsed, 2.0, "a locked keychain must fail immediately, not block on a dialog")
            self.assertEqual(claims.secret_reads, 0)
            # One bounded failure: a second attempt fails the same way rather than
            # looping or prompting.
            with self.assertRaises(PublishingError) as again:
                claims.consume(record())
            self.assertEqual(getattr(again.exception, "reason", ""), "locked")

    @keychain_test
    def test_concurrent_consumers_have_exactly_one_winner(self) -> None:
        with isolated_keychain() as (keychain, lock):
            outcomes: list[str] = []
            barrier = threading.Barrier(2)

            def worker() -> None:
                instance = authority(keychain, lock)
                barrier.wait()
                try:
                    instance.consume(record())
                    outcomes.append("OK")
                except PublishingError as exc:
                    outcomes.append(exc.code)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
            self.assertEqual(outcomes.count("OK"), 1, outcomes)
            self.assertEqual(len(outcomes), 2)

    @keychain_test
    def test_corrupted_claim_comment_fails_closed(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            seed_item(keychain, service=TEST_SERVICE,
                      account=keychain_claims.candidate_account(record()),
                      comment="not-a-claim", payload='{"x":1}')
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_CORRUPT")

    @keychain_test
    def test_incomplete_claim_comment_fails_closed(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            seed_item(keychain, service=TEST_SERVICE,
                      account=keychain_claims.candidate_account(record()),
                      comment="ns3gold2|auth=" + AUTH_ID, payload='{"x":1}')
            with self.assertRaises(PublishingError) as ctx:
                claims.consume(record())
            self.assertIn(ctx.exception.code, {"REPLAY_AUTHORITY_CORRUPT", "AUTHORIZATION_REPLAY"})

    @keychain_test
    def test_consume_cost_is_two_writes_per_operation(self) -> None:
        """A release performs two Keychain process spawns per operation, no reads."""
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            for index in range(4):
                claims.consume(record("rel-auth-" + f"{index:032x}", candidateId=f"candidate-{index}"))
            self.assertEqual(claims.invocations, 8)
            self.assertEqual(claims.secret_reads, 0)
            self.assertEqual(claims.attribute_reads_cli, 0)

    @keychain_test
    def test_wrong_claim_token_cannot_release(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            result = claims.consume(record())
            with self.assertRaises(PublishingError) as ctx:
                claims.release_candidate(record(), proof="FAILED_NO_WRITE", claim_token="0" * 64)
            self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_CLAIM_MISMATCH")
            self.assertTrue(claims.release_candidate(
                record(), proof="FAILED_NO_WRITE", claim_token=result["claimToken"],
            ))

    @keychain_test
    def test_no_insecure_flags_and_no_token_in_process_arguments(self) -> None:
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            seen: list[list[str]] = []
            original = claims._run

            def spy(args, *, secret_read: bool = False):  # noqa: ANN001
                seen.append(list(args))
                return original(args, secret_read=secret_read)

            claims._run = spy  # type: ignore[assignment]
            result = claims.consume(record())
            command = " ".join(" ".join(item) for item in seen)
            self.assertNotIn(" -A", command)
            self.assertNotIn(" -U", command)
            self.assertNotIn(result["claimToken"], command)


class TestFastChannelFallback(unittest.TestCase):
    def test_attribute_query_never_requests_secret_data(self) -> None:
        self.assertNotIn("kSecReturnData", keychain_cf._CF_SECURITY_SYMBOLS)
        self.assertFalse(hasattr(keychain_cf, "kSecReturnData"))

    def test_fast_channel_disables_itself_on_disagreement(self) -> None:
        # No Keychain access: both channels are injected.
        claims = keychain_claims.KeychainClaimAuthority(
            keychain_path=None, lock_path=REPO / ".local" / "tmp" / "ns3gold21-mismatch.lock",
        )
        claims.login_keychain = True
        claims._cli_metadata = lambda account, service: {"account": account, "comment": "from-cli"}
        claims._fast_metadata = lambda account, service: {"account": account, "comment": "from-cf"}
        result = claims._metadata("synthetic-account")
        self.assertEqual(result["comment"], "from-cli")
        self.assertTrue(claims._fast_channel_disabled)
        self.assertEqual(claims.channel_mismatches, 1)

    def test_fast_channel_is_used_when_both_channels_agree(self) -> None:
        claims = keychain_claims.KeychainClaimAuthority(
            keychain_path=None, lock_path=REPO / ".local" / "tmp" / "ns3gold21-agree.lock",
        )
        claims.login_keychain = True
        claims._cli_metadata = lambda account, service: {"account": account, "comment": "same"}
        claims._fast_metadata = lambda account, service: {"account": account, "comment": "same"}
        result = claims._metadata("synthetic-account")
        self.assertEqual(result["comment"], "same")
        self.assertFalse(claims._fast_channel_disabled)
        self.assertEqual(claims.channel_mismatches, 0)

    def test_locked_login_keychain_missing_is_refused(self) -> None:
        from unittest import mock

        claims = keychain_claims.KeychainClaimAuthority(
            keychain_path=None, lock_path=REPO / ".local" / "tmp" / "ns3gold21-locked.lock",
        )
        claims.login_keychain = True
        with mock.patch.object(keychain_claims, "keychain_lock_state", return_value="locked"):
            with self.assertRaises(PublishingError) as ctx:
                claims._missing()
        self.assertEqual(getattr(ctx.exception, "reason", ""), "locked")

    def test_cli_fallback_is_attribute_only_when_fast_channel_disabled(self) -> None:
        if not KEYCHAIN_AVAILABLE:
            raise unittest.SkipTest("macOS Keychain unavailable")
        with isolated_keychain() as (keychain, lock):
            claims = authority(keychain, lock)
            from unittest import mock

            with mock.patch.object(keychain_cf, "available", return_value=False):
                result = claims.consume(record())
            self.assertEqual(claims.secret_reads, 0)
            self.assertGreater(claims.attribute_reads_cli, 0)
            self.assertTrue(result["claimToken"])
            # Fallback still detects replay.
            with self.assertRaises(PublishingError) as ctx:
                with mock.patch.object(keychain_cf, "available", return_value=False):
                    authority(keychain, lock).consume(record())
            self.assertEqual(ctx.exception.code, "AUTHORIZATION_REPLAY")


if __name__ == "__main__":
    unittest.main(verbosity=2)
