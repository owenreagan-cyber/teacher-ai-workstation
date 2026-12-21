"""P1-S1 F-07 / N-4: recovery reconciles terminal tasks, never resurrects them, and runs lazily.

Required test 8.
"""
from __future__ import annotations

import threading
import time
import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cos.config import load_config
from cosd.monitor import runtime_snapshot


class TerminalReconcileTests(HardeningTest):
    def _cancel_while_running(self, kind: str = "noop") -> tuple[str, dict]:
        tid = self.new_task(kind)
        c = self.claim(tid)
        self.registry.cancel_task(tid)
        return tid, c

    def test_cancelled_task_with_an_unfinished_attempt_is_reconciled(self):
        tid, c = self._cancel_while_running()
        self.assertIsNone(self.attempt_row(c["attempt_id"])["finished_at"])
        self.assertEqual(self.lease_row(c["lease_id"])["state"], "active")

        report = self.engine.recovery.run()

        self.assertIn(tid, [r["task_id"] for r in report["repaired"]])
        self.assertEqual(self.task_state(tid), "CANCELLED")
        self.assertIsNotNone(self.attempt_row(c["attempt_id"])["finished_at"])
        self.assertNotEqual(self.lease_row(c["lease_id"])["state"], "active")
        self.assertIn("recovery", self.event_types(tid))

    def test_cancelled_task_with_only_an_active_lease_is_reconciled(self):
        tid, c = self._cancel_while_running()
        with self.db.transaction() as conn:  # the attempt is already over; the lease was never released
            conn.execute(
                "UPDATE execution_attempts SET state = 'FAILED', finished_at = ? WHERE id = ?",
                ("2000-01-01T00:00:00.000+00:00", c["attempt_id"]),
            )
        self.engine.recovery.run()
        self.assertEqual(self.task_state(tid), "CANCELLED")
        self.assertNotEqual(self.lease_row(c["lease_id"])["state"], "active")

    def test_terminal_tasks_are_never_requeued_even_with_a_replayable_handler(self):
        # noop is safe_replay: the policy that would requeue an interrupted RUNNING task
        cancelled, c1 = self._cancel_while_running("noop")
        self.expire_lease(c1["lease_id"])
        completed = self.new_task("noop", title="completed")
        c2 = self.claim(completed)
        self.assertTrue(
            self.worker._complete(completed, c2["attempt_id"], c2["worker_id"], c2["lease_id"], result={})["ok"]
        )
        with self.db.transaction() as conn:  # a stray unfinished attempt and an expired active lease
            conn.execute(
                """INSERT INTO execution_attempts(task_id, attempt_number, worker_id, state, started_at, heartbeat_at)
                   VALUES (?, 9, 'ghost', 'RUNNING', '2000-01-01T00:00:00.000+00:00', '2000-01-01T00:00:00.000+00:00')""",
                (completed,),
            )
            attempt_id = conn.execute("SELECT MAX(id) FROM execution_attempts").fetchone()[0]
            conn.execute(  # worker_leases.task_id is UNIQUE: revive the spent row as a stale active lease
                """UPDATE worker_leases SET lease_id = 'ghostlease', worker_id = 'ghost', attempt_id = ?,
                   expires_at = '2000-01-01T00:00:01.000+00:00', state = 'active' WHERE task_id = ?""",
                (attempt_id, completed),
            )

        for _ in range(3):  # repeatedly: reconciliation is idempotent
            self.engine.recovery.run()
            self.assertEqual(self.task_state(cancelled), "CANCELLED")
            self.assertEqual(self.task_state(completed), "COMPLETED")
        self.assertIsNotNone(self.attempt_row(attempt_id)["finished_at"])
        self.assertEqual(self.lease_row("ghostlease")["state"], "expired")
        # and the queue never offers them
        self.assertEqual(self.engine.queue.list_eligible(), [])

    def test_a_live_running_task_is_not_touched(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        report = self.engine.recovery.run()
        self.assertEqual(report["repaired"], [])
        self.assertEqual(self.task_state(tid), "RUNNING")
        self.assertEqual(self.lease_row(c["lease_id"])["state"], "active")

    def test_interrupted_running_task_is_still_requeued_by_policy(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        self.expire_lease(c["lease_id"])
        report = self.engine.recovery.run()
        self.assertEqual(report["repaired"], [{"task_id": tid, "action": "requeued"}])
        self.assertEqual(self.task_state(tid), "QUEUED")

    def test_reconciliation_is_idempotent_and_does_not_double_count(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        self.expire_lease(c["lease_id"])
        self.assertEqual(len(self.engine.recovery.run()["repaired"]), 1)
        self.assertEqual(self.engine.recovery.run()["repaired"], [])
        self.assertEqual(self.event_types(tid).count("recovery"), 1)


class LazyReconcileTests(HardeningTest):
    """Reconciliation runs when a task is claimed or executed and when runtime status is read."""

    def _stale_running(self) -> tuple[str, dict]:
        tid = self.new_task("noop", title="stale")
        c = self.claim(tid)
        self.expire_lease(c["lease_id"])
        self.assertEqual(self.task_state(tid), "RUNNING")
        return tid, c

    def _cancelled_running(self) -> tuple[str, dict]:
        tid = self.new_task("noop", title="cancelled")
        c = self.claim(tid)
        self.registry.cancel_task(tid)
        return tid, c

    def test_runs_on_claim(self):
        stale, _ = self._stale_running()
        cancelled, cc = self._cancelled_running()
        other = self.new_task("noop", title="other")
        self.claim(other)
        self.assertEqual(self.task_state(stale), "QUEUED")
        self.assertIsNotNone(self.attempt_row(cc["attempt_id"])["finished_at"])
        self.assertEqual(self.task_state(cancelled), "CANCELLED")

    def test_runs_on_execute(self):
        stale, _ = self._stale_running()
        cancelled, cc = self._cancelled_running()
        other = self.new_task("noop", title="other")
        self.assertTrue(self.engine.execute_task(other)["ok"])
        self.assertEqual(self.task_state(stale), "QUEUED")
        self.assertIsNotNone(self.attempt_row(cc["attempt_id"])["finished_at"])
        self.assertEqual(self.task_state(cancelled), "CANCELLED")

    def test_runs_on_execute_claimed(self):
        other = self.new_task("noop", title="other")
        c = self.claim(other)  # claimed first, so the stale task below is not seen by this claim
        stale, _ = self._stale_running()
        self.assertEqual(self.task_state(stale), "RUNNING")
        self.worker.execute_claimed(
            task_id=other, attempt_id=c["attempt_id"], worker_id=c["worker_id"], lease_id=c["lease_id"]
        )
        self.assertNotEqual(self.task_state(stale), "RUNNING")

    def test_runs_on_runtime_status_read(self):
        stale, _ = self._stale_running()
        cancelled, cc = self._cancelled_running()
        body = runtime_snapshot(
            registry=self.registry, engine=self.engine, cfg=load_config(), state_base=self.state
        )
        self.assertTrue(body["ok"])
        self.assertEqual(self.task_state(stale), "QUEUED")
        self.assertIsNotNone(self.attempt_row(cc["attempt_id"])["finished_at"])
        self.assertEqual(body["task_counts"]["RUNNING"], 0, "status must report the reconciled counts")

    def test_status_read_never_fails_because_reconciliation_failed(self):
        from unittest import mock

        with mock.patch.object(self.engine.recovery, "run", side_effect=RuntimeError("boom")):
            body = runtime_snapshot(
                registry=self.registry, engine=self.engine, cfg=load_config(), state_base=self.state
            )
        self.assertTrue(body["ok"])

    def test_no_background_thread_is_started(self):
        before = {t.ident for t in threading.enumerate()}
        from cosd.execution.engine import ExecutionEngine

        engine = ExecutionEngine.open(self.state)
        engine.startup_recovery()
        tid = engine.registry.create_task(kind="noop", title="x")[0]["id"]
        engine.execute_task(tid)
        runtime_snapshot(registry=engine.registry, engine=engine, cfg=load_config(), state_base=self.state)
        # a finished handler's pool thread winds down asynchronously; nothing may outlive that
        deadline = time.monotonic() + 3
        leftover: set = set()
        while time.monotonic() < deadline:
            leftover = {t.ident for t in threading.enumerate()} - before
            if not leftover:
                break
            time.sleep(0.02)
        self.assertEqual(leftover, set(), "reconciliation must not leave a thread behind")


if __name__ == "__main__":
    unittest.main()
