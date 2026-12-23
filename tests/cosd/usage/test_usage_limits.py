"""P1-S3b-1: limits are required, bounded, append-only and fail closed (required tests 3, 4, 5, 11)."""
from __future__ import annotations

import sqlite3
import unittest

from usage_support import UsageTest


class LimitsTests(UsageTest):
    def test_presets_give_all_five_limits(self):
        mid = self.make_mission()["mission_id"]
        limits = self.ok(self.usage.set_initial_limits(mid, "api", "owen", preset="small"))["limits"]
        self.assertEqual(
            (limits["max_cost_microusd"], limits["max_tokens"], limits["max_runtime_seconds"], limits["max_attempts"]),
            (1_000_000, 200_000, 1800, 6),
        )
        self.assertEqual(limits["revision"], 1)
        self.assertEqual(limits["preset"], "small")
        self.assertGreater(limits["deadline_at"], self.later())  # 24 hours from the fixed clock

    def test_every_limit_is_required_and_bounded(self):
        mid = self.make_mission()["mission_id"]
        good = dict(max_cost_microusd=1, max_tokens=1, max_runtime_seconds=1, max_attempts=1, deadline_at=self.later(days=1))
        for name in good:
            bad = dict(good)
            bad[name] = None
            self.refused(self.usage.set_initial_limits(mid, "api", "owen", **bad), "limits_required")
        for value in (0, -1, True, 1.5, "unlimited", "", None, float("inf"), 10**15):
            for name in ("max_cost_microusd", "max_tokens", "max_runtime_seconds", "max_attempts"):
                with self.subTest(name=name, value=value):
                    bad = dict(good)
                    bad[name] = value
                    result = self.usage.set_initial_limits(mid, "api", "owen", **bad)
                    self.assertFalse(result["ok"], result)
        self.refused(self.usage.set_initial_limits(mid, "api", "owen", preset="small", max_tokens=5), "preset_and_numbers")
        self.refused(self.usage.set_initial_limits(mid, "api", "owen", preset="huge"))
        self.refused(self.usage.set_initial_limits(mid, "free", "owen", preset="small"))
        self.refused(self.usage.set_initial_limits(mid, "api", "owen", **{**good, "deadline_at": self.later(seconds=-1)}), "deadline_in_past")
        self.refused(self.usage.set_initial_limits(mid, "api", "owen", **{**good, "deadline_at": "tomorrow"}))
        self.refused(self.usage.set_initial_limits("nope", "api", "owen", preset="small"), "mission_not_found")
        self.assertEqual(self.count("mission_limits"), 0)

    def test_limits_can_be_set_only_once_here(self):
        mid = self.make_mission()["mission_id"]
        self.ok(self.usage.set_initial_limits(mid, "api", "owen", preset="small"))
        self.refused(self.usage.set_initial_limits(mid, "api", "owen", preset="large"), "limits_already_set")
        self.assertEqual(self.ok(self.usage.get_limits(mid))["limits"]["preset"], "small")

    def test_no_limits_row_means_no_reservation(self):
        """Required test 3. The repository refuses, and so does the database itself."""
        mid = self.make_mission()["mission_id"]
        self.refused(self.reserve(mid, billing_mode="local"), "no_limits")
        self.refused(self.usage.get_limits(mid), "no_limits")
        with self.assertRaises(sqlite3.DatabaseError):
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO usage_ledger(entry_id, kind, mission_id, agent_slug, provider, model, billing_mode,"
                    " tokens_in, tokens_out, cost_microusd, cost_confidence, elapsed_seconds, created_at)"
                    " VALUES ('x', 'reservation', ?, 'a', 'p', 'm', 'local', 1, 0, 0, 'measured', 1, ?)",
                    (mid, "2026-12-23T12:00:00.000+00:00"),
                )
        self.assertEqual(self.count("usage_ledger"), 0)


class DatabaseRulesTests(UsageTest):
    """Required test 4: the database refuses bad limits without the repository's help."""

    def insert_limits(self, **over):
        row = dict(
            mission_id=self.mission_id, revision=1, preset="custom", max_cost_microusd=1, max_tokens=1,
            max_runtime_seconds=1, max_attempts=1, deadline_at="2026-12-24T12:00:00.000+00:00", billing_mode="api",
            pool=None, pool_share_limit_pct=None, reason="", approval_id=None, created_by="owen",
            created_at="2026-12-23T12:00:00.000+00:00",
        )
        row.update(over)
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        with self.db.transaction() as conn:
            conn.execute(f"INSERT INTO mission_limits({cols}) VALUES ({marks})", tuple(row.values()))  # test-only

    def setUp(self):
        super().setUp()
        self.mission_id = self.make_mission()["mission_id"]

    def test_blank_zero_negative_and_absurd_limits_are_refused_by_the_database(self):
        for name in ("max_cost_microusd", "max_tokens", "max_runtime_seconds", "max_attempts", "deadline_at", "billing_mode"):
            # text "1" is left out for the integer columns: SQLite stores it as the integer 1, a legal limit
            for value in (None, 0, -5, "1" if name in ("deadline_at", "billing_mode") else "-1", "unlimited", 10**15, 1.5):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(sqlite3.DatabaseError):
                        self.insert_limits(**{name: value})
        with self.assertRaises(sqlite3.DatabaseError):
            self.insert_limits(pool_share_limit_pct=101, pool="claude")
        with self.assertRaises(sqlite3.DatabaseError):
            self.insert_limits(preset="unlimited")
        self.assertEqual(self.count("mission_limits"), 0)

    def test_a_raise_must_name_a_sealed_approval_and_advance_by_one(self):
        self.insert_limits()
        with self.assertRaises(sqlite3.DatabaseError):
            self.insert_limits(revision=2)  # no approval
        with self.assertRaises(sqlite3.DatabaseError):
            self.insert_limits(revision=3, approval_id="nope")
        self.assertEqual(self.count("mission_limits"), 1)


class AppendOnlyTests(UsageTest):
    """Required test 5."""

    def setUp(self):
        super().setUp()
        self.mission_id = self.mission_with_limits()
        self.price = self.add_price()
        self.res = self.ok(self.reserve(self.mission_id))["reservation"]

    def assert_refused(self, sql, params=()):
        with self.assertRaises(sqlite3.DatabaseError):
            with self.db.transaction() as conn:
                conn.execute(sql, params)

    def test_updates_deletes_and_replaces_are_rejected(self):
        mid, pid, eid = self.mission_id, self.price["price_id"], self.res["entry_id"]
        self.assert_refused("UPDATE mission_limits SET max_tokens = 5 WHERE mission_id = ?", (mid,))
        self.assert_refused("DELETE FROM mission_limits WHERE mission_id = ?", (mid,))
        self.assert_refused(
            "INSERT OR REPLACE INTO mission_limits(mission_id, revision, preset, max_cost_microusd, max_tokens,"
            " max_runtime_seconds, max_attempts, deadline_at, billing_mode, created_by, created_at)"
            " VALUES (?, 1, 'custom', 9, 9, 9, 9, '2026-12-24T12:00:00.000+00:00', 'api', 'x', '2026-12-23T12:00:00.000+00:00')",
            (mid,),
        )
        self.assert_refused("UPDATE model_prices SET input_microusd_per_mtok = 0 WHERE price_id = ?", (pid,))
        self.assert_refused("DELETE FROM model_prices WHERE price_id = ?", (pid,))
        self.assert_refused(
            "INSERT OR REPLACE INTO model_prices(price_id, provider, model, input_microusd_per_mtok,"
            " output_microusd_per_mtok, effective_from, source, created_by, created_at)"
            " VALUES (?, 'p', 'm', 0, 0, '2026-02-01T00:00:00.000+00:00', 's', 'x', '2026-12-23T12:00:00.000+00:00')",
            (pid,),
        )
        self.assert_refused("UPDATE usage_ledger SET cost_microusd = 0 WHERE entry_id = ?", (eid,))
        self.assert_refused("DELETE FROM usage_ledger WHERE entry_id = ?", (eid,))
        self.assert_refused(
            "INSERT OR REPLACE INTO usage_ledger(entry_id, kind, mission_id, agent_slug, provider, model, billing_mode,"
            " tokens_in, tokens_out, cost_microusd, cost_confidence, elapsed_seconds, created_at)"
            " VALUES (?, 'reservation', ?, 'a', 'p', 'm', 'api', 0, 1, 0, 'estimated', 1, '2026-12-23T12:00:00.000+00:00')",
            (eid, mid),
        )
        self.assertEqual(self.count("usage_ledger"), 1)
        self.assertEqual(self.count("mission_limits"), 1)
        self.assertEqual(self.count("model_prices"), 1)

    def test_foreign_keys_restrict_deletion_and_unknown_parents(self):
        """Required test 11."""
        self.assert_refused("DELETE FROM missions WHERE mission_id = ?", (self.mission_id,))
        self.assert_refused(
            "INSERT INTO usage_ledger(entry_id, kind, mission_id, agent_slug, provider, model, billing_mode,"
            " tokens_in, tokens_out, cost_microusd, cost_confidence, elapsed_seconds, created_at)"
            " VALUES ('y', 'reservation', 'no-such-mission', 'a', 'p', 'm', 'local', 1, 0, 0, 'measured', 1,"
            " '2026-12-23T12:00:00.000+00:00')"
        )
        self.assertEqual(self.count("usage_ledger"), 1)
        self.assertEqual(self.db.query_one("SELECT COUNT(*) AS c FROM missions")["c"], 1)


if __name__ == "__main__":
    unittest.main()
