"""PR 510 audit F-4: direct tests for the lease fences and the handler timeout.

The audit removed `AND expires_at > ?` from renew_lease and no test failed. These tests pin each fence
on its own, at the function that implements it, so a mutation of any one of them is caught here and not
only by a behaviour test that happens to touch it:

* renew_lease      - an expired (but still 'active') lease is never revived.
* release_if_live  - the settle fence: live, unexpired, same task, worker and attempt.
* _HandlerRun      - result(timeout) returns promptly when the handler does not.
"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cosd.execution.leases import release_if_live, renew_lease
from cosd.execution.worker import _HandlerRun

PAST = "2000-01-01T00:00:00.000+00:00"
SOON = "2999-01-01T00:00:00.000+00:00"


class _LeaseTest(HardeningTest):
    def setUp(self):
        super().setUp()
        self.tid = self.new_task("noop")
        self.c = self.claim(self.tid)
        self.lease_id = self.c["lease_id"]

    def set_lease(self, **cols) -> None:
        sets = ", ".join(f"{k} = ?" for k in cols)
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE worker_leases SET {sets} WHERE lease_id = ?", (*cols.values(), self.lease_id))

    def renew(self, worker_id: str | None = None) -> None:
        with self.db.transaction() as conn:
            renew_lease(conn, lease_id=self.lease_id, worker_id=worker_id or self.c["worker_id"])

    def release(self, **override) -> bool:
        args = dict(
            lease_id=self.lease_id,
            task_id=self.tid,
            worker_id=self.c["worker_id"],
            attempt_id=self.c["attempt_id"],
        )
        args.update(override)
        with self.db.transaction() as conn:
            return release_if_live(conn, **args)


class RenewLeaseTests(_LeaseTest):
    def test_a_live_lease_is_extended(self):
        # live but close to expiry, so the extension is visible
        near = (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat(timespec="milliseconds")
        self.set_lease(expires_at=near)
        self.renew()
        row = self.lease_row(self.lease_id)
        self.assertGreater(row["expires_at"], near)
        self.assertEqual(row["state"], "active")

    def test_an_expired_lease_that_is_still_marked_active_cannot_be_renewed(self):
        self.set_lease(expires_at=PAST)
        before = dict(self.lease_row(self.lease_id))
        with self.assertRaises(RuntimeError):
            self.renew()
        after = dict(self.lease_row(self.lease_id))
        self.assertEqual(after, before, "a refused renewal must not touch the row")
        self.assertEqual(after["expires_at"], PAST, "expires_at was not extended")
        self.assertEqual(after["state"], "active")

    def test_a_lease_that_expires_between_two_renewals_is_not_revived(self):
        self.renew()  # healthy
        self.set_lease(expires_at=PAST)  # then the heartbeat stalls past the TTL
        with self.assertRaises(RuntimeError):
            self.renew()
        self.assertEqual(self.lease_row(self.lease_id)["expires_at"], PAST)

    def test_another_worker_cannot_renew(self):
        before = dict(self.lease_row(self.lease_id))
        with self.assertRaises(RuntimeError):
            self.renew(worker_id="someone-else")
        self.assertEqual(dict(self.lease_row(self.lease_id)), before)

    def test_a_released_or_expired_state_cannot_be_renewed(self):
        for state in ("released", "expired"):
            with self.subTest(state=state):
                self.set_lease(state=state, expires_at=SOON)
                with self.assertRaises(RuntimeError):
                    self.renew()
                self.assertEqual(self.lease_row(self.lease_id)["state"], state)

    def test_an_unknown_lease_cannot_be_renewed(self):
        with self.assertRaises(RuntimeError):
            with self.db.transaction() as conn:
                renew_lease(conn, lease_id="nope", worker_id=self.c["worker_id"])


class ReleaseIfLiveTests(_LeaseTest):
    def test_a_live_owned_lease_is_released(self):
        self.assertTrue(self.release())
        self.assertEqual(self.lease_row(self.lease_id)["state"], "released")

    def test_an_expired_lease_is_refused_and_left_alone(self):
        self.set_lease(expires_at=PAST)
        self.assertFalse(self.release())
        row = self.lease_row(self.lease_id)
        self.assertEqual(row["state"], "active")
        self.assertEqual(row["expires_at"], PAST)

    def test_every_identity_field_is_part_of_the_fence(self):
        cases = {
            "worker": {"worker_id": "someone-else"},
            "attempt": {"attempt_id": self.c["attempt_id"] + 1000},
            "task": {"task_id": "not-this-task"},
            "lease": {"lease_id": "not-this-lease"},
        }
        for name, override in cases.items():
            with self.subTest(field=name):
                self.assertFalse(self.release(**override))
                self.assertEqual(self.lease_row(self.lease_id)["state"], "active")

    def test_a_lease_can_be_released_only_once(self):
        self.assertTrue(self.release())
        self.assertFalse(self.release())


class HandlerRunTests(unittest.TestCase):
    def _result_in_thread(self, run: _HandlerRun, timeout: float):
        box: dict = {}

        def target():
            try:
                box["value"] = run.result(timeout)
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        t = threading.Thread(target=target, daemon=True)
        t.start()
        return t, box

    def test_returns_the_value(self):
        run = _HandlerRun(lambda: {"v": 1})
        run.start()
        self.assertEqual(run.result(5), {"v": 1})

    def test_reraises_what_the_handler_raised(self):
        def boom():
            raise ValueError("bad")

        run = _HandlerRun(boom)
        run.start()
        with self.assertRaises(ValueError):
            run.result(5)

    def test_a_handler_that_does_not_return_times_out_promptly(self):
        release = threading.Event()
        self.addCleanup(release.set)
        run = _HandlerRun(lambda: release.wait(30))
        run.start()
        started = time.monotonic()
        # In a helper thread, so a broken timeout fails this test instead of hanging the suite.
        t, box = self._result_in_thread(run, 0.2)
        t.join(5)
        self.assertFalse(t.is_alive(), "result(timeout) must not wait for a hung handler")
        self.assertIsInstance(box.get("error"), FuturesTimeout)
        self.assertLess(time.monotonic() - started, 3.0)

    def test_the_handler_thread_is_a_daemon_and_a_late_result_stays_unread(self):
        release = threading.Event()
        run = _HandlerRun(lambda: release.wait(30) and "late")
        run.start()
        self.assertTrue(run._thread.daemon)
        t, box = self._result_in_thread(run, 0.1)
        t.join(5)
        self.assertIsInstance(box.get("error"), FuturesTimeout)
        release.set()
        run._thread.join(5)
        # the late value is held by the run object only; the timed-out caller never saw it
        self.assertNotIn("value", box)


if __name__ == "__main__":
    unittest.main()
