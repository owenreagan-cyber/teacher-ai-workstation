"""P1-S3b-1: reserving against limits (required tests 1, 2, 8, plus billing and mission-state rules)."""
from __future__ import annotations

import threading
import unittest
from datetime import timedelta

from usage_support import UsageTest


class ConcurrencyTests(UsageTest):
    """Required test 1: fifty threads on separate connections cannot spend past one budget."""

    def hammer(self, mission_id, count=50, **kw):
        from cosd.storage import TaskDatabase
        from cosd.usage import UsageRepository

        barrier = threading.Barrier(count)
        results: list = [None] * count
        dbs = [TaskDatabase(path=self.db.path) for _ in range(count)]
        self.addCleanup(lambda: [d.close() for d in dbs])

        def work(i):
            repo = UsageRepository(dbs[i], clock=self.clock)
            barrier.wait()
            results[i] = repo.reserve(
                mission_id, agent_slug="a", provider="p", model="m",
                worst_case_seconds=kw.get("seconds", 10), **{k: v for k, v in kw.items() if k != "seconds"},
            )

        threads = [threading.Thread(target=work, args=(i,)) for i in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        return results

    def test_fifty_threads_never_exceed_the_cost_limit(self):
        self.add_price(price_in=1_000_000, price_out=1_000_000)
        mid = self.mission_with_limits("api", max_cost_microusd=1_000_000)
        # each call reserves 100k + 100k tokens at $1 per million each way = 200,000 micro-dollars
        results = self.hammer(mid, billing_mode="api", worst_case_tokens_in=100_000, worst_case_tokens_out=100_000)
        won = [r for r in results if r["ok"]]
        lost = [r for r in results if not r["ok"]]
        self.assertEqual(len(won), 5, results)
        self.assertTrue(all(r["error"]["error"] == "cost_exhausted" for r in lost), lost)
        totals = self.totals(mid)
        self.assertEqual(totals["reserved_cost_microusd"], 1_000_000)
        self.assertLessEqual(totals["reserved_cost_microusd"], 1_000_000)

    def test_fifty_threads_never_exceed_the_attempt_limit(self):
        mid = self.mission_with_limits("subscription", max_attempts=7)
        results = self.hammer(mid, billing_mode="subscription", worst_case_tokens_in=10, worst_case_tokens_out=10)
        self.assertEqual(sum(1 for r in results if r["ok"]), 7)
        self.assertTrue(all(r["error"]["error"] == "attempts_exhausted" for r in results if not r["ok"]))
        self.assertEqual(self.totals(mid)["attempts_used"], 7)


class UnknownCostTests(UsageTest):
    """Required test 2."""

    def test_api_without_a_price_is_denied_and_then_allowed_once_priced(self):
        mid = self.mission_with_limits("api")
        denied = self.refused(self.reserve(mid), "cost_unknown")
        self.assertEqual(denied["error"]["limit_name"], "cost")
        self.assertEqual(self.count("usage_ledger"), 0)
        self.add_price()
        self.ok(self.reserve(mid))

    def test_a_price_for_a_different_model_or_date_does_not_count(self):
        mid = self.mission_with_limits("api")
        self.add_price(model="other")
        self.add_price(effective_from=self.later(days=1))  # not yet effective
        self.refused(self.reserve(mid), "cost_unknown")

    def test_the_latest_effective_price_is_used(self):
        mid = self.mission_with_limits("api", max_cost_microusd=100_000_000)
        self.add_price(price_in=1_000_000, price_out=1_000_000)
        self.add_price(price_in=2_000_000, price_out=4_000_000, effective_from="2026-06-01T00:00:00+00:00")
        res = self.ok(self.reserve(mid, worst_case_tokens_in=1_000_000, worst_case_tokens_out=1_000_000))["reservation"]
        self.assertEqual(res["cost_microusd"], 6_000_000)  # 1M in at 2.0 plus 1M out at 4.0

    def test_subscription_and_local_are_not_denied_for_unknown_cost(self):
        for mode, confidence in (("subscription", "unknown"), ("local", "measured")):
            with self.subTest(mode=mode):
                mid = self.mission_with_limits(mode)
                res = self.ok(self.reserve(mid, billing_mode=mode))["reservation"]
                self.assertEqual((res["cost_microusd"], res["cost_confidence"]), (0, confidence))

    def test_cost_is_rounded_up_in_integer_micro_dollars(self):
        mid = self.mission_with_limits("api")
        self.add_price(price_in=1, price_out=1)  # one micro-dollar per million tokens
        res = self.ok(self.reserve(mid, worst_case_tokens_in=1, worst_case_tokens_out=1))["reservation"]
        self.assertEqual(res["cost_microusd"], 2)  # each side rounds up to 1
        self.assertIsInstance(res["cost_microusd"], int)

    def test_a_reservation_without_a_worst_case_figure_is_refused(self):
        mid = self.mission_with_limits("local")
        for bad in (dict(worst_case_tokens_in=0, worst_case_tokens_out=0), dict(worst_case_seconds=0),
                    dict(worst_case_tokens_in=-1), dict(worst_case_tokens_in=True), dict(worst_case_tokens_in=1.5)):
            with self.subTest(bad=bad):
                self.refused(self.reserve(mid, billing_mode="local", **bad))


class BoundaryTests(UsageTest):
    """Required test 8: N is allowed, N+1 is refused, for every limit."""

    def test_attempts(self):
        mid = self.mission_with_limits("local", max_attempts=3)
        for _ in range(3):
            self.ok(self.reserve(mid, billing_mode="local"))
        refused = self.refused(self.reserve(mid, billing_mode="local"), "attempts_exhausted")
        self.assertEqual((refused["error"]["limit"], refused["error"]["used"]), (3, 3))

    def test_a_release_gives_the_attempt_back(self):
        mid = self.mission_with_limits("local", max_attempts=1)
        res = self.ok(self.reserve(mid, billing_mode="local"))["reservation"]
        self.refused(self.reserve(mid, billing_mode="local"), "attempts_exhausted")
        self.ok(self.usage.release(res["entry_id"], "never started"))
        self.ok(self.reserve(mid, billing_mode="local"))

    def test_tokens(self):
        mid = self.mission_with_limits("local", max_tokens=1000)
        self.ok(self.reserve(mid, billing_mode="local", worst_case_tokens_in=600, worst_case_tokens_out=400))
        self.refused(self.reserve(mid, billing_mode="local", worst_case_tokens_in=1, worst_case_tokens_out=0), "tokens_exhausted")

    def test_runtime(self):
        mid = self.mission_with_limits("local", max_runtime_seconds=100)
        self.ok(self.reserve(mid, billing_mode="local", worst_case_seconds=100))
        self.refused(self.reserve(mid, billing_mode="local", worst_case_seconds=1), "runtime_exhausted")

    def test_cost(self):
        self.add_price(price_in=1_000_000, price_out=0)
        mid = self.mission_with_limits("api", max_cost_microusd=1000)
        self.ok(self.reserve(mid, worst_case_tokens_in=1000, worst_case_tokens_out=0))  # exactly 1000
        self.refused(self.reserve(mid, worst_case_tokens_in=1, worst_case_tokens_out=0), "cost_exhausted")

    def test_deadline(self):
        mid = self.mission_with_limits("local", deadline_at=self.later(hours=1))
        self.ok(self.reserve(mid, billing_mode="local"))
        self.now = self.now + timedelta(hours=1)  # exactly at the deadline
        self.refused(self.reserve(mid, billing_mode="local"), "deadline_passed")


class RuleTests(UsageTest):
    def test_the_billing_mode_matrix(self):
        self.add_price()
        allowed = {"api": {"api", "subscription", "local"}, "subscription": {"subscription", "local"}, "local": {"local"}}
        for mission_mode, ok_modes in allowed.items():
            mid = self.mission_with_limits(mission_mode)
            for call_mode in ("api", "subscription", "local"):
                with self.subTest(mission=mission_mode, call=call_mode):
                    result = self.reserve(mid, billing_mode=call_mode)
                    if call_mode in ok_modes:
                        self.ok(result)
                    else:
                        self.refused(result, "billing_mode_not_allowed")

    def test_a_paused_or_ended_mission_reserves_nothing(self):
        for state, code in (("BLOCKED", "mission_blocked"), ("COMPLETED", "mission_closed"),
                            ("CANCELLED", "mission_closed"), ("FAILED", "mission_closed")):
            with self.subTest(state=state):
                mid = self.mission_in_state(state)["mission_id"]
                self.custom_limits(mid, "local")
                self.refused(self.reserve(mid, billing_mode="local"), code)

    def test_a_task_must_belong_to_the_mission(self):
        a, b = self.mission_with_limits("local"), self.mission_with_limits("local")
        task = self.make_task(a)
        self.ok(self.reserve(a, billing_mode="local", task_id=task))
        self.refused(self.reserve(b, billing_mode="local", task_id=task), "task_not_in_mission")
        self.refused(self.reserve(a, billing_mode="local", task_id="nope"), "task_not_found")

    def test_missions_do_not_share_budgets(self):
        a, b = self.mission_with_limits("local", max_attempts=1), self.mission_with_limits("local", max_attempts=1)
        self.ok(self.reserve(a, billing_mode="local"))
        self.ok(self.reserve(b, billing_mode="local"))

    def test_garbage_input_never_raises(self):
        mid = self.mission_with_limits("local")
        for value in (None, 5, [], {}, "x" * 500, "\x00", b"bytes"):
            with self.subTest(value=value):
                for result in (
                    self.usage.reserve(value, "a", "p", "m", "local", 1, 1, 1),
                    self.usage.reserve(mid, value, "p", "m", "local", 1, 1, 1),
                    self.usage.settle(value, 1),
                    self.usage.release(value),
                    self.usage.mission_totals(value),
                ):
                    self.assertFalse(result["ok"])

    def test_prices_are_append_only_and_looked_up_by_date(self):
        old = self.add_price(price_in=1, price_out=1, effective_from="2026-01-01T00:00:00+00:00")
        self.refused(
            self.usage.add_price("p", "m", 9, 9, "2026-01-01T00:00:00+00:00", "dup", "owen"), "price_exists"
        )
        self.add_price(price_in=7, price_out=7, effective_from="2026-06-01T00:00:00+00:00")
        self.assertEqual(self.ok(self.usage.get_price("p", "m"))["price"]["input_microusd_per_mtok"], 7)
        self.assertEqual(
            self.ok(self.usage.get_price("p", "m", at="2026-03-01T00:00:00+00:00"))["price"]["price_id"], old["price_id"]
        )
        self.refused(self.usage.get_price("p", "m", at="2025-01-01T00:00:00+00:00"), "no_price")
        self.refused(self.usage.get_price("p", "unknown"), "no_price")


if __name__ == "__main__":
    unittest.main()
