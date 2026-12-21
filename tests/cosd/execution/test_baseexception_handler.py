"""PR 510 audit F-1: a handler that raises a BaseException must take the normal failure path.

SystemExit, KeyboardInterrupt and GeneratorExit are not Exceptions, so an `except Exception` in the
worker misses them. They must never escape execute_task: the attempt fails with the handler's retry
policy and the task is never left RUNNING.
"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cosd.execution.worker import _HandlerRun

CASES = (("SystemExit", SystemExit), ("KeyboardInterrupt", KeyboardInterrupt), ("GeneratorExit", GeneratorExit))


class BaseExceptionHandlerTests(HardeningTest):
    def _run(self, exc_type, **spec_kw):
        def raises(payload, checkpoint):
            raise exc_type("from-handler")

        self.add_handler("raises", raises, **spec_kw)
        tid = self.new_task("raises")
        try:
            out = self.engine.execute_task(tid)
        except BaseException as exc:  # noqa: BLE001 - the defect: it escaped the worker
            self.fail(f"{type(exc).__name__} escaped execute_task")
        return tid, out

    def test_base_exceptions_fail_the_attempt_with_the_retry_policy(self):
        for name, exc_type in CASES:
            with self.subTest(exc=name):
                tid, out = self._run(exc_type, retryable=True, max_attempts=3)
                self.assertIs(out["ok"], False)
                self.assertEqual(out["status"], "failed")
                self.assertEqual(out["error"], {"error": name, "retriable": True})
                self.assertIsNotNone(out["retry_after_at"])
                snap = self.snapshot(tid)
                self.assertEqual(snap["task"]["state"], "FAILED")
                (attempt,) = snap["attempts"]
                self.assertEqual(attempt["state"], "RETRY_WAIT")
                self.assertIsNotNone(attempt["finished_at"])
                self.assertEqual(snap["leases"][0]["state"], "released")
                self.assertIn("failed", [e["event_type"] for e in snap["events"]])

    def test_a_non_retryable_handler_fails_permanently(self):
        for name, exc_type in CASES:
            with self.subTest(exc=name):
                tid, out = self._run(exc_type, retryable=False, max_attempts=1)
                self.assertEqual(out["status"], "failed")
                self.assertEqual(out["error"], {"error": name, "retriable": False})
                self.assertIsNone(out["retry_after_at"])
                (attempt,) = self.snapshot(tid)["attempts"]
                self.assertEqual(attempt["state"], "FAILED")

    def test_the_task_is_never_left_running(self):
        for name, exc_type in CASES:
            with self.subTest(exc=name):
                tid, _ = self._run(exc_type)
                self.assertNotEqual(self.task_state(tid), "RUNNING")

    def test_the_wrapper_never_raises_a_base_exception(self):
        """_HandlerRun.result() raises only Exceptions, so no caller can be bypassed by `except Exception`."""
        for name, exc_type in CASES:
            with self.subTest(exc=name):

                def raises():
                    raise exc_type("x")

                run = _HandlerRun(raises)
                run.start()
                try:
                    run.result(5)
                except Exception:  # noqa: BLE001 - the contract
                    pass
                except BaseException as exc:  # noqa: BLE001
                    self.fail(f"{type(exc).__name__} escaped _HandlerRun.result()")
                else:
                    self.fail("expected an error")

    def test_a_late_base_exception_after_a_timeout_changes_nothing(self):
        release, finished = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def late_exit(payload, checkpoint):
            try:
                release.wait(8)
                raise SystemExit(3)
            finally:
                finished.set()

        self.add_handler("late_exit", late_exit, timeout_s=0.3)
        tid = self.new_task("late_exit")
        out = self.engine.execute_task(tid)
        self.assertEqual(out["error"]["error"], "timeout")
        before = self.snapshot(tid)
        release.set()
        self.assertTrue(finished.wait(5))
        time.sleep(0.2)
        self.assertEqual(self.snapshot(tid), before)


if __name__ == "__main__":
    unittest.main()
