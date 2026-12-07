#!/usr/bin/env python3
"""NS3-M replay-marker durability, concurrency, and rollback-limitation tests.

No Canvas contact and no live release. Synthetic markers only.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.newsletter_studio.publishing import approvals, front_page, models, production_release, release, release_authority, replay_authority  # noqa: E402

FAILURES: list[str] = []
AUTH_ID = "rel-auth-" + "a" * 32
NONCE = "b" * 32


def ok(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_durable_exclusive_write_is_atomic_owner_only_and_persistent() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-marker-") as tmp:
        path = Path(tmp) / "marker.json"
        models.durable_exclusive_write(path, {"value": 1})
        ok(stat.S_IMODE(path.stat().st_mode) == 0o600, "marker mode is not 0600")
        ok(json.loads(path.read_text()) == {"value": 1}, "marker payload mismatch")
        try:
            models.durable_exclusive_write(path, {"value": 2})
            ok(False, "exclusive marker overwrote an existing file")
        except FileExistsError:
            pass
        ok(json.loads(path.read_text()) == {"value": 1}, "exclusive marker was modified")


def test_consumed_authorization_marker_survives_process_restart() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-restart-") as home:
        env = os.environ.copy()
        env["NEWSLETTER_STUDIO_HOME"] = home
        env["PYTHONPATH"] = str(REPO_ROOT)
        create = (
            "from scripts.newsletter_studio.publishing import release_authority as ra, replay_authority as rpa;"
            f"a = rpa.FileReplayAuthority({home!r} + '/replay-authority');"
            f"ra._consume_signed_authorization({{'authorizationId': '{AUTH_ID}', 'nonce': '{NONCE}'}}, replay_authority=a);"
            f"print(ra.consumed_path('{AUTH_ID}'))"
        )
        created = subprocess.run([sys.executable, "-c", create], capture_output=True, text=True, env=env)
        ok(created.returncode == 0, f"marker creation failed: {created.stderr.strip()[:200]}")
        check = (
            "from scripts.newsletter_studio.publishing import release_authority as ra;"
            f"p = ra.consumed_path('{AUTH_ID}');"
            "print(p.exists())"
        )
        second = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True, env=env)
        ok(second.returncode == 0 and second.stdout.strip().endswith("True"), "consumed marker did not survive restart")


def test_corrupt_marker_is_reported_and_blocks_activation() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-corrupt-") as tmp:
        root = Path(tmp) / "release-authority"
        consumed = root / "consumed"
        consumed.mkdir(parents=True)
        (consumed / f"{AUTH_ID}.json").write_text("{not-json", encoding="utf-8")
        approvals_root = Path(tmp) / "approvals"
        with mock.patch.object(release_authority, "AUTHORITY_ROOT", root), \
             mock.patch.object(approvals, "CONSUMED_ROOT", approvals_root):
            status = release_authority.replay_registry_status()
            ok(status["corruptMarkers"] == [f"{AUTH_ID}.json"], "corrupt marker was not reported")
            authority = release_authority.authority_status()
            ok(authority["productionActivationBlocked"] is True, "corrupt marker did not block activation")
            ok("REPLAY REGISTRY CORRUPT" in authority["displayStatus"], "corrupt status is not displayed")
            ok(any("corrupt" in blocker for blocker in authority["blockers"]), "corrupt blocker is missing")


def test_replay_authority_status_is_explicit() -> None:
    status = release_authority.replay_registry_status()
    authority = status["authority"]
    if status.get("writePathProven"):
        ok(status["rollbackResistant"] is True, "write-proven Keychain authority is not rollback-resistant")
        ok("full Keychain restore" in status["rollbackLimitation"], "Keychain rollback limit is not documented")
    else:
        ok(status["rollbackResistant"] is False, "unproven authority claims rollback resistance")
    ok(status["productionActivationBlocked"] is True, "activation is not blocked")
    ok(status["atomicExclusiveWrite"] is True, "atomic exclusive write is not reported")
    ok(status["fileAndDirectoryFsync"] is True, "fsync durability is not reported")
    ok(bool(status["requiredForActivation"]), "required activation authority is not documented")


def test_concurrent_authorization_consumption_has_one_winner() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-race-") as tmp:
        root = Path(tmp) / "release-authority"
        authority = replay_authority.FileReplayAuthority(Path(tmp) / "replay-authority")
        with mock.patch.object(release_authority, "AUTHORITY_ROOT", root):
            results: list[str] = []
            barrier = threading.Barrier(8)

            def worker() -> None:
                barrier.wait()
                try:
                    release_authority._consume_signed_authorization(
                        {"authorizationId": AUTH_ID, "nonce": NONCE}, replay_authority=authority,
                    )
                    results.append("ok")
                except models.PublishingError as exc:
                    results.append(exc.code)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
            ok(results.count("ok") == 1, f"expected one winner, got {results}")
            ok(results.count("AUTHORIZATION_REPLAY") == 7, f"expected seven replay refusals, got {results}")
            ok(len(list((root / "consumed").glob("*.json"))) == 1, "more than one consumption marker exists")


def test_existing_or_empty_marker_fails_closed() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-empty-") as tmp:
        root = Path(tmp) / "release-authority"
        consumed = root / "consumed"
        consumed.mkdir(parents=True)
        (consumed / f"{AUTH_ID}.json").write_bytes(b"")
        with mock.patch.object(release_authority, "AUTHORITY_ROOT", root):
            try:
                release_authority._consume_signed_authorization({"authorizationId": AUTH_ID, "nonce": NONCE})
                ok(False, "empty marker did not block consumption")
            except release_authority.ReleaseAuthorityError as exc:
                ok(exc.code == "AUTHORIZATION_REPLAY", f"empty marker code: {exc.code}")


def test_concurrent_lock_acquisition_has_one_winner() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-lock-race-") as tmp:
        root = Path(tmp)
        results: list[str] = []
        barrier = threading.Barrier(8)

        def worker() -> None:
            barrier.wait()
            try:
                production_release._acquire_lock(root, AUTH_ID)
                results.append("ok")
            except production_release.ProductionReleaseError as exc:
                results.append(exc.code)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        ok(results.count("ok") == 1, f"expected one lock winner, got {results}")
        ok(results.count("RELEASE_IN_PROGRESS") == 7, f"expected seven lock refusals, got {results}")


def test_malformed_approval_nonce_cannot_escape_the_state_root() -> None:
    try:
        approvals.consumed_path("../../escape")
        ok(False, "malformed approval nonce was accepted")
    except models.PublishingError as exc:
        ok(exc.code == "BAD_APPROVAL_NONCE", f"malformed nonce code: {exc.code}")


def test_approval_nonce_marker_is_owner_only_and_blocks_replay() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-nonce-") as tmp:
        consumed = Path(tmp)
        with mock.patch.object(approvals, "CONSUMED_ROOT", consumed):
            path = approvals.consume_nonce({"nonce": NONCE, "approvalId": "synthetic"})
            ok(stat.S_IMODE(path.stat().st_mode) == 0o600, "approval nonce marker mode is not 0600")
            ok(json.loads(path.read_text())["nonce"] == NONCE, "approval nonce marker payload mismatch")
            try:
                approvals.consume_nonce({"nonce": NONCE, "approvalId": "synthetic"})
                ok(False, "approval nonce was consumed twice")
            except models.PublishingError as exc:
                ok(exc.code == "APPROVAL_REPLAY", f"approval replay code: {exc.code}")


def test_lock_and_claim_are_owner_only_and_block_duplicates() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3m-lock-") as tmp:
        root = Path(tmp)
        lock = production_release._acquire_lock(root, AUTH_ID)
        ok(stat.S_IMODE(lock.stat().st_mode) == 0o600, "lock mode is not 0600")
        try:
            production_release._acquire_lock(root, AUTH_ID)
            ok(False, "duplicate lock was acquired")
        except production_release.ProductionReleaseError as exc:
            ok(exc.code == "RELEASE_IN_PROGRESS", f"duplicate lock code: {exc.code}")
        production_release._release_lock(lock)
        claim = production_release._acquire_claim(root, "ns3d-q2w9-synthetic", AUTH_ID)
        ok(stat.S_IMODE(claim.stat().st_mode) == 0o600, "claim mode is not 0600")
        try:
            production_release._acquire_claim(root, "ns3d-q2w9-synthetic", AUTH_ID)
            ok(False, "duplicate claim was acquired")
        except production_release.ProductionReleaseError as exc:
            ok(exc.code == "RELEASE_ALREADY_EXISTS", f"duplicate claim code: {exc.code}")
        production_release._release_claim(claim)


def test_legacy_front_page_path_rejects_an_injected_live_transport() -> None:
    class LiveTransport:
        transport = "live"

    try:
        front_page.execute_front_page_release(
            "synthetic-candidate", preflight_id="synthetic", confirmation="synthetic", transport=LiveTransport(),
        )
        ok(False, "legacy front-page path accepted a live transport")
    except models.PublishingError as exc:
        ok(exc.code == "LIVE_WRITES_DISABLED", f"legacy live transport code: {exc.code}")


def test_legacy_announcement_and_rollback_paths_reject_live_transports() -> None:
    class LiveTransport:
        transport = "live"

    for label, call in (
        ("announcement operation", lambda: release.execute_announcement_operation_release(
            "synthetic-candidate", scope="ANNOUNCEMENT_UPDATE", preflight_id="synthetic",
            confirmation="synthetic", transport=LiveTransport(),
        )),
        ("rollback", lambda: release.simulate_rollback(
            "synthetic-candidate", release_id="synthetic", approval={}, transport=LiveTransport(),
            confirmation="synthetic",
        )),
    ):
        try:
            call()
            ok(False, f"legacy {label} path accepted a live transport")
        except models.PublishingError as exc:
            ok(exc.code == "LIVE_WRITES_DISABLED", f"legacy {label} code: {exc.code}")


def test_restoring_an_older_marker_copy_is_not_claimed_as_detected() -> None:
    # A .local restore does not remove Keychain claims, but a full Keychain
    # restore or owner deletion is still a limitation and must be stated.
    status = release_authority.replay_registry_status()
    authority = status["authority"]
    if status.get("writePathProven"):
        ok(status["rollbackResistant"] is True, "write-proven Keychain authority is not rollback-resistant")
        ok("full Keychain restore" in status["rollbackLimitation"], "Keychain rollback limit is not explicit")
    else:
        ok(status["rollbackResistant"] is False, "unproven authority claims rollback resistance")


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
    print(f"PASS {len(tests)} NS3-M replay-marker tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
