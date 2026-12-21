"""P1-S1 F-02 / N-2: a result can never overwrite CANCELLED, and only the live lease holder may settle.

Required tests 1, 2, 3 and 6, plus the cancel signal and the transition guard.
"""
from __future__ import annotations

import inspect
import random
import threading
import time
import unittest
from pathlib import Path

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cosd.execution.queue import QueueError
from cosd.tasks import _ALLOWED, TaskError, TaskRegistry


class CancelQueuedTests(HardeningTest):
    """Required test 1."""

    def test_cancelled_queued_task_stays_cancelled_and_cannot_be_claimed(self):
        tid = self.new_task("noop")
        self.registry.cancel_task(tid)
        self.assertEqual(self.task_state(tid), "CANCELLED")
        with self.assertRaises(QueueError) as ctx:
            self.claim(tid)
        self.assertEqual(ctx.exception.http_status, 409)
        with self.assertRaises(QueueError):
            self.engine.execute_task(tid)
        self.assertEqual(self.task_state(tid), "CANCELLED")
        self.assertEqual(self.snapshot(tid)["attempts"], [])


class CancelRunningTests(HardeningTest):
    """Required test 2."""

    def test_cancel_running_then_handler_finishes_is_discarded(self):
        started, release = threading.Event(), threading.Event()

        def slow(payload, checkpoint):
            started.set()
            release.wait(10)
            return {"value": 1}

        self.add_handler("slow", slow)
        tid = self.new_task("slow")
        t, box = self.run_in_thread(lambda: self.engine.execute_task(tid))
        self.assertTrue(started.wait(5))
        self.registry.cancel_task(tid, reason="user")
        release.set()
        t.join(10)
        self.assertNotIn("error", box, box.get("error"))
        out = box["value"]

        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "discarded")
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "CANCELLED")
        self.assertIsNone(snap["task"]["result"])
        self.assertIsNone(snap["task"]["completed_at"])
        types = [e["event_type"] for e in snap["events"]]
        self.assertIn("late_result_discarded", types)
        self.assertNotIn("completed", types)
        (attempt,) = snap["attempts"]
        self.assertIsNotNone(attempt["finished_at"])
        self.assertNotEqual(attempt["state"], "COMPLETED")
        self.assertIsNone(attempt["result_json"])
        (lease,) = snap["leases"]
        self.assertEqual(lease["state"], "released")

    def test_late_failure_after_cancel_is_discarded_too(self):
        started, release = threading.Event(), threading.Event()

        def boom(payload, checkpoint):
            started.set()
            release.wait(10)
            raise ValueError("late failure")

        self.add_handler("boom", boom)
        tid = self.new_task("boom")
        t, box = self.run_in_thread(lambda: self.engine.execute_task(tid))
        self.assertTrue(started.wait(5))
        self.registry.cancel_task(tid)
        release.set()
        t.join(10)
        out = box["value"]
        self.assertEqual(out["status"], "discarded")
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "CANCELLED")
        self.assertIsNone(snap["task"]["error"])
        self.assertIsNone(snap["task"]["completed_at"])
        self.assertIn("late_result_discarded", [e["event_type"] for e in snap["events"]])
        self.assertNotIn("failed", [e["event_type"] for e in snap["events"]])
        self.assertEqual(snap["leases"][0]["state"], "released")

    def test_cancel_between_claim_and_run_skips_the_handler(self):
        calls: list[int] = []
        self.add_handler("counted", lambda p, c: calls.append(1) or {"ok": True})
        tid = self.new_task("counted")
        claim = self.claim(tid)
        self.registry.cancel_task(tid)
        out = self.worker.execute_claimed(
            task_id=tid,
            attempt_id=claim["attempt_id"],
            worker_id=claim["worker_id"],
            lease_id=claim["lease_id"],
        )
        self.assertEqual(calls, [])
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "discarded")
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["state"], "CANCELLED")
        self.assertIsNotNone(snap["attempts"][0]["finished_at"])
        self.assertEqual(snap["leases"][0]["state"], "released")

    def test_late_result_is_discarded_only_once(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        first = self.worker._complete(tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={"v": 1})
        self.assertTrue(first["ok"])
        second = self.worker._complete(tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={"v": 2})
        self.assertIs(second["ok"], False)
        snap = self.snapshot(tid)
        self.assertEqual(snap["task"]["result"], {"v": 1})
        self.assertEqual([e["event_type"] for e in snap["events"]].count("completed"), 1)


class CancelSignalTests(HardeningTest):
    """The cancel signal is the task row becoming CANCELLED; handlers opt in by declaring cancel_check."""

    def test_cancel_check_is_passed_only_when_the_signature_declares_it(self):
        seen: dict[str, object] = {}

        def declares(payload, checkpoint, cancel_check=None):
            seen["declares"] = callable(cancel_check) and cancel_check() is False
            return {"ok": True}

        def plain(payload, checkpoint):
            seen["plain"] = True
            return {"ok": True}

        self.add_handler("declares", declares)
        self.add_handler("plain", plain)
        self.assertTrue(self.engine.execute_task(self.new_task("declares"))["ok"])
        self.assertTrue(self.engine.execute_task(self.new_task("plain"))["ok"])
        self.assertIs(seen["declares"], True)
        self.assertIs(seen["plain"], True)

    def test_cancel_check_turns_true_once_the_task_is_cancelled(self):
        started = threading.Event()
        observed: list[bool] = []

        def cooperative(payload, checkpoint, cancel_check):
            started.set()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if cancel_check():
                    observed.append(True)
                    return {"stopped_early": True}
                time.sleep(0.01)
            observed.append(False)
            return {"stopped_early": False}

        self.add_handler("cooperative", cooperative)
        tid = self.new_task("cooperative")
        t, box = self.run_in_thread(lambda: self.engine.execute_task(tid))
        self.assertTrue(started.wait(5))
        self.registry.cancel_task(tid)
        t.join(10)
        self.assertEqual(observed, [True])
        self.assertEqual(box["value"]["status"], "discarded")
        self.assertEqual(self.task_state(tid), "CANCELLED")

    def test_dev_hq_scan_handler_signature_is_unchanged(self):
        spec = self.engine.handlers.get("dev_hq_scan")
        self.assertEqual(list(inspect.signature(spec.execute).parameters), ["payload", "_checkpoint"])

    def test_is_cancelled_helper_is_read_only(self):
        tid = self.new_task("noop")
        before = self.snapshot(tid)
        self.assertFalse(self.registry.is_cancelled(tid))
        self.registry.cancel_task(tid)
        self.assertTrue(self.registry.is_cancelled(tid))
        self.assertFalse(self.registry.is_cancelled("0" * 32))  # unknown task: not cancelled, no raise
        self.assertEqual(self.snapshot(tid)["attempts"], before["attempts"])


class CancelCompleteRaceTests(HardeningTest):
    """Required test 3: the task never leaves CANCELLED, under 200 interleavings.

    The canceller uses a second TaskRegistry (its own SQLite connection) so the two sides are not
    serialised by the in-process lock: only the conditional writes and SQLite's own locking decide.
    """

    ITERATIONS = 200

    def test_cancel_complete_race_never_leaves_cancelled(self):
        other = TaskRegistry.open(self.state)
        self.addCleanup(other.db.close)
        cancel_won = complete_won = 0
        for i in range(self.ITERATIONS):
            rng = random.Random(i)
            tid = self.new_task("noop", title=f"race-{i}")
            c = self.claim(tid)
            barrier = threading.Barrier(2)
            box: dict[str, object] = {}

            def do_complete() -> None:
                barrier.wait(5)
                time.sleep(rng.random() * 0.002)
                box["complete"] = self.worker._complete(
                    tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={"i": i}
                )

            def do_cancel() -> None:
                barrier.wait(5)
                time.sleep(rng.random() * 0.002)
                try:
                    other.cancel_task(tid)
                    box["cancel_ok"] = True
                    box["seen_after_cancel"] = other.get_task(tid)["state"]
                except TaskError:
                    box["cancel_ok"] = False

            threads = [threading.Thread(target=do_complete), threading.Thread(target=do_cancel)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertFalse(any(t.is_alive() for t in threads), f"iteration {i} hung")

            final = self.task_state(tid)
            complete = box["complete"]
            if box["cancel_ok"]:
                cancel_won += 1
                self.assertEqual(box["seen_after_cancel"], "CANCELLED", f"iteration {i}")
                self.assertEqual(final, "CANCELLED", f"iteration {i}: CANCELLED was overwritten")
                self.assertIs(complete["ok"], False, f"iteration {i}")
                self.assertIsNone(self.registry.get_task(tid)["result"], f"iteration {i}")
            else:
                complete_won += 1
                self.assertEqual(final, "COMPLETED", f"iteration {i}")
                self.assertTrue(complete["ok"], f"iteration {i}")
        self.assertEqual(cancel_won + complete_won, self.ITERATIONS)

    def test_deterministic_orders(self):
        # cancel first, then the result arrives
        tid = self.new_task("noop")
        c = self.claim(tid)
        self.registry.cancel_task(tid)
        out = self.worker._complete(tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={"v": 1})
        self.assertIs(out["ok"], False)
        self.assertEqual(self.task_state(tid), "CANCELLED")
        # result first, then the cancel
        tid2 = self.new_task("noop", title="second")
        c2 = self.claim(tid2)
        self.assertTrue(self.worker._complete(tid2, c2["attempt_id"], c2["worker_id"], c2["lease_id"], result={})["ok"])
        with self.assertRaises(TaskError):
            self.registry.cancel_task(tid2)
        self.assertEqual(self.task_state(tid2), "COMPLETED")


class CrossConnectionWriteTests(HardeningTest):
    """The conditional writes, proven deterministically.

    A second connection (standing in for another process) commits a competing change at the exact
    moment the first connection has read a task but not yet written it: SQLite's trace hook fires at
    the BEGIN IMMEDIATE that precedes the write. A write that is not conditional on the state it
    read would overwrite the competitor.
    """

    def _inject_at_first_write(self, registry: TaskRegistry, action) -> list[int]:
        fired: list[int] = []

        def trace(statement: str) -> None:
            if statement.lstrip().upper().startswith("BEGIN") and not fired:
                fired.append(1)
                action()

        registry.db._conn.set_trace_callback(trace)  # noqa: SLF001 - test seam on the sqlite connection
        self.addCleanup(registry.db._conn.set_trace_callback, None)
        return fired

    def test_cancel_cannot_overwrite_a_result_committed_after_it_read_the_task(self):
        from cosd.execution.engine import ExecutionEngine

        worker_side = ExecutionEngine.open(self.state)  # its own connection
        tid = self.new_task("noop")
        c = self.claim(tid)

        def result_arrives() -> None:
            self.assertTrue(
                worker_side.worker._complete(tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={"v": 1})["ok"]
            )

        fired = self._inject_at_first_write(self.registry, result_arrives)
        with self.assertRaises(TaskError):
            self.registry.cancel_task(tid)
        self.assertEqual(fired, [1])
        self.assertEqual(self.task_state(tid), "COMPLETED", "a late cancel overwrote a committed result")
        self.assertNotIn("cancelled", self.event_types(tid))

    def test_claim_cannot_resurrect_a_task_cancelled_after_it_read_the_task(self):
        other = TaskRegistry.open(self.state)  # its own connection
        self.addCleanup(other.db.close)
        tid = self.new_task("noop")
        fired = self._inject_at_first_write(self.registry, lambda: other.cancel_task(tid))
        with self.assertRaises(QueueError) as ctx:
            self.claim(tid)
        self.assertEqual(fired, [1])
        self.assertEqual(ctx.exception.http_status, 409)
        self.assertEqual(self.task_state(tid), "CANCELLED", "a claim resurrected a CANCELLED task")
        snap = self.snapshot(tid)
        self.assertEqual(snap["attempts"], [], "the claim's attempt insert must roll back with it")
        self.assertEqual(snap["leases"], [])


class StaleWorkerTests(HardeningTest):
    """Required test 6: _complete and _fail refuse to write unless the caller holds the live lease."""

    def _assert_untouched_result(self, tid: str) -> None:
        task = self.registry.get_task(tid)
        self.assertNotEqual(task["state"], "COMPLETED")
        self.assertIsNone(task["result"])
        self.assertIsNone(task["completed_at"])

    def test_expired_lease_refuses_complete(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        self.expire_lease(c["lease_id"])
        out = self.worker._complete(tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={"v": 1})
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "discarded")
        self._assert_untouched_result(tid)
        self.assertIsNone(self.attempt_row(c["attempt_id"])["result_json"])
        self.assertIn("late_result_discarded", self.event_types(tid))
        self.assertNotIn("completed", self.event_types(tid))

    def test_expired_lease_refuses_fail(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        self.expire_lease(c["lease_id"])
        spec = self.engine.handlers.get("noop")
        out = self.worker._fail(
            tid, c["attempt_id"], c["worker_id"], c["lease_id"], spec,
            error={"error": "x", "retriable": False}, permanent=True,
        )
        self.assertIs(out["ok"], False)
        self.assertEqual(out["status"], "discarded")
        self.assertIsNone(self.registry.get_task(tid)["error"])
        self.assertNotIn("failed", self.event_types(tid))

    def test_taken_over_lease_refuses_the_old_worker_and_leaves_the_new_one_alone(self):
        tid = self.new_task("noop")
        c1 = self.claim(tid, worker_id="worker-one")
        self.expire_lease(c1["lease_id"])
        self.engine.recovery.run()  # requeues: the first attempt is over
        self.assertEqual(self.task_state(tid), "QUEUED")
        c2 = self.claim(tid, worker_id="worker-two")

        out = self.worker._complete(tid, c1["attempt_id"], "worker-one", c1["lease_id"], result={"v": "old"})
        self.assertIs(out["ok"], False)
        spec = self.engine.handlers.get("noop")
        out = self.worker._fail(
            tid, c1["attempt_id"], "worker-one", c1["lease_id"], spec,
            error={"error": "old", "retriable": True}, permanent=False,
        )
        self.assertIs(out["ok"], False)

        # the new worker's attempt and lease are untouched and it can still finish
        self.assertEqual(self.task_state(tid), "RUNNING")
        self.assertIsNone(self.attempt_row(c2["attempt_id"])["finished_at"])
        self.assertEqual(self.lease_row(c2["lease_id"])["state"], "active")
        self.assertTrue(
            self.worker._complete(tid, c2["attempt_id"], "worker-two", c2["lease_id"], result={"v": "new"})["ok"]
        )
        self.assertEqual(self.registry.get_task(tid)["result"], {"v": "new"})

    def test_wrong_worker_id_is_refused(self):
        tid = self.new_task("noop")
        c = self.claim(tid, worker_id="owner")
        out = self.worker._complete(tid, c["attempt_id"], "intruder", c["lease_id"], result={"v": 1})
        self.assertIs(out["ok"], False)
        self.assertEqual(self.task_state(tid), "RUNNING")
        self.assertEqual(self.lease_row(c["lease_id"])["state"], "active")

    def test_released_lease_refuses_a_second_settle(self):
        tid = self.new_task("noop")
        c = self.claim(tid)
        self.assertTrue(self.worker._complete(tid, c["attempt_id"], c["worker_id"], c["lease_id"], result={})["ok"])
        spec = self.engine.handlers.get("noop")
        out = self.worker._fail(
            tid, c["attempt_id"], c["worker_id"], c["lease_id"], spec,
            error={"error": "late", "retriable": False}, permanent=True,
        )
        self.assertIs(out["ok"], False)
        self.assertEqual(self.task_state(tid), "COMPLETED")


class TransitionGuardTests(HardeningTest):
    """Every state change made by the execution layer goes through the central transition model."""

    def test_every_engine_transition_is_allowed(self):
        from cosd.tasks import _RECOVERY_EXTRA

        self.add_handler("boom", lambda p, c: (_ for _ in ()).throw(ValueError("x")), retryable=False)
        done = self.new_task("noop", title="done")
        self.engine.execute_task(done)
        failed = self.new_task("boom", title="failed")
        self.engine.execute_task(failed)
        self.registry.retry_task(failed)
        cancelled = self.new_task("noop", title="cancelled")
        self.registry.cancel_task(cancelled)
        stale = self.new_task("noop", title="stale")
        c = self.claim(stale)
        self.expire_lease(c["lease_id"])
        self.engine.recovery.run()  # RUNNING -> QUEUED (the one engine-only transition)
        running = self.new_task("noop", title="running")
        self.claim(running)
        self.registry.cancel_task(running)
        self.engine.recovery.run()

        allowed = {(a, b) for a, bs in _ALLOWED.items() for b in bs} | set(_RECOVERY_EXTRA)
        seen = set()
        for tid in (done, failed, cancelled, stale, running):
            for e in self.registry.get_task_history(tid)["events"]:
                if e["previous_state"] and e["new_state"]:
                    seen.add((e["previous_state"], e["new_state"]))
        self.assertTrue(seen)
        self.assertEqual(seen - allowed, set())
        self.assertIn(("RUNNING", "QUEUED"), seen)

    def test_only_reviewed_modules_write_task_state(self):
        """A new writer of tasks.state must be added here deliberately, after checking it is guarded."""
        from cosd import tasks as tasks_module

        root = Path(tasks_module.__file__).resolve().parent
        writers = sorted(
            str(p.relative_to(root))
            for p in root.rglob("*.py")
            if "UPDATE tasks" in p.read_text(encoding="utf-8")
        )
        self.assertEqual(
            writers,
            ["execution/queue.py", "execution/recovery.py", "execution/worker.py", "tasks.py"],
        )

    def test_guard_refuses_any_move_out_of_a_terminal_state(self):
        from cosd.tasks import guard_transition

        for terminal in ("COMPLETED", "CANCELLED"):
            for target in ("QUEUED", "RUNNING", "FAILED", "BLOCKED", "COMPLETED", "CANCELLED"):
                with self.assertRaises(TaskError):
                    guard_transition(terminal, target)
                with self.assertRaises(TaskError):
                    guard_transition(terminal, target, recovery=True)
        guard_transition("RUNNING", "QUEUED", recovery=True)
        with self.assertRaises(TaskError):
            guard_transition("RUNNING", "QUEUED")


if __name__ == "__main__":
    unittest.main()
