"""Independent audit of PR 512, round 2 (A-3 to A-6 of the batch on storage, reviews and missions).

A-3: an existing file with no stored schema version is still backed up before it is migrated.
A-4: review events record both states and a non-empty actor.
A-5: a finding can only be resolved by a task of its own mission.
A-6: the mission event list is paged and clamped like every other list.
"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test, stored_version

from cosd.storage import TaskDatabase, database_path


class UnversionedFileBackupTests(V3Test):
    """A-3. Built by hand: a file the old code would have migrated in place with no backup."""

    def setUp(self):
        from support import CosdStateTest

        CosdStateTest.setUp(self)
        self.path = database_path(self.state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = None

    def tearDown(self):
        from support import CosdStateTest

        if self.db is not None:
            self.db.close()
        CosdStateTest.tearDown(self)

    def backups(self) -> list[Path]:
        return sorted(self.path.parent.glob("tasks.sqlite3.pre-v3.*"))

    def build(self, sql: str) -> None:
        conn = sqlite3.connect(self.path)
        try:
            conn.executescript(sql)
            conn.commit()
        finally:
            conn.close()

    def migrate_and_check(self, marker_table: str) -> None:
        self.db = TaskDatabase(self.state)
        self.assertEqual(stored_version(self.path), "3")
        found = self.backups()
        self.assertEqual(len(found), 1, "an existing file must be backed up before its first migration")
        copy = sqlite3.connect(found[0])
        try:
            names = {r[0] for r in copy.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            copy.close()
        self.assertIn(marker_table, names, "the backup holds the file as it was before migration")
        self.assertNotIn("projects", names, "the backup is from before any v3 table existed")

    def test_schema_meta_without_a_version_row_is_backed_up(self):
        self.build("CREATE TABLE schema_meta(key TEXT PRIMARY KEY, value TEXT); CREATE TABLE marker_one(x);")
        self.migrate_and_check("marker_one")

    def test_a_non_empty_file_with_no_schema_meta_is_backed_up(self):
        self.build("CREATE TABLE marker_two(x); INSERT INTO marker_two VALUES (1);")
        self.migrate_and_check("marker_two")

    def test_a_brand_new_file_needs_no_backup(self):
        self.db = TaskDatabase(self.state)
        self.assertEqual(self.backups(), [])


class ReviewFixture(V3Test):
    def setUp(self):
        super().setUp()
        self.mid = self.make_mission()["mission_id"]
        self.impl = self.make_agent("impl", role="implementer", family="Claude")
        self.rev = self.make_agent("rev", role="reviewer", family="DeepSeek")
        self.task = self.make_task(self.mid, agent_id=self.impl)

    def review(self) -> str:
        return self.ok(self.reviews.create_review(self.mid, self.task, self.rev))["review"]["review_id"]

    def events(self, mission_id: str | None = None) -> list[dict]:
        return self.ok(self.missions.list_mission_events(mission_id or self.mid, limit=100))["events"]

    def of_type(self, event_type: str) -> dict:
        found = [e for e in self.events() if e["event_type"] == event_type]
        self.assertEqual(len(found), 1, (event_type, found))
        return found[0]


class ReviewEventTests(ReviewFixture):
    """A-4."""

    def test_start_and_decide_record_both_states_and_the_reviewer(self):
        review_id = self.review()
        self.ok(self.reviews.start_review(review_id))
        self.ok(self.reviews.decide_review(review_id, "ACCEPTED", "fine"))
        started, decided = self.of_type("review_started"), self.of_type("review_decided")
        self.assertEqual((started["previous_state"], started["new_state"]), ("PENDING", "IN_PROGRESS"))
        self.assertEqual((decided["previous_state"], decided["new_state"]), ("IN_PROGRESS", "ACCEPTED"))
        self.assertEqual((started["actor"], decided["actor"]), (self.rev, self.rev))

    def test_a_cancel_is_attributed_to_the_system_not_to_nobody(self):
        review_id = self.review()
        self.ok(self.reviews.cancel_review(review_id))
        cancelled = self.of_type("review_cancelled")
        self.assertEqual((cancelled["previous_state"], cancelled["new_state"]), ("PENDING", "CANCELLED"))
        self.assertEqual(cancelled["actor"], "system")

    def test_findings_record_the_reviewer_and_the_resolver(self):
        review_id = self.review()
        self.ok(self.reviews.start_review(review_id))
        finding = self.ok(self.reviews.add_finding(review_id, "minor", "title"))["finding"]["finding_id"]
        self.ok(self.reviews.resolve_finding(finding, "resolved", "owen"))
        self.assertEqual(self.of_type("finding_added")["actor"], self.rev)
        self.assertEqual(self.of_type("finding_resolved")["actor"], "owen")

    def test_no_review_event_has_an_empty_actor(self):
        review_id = self.review()
        self.ok(self.reviews.start_review(review_id))
        self.ok(self.reviews.add_finding(review_id, "info", "t"))
        self.ok(self.reviews.decide_review(review_id, "CHANGES_REQUESTED"))
        other = self.review()
        self.ok(self.reviews.cancel_review(other))
        review_events = [e for e in self.events() if e["event_type"].startswith(("review_", "finding_"))]
        self.assertGreaterEqual(len(review_events), 6)
        self.assertTrue(all(e["actor"] for e in review_events), review_events)


class ResolutionTaskTests(ReviewFixture):
    """A-5."""

    def setUp(self):
        super().setUp()
        self.review_id = self.review()
        self.ok(self.reviews.start_review(self.review_id))
        self.finding = self.ok(self.reviews.add_finding(self.review_id, "minor", "t"))["finding"]["finding_id"]

    def status(self) -> str:
        return self.ok(self.reviews.get_review(self.review_id))["review"]["findings"][0]["status"]

    def test_a_task_of_another_mission_is_refused_and_nothing_changes(self):
        other_mission = self.make_mission()["mission_id"]
        foreign = self.make_task(other_mission)
        before = len(self.events())
        self.refused(self.reviews.resolve_finding(self.finding, "resolved", "owen", resolution_task_id=foreign),
                     "task_not_in_mission")
        self.assertEqual(self.status(), "open")
        self.assertEqual(len(self.events()), before)

    def test_a_task_with_no_mission_is_refused(self):
        legacy = self.make_task()
        self.refused(self.reviews.resolve_finding(self.finding, "resolved", "owen", resolution_task_id=legacy),
                     "task_not_in_mission")
        self.assertEqual(self.status(), "open")

    def test_a_task_of_the_same_mission_is_accepted(self):
        own = self.make_task(self.mid)
        result = self.ok(self.reviews.resolve_finding(self.finding, "resolved", "owen", resolution_task_id=own))
        self.assertEqual(result["finding"]["resolution_task_id"], own)

    def test_an_unknown_task_still_says_not_found(self):
        self.refused(self.reviews.resolve_finding(self.finding, "resolved", "owen", resolution_task_id="f" * 32),
                     "task_not_found")


class EventPagingTests(ReviewFixture):
    """A-6."""

    def setUp(self):
        super().setUp()
        self.review_id = self.review()
        self.ok(self.reviews.start_review(self.review_id))
        for i in range(130):
            self.ok(self.reviews.add_finding(self.review_id, "info", f"finding {i}"))

    def test_the_default_window_is_bounded_and_reports_the_total(self):
        result = self.ok(self.missions.list_mission_events(self.mid))
        self.assertEqual(len(result["events"]), 50)
        self.assertEqual((result["limit"], result["offset"]), (50, 0))
        self.assertGreaterEqual(result["total"], 132)

    def test_an_oversized_limit_is_clamped_to_the_list_maximum(self):
        result = self.ok(self.missions.list_mission_events(self.mid, limit=100_000))
        self.assertEqual((len(result["events"]), result["limit"]), (100, 100))

    def test_windows_tile_the_history_in_order_without_gaps_or_overlap(self):
        seen: list[int] = []
        total = self.ok(self.missions.list_mission_events(self.mid, limit=1))["total"]
        for offset in range(0, total + 40, 40):  # a fixed number of windows: a broken limit must fail, not hang
            chunk = self.ok(self.missions.list_mission_events(self.mid, limit=40, offset=offset))
            self.assertLessEqual(len(chunk["events"]), 40)
            seen += [e["id"] for e in chunk["events"]]
        self.assertEqual(seen, sorted(set(seen)))
        self.assertEqual(len(seen), total)

    def test_bad_window_values_are_refused(self):
        self.refused(self.missions.list_mission_events(self.mid, limit="5"), "invalid_field")
        self.refused(self.missions.list_mission_events(self.mid, offset=True), "invalid_field")

    def test_an_unknown_mission_is_still_not_found(self):
        self.refused(self.missions.list_mission_events("f" * 32), "mission_not_found")


if __name__ == "__main__":
    unittest.main()
