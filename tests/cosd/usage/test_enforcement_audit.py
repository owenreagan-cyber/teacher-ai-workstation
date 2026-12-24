"""P1-S3b-2 required test 11: every limit, price, reservation, settlement, pause and decision is in the
hash-chained audit log, and the log holds ids, names and numbers only."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from enforce_support import EnforceTest  # noqa: E402

SECRET_REASON = "PRIVATE-REASON-TEXT-4711"
SECRET_PROMPT = "PROMPT-TEXT-THAT-MUST-NOT-APPEAR"


class AuditChainTests(EnforceTest):
    def setUp(self):
        super().setUp()
        from cosd.limit_enforcement import LimitEnforcer
        from cosd.task_audit import TaskAudit

        self.log_path = self.state / "audit.jsonl"
        self.enf = LimitEnforcer(self.db, self.usage, self.missions, audit=TaskAudit(self.log_path), clock=self.clock)

    def entries(self) -> list[dict]:
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_a_whole_mission_lifecycle_is_in_a_log_that_still_verifies(self):
        from cos.audit import verify

        self.add_agent("other", provider="q", mode="api")
        mid = self.make_mission()["mission_id"]
        self.ok(self.enf.set_limits(mid, "api", "owen", preset="small"))
        self.ok(self.enf.add_price("q", "m9", 1, 2, "2026-01-01T00:00:00+00:00", "test", "owen"))
        self.advance(mid, "PLANNED", "READY", "ACTIVE")
        self.ok(self.run_call(mid, outcome="completed"))
        res = self.ok(self.call(mid))["reservation"]["entry_id"]
        self.ok(self.enf.release_call(res, outcome="never_started"))
        # exhaust the attempt limit of a second, tight mission to get a pause, then answer it
        tight = self.active_mission(max_attempts=1)
        self.ok(self.call(tight))
        self.refused(self.call(tight), "attempts_exhausted")
        self.ok(self.enf.decide(tight, "cancel_mission", "owen", "local_owner", reason=SECRET_REASON))
        kinds = [e["kind"] for e in self.entries()]
        for wanted in (
            "usage.limits_set",
            "usage.price_added",
            "usage.reserved",
            "usage.settled",
            "usage.released",
            "usage.refused",
            "usage.mission_paused",
            "usage.decision",
        ):
            self.assertIn(wanted, kinds)
        result = verify(self.log_path)
        self.assertTrue(result.ok, result)

    def test_the_log_never_holds_free_text_or_prompts(self):
        mid = self.active_mission(max_attempts=1)
        self.ok(self.call(mid, agent_slug="a-" + "x" * 10))
        self.refused(self.call(mid), "attempts_exhausted")
        self.ok(self.enf.decide(mid, "stop_and_diagnose", "owen", "local_owner", reason=SECRET_REASON))
        text = self.log_path.read_text(encoding="utf-8")
        self.assertNotIn(SECRET_REASON, text)
        self.assertNotIn(SECRET_PROMPT, text)
        self.assertIn(SECRET_REASON, json.dumps(self.events(mid, "limit_decision")), "Owen's words are kept in the mission, not the log")

    def test_the_audit_entries_carry_ids_and_numbers_only(self):
        mid = self.active_mission()
        self.run_call(mid)
        for entry in self.entries():
            for key, value in entry.items():
                self.assertIsInstance(value, (str, int, bool, type(None), dict, list), (key, value))
                self.assertNotIsInstance(value, float, (entry["kind"], key))

    def test_a_loop_pause_and_a_dismissal_are_audited(self):
        mid = self.active_mission()
        for _ in range(5):
            self.run_call(mid)
        kinds = [e["kind"] for e in self.entries()]
        self.assertIn("usage.loop_signal", kinds)
        self.assertIn("usage.mission_paused", kinds)
        from cosd.loop_signals import detect_loop_signals

        cause = next(s["cause"] for s in detect_loop_signals(self.db, mid) if s["signal"] == "no_progress")
        self.ok(self.enf.dismiss_signal(mid, "no_progress", cause, "owen", "local_owner", "false alarm"))
        self.assertIn("usage.loop_dismissed", [e["kind"] for e in self.entries()])

    def test_an_unwritable_audit_never_changes_what_the_caller_sees(self):
        from cosd.limit_enforcement import LimitEnforcer
        from cosd.task_audit import TaskAudit

        blocked = self.state / "not-a-dir"
        blocked.write_text("x", encoding="utf-8")
        audit = TaskAudit(blocked / "audit.jsonl")
        enf = LimitEnforcer(self.db, self.usage, self.missions, audit=audit, clock=self.clock)
        mid = self.active_mission(max_attempts=1)
        self.ok(enf.begin_call(mid, "a", "p", "m", "api", 10, 10, 10))
        self.refused(enf.begin_call(mid, "a", "p", "m", "api", 10, 10, 10), "attempts_exhausted")
        self.assertTrue(audit.degraded)
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
