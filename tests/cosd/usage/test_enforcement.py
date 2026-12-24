"""P1-S3b-2: the call hooks. A limit or a loop pauses the mission; a pause never continues by itself."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from enforce_support import EnforceTest  # noqa: E402


class BeginCallTests(EnforceTest):
    def test_a_call_within_the_limits_is_reserved_and_audited(self):
        mid = self.active_mission()
        done = self.ok(self.call(mid))
        self.assertEqual(done["reservation"]["kind"], "reservation")
        self.assertEqual(self.mission(mid)["state"], "ACTIVE")
        self.assertIn("usage.reserved", self.audit.kinds())

    def test_every_limit_refusal_pauses_the_mission_and_shows_the_card(self):
        cases = {
            "cost_exhausted": dict(max_cost_microusd=3000),
            "tokens_exhausted": dict(max_tokens=3000),
            "runtime_exhausted": dict(max_runtime_seconds=100),
            "attempts_exhausted": dict(max_attempts=1),
        }
        for code, limits in cases.items():
            with self.subTest(code=code):
                mid = self.active_mission(**limits)
                self.ok(self.call(mid))
                refused = self.refused(self.call(mid), code)
                self.assertTrue(refused["paused"])
                self.assertEqual(self.mission(mid)["state"], "BLOCKED")
                self.assertEqual(self.mission(mid)["state_reason"], f"limit:{code}")
                self.assertEqual(refused["card"]["reason"], {"kind": "limit", "code": code})

    def test_a_passed_deadline_and_an_unpriced_api_model_pause_the_mission(self):
        mid = self.active_mission(deadline_at=self.later(hours=1))
        self.tick(hours=2)
        self.refused(self.call(mid), "deadline_passed")
        self.assertEqual(self.mission(mid)["state_reason"], "limit:deadline_passed")
        other = self.active_mission()
        refused = self.refused(self.call(other, model="no-price-model"), "cost_unknown")
        self.assertTrue(refused["paused"])
        self.assertEqual(self.mission(other)["state_reason"], "limit:cost_unknown")

    def test_a_refusal_that_is_not_about_a_limit_does_not_pause(self):
        mid = self.active_mission(mode="subscription")
        self.refused(self.call(mid, billing_mode="api"), "billing_mode_not_allowed")
        self.assertEqual(self.mission(mid)["state"], "ACTIVE")
        self.refused(self.enf.begin_call("0" * 32, "a", "p", "m", "api", 1, 1, 1), "mission_not_found")

    def test_a_mission_that_is_not_active_is_refused_but_cannot_be_moved_to_blocked(self):
        mid = self.make_mission()["mission_id"]
        self.custom_limits(mid, max_attempts=1)
        self.advance(mid, "PLANNED", "READY")
        self.ok(self.call(mid))
        refused = self.refused(self.call(mid), "attempts_exhausted")
        self.assertFalse(refused["paused"])
        self.assertEqual(self.mission(mid)["state"], "READY")

    def test_a_paused_mission_refuses_every_new_call_and_reserves_nothing(self):
        mid = self.active_mission(max_attempts=1)
        self.ok(self.call(mid))
        self.refused(self.call(mid), "attempts_exhausted")
        before = self.count("usage_ledger")
        for _ in range(3):
            again = self.refused(self.call(mid), "mission_blocked")
            self.assertIsNotNone(again["card"])
        self.assertEqual(self.count("usage_ledger"), before)

    def test_a_pause_does_not_kill_work_already_running_within_its_own_limits(self):
        mid = self.active_mission(max_attempts=1)
        running = self.ok(self.call(mid))["reservation"]["entry_id"]
        self.refused(self.call(mid), "attempts_exhausted")
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        settled = self.enf.end_call(running, 10, tokens_in=100, tokens_out=100, outcome="completed")
        self.ok(settled)
        self.assertEqual(self.totals(mid)["attempts_used"], 1)

    def test_an_unreadable_monitor_fails_closed_and_pauses(self):
        mid = self.active_mission()
        with mock.patch.object(type(self.enf), "_live_signals", side_effect=RuntimeError("boom")):
            self.refused(self.call(mid), "monitor_unreadable")
        self.assertEqual(self.mission(mid)["state_reason"], "limit:ledger_unreadable")
        self.assertEqual(self.count("usage_ledger"), 0)

    def test_nothing_raises_past_the_boundary(self):
        for bad in ("", None, "x" * 500):
            with self.subTest(mission_id=bad):
                result = self.enf.begin_call(bad, "a", "p", "m", "api", 1, 1, 1)
                self.assertFalse(result["ok"])
        self.assertFalse(self.enf.end_call("", 1)["ok"])
        self.assertFalse(self.enf.pause_card(None)["ok"])


class EndCallTests(EnforceTest):
    def test_crossing_a_threshold_is_reported_once_and_audited(self):
        mid = self.active_mission(max_cost_microusd=40_000)
        first = self.run_call(mid, tokens_in=1000, tokens_out=1000)  # 2000 of 40000: 5 percent
        self.assertEqual(first["crossed"], [])
        self.assertFalse(first["paused"])
        big = self.run_call(mid, tokens_in=10_000, tokens_out=10_000, worst_case_tokens_in=10_000, worst_case_tokens_out=10_000)
        self.assertEqual([(c["limit"], c["band"]) for c in big["crossed"]], [("cost", 50)])
        self.assertIn("usage.threshold", self.audit.kinds())
        again = self.run_call(mid, tokens_in=100, tokens_out=100)
        self.assertEqual(again["crossed"], [])

    def test_landing_exactly_on_a_band_reports_it_once_and_not_again_on_the_next_call(self):
        mid = self.active_mission(max_cost_microusd=40_000)
        exact = self.run_call(mid, tokens_in=10_000, tokens_out=10_000, worst_case_tokens_in=10_000, worst_case_tokens_out=10_000)
        self.assertEqual([(c["limit"], c["band"]) for c in exact["crossed"]], [("cost", 50)])
        after = self.run_call(mid, tokens_in=100, tokens_out=100)
        self.assertEqual(after["crossed"], [], "the 50 percent band was already reported")

    def test_a_hundred_percent_pauses_the_mission_and_lists_anything_still_running(self):
        mid = self.active_mission(max_cost_microusd=4002)
        self.run_call(mid, tokens_in=1000, tokens_out=1000)
        parallel = self.ok(self.call(mid, worst_case_tokens_in=1, worst_case_tokens_out=1))["reservation"]["entry_id"]
        self.tick()
        last = self.ok(self.call(mid))["reservation"]["entry_id"]
        self.tick()
        done = self.enf.end_call(last, 10, tokens_in=1000, tokens_out=1000, outcome="completed")
        self.assertTrue(done["paused"], done)
        self.assertEqual(done["pause_reason"], "limit:cost_reached")
        self.assertEqual(done["still_running"], [parallel])
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        self.assertIsNotNone(done["card"])

    def test_settling_the_last_permitted_attempt_pauses_at_a_hundred_percent(self):
        mid = self.active_mission(max_attempts=1)
        done = self.run_call(mid)
        self.assertTrue(done["paused"], done)
        self.assertEqual(done["pause_reason"], "limit:attempts_reached")
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        self.assertEqual(done["card"]["reason"], {"kind": "limit", "code": "attempts_reached"})
        self.assertIn(("attempts", 100), [(c["limit"], c["band"]) for c in done["crossed"]])
        self.refused(self.call(mid), "mission_blocked")

    def test_settling_the_same_reservation_twice_is_refused_and_reports_nothing_new(self):
        mid = self.active_mission(max_cost_microusd=40_000)
        res = self.ok(self.call(mid, worst_case_tokens_in=10_000, worst_case_tokens_out=10_000))["reservation"]["entry_id"]
        first = self.enf.end_call(res, 10, tokens_in=10_000, tokens_out=10_000, outcome="completed")
        self.assertEqual([(c["limit"], c["band"]) for c in first["crossed"]], [("cost", 50)])
        audit_before = len(self.audit.records)
        ledger = self.count("usage_ledger")
        again = self.refused(self.enf.end_call(res, 10, tokens_in=10_000, tokens_out=10_000), "already_closed")
        self.assertNotIn("crossed", again)
        self.assertEqual(self.count("usage_ledger"), ledger)
        self.assertEqual(len(self.audit.records), audit_before)
        self.assertEqual(self.mission(mid)["state"], "ACTIVE")

    def test_an_overrun_pauses_the_mission(self):
        mid = self.active_mission()
        begun = self.ok(self.call(mid))["reservation"]["entry_id"]
        done = self.enf.end_call(begun, 10, tokens_in=5000, tokens_out=5000, outcome="completed")
        self.assertTrue(done["overrun"])
        self.assertEqual(done["pause_reason"], "limit:overrun")
        self.assertEqual(self.mission(mid)["state_reason"], "limit:overrun")

    def test_settling_an_unknown_reservation_is_refused_and_pauses_nothing(self):
        mid = self.active_mission()
        self.refused(self.enf.end_call("0" * 32, 1), "reservation_not_found")
        self.assertEqual(self.mission(mid)["state"], "ACTIVE")

    def test_releasing_a_reservation_returns_its_budget_and_is_audited(self):
        mid = self.active_mission(max_attempts=1)
        res = self.ok(self.call(mid))["reservation"]["entry_id"]
        self.ok(self.enf.release_call(res, outcome="never_started"))
        self.ok(self.call(mid))
        self.assertIn("usage.released", self.audit.kinds())

    def test_a_pause_with_no_answer_never_continues_by_itself(self):
        mid = self.active_mission(max_attempts=1)
        self.ok(self.call(mid))
        self.refused(self.call(mid), "attempts_exhausted")
        ledger = self.count("usage_ledger")
        for days in (1, 3, 30):
            self.tick(days=days)
            self.refused(self.call(mid), "mission_blocked")
            self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        self.assertEqual(self.count("usage_ledger"), ledger)


class SetupTests(EnforceTest):
    def test_limits_and_prices_set_through_the_service_are_audited(self):
        mid = self.make_mission()["mission_id"]
        self.ok(self.enf.set_limits(mid, "api", "owen", preset="small"))
        self.ok(self.enf.add_price("q", "m2", 1, 2, "2026-01-01T00:00:00+00:00", "test", "owen"))
        self.assertIn("usage.limits_set", self.audit.kinds())
        self.assertIn("usage.price_added", self.audit.kinds())
        self.refused(self.enf.set_limits(mid, "api", "owen", preset="small"), "limits_already_set")

    def test_an_audit_that_raises_never_changes_the_result(self):
        class Broken:
            def record(self, kind, **fields):
                raise OSError("disk full")

        from cosd.limit_enforcement import LimitEnforcer

        enf = LimitEnforcer(self.db, self.usage, self.missions, audit=Broken(), clock=self.clock)
        mid = self.active_mission(max_attempts=1)
        self.ok(enf.begin_call(mid, "a", "p", "m", "api", 10, 10, 10))
        self.refused(enf.begin_call(mid, "a", "p", "m", "api", 10, 10, 10), "attempts_exhausted")
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
