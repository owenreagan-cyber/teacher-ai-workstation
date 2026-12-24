"""P1-S3b-2: loop signals fire at their thresholds and never below; a dismissal covers one cause only."""
from __future__ import annotations

import sys
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from enforce_support import EnforceTest  # noqa: E402


class SignalTests(EnforceTest):
    def signals(self, mid: str, **thresholds) -> list[str]:
        from cosd.loop_signals import detect_loop_signals

        return [s["signal"] for s in detect_loop_signals(self.db, mid, thresholds or None)]

    def task_with_attempts(self, mid: str, attempts: int, *, state="FAILED", kind="work", payload=None) -> str:
        tid = self.make_task(mid, kind=kind, payload=payload or {"n": uuid.uuid4().hex})
        for n in range(1, attempts + 1):
            self.attempt(tid, n)
        self.set_task_state(tid, state)
        return tid

    def test_the_retry_cap_matches_the_execution_layer(self):
        from cosd.execution.retry import MAX_ATTEMPTS_DEFAULT
        from cosd.loop_signals import RETRY_CAP

        self.assertEqual(RETRY_CAP, MAX_ATTEMPTS_DEFAULT)

    def test_same_work_repeated_needs_three_attempts_and_no_success(self):
        mid = self.active_mission()
        payload = {"same": "input"}
        tid = self.task_with_attempts(mid, 2, payload=payload)
        self.assertNotIn("same_work_repeated", self.signals(mid))
        self.attempt(tid, 3)
        self.assertIn("same_work_repeated", self.signals(mid))
        done = self.task_with_attempts(mid, 1, state="COMPLETED", payload=payload)
        self.assertTrue(done)
        self.assertNotIn("same_work_repeated", self.signals(mid), "a success of the same work clears it")

    def test_different_input_is_not_the_same_work(self):
        mid = self.active_mission()
        for i in range(3):
            self.task_with_attempts(mid, 1, payload={"i": i})
        self.assertNotIn("same_work_repeated", self.signals(mid))

    def test_retry_churn_needs_two_tasks_that_used_up_their_retries(self):
        mid = self.active_mission()
        self.task_with_attempts(mid, 3)
        self.assertNotIn("retry_churn", self.signals(mid))
        self.task_with_attempts(mid, 2)
        self.assertNotIn("retry_churn", self.signals(mid), "a task with a retry left does not count")
        self.task_with_attempts(mid, 3)
        self.assertIn("retry_churn", self.signals(mid))

    def test_no_progress_needs_five_settled_calls_and_no_new_evidence(self):
        mid = self.active_mission()
        tid = self.make_task(mid)
        for _ in range(4):
            self.run_call(mid)
        self.assertNotIn("no_progress", self.signals(mid))
        self.run_call(mid)
        self.assertIn("no_progress", self.signals(mid))
        self.add_evidence(tid, self.later(seconds=1000))
        self.assertNotIn("no_progress", self.signals(mid), "evidence inside the window clears it")

    def test_evidence_from_before_the_window_does_not_clear_no_progress(self):
        mid = self.active_mission()
        tid = self.make_task(mid)
        self.add_evidence(tid, self.later(seconds=-1000))
        for _ in range(5):
            self.run_call(mid)
        self.assertIn("no_progress", self.signals(mid))

    def add_evidence(self, task_id: str, created_at: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO task_evidence(evidence_id, task_id, attempt_id, kind, summary, payload_json, content_hash,
                       created_at) VALUES (?, ?, NULL, 'note', '', '{}', ?, ?)""",
                (uuid.uuid4().hex, task_id, uuid.uuid4().hex, created_at),
            )

    def settle_api(self, mid: str, cost: int, elapsed: int) -> None:
        res = self.ok(self.reserve(mid, worst_case_tokens_in=1000, worst_case_tokens_out=1000, worst_case_seconds=120))
        self.tick()
        self.ok(self.usage.settle(res["reservation"]["entry_id"], elapsed, tokens_in=500, tokens_out=500, reported_cost_microusd=cost))

    def test_a_spend_spike_needs_history_and_three_times_the_median_rate(self):
        mid = self.active_mission()
        for _ in range(5):
            self.settle_api(mid, 1000, 60)  # 1000 micro-dollars a minute
        self.settle_api(mid, 2000, 60)  # 2000 a minute: only twice the median
        self.assertNotIn("spend_spike", self.signals(mid))
        self.settle_api(mid, 2000, 10)  # 12000 a minute
        self.assertIn("spend_spike", self.signals(mid))

    def test_a_spend_spike_stays_quiet_without_enough_history(self):
        mid = self.active_mission()
        for _ in range(4):
            self.settle_api(mid, 1000, 60)
        self.settle_api(mid, 2000, 1)
        self.assertNotIn("spend_spike", self.signals(mid))

    def test_task_fan_out_needs_open_tasks_and_over_half_the_attempts(self):
        mid = self.active_mission(max_attempts=10)
        for _ in range(3):
            self.make_task(mid, payload={"n": uuid.uuid4().hex})
        for _ in range(5):
            self.ok(self.reserve(mid))
        self.assertNotIn("task_fan_out", self.signals(mid), "exactly half is not more than half")
        self.ok(self.reserve(mid))
        self.assertIn("task_fan_out", self.signals(mid))

    def test_task_fan_out_does_not_fire_while_work_is_getting_finished(self):
        mid = self.active_mission(max_attempts=10)
        done = [self.make_task(mid, payload={"n": uuid.uuid4().hex}) for _ in range(2)]
        for tid in done:
            self.set_task_state(tid, "COMPLETED")
        for _ in range(3):
            self.make_task(mid, payload={"n": uuid.uuid4().hex})
        for _ in range(7):
            self.ok(self.reserve(mid))
        self.assertNotIn("task_fan_out", self.signals(mid), "3 open tasks is not more than twice 2 completed")

    def test_ping_pong_by_chain_depth(self):
        mid = self.active_mission()
        parent = None
        for depth in range(1, 8):
            parent = self.make_task(mid, payload={"d": depth}, parent_task_id=parent)
            expected = depth > 5
            self.assertEqual("ping_pong" in self.signals(mid), expected, f"depth {depth}")

    def test_ping_pong_by_two_agents_handing_work_back_and_forth(self):
        mid = self.active_mission()
        a = self.add_agent("agent-a")
        b = self.add_agent("agent-b")
        c = self.add_agent("agent-c")
        for i, agent in enumerate([a, b, a, b, a]):
            self.make_task(mid, payload={"i": i}, agent_id=agent)
            self.tick()
        self.assertNotIn("ping_pong", self.signals(mid))
        self.make_task(mid, payload={"i": 5}, agent_id=b)
        self.assertIn("ping_pong", self.signals(mid))
        self.tick()
        self.make_task(mid, payload={"i": 6}, agent_id=c)
        self.assertNotIn("ping_pong", self.signals(mid), "a third agent breaks the pattern")

    def test_thresholds_can_be_changed_and_bad_values_are_refused(self):
        mid = self.active_mission()
        self.task_with_attempts(mid, 2)
        self.assertIn("same_work_repeated", self.signals(mid, same_work_attempts=2))
        for bad in ({"nope": 1}, {"same_work_attempts": 0}, {"same_work_attempts": True}, {"same_work_attempts": "3"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.signals(mid, **bad)

    def test_detection_reads_and_never_writes(self):
        mid = self.active_mission()
        self.task_with_attempts(mid, 3)
        before = self.snapshot()
        extra = lambda: [tuple(r) for t in ("execution_attempts", "task_evidence") for r in self.db.query_all(f"SELECT * FROM {t} ORDER BY rowid", ())]  # noqa: E731,E501  test-only fixed names
        extra_before = extra()
        self.signals(mid)
        self.signals(mid)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(extra(), extra_before)


class SignalEnforcementTests(EnforceTest):
    """The same signals, through the hooks: a firing signal pauses the mission and a dismissal is for one cause."""

    def five_calls(self, mid: str) -> dict:
        last = {}
        for _ in range(5):
            last = self.run_call(mid)
        return last

    def test_the_fifth_call_with_no_evidence_pauses_the_mission_as_a_loop(self):
        mid = self.active_mission()
        done = self.five_calls(mid)
        self.assertTrue(done["paused"])
        self.assertEqual(done["pause_reason"], "loop:no_progress")
        self.assertEqual(done["card"]["recommended"], "stop_and_diagnose")
        self.assertIn("usage.loop_signal", self.audit.kinds())

    def test_a_loop_signal_refuses_the_next_call_before_it_is_reserved(self):
        mid = self.active_mission()
        for _ in range(5):
            self.run_call(mid)
        with self.db.transaction() as conn:  # let the mission run again without dismissing the signal
            conn.execute(
                "UPDATE missions SET state = 'ACTIVE', state_reason = '', version = version + 1 WHERE mission_id = ?", (mid,)
            )
        self.assertEqual((self.mission(mid)["state"], self.mission(mid)["state_reason"]), ("ACTIVE", ""))
        before = self.snapshot_ledger()
        refused = self.refused(self.call(mid), "suspected_loop")
        self.assertEqual(refused["error"]["signals"], ["no_progress"])
        self.assertTrue(refused["paused"])
        self.assertEqual(self.snapshot_ledger(), before)
        after = self.mission(mid)
        self.assertEqual((after["state"], after["state_reason"]), ("BLOCKED", "loop:no_progress"), "the refusal itself paused it")

    def snapshot_ledger(self) -> list[tuple]:
        return [tuple(r) for r in self.db.query_all("SELECT * FROM usage_ledger ORDER BY rowid", ())]

    def firing_cause(self, mid: str) -> str:
        from cosd.loop_signals import detect_loop_signals

        return next(s["cause"] for s in detect_loop_signals(self.db, mid) if s["signal"] == "no_progress")

    def dismiss(self, mid: str, cause: str, **kw) -> dict:
        args = dict(actor="owen", actor_kind="local_owner", reason="false alarm")
        args.update(kw)
        return self.enf.dismiss_signal(mid, "no_progress", cause, **args)

    def test_a_dismissal_covers_that_cause_once_and_the_signal_can_fire_again(self):
        mid = self.active_mission()
        self.five_calls(mid)
        cause = self.firing_cause(mid)
        done = self.ok(self.dismiss(mid, cause))
        self.assertTrue(done["resumed"])
        self.assertEqual(self.mission(mid)["state"], "ACTIVE")
        self.ok(self.call(mid))  # the dismissed cause does not stop the next call
        later = self.run_call(mid)  # but a new call changes the cause and the signal fires again
        self.assertEqual(later["pause_reason"], "loop:no_progress", later)
        self.refused(self.dismiss(mid, self.firing_cause(mid)), "already_dismissed_once")
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")

    def test_only_the_owner_may_dismiss_and_only_a_firing_signal(self):
        mid = self.active_mission()
        self.five_calls(mid)
        cause = self.firing_cause(mid)
        for kind in ("device", "system"):
            self.refused(self.dismiss(mid, cause, actor_kind=kind), "owner_only")
        self.refused(self.dismiss(mid, "settled_through:wrong"), "signal_not_firing")
        self.refused(self.enf.dismiss_signal(mid, "no_such_signal", cause, "owen", "local_owner", "r"), "invalid_field")
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        self.assertEqual(self.events(mid, "loop_dismissed"), [])


if __name__ == "__main__":
    unittest.main()
