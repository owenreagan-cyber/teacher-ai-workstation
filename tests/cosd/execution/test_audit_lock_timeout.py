"""PR 510 audit F-3: the audit append must not block forever on the log's flock.

AuditLog gains an optional lock_timeout. Its default (None) keeps the old blocking behaviour for every
existing caller. TaskAudit uses a bounded wait, so a lock held elsewhere only degrades the audit trail:
the committed task change and the caller's result are untouched.
"""
from __future__ import annotations

import contextlib
import fcntl
import io
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cos.audit import AuditLog, verify
from cosd import task_audit


class _HeldLock:
    """Hold the audit log's exclusive flock from a separate open file description."""

    def __init__(self, path: Path):
        self._fh = open(path, "r+b")
        fcntl.flock(self._fh, fcntl.LOCK_EX)
        self.held = True

    def release(self) -> None:
        if self.held:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            self.held = False


class AuditLogLockTimeoutTests(HardeningTest):
    def setUp(self):
        super().setUp()
        self.log_path = self.state / "lock-timeout-audit.jsonl"
        AuditLog(self.log_path)("seed", n=1)

    def hold(self) -> _HeldLock:
        lock = _HeldLock(self.log_path)
        self.addCleanup(lock.release)  # never leave a test hanging on a held lock
        return lock

    def test_a_timeout_raises_promptly_and_writes_nothing(self):
        before = self.log_path.read_bytes()
        self.hold()
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            AuditLog(self.log_path, lock_timeout=0.3)("blocked", n=2)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(self.log_path.read_bytes(), before)

    def test_the_chain_is_intact_after_a_timeout_and_a_later_write(self):
        lock = self.hold()
        with self.assertRaises(TimeoutError):
            AuditLog(self.log_path, lock_timeout=0.2)("blocked", n=2)
        lock.release()
        AuditLog(self.log_path, lock_timeout=0.2)("after", n=3)
        result = verify(self.log_path)
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.records, 2)

    def test_a_timeout_acquires_the_lock_when_it_frees_in_time(self):
        lock = self.hold()
        threading.Timer(0.2, lock.release).start()
        record = AuditLog(self.log_path, lock_timeout=5.0)("late", n=2)
        self.assertEqual(record["seq"], 1)
        self.assertEqual(verify(self.log_path).status, "ok")

    def test_the_default_still_blocks_until_the_lock_is_released(self):
        lock = self.hold()
        thread, box = self.run_in_thread(lambda: AuditLog(self.log_path)("waits", n=2))
        thread.join(0.6)
        self.assertTrue(thread.is_alive(), "no timeout configured: the append must still wait")
        lock.release()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(box["value"]["seq"], 1)
        self.assertEqual(verify(self.log_path).status, "ok")


class TaskAuditBoundedWaitTests(HardeningTest):
    def _prime(self) -> None:
        self.new_task("noop", title="seed")  # creates audit.jsonl

    def hold(self) -> _HeldLock:
        lock = _HeldLock(self.audit_path)
        self.addCleanup(lock.release)
        return lock

    def test_the_wait_is_two_seconds(self):
        self.assertEqual(task_audit.AUDIT_LOCK_TIMEOUT_S, 2.0)

    def test_a_held_lock_degrades_the_audit_and_never_stalls_the_caller(self):
        self._prime()
        self.assertFalse(self.registry.audit.degraded)
        self.hold()
        started = time.monotonic()
        thread, box = self.run_in_thread(lambda: self.registry.create_task(kind="noop", title="blocked"))
        thread.join(10)
        self.assertFalse(thread.is_alive(), "create_task must not block on the audit lock")
        self.assertNotIn("error", box)
        self.assertGreaterEqual(time.monotonic() - started, 1.5, "waited the bounded time first")
        self.assertLess(time.monotonic() - started, 8.0)
        task, _ = box["value"]
        self.assertEqual(self.task_state(task["id"]), "QUEUED")  # committed, result unchanged
        self.assertTrue(self.registry.audit.degraded)

    def test_a_later_write_clears_the_flag_and_the_chain_verifies(self):
        self._prime()
        lock = self.hold()
        with mock.patch.object(task_audit, "AUDIT_LOCK_TIMEOUT_S", 0.2):
            self.new_task("noop", title="during")
            self.assertTrue(self.registry.audit.degraded)
            lock.release()
            self.new_task("noop", title="after")
        self.assertFalse(self.registry.audit.degraded)
        result = verify(self.audit_path)
        self.assertEqual(result.status, "ok", result.message)
        kinds = [r["kind"] for r in self.audit_records()]
        self.assertEqual(kinds.count("cosd_task_created"), 2, "the entry written while locked was skipped")

        from cos.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["audit", "verify"])
        self.assertEqual(code, 0, out.getvalue())

    def test_the_status_reports_audit_degraded_while_the_lock_is_held(self):
        from cos.config import load_config
        from cosd.monitor import runtime_snapshot

        self._prime()
        self.hold()
        with mock.patch.object(task_audit, "AUDIT_LOCK_TIMEOUT_S", 0.2):
            self.new_task("noop", title="during")
        snap = runtime_snapshot(
            registry=self.registry, engine=self.engine, cfg=load_config(), state_base=self.state
        )
        self.assertIs(snap["audit_degraded"], True)


if __name__ == "__main__":
    unittest.main()
