"""PR 510 audit F-2: sqlite3 errors in the start, checkpoint and settle paths.

A busy database or a failing transaction must not escape execute_claimed, must not lose a result
silently, and must not leave the task RUNNING for good. The settle is retried a bounded number of
times; if it still fails the worker returns a clear non-success status and leaves the lease and the
attempt for lazy reconciliation, which repairs the task once the lease has expired.

Errors are injected (no real lock waits), so the tests are fast and deterministic.
"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cosd.execution import worker as worker_module

FOREVER = 10**6


class _FlakyTransactions:
    """Make db.transaction() raise sqlite3.OperationalError while armed, a limited number of times."""

    def __init__(self, db, fail_times: int, *, armed: bool = False):
        self._db = db
        self._real = db.transaction
        self.remaining = fail_times
        self.failed = 0
        self.armed = armed
        db.transaction = self

    def __call__(self):
        if self.armed and self.remaining > 0:
            self.remaining -= 1
            self.failed += 1
            raise sqlite3.OperationalError("database is locked")
        return self._real()

    def restore(self) -> None:
        self._db.__dict__.pop("transaction", None)


class StorageErrorTest(HardeningTest):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(worker_module, "STORAGE_RETRY_SLEEPS_S", (0.0, 0.0), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def flaky(self, fail_times: int, *, armed: bool = False) -> _FlakyTransactions:
        f = _FlakyTransactions(self.db, fail_times, armed=armed)
        self.addCleanup(f.restore)
        return f

    def execute(self, tid: str, c: dict) -> dict:
        try:
            return self.worker.execute_claimed(
                task_id=tid, attempt_id=c["attempt_id"], worker_id=c["worker_id"], lease_id=c["lease_id"]
            )
        except BaseException as exc:  # noqa: BLE001 - the defect: a raw sqlite3 error escaped
            self.fail(f"{type(exc).__name__} escaped execute_claimed: {exc}")

    def assert_left_for_reconciliation(self, tid: str, c: dict) -> None:
        """Nothing was written: RUNNING task, unfinished attempt, still-active lease."""
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "RUNNING")
        self.assertIsNone(snap["attempts"][0]["finished_at"])
        self.assertEqual(snap["leases"][0]["state"], "active")

    def assert_repaired_lazily(self, tid: str, c: dict, flaky: _FlakyTransactions | None) -> None:
        """Once the database is healthy and the lease has expired, lazy reconciliation repairs the task."""
        if flaky is not None:
            flaky.restore()
        self.expire_lease(c["lease_id"])
        self.engine.recovery.run()
        snap = self.snapshot(tid)
        self.assertNotEqual(snap["task"]["state"], "RUNNING")
        self.assertIsNotNone(snap["attempts"][0]["finished_at"])
        self.assertNotEqual(snap["leases"][0]["state"], "active")

    def assert_unavailable(self, out: dict, stage: str) -> None:
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "storage_unavailable")
        self.assertEqual(out["stage"], stage)
        self.assertIs(out["result_saved"], False)
        self.assertTrue(out["error"]["retriable"])


class StartPathTests(StorageErrorTest):
    def test_persistent_error_returns_a_status_and_leaves_the_task_for_reconciliation(self):
        ran = []
        self.add_handler("ok", lambda payload, checkpoint: ran.append(1) or {"v": 1})
        tid = self.new_task("ok")
        c = self.claim(tid)
        flaky = self.flaky(FOREVER, armed=True)
        out = self.execute(tid, c)
        self.assert_unavailable(out, "start")
        self.assertEqual(ran, [], "the handler must not run when the attempt could not be started")
        flaky.restore()
        self.assert_left_for_reconciliation(tid, c)
        self.assert_repaired_lazily(tid, c, None)
        self.assertEqual(self.task_state(tid), "QUEUED")  # safe_replay

    def test_transient_error_is_retried(self):
        self.add_handler("ok", lambda payload, checkpoint: {"v": 1})
        tid = self.new_task("ok")
        c = self.claim(tid)
        flaky = self.flaky(1, armed=True)
        out = self.execute(tid, c)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(flaky.failed, 1)
        self.assertEqual(self.task_state(tid), "COMPLETED")


class CheckpointPathTests(StorageErrorTest):
    def _handler(self, flaky_box):
        def handler(payload, checkpoint):
            flaky_box["flaky"].armed = True
            return {"_checkpoint": {"checkpoint_key": "progress", "data": {"x": 1}}, "partial": 1}

        return handler

    def test_persistent_error_returns_a_status_and_leaves_the_task_for_reconciliation(self):
        box: dict = {}
        self.add_handler("cp", self._handler(box))
        tid = self.new_task("cp")
        c = self.claim(tid)
        box["flaky"] = flaky = self.flaky(FOREVER)
        out = self.execute(tid, c)
        self.assert_unavailable(out, "checkpoint")
        flaky.restore()
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "RUNNING")
        self.assertIsNone(snap["attempts"][0]["finished_at"])
        self.assertEqual(snap["leases"][0]["state"], "active")
        self.assert_repaired_lazily(tid, c, None)

    def test_transient_error_is_retried(self):
        box: dict = {}
        self.add_handler("cp", self._handler(box))
        tid = self.new_task("cp")
        c = self.claim(tid)
        box["flaky"] = flaky = self.flaky(1)
        out = self.execute(tid, c)
        self.assertEqual(out["status"], "checkpointed")
        self.assertEqual(flaky.failed, 1)


class SettlePathTests(StorageErrorTest):
    def _arming_handler(self, box, result=None):
        def handler(payload, checkpoint):
            box["flaky"].armed = True
            return result if result is not None else {"v": 1}

        return handler

    def test_persistent_error_is_bounded_and_the_result_is_not_lost_silently(self):
        box: dict = {}
        self.add_handler("ok", self._arming_handler(box, {"v": 7}))
        tid = self.new_task("ok")
        c = self.claim(tid)
        box["flaky"] = flaky = self.flaky(FOREVER)
        out = self.execute(tid, c)
        self.assert_unavailable(out, "settle")
        self.assertEqual(out["result"], {"v": 7}, "the handler's result is handed back, not dropped")
        self.assertEqual(flaky.failed, 3, "one try plus two bounded retries")
        flaky.restore()
        self.assert_left_for_reconciliation(tid, c)
        self.assert_repaired_lazily(tid, c, None)

    def test_transient_error_is_retried_and_completes_exactly_once(self):
        box: dict = {}
        self.add_handler("ok", self._arming_handler(box))
        tid = self.new_task("ok")
        c = self.claim(tid)
        box["flaky"] = flaky = self.flaky(2)
        out = self.execute(tid, c)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(flaky.failed, 2)
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "COMPLETED")
        self.assertEqual([e["event_type"] for e in snap["events"]].count("completed"), 1)
        self.assertEqual(snap["leases"][0]["state"], "released")

    def test_a_failing_settle_of_a_failed_result_is_also_contained(self):
        box: dict = {}

        def boom(payload, checkpoint):
            box["flaky"].armed = True
            raise RuntimeError("handler failed")

        self.add_handler("boom", boom)
        tid = self.new_task("boom")
        c = self.claim(tid)
        box["flaky"] = flaky = self.flaky(FOREVER)
        out = self.execute(tid, c)
        self.assert_unavailable(out, "settle")
        flaky.restore()
        self.assert_left_for_reconciliation(tid, c)
        self.assert_repaired_lazily(tid, c, None)

    def test_an_error_raised_inside_the_settle_transaction_is_contained(self):
        """The audit's own repro: a trigger aborts the INSERT of the completed event."""
        self.add_handler("ok", lambda payload, checkpoint: {"v": 1})
        tid = self.new_task("ok")
        c = self.claim(tid)
        with self.db.transaction() as conn:
            conn.execute(
                """CREATE TRIGGER fail_completed BEFORE INSERT ON task_events
                   WHEN NEW.event_type = 'completed'
                   BEGIN SELECT RAISE(ABORT, 'boom'); END"""
            )
        out = self.execute(tid, c)
        self.assert_unavailable(out, "settle")
        self.assert_left_for_reconciliation(tid, c)
        with self.db.transaction() as conn:
            conn.execute("DROP TRIGGER fail_completed")
        self.assert_repaired_lazily(tid, c, None)


class OuterNetTests(StorageErrorTest):
    def test_a_read_error_anywhere_in_execute_claimed_never_escapes(self):
        self.add_handler("ok", lambda payload, checkpoint: {"v": 1})
        tid = self.new_task("ok")
        c = self.claim(tid)
        with mock.patch.object(
            self.db, "query_one", side_effect=sqlite3.OperationalError("disk I/O error"), create=True
        ):
            out = self.execute(tid, c)
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "storage_unavailable")
        self.assertIs(out["result_saved"], False)

    def test_the_ownership_mismatch_error_still_raises(self):
        self.add_handler("ok", lambda payload, checkpoint: {"v": 1})
        tid = self.new_task("ok")
        c = self.claim(tid)
        with self.assertRaises(RuntimeError):
            self.worker.execute_claimed(
                task_id=tid, attempt_id=c["attempt_id"], worker_id="someone-else", lease_id=c["lease_id"]
            )


if __name__ == "__main__":
    unittest.main()
