"""P1-S1 F-03 / N-1 / N-3: lease heartbeat, handler timeout, and lease loss.

Required tests 4, 5 and 7.
"""
from __future__ import annotations

import os
import threading
import time
import unittest
from unittest import mock

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cosd.execution import leases


class LeaseHeartbeatTests(HardeningTest):
    """Required test 4."""

    def test_lease_ttl_is_overridable(self):
        with mock.patch.object(leases, "LEASE_TTL_S", 0.5):
            tid = self.new_task("noop")
            c = self.claim(tid)
            row = self.lease_row(c["lease_id"])
            acquired = leases._parse(row["acquired_at"])
            expires = leases._parse(row["expires_at"])
            self.assertAlmostEqual((expires - acquired).total_seconds(), 0.5, delta=0.2)

    def test_handler_longer_than_the_ttl_keeps_its_lease_and_completes_once(self):
        runs: list[int] = []
        midway: dict[str, object] = {}

        def long_handler(payload, checkpoint):
            runs.append(1)
            time.sleep(0.6)
            # another process runs reconciliation while this handler is mid-flight, past the TTL
            time.sleep(0.6)
            midway["repaired"] = self.engine.recovery.run()["repaired"]
            time.sleep(0.6)
            return {"done": True}

        with mock.patch.object(leases, "LEASE_TTL_S", 0.9):
            self.add_handler("long", long_handler, timeout_s=10)
            tid = self.new_task("long")
            t, box = self.run_in_thread(lambda: self.engine.execute_task(tid))
            time.sleep(0.15)
            lease = self.db.query_one("SELECT * FROM worker_leases WHERE task_id = ?", (tid,))
            first_expiry = lease["expires_at"]
            t.join(15)
            self.assertNotIn("error", box, box.get("error"))
            out = box["value"]

        self.assertTrue(out["ok"], out)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(runs, [1])
        self.assertEqual(midway["repaired"], [], "a live, heartbeating lease must not be reconciled")
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "COMPLETED")
        self.assertEqual([e["event_type"] for e in snap["events"]].count("completed"), 1)
        (attempt,) = snap["attempts"]
        self.assertEqual(attempt["state"], "COMPLETED")
        self.assertEqual(snap["leases"][0]["state"], "released")
        # the lease really was extended beyond its first expiry while the handler ran
        self.assertGreater(snap["leases"][0]["expires_at"], first_expiry)

    def test_heartbeat_thread_stops_when_the_handler_ends(self):
        before = {t.name for t in threading.enumerate()}
        with mock.patch.object(leases, "LEASE_TTL_S", 0.6):
            self.add_handler("brief", lambda p, c: (time.sleep(0.3), {"ok": True})[1])
            self.assertTrue(self.engine.execute_task(self.new_task("brief"))["ok"])
        time.sleep(0.1)
        extra = [t.name for t in threading.enumerate() if t.name not in before and "heartbeat" in t.name]
        self.assertEqual(extra, [])

    def test_heartbeat_stops_after_a_handler_timeout(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(leases, "LEASE_TTL_S", 0.6):
            self.add_handler("hang", lambda p, c: release.wait(10) and {"ok": True}, timeout_s=0.3)
            self.engine.execute_task(self.new_task("hang"))
            time.sleep(0.1)
        names = [t.name for t in threading.enumerate() if "heartbeat" in t.name]
        self.assertEqual(names, [])


class HandlerTimeoutTests(HardeningTest):
    """Required test 5: a handler that blocks past its timeout cannot hold the worker, or change anything later."""

    BOUND_S = 3.0

    def _run_hung_handler(self, **spec_kw):
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hang(payload, checkpoint):
            started.set()
            try:
                release.wait(8)
                return {"late": "result"}
            finally:
                finished.set()

        self.add_handler("hang", hang, timeout_s=0.3, **spec_kw)
        tid = self.new_task("hang")
        t0 = time.monotonic()
        out = self.engine.execute_task(tid)
        elapsed = time.monotonic() - t0
        self.assertTrue(started.is_set())
        return tid, out, elapsed, release, finished

    def test_worker_returns_promptly_and_marks_the_attempt_failed_with_the_retry_policy(self):
        tid, out, elapsed, release, finished = self._run_hung_handler(retryable=True, max_attempts=3)
        self.assertLess(elapsed, self.BOUND_S, "the worker waited for the hung handler")
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["error"]["error"], "timeout")
        self.assertTrue(out["error"]["retriable"])
        self.assertIsNotNone(out["retry_after_at"])
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "FAILED")
        (attempt,) = snap["attempts"]
        self.assertEqual(attempt["state"], "RETRY_WAIT")
        self.assertIsNotNone(attempt["finished_at"])
        self.assertEqual(snap["leases"][0]["state"], "released")

        # now let the abandoned handler finish: nothing may change
        before = self.snapshot(tid)
        release.set()
        self.assertTrue(finished.wait(5))
        time.sleep(0.2)
        self.assertEqual(self.snapshot(tid), before)

    def test_non_retryable_handler_fails_permanently_on_timeout(self):
        tid, out, elapsed, release, finished = self._run_hung_handler(retryable=False, max_attempts=1)
        self.assertLess(elapsed, self.BOUND_S)
        self.assertEqual(out["status"], "failed")
        self.assertFalse(out["error"]["retriable"])
        self.assertIsNone(out["retry_after_at"])
        (attempt,) = self.snapshot(tid)["attempts"]
        self.assertEqual(attempt["state"], "FAILED")
        before = self.snapshot(tid)
        release.set()
        self.assertTrue(finished.wait(5))
        time.sleep(0.2)
        self.assertEqual(self.snapshot(tid), before)

    def test_abandoned_handler_sees_cancel_check_turn_true(self):
        seen: list[bool] = []
        release = threading.Event()
        finished = threading.Event()
        self.addCleanup(release.set)

        def hang(payload, checkpoint, cancel_check):
            release.wait(8)
            seen.append(cancel_check())
            finished.set()
            return {"late": True}

        self.add_handler("hang", hang, timeout_s=0.3)
        tid = self.new_task("hang")
        self.engine.execute_task(tid)
        release.set()
        self.assertTrue(finished.wait(5))
        self.assertEqual(seen, [True])


class InterpreterExitTests(HardeningTest):
    """A handler that never returns must not keep the process alive after its task has timed out."""

    EXIT_BOUND_S = 10.0

    def test_process_exits_promptly_with_a_handler_blocked_forever(self):
        import subprocess
        import sys

        script = Path(__file__).resolve().parent / "hung_handler_script.py"
        repo_root = Path(__file__).resolve().parents[3]
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [sys.executable, "-s", "-E", str(script), str(repo_root), str(self.state)],
                capture_output=True,
                text=True,
                timeout=self.EXIT_BOUND_S,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        except subprocess.TimeoutExpired:
            self.fail(f"the process was still alive {self.EXIT_BOUND_S}s after its only task timed out")
        elapsed = time.monotonic() - t0
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "failed")  # the timeout was handled as before
        self.assertLess(elapsed, self.EXIT_BOUND_S)


class LeaseLossTests(HardeningTest):
    """Required test 7 (N-3): losing the lease at any renew point ends the attempt cleanly."""

    def _phased_handler(self, *, lose_lease: bool):
        def phased(payload, checkpoint):
            if lose_lease:
                with self.db.transaction() as conn:
                    conn.execute("UPDATE worker_leases SET state = 'expired'")
            return {
                "_checkpoint": {"checkpoint_key": "progress", "data": {"done": True, "partial": 1.0}},
                "partial": 1.0,
            }

        return phased

    def _assert_ended_cleanly(self, tid: str, out: dict) -> None:
        self.assertIs(out["ok"], False)
        snap = self.snapshot(tid)
        self.assertNotEqual(snap["task"]["state"], "RUNNING", "the task was left RUNNING")
        for attempt in snap["attempts"]:
            self.assertIsNotNone(attempt["finished_at"], "an attempt was left unfinished")
        for lease in snap["leases"]:
            self.assertNotEqual(lease["state"], "active")

    def test_lease_lost_during_the_checkpoint_path(self):
        self.add_handler("phased", self._phased_handler(lose_lease=True), policy="checkpoint_resume")
        tid = self.new_task("phased")
        out = self.engine.execute_task(tid)  # must not raise
        self._assert_ended_cleanly(tid, out)
        self.assertEqual(self.engine.list_checkpoints(tid)["checkpoints"], [])

    def test_renew_lease_raising_in_the_checkpoint_path(self):
        self.add_handler("phased", self._phased_handler(lose_lease=False), policy="checkpoint_resume")
        tid = self.new_task("phased")
        real = leases.renew_lease
        calls: list[int] = []

        def flaky(conn, *, lease_id, worker_id):
            calls.append(1)
            if len(calls) >= 2:  # the first renewal is the start of execution; the second is the checkpoint
                raise RuntimeError("lease not owned by worker")
            return real(conn, lease_id=lease_id, worker_id=worker_id)

        with mock.patch("cosd.execution.worker.renew_lease", flaky):
            out = self.engine.execute_task(tid)
        self.assertGreaterEqual(len(calls), 2)
        self._assert_ended_cleanly(tid, out)

    def test_renew_lease_raising_at_the_start_of_execution(self):
        tid = self.new_task("noop")
        with mock.patch(
            "cosd.execution.worker.renew_lease", side_effect=RuntimeError("lease not owned by worker")
        ):
            out = self.engine.execute_task(tid)
        self._assert_ended_cleanly(tid, out)

    def test_lease_lost_mid_handler_discards_the_result_and_reconciles(self):
        def loses(payload, checkpoint):
            with self.db.transaction() as conn:
                conn.execute("UPDATE worker_leases SET state = 'expired'")
            return {"v": 1}

        self.add_handler("loses", loses)
        tid = self.new_task("loses")
        out = self.engine.execute_task(tid)
        self._assert_ended_cleanly(tid, out)
        self.assertIsNone(self.registry.get_task(tid)["result"])
        self.assertIn("late_result_discarded", self.event_types(tid))
        self.assertNotIn("completed", self.event_types(tid))

    def test_unexpected_error_in_the_checkpoint_write_never_strands_the_task(self):
        self.add_handler("phased", self._phased_handler(lose_lease=False), policy="checkpoint_resume")
        tid = self.new_task("phased")
        with mock.patch("cosd.execution.worker.write_checkpoint", side_effect=ValueError("bad checkpoint")):
            out = self.engine.execute_task(tid)
        self.assertIs(out["ok"], False)
        self.assertEqual(self.task_state(tid), "FAILED")


if __name__ == "__main__":
    unittest.main()
