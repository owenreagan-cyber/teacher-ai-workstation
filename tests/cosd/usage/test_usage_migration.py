"""P1-S3b-1: the usage schema migration (required tests 3, 4, 5, 10)."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[0] / "storage_v3"))
from usage_support import UsageTest  # noqa: E402
from v3_support import V3Test, build_v2_database, row_checksums, schema_definitions, schema_objects, stored_version, table_names  # noqa: E402

from cosd.migrate_usage import USAGE_SCHEMA_KEY, USAGE_SCHEMA_VERSION, USAGE_STEPS, apply_usage  # noqa: E402
from cosd.storage import SCHEMA_VERSION, TaskDatabase, database_path  # noqa: E402

USAGE_OBJECTS = {
    ("table", "mission_limits"), ("table", "model_prices"), ("table", "usage_ledger"),
    ("view", "mission_limits_current"), ("view", "mission_usage_totals"),
}


def usage_key(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = ?", (USAGE_SCHEMA_KEY,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


class NotAppliedOnOpenTests(V3Test):
    """The task database is left exactly as it was until the service layer asks for usage."""

    def test_plain_open_adds_no_usage_object_and_keeps_schema_three(self):
        names = schema_objects(self.db.path)
        self.assertFalse(names & USAGE_OBJECTS)
        self.assertIsNone(usage_key(self.db.path))
        self.assertEqual(stored_version(self.db.path), "3")
        self.assertEqual(SCHEMA_VERSION, 3)

    def test_methods_fail_closed_before_the_schema_exists(self):
        from cosd.usage import UsageRepository

        repo = UsageRepository(self.db)
        mid = self.make_mission()["mission_id"]
        for result in (repo.reserve(mid, "a", "p", "m", "local", 1, 1, 1), repo.get_limits(mid), repo.mission_totals(mid)):
            self.assertFalse(result["ok"])
        self.assertIsNone(usage_key(self.db.path))
        self.assertFalse(schema_objects(self.db.path) & USAGE_OBJECTS)


class ApplyTests(V3Test):
    def test_ensure_creates_every_object_once_and_is_idempotent(self):
        from cosd.usage import ensure_usage_schema

        ensure_usage_schema(self.db)
        names = schema_objects(self.db.path)
        self.assertTrue(USAGE_OBJECTS <= names)
        self.assertEqual(usage_key(self.db.path), str(USAGE_SCHEMA_VERSION))
        defs = schema_definitions(self.db.path)
        ensure_usage_schema(self.db)
        ensure_usage_schema(self.db)
        self.assertEqual(schema_definitions(self.db.path), defs)
        self.assertEqual(stored_version(self.db.path), "3")  # the global version never moved

    def test_existing_task_rows_and_tables_are_untouched(self):
        from cosd.usage import ensure_usage_schema

        self.make_task()
        tables = [t for t in table_names(self.db.path) if t != "schema_meta"]
        before = row_checksums(self.db.path, tables=tables)
        meta_before = {r["key"]: r["value"] for r in self.db.query_all("SELECT key, value FROM schema_meta")}
        objects_before = schema_objects(self.db.path)
        ensure_usage_schema(self.db)
        self.assertEqual(row_checksums(self.db.path, tables=tables), before)
        meta_after = {r["key"]: r["value"] for r in self.db.query_all("SELECT key, value FROM schema_meta")}
        self.assertEqual({k: v for k, v in meta_after.items() if k != USAGE_SCHEMA_KEY}, meta_before)
        self.assertEqual(meta_after[USAGE_SCHEMA_KEY], str(USAGE_SCHEMA_VERSION))
        self.assertEqual(schema_objects(self.db.path) - objects_before, USAGE_OBJECTS | {
            n for n in schema_objects(self.db.path) - objects_before if n[0] in ("index", "trigger")
        })
        self.assertEqual(self.db.integrity_check(), "ok")
        self.assertEqual(self.db.query_all("PRAGMA foreign_key_check"), [])

    def test_a_newer_usage_schema_is_refused_and_not_touched(self):
        from cosd.usage import ensure_usage_schema

        ensure_usage_schema(self.db)
        with self.db.transaction() as conn:
            conn.execute("UPDATE schema_meta SET value = ? WHERE key = ?", (str(USAGE_SCHEMA_VERSION + 1), USAGE_SCHEMA_KEY))
        defs = schema_definitions(self.db.path)
        with self.assertRaises(RuntimeError):
            ensure_usage_schema(self.db)
        self.assertEqual(schema_definitions(self.db.path), defs)
        self.assertEqual(usage_key(self.db.path), str(USAGE_SCHEMA_VERSION + 1))

    def test_every_foreign_key_is_restrict(self):
        from cosd.usage import ensure_usage_schema

        ensure_usage_schema(self.db)
        for table in ("mission_limits", "usage_ledger"):
            for fk in self.db.query_all(f"PRAGMA foreign_key_list({table})"):  # fixed table names
                self.assertIn(fk["on_delete"], ("RESTRICT", "NO ACTION"), (table, fk["from"]))
        self.assertGreaterEqual(len(self.db.query_all("PRAGMA foreign_key_list(usage_ledger)")), 2)

    def test_the_migration_never_uses_executescript(self):
        import ast

        source = Path(sys.modules["cosd.migrate_usage"].__file__).read_text(encoding="utf-8")
        calls = {n.func.attr for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        self.assertNotIn("executescript", calls)
        self.assertIn("BEGIN IMMEDIATE", source)


class FailureTests(V3Test):
    """Required test 4: a failure at any statement leaves the file exactly as it was."""

    def test_a_failure_at_every_step_rolls_everything_back(self):
        names_before = schema_objects(self.db.path)
        defs_before = schema_definitions(self.db.path)
        steps = len(USAGE_STEPS)
        self.assertGreater(steps, 10)
        for fail_at in range(1, steps + 2):  # the last value fails the schema_meta insert
            with self.subTest(fail_at=fail_at):
                conn = sqlite3.connect(str(self.db.path), isolation_level=None)
                counter = {"n": 0}

                def authorizer(action, a, b, c, d, _counter=counter, _fail=fail_at):
                    if action in (sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_CREATE_VIEW, sqlite3.SQLITE_CREATE_INDEX,
                                  sqlite3.SQLITE_CREATE_TRIGGER, sqlite3.SQLITE_INSERT) and b != "sqlite_master" and a != "sqlite_master":
                        if action != sqlite3.SQLITE_INSERT or a == "schema_meta":
                            _counter["n"] += 1
                            if _counter["n"] == _fail:
                                return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                conn.set_authorizer(authorizer)
                try:
                    with self.assertRaises(sqlite3.DatabaseError):
                        apply_usage(conn)
                finally:
                    conn.set_authorizer(None)
                    conn.close()
                self.assertEqual(schema_objects(self.db.path), names_before)
                self.assertEqual(schema_definitions(self.db.path), defs_before)
                self.assertIsNone(usage_key(self.db.path))
        # after all those failures a clean run still works
        conn = sqlite3.connect(str(self.db.path), isolation_level=None)
        try:
            apply_usage(conn)
        finally:
            conn.close()
        self.assertTrue(USAGE_OBJECTS <= schema_objects(self.db.path))


class FromV2Tests(V3Test):
    """A v2 file migrates to v3 on open, then gains the usage tables when asked, keeping every row."""

    def setUp(self):
        from support import CosdStateTest

        CosdStateTest.setUp(self)
        self.path = database_path(self.state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        build_v2_database(self.path)
        self.tables = [t for t in table_names(self.path) if t != "schema_meta"]
        self.before = row_checksums(self.path, tables=self.tables)
        self.db = None

    def tearDown(self):
        if self.db is not None:
            self.db.close()
        super(V3Test, self).tearDown()

    def test_v2_to_v3_to_usage_keeps_every_row(self):
        from cosd.usage import UsageRepository

        self.db = TaskDatabase(path=self.path)
        self.assertEqual(stored_version(self.path), "3")
        self.assertIsNone(usage_key(self.path))
        UsageRepository.open(self.db)
        self.assertEqual(usage_key(self.path), str(USAGE_SCHEMA_VERSION))
        self.assertEqual(row_checksums(self.path, tables=self.tables), self.before)
        self.assertEqual(self.db.integrity_check(), "ok")


class ConcurrentEnsureTests(V3Test):
    def test_two_connections_applying_at_once_end_with_one_schema(self):
        import threading

        results = []
        barrier = threading.Barrier(4)

        def work():
            db = TaskDatabase(path=self.db.path)
            try:
                barrier.wait()
                from cosd.usage import ensure_usage_schema

                ensure_usage_schema(db)
                results.append("ok")
            except Exception as exc:  # noqa: BLE001
                results.append(repr(exc))
            finally:
                db.close()

        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(results, ["ok"] * 4)
        self.assertTrue(USAGE_OBJECTS <= schema_objects(self.db.path))
        self.assertEqual(usage_key(self.db.path), str(USAGE_SCHEMA_VERSION))


if __name__ == "__main__":
    unittest.main()
