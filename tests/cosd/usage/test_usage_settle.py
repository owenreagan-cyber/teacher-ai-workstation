"""P1-S3b-1: settling, releasing, derived totals and overruns (required tests 6, 7, 9, 12)."""
from __future__ import annotations

import json
import unittest

from usage_support import UsageTest


class SettleTests(UsageTest):
    def setUp(self):
        super().setUp()
        self.add_price(price_in=1_000_000, price_out=2_000_000)
        self.mid = self.mission_with_limits("api", max_cost_microusd=10_000_000)

    def reservation(self, mid=None, **kw):
        return self.ok(self.reserve(mid or self.mid, **kw))["reservation"]

    def test_a_reservation_is_closed_exactly_once(self):
        """Required test 6."""
        res = self.reservation()
        self.ok(self.usage.settle(res["entry_id"], 5, tokens_in=10, tokens_out=10))
        self.refused(self.usage.settle(res["entry_id"], 5, tokens_in=10, tokens_out=10), "already_closed")
        self.refused(self.usage.release(res["entry_id"]), "already_closed")
        released = self.reservation()
        self.ok(self.usage.release(released["entry_id"]))
        self.refused(self.usage.settle(released["entry_id"], 1, tokens_in=1, tokens_out=1), "already_closed")
        self.refused(self.usage.release(released["entry_id"]), "already_closed")
        self.assertEqual(self.count("usage_ledger"), 4)

    def test_only_a_reservation_can_be_closed_and_only_by_its_own_mission(self):
        other = self.mission_with_limits("local")
        res = self.reservation()
        settlement = self.ok(self.usage.settle(res["entry_id"], 1, tokens_in=1, tokens_out=1))["settlement"]
        self.refused(self.usage.settle(settlement["entry_id"], 1), "reservation_not_found")  # a settlement is not a reservation
        self.refused(self.usage.settle("no-such-reservation", 1), "reservation_not_found")
        # the database refuses a close written against another mission's reservation, even by raw SQL
        import sqlite3

        fresh = self.reservation()
        with self.assertRaises(sqlite3.DatabaseError):
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO usage_ledger(entry_id, kind, reservation_id, mission_id, agent_slug, provider, model,"
                    " billing_mode, tokens_in, tokens_out, cost_microusd, cost_confidence, elapsed_seconds, created_at)"
                    " VALUES ('z', 'settlement', ?, ?, 'a', 'p', 'm', 'api', 0, 0, 0, 'measured', 0, '2026-12-23T12:00:00.000+00:00')",
                    (fresh["entry_id"], other),
                )
        self.assertEqual(self.totals(other)["settled_cost_microusd"], 0)

    def test_the_database_itself_refuses_a_second_close_of_one_reservation(self):
        """The unique index, not only the repository check, is what makes "exactly once" true."""
        import sqlite3

        res = self.reservation()
        sql = (
            "INSERT INTO usage_ledger(entry_id, kind, reservation_id, mission_id, agent_slug, provider, model,"
            " billing_mode, tokens_in, tokens_out, cost_microusd, cost_confidence, elapsed_seconds, created_at)"
            " VALUES (?, ?, ?, ?, 'a', 'p', 'm', 'api', 0, 0, 0, 'measured', 0, '2026-12-23T12:00:00.000+00:00')"
        )
        with self.db.transaction() as conn:
            conn.execute(sql, ("close-1", "settlement", res["entry_id"], self.mid))
        for entry, kind in (("close-2", "settlement"), ("close-3", "release")):
            with self.subTest(second=kind):
                with self.assertRaises(sqlite3.IntegrityError):
                    with self.db.transaction() as conn:
                        conn.execute(sql, (entry, kind, res["entry_id"], self.mid))
        self.assertEqual(self.count("usage_ledger"), 2)

    def test_totals_come_from_the_rows_and_settling_does_not_double_count(self):
        """Required test 7."""
        a = self.reservation(worst_case_tokens_in=1_000_000, worst_case_tokens_out=1_000_000)
        self.assertEqual(a["cost_microusd"], 3_000_000)
        t = self.totals(self.mid)
        self.assertEqual((t["reserved_cost_microusd"], t["settled_cost_microusd"], t["attempts_used"]), (3_000_000, 0, 1))
        self.assertEqual(t["reserved_tokens"], 2_000_000)
        self.ok(self.usage.settle(a["entry_id"], 30, tokens_in=500_000, tokens_out=100_000))  # 0.5 + 0.2 dollars
        t = self.totals(self.mid)
        self.assertEqual((t["reserved_cost_microusd"], t["settled_cost_microusd"]), (0, 700_000))
        self.assertEqual((t["settled_tokens"], t["reserved_tokens"], t["settled_runtime_seconds"]), (600_000, 0, 30))
        self.assertEqual(t["attempts_used"], 1)
        # the view equals a fresh sum over the rows
        rows = self.db.query_all("SELECT * FROM usage_ledger WHERE mission_id = ?", (self.mid,))
        self.assertEqual(sum(r["cost_microusd"] for r in rows if r["kind"] == "settlement"), t["settled_cost_microusd"])

    def test_a_release_returns_the_budget_and_the_attempt(self):
        res = self.reservation(worst_case_tokens_in=1_000_000, worst_case_tokens_out=1_000_000)
        self.ok(self.usage.release(res["entry_id"], "never started"))
        t = self.totals(self.mid)
        self.assertEqual((t["reserved_cost_microusd"], t["reserved_tokens"], t["reserved_runtime_seconds"], t["attempts_used"]), (0, 0, 0, 0))
        self.assertEqual(t["settled_cost_microusd"], 0)
        remaining = self.ok(self.usage.mission_totals(self.mid))["remaining"]
        self.assertEqual(remaining["cost_microusd"], 10_000_000)
        self.assertEqual(remaining["attempts"], 100)

    def test_an_overrun_is_recorded_in_full_and_flagged(self):
        """Required test 9. A stop or a late report never hides cost."""
        res = self.reservation(worst_case_tokens_in=1000, worst_case_tokens_out=1000)
        out = self.ok(self.usage.settle(res["entry_id"], 61, tokens_in=5000, tokens_out=5000))
        self.assertTrue(out["overrun"])
        self.assertEqual(out["settlement"]["tokens_in"] + out["settlement"]["tokens_out"], 10_000)
        self.assertEqual(out["settlement"]["overrun"], 1)
        self.assertEqual(self.totals(self.mid)["overruns"], 1)
        self.assertEqual(self.totals(self.mid)["settled_tokens"], 10_000)
        under = self.reservation()
        self.assertFalse(self.ok(self.usage.settle(under["entry_id"], 1, tokens_in=1, tokens_out=1))["overrun"])

    def test_each_kind_of_overrun_is_flagged_on_its_own(self):
        """Tokens alone, time alone and cost alone each count, even when the other two are within bounds."""
        local = self.mission_with_limits("local")
        cases = {
            "tokens only": dict(elapsed=1, tokens_in=900, tokens_out=900),
            "time only": dict(elapsed=500, tokens_in=1, tokens_out=1),
        }
        for label, c in cases.items():
            with self.subTest(label):
                res = self.ok(self.reserve(local, billing_mode="local", worst_case_tokens_in=500, worst_case_tokens_out=500, worst_case_seconds=60))["reservation"]
                out = self.ok(self.usage.settle(res["entry_id"], c["elapsed"], tokens_in=c["tokens_in"], tokens_out=c["tokens_out"]))
                self.assertTrue(out["overrun"], label)
        within = self.ok(self.reserve(local, billing_mode="local", worst_case_tokens_in=500, worst_case_tokens_out=500, worst_case_seconds=60))["reservation"]
        self.assertFalse(self.ok(self.usage.settle(within["entry_id"], 60, tokens_in=500, tokens_out=500))["overrun"])
        self.assertEqual(self.totals(local)["overruns"], 2)

    def test_an_api_call_that_reports_nothing_is_charged_its_worst_case(self):
        res = self.reservation(worst_case_tokens_in=1000, worst_case_tokens_out=1000)
        s = self.ok(self.usage.settle(res["entry_id"], 3))["settlement"]
        self.assertEqual((s["cost_microusd"], s["tokens_in"], s["tokens_out"]), (res["cost_microusd"], 1000, 1000))
        self.assertEqual(s["cost_confidence"], "estimated")

    def test_reported_tokens_are_priced_and_a_reported_cost_wins(self):
        res = self.reservation(worst_case_tokens_in=10_000, worst_case_tokens_out=10_000)
        s = self.ok(self.usage.settle(res["entry_id"], 3, tokens_in=1000, tokens_out=500))["settlement"]
        self.assertEqual((s["cost_microusd"], s["cost_confidence"]), (1000 + 1000, "measured"))
        res2 = self.reservation()
        s2 = self.ok(self.usage.settle(res2["entry_id"], 3, tokens_in=1, tokens_out=1, reported_cost_microusd=777))["settlement"]
        self.assertEqual((s2["cost_microusd"], s2["cost_confidence"]), (777, "measured"))

    def test_subscription_and_local_settle_at_zero_cost(self):
        for mode, confidence in (("subscription", "unknown"), ("local", "measured")):
            with self.subTest(mode=mode):
                mid = self.mission_with_limits(mode)
                res = self.ok(self.reserve(mid, billing_mode=mode))["reservation"]
                s = self.ok(self.usage.settle(res["entry_id"], 12))["settlement"]
                self.assertEqual((s["cost_microusd"], s["cost_confidence"], s["tokens_in"], s["tokens_out"]), (0, confidence, 0, 0))
                self.assertEqual(self.totals(mid)["settled_runtime_seconds"], 12)

    def test_settlement_validates_its_input(self):
        res = self.reservation()
        for bad in (dict(elapsed_seconds=-1), dict(elapsed_seconds=True), dict(elapsed_seconds=1.5),
                    dict(elapsed_seconds=1, tokens_in=-1), dict(elapsed_seconds=1, reported_cost_microusd=-1)):
            with self.subTest(bad=bad):
                self.refused(self.usage.settle(res["entry_id"], **bad))
        self.assertEqual(self.count("usage_ledger"), 1)  # nothing was written, so it can still be settled
        self.ok(self.usage.settle(res["entry_id"], 1, tokens_in=1, tokens_out=1))


class EventTests(UsageTest):
    """Required test 12: what is handed to the audit layer carries no prompt text and no secrets."""

    SAFE_KEYS = {
        "event", "mission_id", "revision", "preset", "billing_mode", "max_cost_microusd", "max_tokens",
        "max_runtime_seconds", "max_attempts", "deadline_at", "actor", "price_id", "provider", "model",
        "input_microusd_per_mtok", "output_microusd_per_mtok", "reservation_id", "agent_slug", "tokens_in",
        "tokens_out", "cost_microusd", "cost_confidence", "worst_case_seconds", "settlement_id", "elapsed_seconds",
        "overrun", "outcome", "release_id",
    }

    def test_events_hold_only_ids_names_and_numbers(self):
        events = []
        mid = self.make_mission()["mission_id"]
        events.append(self.ok(self.usage.set_initial_limits(mid, "api", "owen", preset="small"))["event"])
        self.add_price()
        events.append(self.ok(self.usage.add_price("p", "m2", 1, 1, "2026-01-01T00:00:00+00:00", "docs", "owen"))["event"])
        res = self.ok(self.reserve(mid))
        events.append(res["event"])
        events.append(self.ok(self.usage.settle(res["reservation"]["entry_id"], 2, tokens_in=1, tokens_out=1))["event"])
        res2 = self.ok(self.reserve(mid))
        events.append(self.ok(self.usage.release(res2["reservation"]["entry_id"], "never started"))["event"])
        self.assertEqual(
            [e["event"] for e in events],
            ["usage.limits_set", "usage.price_added", "usage.reserved", "usage.settled", "usage.released"],
        )
        for event in events:
            self.assertLessEqual(set(event), self.SAFE_KEYS, event)
            for value in event.values():
                self.assertIsInstance(value, (str, int, bool, type(None)), event)
                if isinstance(value, str):
                    self.assertLess(len(value), 200)
        self.assertNotIn("sk-", json.dumps(events))

    def test_the_tables_have_no_column_that_could_hold_a_prompt_or_a_secret(self):
        banned = ("prompt", "secret", "key", "token_value", "password", "credential", "content", "message", "body")
        for table in ("mission_limits", "model_prices", "usage_ledger"):
            cols = [r["name"] for r in self.db.query_all(f"PRAGMA table_info({table})")]  # test-only, fixed names
            for col in cols:
                self.assertFalse(any(word in col for word in banned), f"{table}.{col}")


if __name__ == "__main__":
    unittest.main()
