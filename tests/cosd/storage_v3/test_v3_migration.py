"""P1-S2 schema v3: the migration (required tests 1-5).

The v2 databases here are built by v3_support.build_v2_database from the frozen v1/v2 DDL, never by
the code under test. Failure injection uses SQLite's authorizer, so it does not depend on how the
migration is written: a migration that is not one transaction cannot pass test 4.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import (
    V3_TABLES,
    V3_TASK_COLUMNS,
    V3Test,
    build_v2_database,
    row_checksums,
    V2_BASELINE_SQL,
    schema_definitions,
    schema_objects,
    stored_version,
    table_names,
    task_columns,
)

from cosd import storage
from cosd.storage import SCHEMA_VERSION, TaskDatabase, database_path

EXPECTED_INDEXES = {
    "idx_tasks_mission_key",
    "idx_tasks_mission",
    "idx_tasks_agent",
    "idx_missions_state_priority",
    "idx_missions_project",
    "idx_dependencies_depends_on",
    "idx_approval_packets_subject",
    "idx_approval_packets_expiry",
    "idx_approval_events_approval",
    "idx_reviews_mission",
    "idx_reviews_subject",
    "idx_reviews_state",
    "idx_findings_review",
    "idx_findings_status",
    "idx_mission_events_mission",
    "idx_task_evidence_task",
}
EXPECTED_TRIGGERS = {
    "trg_task_events_no_update",
    "trg_task_events_no_delete",
    "trg_task_events_no_replace",
    "trg_mission_events_no_update",
    "trg_mission_events_no_delete",
    "trg_mission_events_no_replace",
    "trg_approval_packets_no_update",
    "trg_approval_packets_no_delete",
    "trg_approval_packets_no_replace",
    "trg_approval_events_no_update",
    "trg_approval_events_no_delete",
    "trg_approval_events_no_replace",
    "trg_approval_events_transition",
    "trg_approval_consumptions_no_update",
    "trg_approval_consumptions_no_delete",
    "trg_approval_consumptions_requires_approved",
    "trg_missions_insert_draft",
    "trg_missions_no_delete",
    "trg_missions_guard",
    "trg_missions_state_move",
    "trg_missions_complete_requires_evaluation",
    "trg_tasks_mission_fields_immutable",
    "trg_tasks_mission_task_limit",
    "trg_dependencies_same_mission",
    "trg_dependencies_acyclic",
    "trg_reviews_no_delete",
    "trg_reviews_no_replace",
    "trg_reviews_family_separation",
    "trg_reviews_guard",
    "trg_findings_no_delete",
    "trg_findings_no_replace",
    "trg_findings_guard",
    "trg_task_evidence_no_update",
    "trg_task_evidence_no_delete",
    "trg_task_evidence_no_replace",
}
EXPECTED_VIEWS = {"approval_status"}


def _v3_objects() -> set[tuple[str, str]]:
    return (
        {("table", t) for t in V3_TABLES}
        | {("index", i) for i in EXPECTED_INDEXES}
        | {("trigger", t) for t in EXPECTED_TRIGGERS}
        | {("view", v) for v in EXPECTED_VIEWS}
    )


class FreshDatabaseTests(V3Test):
    """1. A fresh database reaches v3 with every table, index, trigger and view."""

    def test_schema_version_constant_is_three(self):
        self.assertEqual(SCHEMA_VERSION, 3)

    def test_fresh_db_has_every_object_and_nothing_stray(self):
        path = self.db.path
        self.assertEqual(stored_version(path), "3")
        names = schema_objects(path)
        self.assertTrue(_v3_objects() <= names, sorted(_v3_objects() - names))
        v2_objects = {
            ("table", n)
            for n in (
                "schema_meta",
                "tasks",
                "task_events",
                "task_metadata",
                "execution_attempts",
                "worker_leases",
                "execution_checkpoints",
            )
        }
        v2_indexes = {
            ("index", n)
            for n in (
                "idx_tasks_state",
                "idx_tasks_created_at",
                "idx_tasks_updated_at",
                "idx_tasks_kind",
                "idx_task_events_task_id",
                "idx_task_events_created_at",
                "idx_attempts_task_id",
                "idx_attempts_state",
                "idx_leases_expires",
                "idx_checkpoints_task",
            )
        }
        stray = names - v2_objects - v2_indexes - _v3_objects()
        self.assertEqual(stray, set(), "objects that are neither v1, v2 nor v3")

    def test_tasks_gained_the_v3_columns_with_safe_defaults(self):
        cols = task_columns(self.db.path)
        for col in V3_TASK_COLUMNS:
            self.assertIn(col, cols)
        self.assertNotIn("cancel_requested", cols, "owner decision 4: no cancel_requested")
        self.assertNotIn("cancel_requested_at", cols)
        task, _ = self.registry.create_task(kind="noop", title="legacy")
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task["id"],))
        self.assertIsNone(row["mission_id"])
        self.assertIsNone(row["agent_id"])
        self.assertEqual(row["role"], "general")
        self.assertIsNone(row["task_key"])
        self.assertEqual(row["contract_json"], "{}")
        self.assertIsNone(row["contract_hash"])
        self.assertIsNone(row["parent_task_id"])
        self.assertIsNone(row["due_at"])

    def test_integrity_and_foreign_keys_clean(self):
        self.assertEqual(self.db.integrity_check(), "ok")
        self.assertEqual(self.db.query_all("PRAGMA foreign_key_check"), [])

    def test_no_pause_state_and_no_cancel_columns(self):
        sql = self.db.query_one("SELECT sql FROM sqlite_master WHERE name = 'missions'")["sql"]
        self.assertNotIn("PAUSED", sql)
        self.assertNotIn("cancel_requested", sql)

    def test_every_new_foreign_key_is_restrict(self):
        """Owner decision 5: no SET NULL and no CASCADE on any v3 foreign key."""
        offenders = []
        for table in V3_TABLES:
            for fk in self.db.query_all(f"PRAGMA foreign_key_list({table})"):  # fixed table names
                if fk["on_delete"] not in ("RESTRICT", "NO ACTION"):
                    offenders.append((table, fk["from"], fk["on_delete"]))
        for fk in self.db.query_all("PRAGMA foreign_key_list(tasks)"):
            if fk["from"] in ("mission_id", "agent_id", "parent_task_id"):
                if fk["on_delete"] not in ("RESTRICT", "NO ACTION"):
                    offenders.append(("tasks", fk["from"], fk["on_delete"]))
        self.assertEqual(offenders, [])


class V2FixtureMigrationTests(V3Test):
    def setUp(self):
        # no TaskRegistry yet: the file must still be a v2 database
        from support import CosdStateTest

        CosdStateTest.setUp(self)
        self.path = database_path(self.state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        build_v2_database(self.path)
        self.tables = table_names(self.path)
        self.before = row_checksums(self.path, tables=self.tables)
        self.objects_before = schema_objects(self.path)
        self.db = None

    def tearDown(self):
        if self.db is not None:
            self.db.close()
        from support import CosdStateTest

        CosdStateTest.tearDown(self)

    def open(self) -> TaskDatabase:
        self.db = TaskDatabase(self.state)
        return self.db

    def test_the_frozen_baseline_file_is_unchanged(self):
        digest = hashlib.sha256(V2_BASELINE_SQL.read_bytes()).hexdigest()
        self.assertEqual(
            digest,
            "ededd72d112462933e53f3b4345dff5a373988b513a26c38ddd4e26b5b04fca7",
            "v2_baseline.sql is a frozen dump of commit 2c6dc7b; it must not be edited or regenerated from this branch",
        )

    def test_the_fixture_has_exactly_the_frozen_v2_shape(self):
        defs = schema_definitions(self.path)
        self.assertEqual(sum(1 for kind, _ in defs if kind in ("table", "index", "trigger", "view")), 36)
        for table in ("tasks", "task_events", "execution_attempts", "worker_leases", "execution_checkpoints", "devices"):
            self.assertIn(("table", table), defs, table)
        tasks_cols = [c[1] for c in json.loads(defs[("columns", "tasks")])]
        self.assertIn("retry_after_at", tasks_cols)
        self.assertTrue(set(V3_TASK_COLUMNS).isdisjoint(tasks_cols), "no v3 column may exist in the v2 fixture")
        self.assertTrue(set(V3_TABLES).isdisjoint({n for k, n in defs if k == "table"}))

    def test_fixture_is_really_v2(self):
        self.assertEqual(stored_version(self.path), "2")
        self.assertIn("devices", self.tables)
        self.assertIn("execution_checkpoints", self.tables)
        self.assertTrue(set(V3_TABLES).isdisjoint(self.tables))

    def test_2_rows_are_byte_identical_after_migration(self):
        self.open()
        self.db.close()
        self.db = None
        after = row_checksums(self.path, tables=self.tables)
        self.assertEqual(after, self.before)
        self.assertEqual(stored_version(self.path), "3")

    def test_2_device_schema_key_untouched(self):
        self.open()
        row = self.db.query_one("SELECT value FROM schema_meta WHERE key = 'device_schema_version'")
        self.assertEqual(row["value"], "2")

    def test_2_old_tasks_keep_legacy_defaults(self):
        db = self.open()
        rows = db.query_all("SELECT * FROM tasks")
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertIsNone(row["mission_id"])
            self.assertEqual(row["role"], "general")
            self.assertEqual(row["contract_json"], "{}")

    def test_2_legacy_tasks_still_work_through_the_registry(self):
        from cosd.tasks import TaskRegistry

        self.db = None
        registry = TaskRegistry.open(self.state)
        self.addCleanup(registry.db.close)
        tid = f"{0:032x}"
        self.assertEqual(registry.get_task(tid)["state"], "QUEUED")
        registry.cancel_task(tid)
        self.assertEqual(registry.get_task(tid)["state"], "CANCELLED")

    def test_3_reopen_is_a_noop(self):
        self.open()
        self.db.close()
        first_objects = schema_objects(self.path)
        first_sums = row_checksums(self.path, tables=self.tables)
        backups_before = sorted(self.path.parent.glob("tasks.sqlite3.pre-v3.*"))
        self.assertEqual(len(backups_before), 1)
        for _ in range(2):
            TaskDatabase(self.state).close()
        self.db = None
        self.assertEqual(schema_objects(self.path), first_objects)
        self.assertEqual(row_checksums(self.path, tables=self.tables), first_sums)
        self.assertEqual(stored_version(self.path), "3")
        self.assertEqual(sorted(self.path.parent.glob("tasks.sqlite3.pre-v3.*")), backups_before)

    def test_3_schema_version_4_is_refused(self):
        self.open()
        self.db.close()
        self.db = None
        raw = sqlite3.connect(str(self.path))
        raw.execute("UPDATE schema_meta SET value = '4' WHERE key = 'schema_version'")
        raw.commit()
        raw.close()
        with self.assertRaisesRegex(RuntimeError, "newer than cosd"):
            TaskDatabase(self.state)
        self.assertEqual(stored_version(self.path), "4", "a refused open changes nothing")

    def test_v2_code_refuses_v3(self):
        """The v2 rule that makes the v3 file safe from an old binary: a newer schema is refused."""
        self.open()
        self.db.close()
        self.db = None
        with mock.patch.object(storage, "SCHEMA_VERSION", 2):
            with self.assertRaisesRegex(RuntimeError, "newer than cosd"):
                TaskDatabase(self.state)


class _Authorizer:
    """Deny the nth v3 statement (or the COMMIT) so the migration is cut off at that point.

    A counting run (fail_at=None) tells how many mutating actions the migration has: new objects,
    ALTER TABLE on any table, INSERT, UPDATE and DELETE on any user table, every DROP, and COMMIT.
    Only objects that a v2 database does not already have are counted for CREATE, so IF NOT EXISTS
    re-runs of v1/v2 DDL are ignored. Nothing mutating goes uncounted, so "after every statement"
    means every one.
    """

    CREATE_INDEX, CREATE_TABLE, CREATE_TRIGGER, CREATE_VIEW = 1, 2, 7, 8
    DELETE, DROP_INDEX, DROP_TABLE, DROP_TRIGGER, DROP_VIEW, INSERT = 9, 10, 11, 13, 15, 18
    UPDATE, TRANSITION, ALTER_TABLE = 23, 22, 26
    DROPS = (DROP_INDEX, DROP_TABLE, DROP_TRIGGER, DROP_VIEW)

    def __init__(self, existing: set[str], fail_at: int | None):
        self.existing = existing
        self.fail_at = fail_at
        self.seen = 0
        self.denied = False

    def __call__(self, action, arg1, arg2, dbname, source):
        counted = False
        if action in (self.CREATE_INDEX, self.CREATE_TABLE, self.CREATE_TRIGGER, self.CREATE_VIEW):
            counted = arg1 not in self.existing
        elif action == self.ALTER_TABLE:
            counted = True  # any table, not only tasks
        elif action in (self.INSERT, self.DELETE, self.UPDATE) or action in self.DROPS:
            counted = not (arg1 or "").startswith("sqlite_")  # every write to a user table counts
        elif action == self.TRANSITION and arg1 == "COMMIT":
            counted = True
        if counted:
            index = self.seen
            self.seen += 1
            if self.fail_at is not None and index == self.fail_at:
                self.denied = True
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK


class FailureInjectionTests(V3Test):
    """4. A failure after any statement of the v3 migration leaves a clean v2."""

    def setUp(self):
        from support import CosdStateTest

        CosdStateTest.setUp(self)
        self.pristine = Path(self._tmp.name) / "pristine.sqlite3"
        build_v2_database(self.pristine)
        self.existing = {name for _, name in schema_objects(self.pristine)}
        self.tables = table_names(self.pristine)
        self.objects_before = schema_objects(self.pristine)
        self.defs_before = schema_definitions(self.pristine)
        self.sums_before = row_checksums(self.pristine, tables=self.tables)
        self.columns_before = task_columns(self.pristine)

    def tearDown(self):
        from support import CosdStateTest

        CosdStateTest.tearDown(self)

    def _attempt(self, fail_at: int | None) -> tuple[_Authorizer, Path, Exception | None]:
        work = Path(self._tmp.name) / f"run-{fail_at}"
        work.mkdir()
        path = work / "tasks.sqlite3"
        shutil.copy2(self.pristine, path)
        auth = _Authorizer(self.existing, fail_at)
        real_connect = TaskDatabase._connect

        def connect(db):
            conn = real_connect(db)
            conn.set_authorizer(auth)
            return conn

        error: Exception | None = None
        with mock.patch.object(TaskDatabase, "_connect", connect):
            try:
                TaskDatabase(path=path).close()
            except Exception as exc:  # noqa: BLE001 - the point of the test
                error = exc
        return auth, path, error

    def test_cutting_the_migration_off_after_every_statement_leaves_clean_v2(self):
        counting, counted_path, error = self._attempt(None)
        self.assertIsNone(error)
        total = counting.seen
        self.assertGreater(total, 60, "the migration should be dozens of mutating actions")
        self.assertEqual(stored_version(counted_path), "3")
        for cut in range(total):
            with self.subTest(statements_completed=cut):
                auth, path, error = self._attempt(cut)
                self.assertTrue(auth.denied, "the injection point was reached")
                self.assertIsNotNone(error, "an interrupted migration must not look successful")
                self.assertEqual(stored_version(path), "2")
                self.assertEqual(schema_objects(path), self.objects_before, "no stray tables, indexes or triggers")
                self.assertEqual(schema_definitions(path), self.defs_before, "no object was altered, even keeping its name")
                self.assertEqual(task_columns(path), self.columns_before)
                self.assertEqual(row_checksums(path, tables=self.tables), self.sums_before)
                conn = sqlite3.connect(str(path))
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                conn.close()

    def test_a_failed_migration_can_be_retried_to_completion(self):
        counting, _, _ = self._attempt(None)
        cut = counting.seen // 2  # the middle of the migration, whatever its length is today
        auth, path, error = self._attempt(cut)
        self.assertTrue(auth.denied)
        self.assertIsNotNone(error)
        # The failed attempt already left its backup. Every backup gets its own name, so an immediate
        # retry (a restart inside the same second) goes through.
        TaskDatabase(path=path).close()
        self.assertEqual(stored_version(path), "3")
        self.assertEqual(len(list(path.parent.glob("tasks.sqlite3.pre-v3.*"))), 2)
        self.assertTrue(_v3_objects() <= schema_objects(path))
        self.assertEqual(row_checksums(path, tables=self.tables), self.sums_before)


    def test_a_successful_migration_changes_no_existing_object_except_tasks(self):
        _, path, error = self._attempt(None)
        self.assertIsNone(error)
        after = schema_definitions(path)
        changed = sorted(key for key, sql in self.defs_before.items() if after.get(key) != sql)
        self.assertEqual(
            [k for k in changed if k not in (("table", "tasks"), ("columns", "tasks"))],
            [],
            "a v2 trigger, view, index or table was replaced or altered by the migration",
        )


class BackupTests(V3Test):
    """5. A failed backup blocks the migration; a successful one is a complete, readable copy."""

    def setUp(self):
        from support import CosdStateTest

        CosdStateTest.setUp(self)
        self.path = database_path(self.state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        build_v2_database(self.path)
        self.tables = table_names(self.path)
        self.sums = row_checksums(self.path, tables=self.tables)
        self.objects = schema_objects(self.path)

    def tearDown(self):
        from support import CosdStateTest

        CosdStateTest.tearDown(self)

    def _assert_still_v2(self):
        self.assertEqual(stored_version(self.path), "2")
        self.assertEqual(schema_objects(self.path), self.objects)
        self.assertEqual(row_checksums(self.path, tables=self.tables), self.sums)

    def test_backup_that_cannot_be_written_blocks_the_migration(self):
        stamp = "20260101T000000Z"
        blocker = Path(f"{self.path}.pre-v3.{stamp}")
        blocker.mkdir()  # sqlite cannot open a directory as the backup file
        with mock.patch.object(storage, "_backup_stamp", lambda: stamp):
            with self.assertRaisesRegex(RuntimeError, "backup"):
                TaskDatabase(self.state)
        self._assert_still_v2()
        self.assertTrue(blocker.is_dir())

    def test_an_existing_backup_is_never_overwritten(self):
        stamp = "20260101T000000Z"
        existing = Path(f"{self.path}.pre-v3.{stamp}")
        existing.write_bytes(b"precious")
        with mock.patch.object(storage, "_backup_stamp", lambda: stamp):
            with self.assertRaisesRegex(RuntimeError, "backup"):
                TaskDatabase(self.state)
        self.assertEqual(existing.read_bytes(), b"precious")
        self._assert_still_v2()

    def test_losing_the_backup_race_to_a_migrating_process_is_not_an_error(self):
        """Two processes open the same v2 file in the same second: the loser must not refuse to start."""
        from cosd.migrate_v3 import apply_v3

        def other_process_wins(src, dest):
            raw = sqlite3.connect(str(self.path), isolation_level=None)
            try:
                apply_v3(raw)
            finally:
                raw.close()
            raise FileExistsError("the other process wrote the backup first")

        with mock.patch.object(storage, "_write_backup", side_effect=other_process_wins):
            TaskDatabase(self.state).close()
        self.assertEqual(stored_version(self.path), "3")
        self.assertTrue(_v3_objects() <= schema_objects(self.path))

    def test_a_name_collision_with_a_competitor_that_died_after_its_own_backup_still_migrates(self):
        """The competitor wrote a backup and crashed before migrating: the loser must not return
        success on a v2 database. It takes a fresh backup name, makes its own backup, and migrates."""
        real = storage._write_backup
        calls: list[Path] = []

        def collide_once(src, dest):
            calls.append(dest)
            if len(calls) == 1:
                raise FileExistsError("a crashed process already took this name")
            real(src, dest)

        with mock.patch.object(storage, "_write_backup", side_effect=collide_once):
            TaskDatabase(self.state).close()
        self.assertEqual(len(calls), 2, "the loser must retry with a new name, not give up")
        self.assertNotEqual(calls[0], calls[1])
        self.assertEqual(stored_version(self.path), "3", "the loser migrated the database itself")
        self.assertTrue(_v3_objects() <= schema_objects(self.path))
        backups = sorted(self.path.parent.glob("tasks.sqlite3.pre-v3.*"))
        self.assertEqual(len(backups), 1, "the loser's own backup exists")
        self.assertEqual(stored_version(backups[0]), "2", "and it is a pre-migration copy")
        self.assertEqual(row_checksums(backups[0], tables=self.tables), self.sums)

    def test_a_copy_taken_after_another_process_migrated_is_discarded_and_startup_succeeds(self):
        """The winner finished migrating before the loser's copy ran: that copy is v3, so it is not a
        pre-v3 backup and is removed; the loser starts without redoing or breaking anything."""
        from cosd.migrate_v3 import apply_v3

        real = storage._write_backup

        def winner_migrates_then_loser_copies(src, dest):
            raw = sqlite3.connect(str(self.path), isolation_level=None)
            try:
                apply_v3(raw)
            finally:
                raw.close()
            real(src, dest)  # a genuine copy, taken from a database that is already v3

        with mock.patch.object(storage, "_write_backup", side_effect=winner_migrates_then_loser_copies):
            TaskDatabase(self.state).close()
        self.assertEqual(stored_version(self.path), "3")
        self.assertTrue(_v3_objects() <= schema_objects(self.path))
        self.assertEqual(list(self.path.parent.glob("tasks.sqlite3.pre-v3.*")), [], "a v3 copy is not a pre-v3 backup")
        self.assertEqual(row_checksums(self.path, tables=self.tables), self.sums, "v2 rows are untouched")

    def test_backup_failure_inside_the_copy_blocks_the_migration(self):
        with mock.patch.object(storage, "_write_backup", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "backup"):
                TaskDatabase(self.state)
        self._assert_still_v2()
        self.assertEqual(list(self.path.parent.glob("tasks.sqlite3.pre-v3.*")), [])

    def test_successful_backup_is_a_readable_complete_copy(self):
        TaskDatabase(self.state).close()
        backups = sorted(self.path.parent.glob("tasks.sqlite3.pre-v3.*"))
        self.assertEqual(len(backups), 1)
        backup = backups[0]
        self.assertRegex(backup.name, r"^tasks\.sqlite3\.pre-v3\.\d{8}T\d{12}Z\.\d+\.[0-9a-f]{4}$")
        self.assertEqual(oct(backup.stat().st_mode & 0o777), oct(0o600))
        conn = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 6)
        finally:
            conn.close()
        self.assertEqual(stored_version(backup), "2")
        self.assertEqual(schema_objects(backup), self.objects)
        self.assertEqual(row_checksums(backup, tables=self.tables), self.sums)

    def test_backup_is_written_before_any_change(self):
        """The copy is a v2 file even though the live file ends up v3."""
        TaskDatabase(self.state).close()
        self.assertEqual(stored_version(self.path), "3")
        (backup,) = self.path.parent.glob("tasks.sqlite3.pre-v3.*")
        self.assertEqual(stored_version(backup), "2")

    def test_fresh_database_makes_no_backup(self):
        fresh = Path(self._tmp.name) / "fresh" / "cosd"
        fresh.mkdir(parents=True)
        TaskDatabase(path=fresh / "tasks.sqlite3").close()
        self.assertEqual(list(fresh.glob("*.pre-v3.*")), [])

    def test_a_v3_database_makes_no_backup(self):
        TaskDatabase(self.state).close()
        (first,) = self.path.parent.glob("tasks.sqlite3.pre-v3.*")
        first.unlink()
        TaskDatabase(self.state).close()
        self.assertEqual(list(self.path.parent.glob("tasks.sqlite3.pre-v3.*")), [])

    def test_tests_never_touch_the_real_state_dir(self):
        self.assertIn("cosd-test-", str(self.state))
        self.assertEqual(self.path.parent.parent, self.state)


if __name__ == "__main__":
    unittest.main()
