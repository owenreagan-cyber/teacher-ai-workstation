"""PR 510 round-2 audit R2-1: a handler BaseException must never leave the run looking successful.

Round 1 converted a handler's BaseException into _HandlerAborted inside the daemon thread. The
conversion read `type(exc).__name__` before storing anything, so an exception class whose metaclass
raises on `__name__` made the conversion itself raise. `_error` stayed None, `_done` was set, and
result() returned None as if the handler had succeeded: the task was committed COMPLETED with a null
result. These tests use that hostile-metaclass repro from the audit report.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cosd.execution import worker as worker_module
from cosd.execution.worker import _HandlerRun


class _Meta(type):
    """A metaclass that raises (a BaseException) when the class name is read."""

    def __getattribute__(cls, name):
        if name == "__name__":
            raise SystemExit("meta-name")
        return super().__getattribute__(name)


class _Weird(BaseException, metaclass=_Meta):
    pass


def _raises_weird():
    raise _Weird("x")


class HostileMetaclassRunTests(HardeningTest):
    def test_the_run_never_looks_successful(self):
        run = _HandlerRun(_raises_weird)
        run.start()
        try:
            value = run.result(5)
        except Exception:  # noqa: BLE001 - the contract: an aborted handler surfaces as an Exception
            return
        except BaseException as exc:  # noqa: BLE001
            self.fail(f"{type(exc).__name__} escaped _HandlerRun.result()")
        self.fail(f"an aborted handler looked successful: result() returned {value!r}")

    def test_the_task_is_failed_not_completed(self):
        self.add_handler("weird", lambda payload, checkpoint: _raises_weird(), retryable=True, max_attempts=3)
        tid = self.new_task("weird")
        out = self.engine.execute_task(tid)
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "failed")
        # the real name cannot be read, so the literal fallback is reported
        self.assertEqual(out["error"], {"error": "BaseException", "retriable": True})
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "FAILED")
        self.assertIsNone(snap["task"].get("result"))
        self.assertNotIn("completed", [e["event_type"] for e in snap["events"]])
        (attempt,) = snap["attempts"]
        self.assertEqual(attempt["state"], "RETRY_WAIT")
        self.assertIsNotNone(attempt["finished_at"])
        self.assertEqual(snap["leases"][0]["state"], "released")

    def test_a_non_retryable_hostile_handler_fails_permanently(self):
        self.add_handler("weird", lambda payload, checkpoint: _raises_weird(), retryable=False, max_attempts=1)
        tid = self.new_task("weird")
        out = self.engine.execute_task(tid)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["error"], {"error": "BaseException", "retriable": False})
        self.assertEqual(self.task_state(tid), "FAILED")


class AbortedRunStateTests(unittest.TestCase):
    """The completed flag, independent of how the conversion fails."""

    def test_a_normal_return_is_completed_and_returns_the_value(self):
        run = _HandlerRun(lambda: {"v": 1})
        run.start()
        self.assertEqual(run.result(5), {"v": 1})

    def test_a_normal_return_of_none_is_still_a_success(self):
        run = _HandlerRun(lambda: None)
        run.start()
        self.assertIsNone(run.result(5))

    def test_done_without_a_completed_flag_and_without_an_error_is_an_aborted_handler(self):
        """If building the conversion itself fails, nothing is stored. That must not read as success."""
        real = worker_module._HandlerAborted
        calls: list[str] = []

        def flaky(kind: str):
            calls.append(kind)
            if len(calls) == 1:
                raise SystemExit("conversion failed")
            return real(kind)

        def raises():
            raise KeyboardInterrupt()

        with mock.patch.object(worker_module, "_HandlerAborted", flaky):
            run = _HandlerRun(raises)
            run.start()
            run._thread.join(5)
            with self.assertRaises(Exception):
                run.result(5)

    def test_the_conversion_never_raises_for_any_name(self):
        for label, value in (
            ("SystemExit", SystemExit),
            ("KeyboardInterrupt", KeyboardInterrupt),
            ("GeneratorExit", GeneratorExit),
            ("hostile", _Weird),
        ):
            with self.subTest(exc=label):

                def raises(v=value):
                    raise v("x")

                run = _HandlerRun(raises)
                run.start()
                run._thread.join(5)
                self.assertFalse(run._thread.is_alive())
                with self.assertRaises(Exception):
                    run.result(5)


if __name__ == "__main__":
    unittest.main()
