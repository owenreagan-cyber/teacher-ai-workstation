"""Audit S2-10: a parent and its child share one mission id, including both having none."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test

from cosd.tasks import TaskError

SQL = """INSERT INTO tasks(id, kind, title, state, created_at, updated_at, schema_version,
             content_fingerprint, mission_id, parent_task_id)
         VALUES (?, 'noop', 't', 'QUEUED', 'x', 'x', 3, 'f', ?, ?)"""


class ParentMissionTests(V3Test):
    def setUp(self):
        super().setUp()
        self.mid = self.make_mission()["mission_id"]
        self.bound = self.make_task(self.mid)
        self.legacy = self.make_task()

    def test_a_legacy_task_cannot_have_a_mission_bound_parent(self):
        with self.assertRaisesRegex(TaskError, "parent task"):
            self.make_task(parent_task_id=self.bound)

    def test_a_mission_task_cannot_have_a_legacy_parent(self):
        with self.assertRaisesRegex(TaskError, "parent task"):
            self.make_task(self.mid, parent_task_id=self.legacy)

    def test_matching_missions_are_allowed(self):
        self.make_task(self.mid, parent_task_id=self.bound)
        self.make_task(parent_task_id=self.legacy)

    def test_the_database_enforces_it_too(self):
        for i, (mission, parent) in enumerate(((None, self.bound), (self.mid, self.legacy))):
            with self.subTest(mission=mission):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "parent"):
                    with self.db.transaction() as conn:
                        conn.execute(SQL, (f"raw-{i}", mission, parent))
        with self.db.transaction() as conn:
            conn.execute(SQL, ("raw-ok", self.mid, self.bound))
            conn.execute(SQL, ("raw-ok-legacy", None, self.legacy))


if __name__ == "__main__":
    unittest.main()
