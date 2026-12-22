"""Audit S2-3: two starts, or a retry, inside one second must not collide on the backup name."""
from __future__ import annotations

import sqlite3
import sys
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test, build_v2_database, stored_version

from cosd import storage
from cosd.storage import TaskDatabase, database_path

NAME = r"^tasks\.sqlite3\.pre-v3\.\d{8}T\d{12}Z\.\d+\.[0-9a-f]{4}$"


class FrozenClock(datetime):
    """Every call returns the same instant, so two backups really are in the same second."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 3, 4, 5, 6, 7, 123456, tzinfo=timezone.utc)


class BackupNameTests(V3Test):
    def setUp(self):
        from support import CosdStateTest

        CosdStateTest.setUp(self)
        self.path = database_path(self.state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        build_v2_database(self.path)
        clock = mock.patch.object(storage, "datetime", FrozenClock)
        clock.start()
        self.addCleanup(clock.stop)

    def tearDown(self):
        from support import CosdStateTest

        CosdStateTest.tearDown(self)

    def backups(self) -> list[Path]:
        return sorted(self.path.parent.glob("tasks.sqlite3.pre-v3.*"))

    def assert_all_backups_are_v2(self):
        for backup in self.backups():
            self.assertRegex(backup.name, NAME)
            self.assertEqual(stored_version(backup), "2")
            conn = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
            try:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 6)
            finally:
                conn.close()

    def test_second_starter_in_the_same_second_opens_cleanly(self):
        real = storage._write_backup
        a_wrote, b_done = threading.Event(), threading.Event()
        errors: list[BaseException] = []

        def write_backup(src, dest):
            real(src, dest)
            if threading.current_thread().name == "A":  # A pauses between its backup and its migration
                a_wrote.set()
                b_done.wait(20)

        def start():
            try:
                TaskDatabase(path=self.path).close()
            except BaseException as exc:  # noqa: BLE001 - reported on the main thread
                errors.append(exc)
            finally:
                if threading.current_thread().name == "B":
                    b_done.set()

        with mock.patch.object(storage, "_write_backup", write_backup):
            a = threading.Thread(target=start, name="A")
            a.start()
            self.assertTrue(a_wrote.wait(20))
            b = threading.Thread(target=start, name="B")
            b.start()
            b.join(30)
            a.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(stored_version(self.path), "3")
        self.assertEqual(len(self.backups()), 2)
        self.assert_all_backups_are_v2()

    def test_a_failed_migration_retried_in_the_same_second_succeeds(self):
        with mock.patch.object(storage, "apply_v3", side_effect=sqlite3.OperationalError("boom")):
            with self.assertRaises(sqlite3.OperationalError):
                TaskDatabase(path=self.path)
        TaskDatabase(path=self.path).close()
        self.assertEqual(stored_version(self.path), "3")
        self.assertEqual(len(self.backups()), 2)
        self.assert_all_backups_are_v2()

    def test_a_name_collision_gets_a_new_name_and_overwrites_nothing(self):
        taken = self.path.parent / "tasks.sqlite3.pre-v3.20260304T050607123456Z.{}.aaaa".format(__import__("os").getpid())
        taken.write_bytes(b"precious")
        with mock.patch.object(storage.secrets, "token_hex", side_effect=["aaaa", "bbbb"]):
            TaskDatabase(path=self.path).close()
        self.assertEqual(taken.read_bytes(), b"precious")
        (new,) = [p for p in self.backups() if p != taken]
        self.assertTrue(new.name.endswith(".bbbb"), new.name)
        self.assertEqual(stored_version(new), "2")

    def test_a_copy_taken_after_another_process_migrated_is_not_kept(self):
        from cosd.migrate_v3 import apply_v3

        real = storage._write_backup

        def other_process_migrates_first(src, dest):
            raw = sqlite3.connect(str(self.path), isolation_level=None)
            try:
                apply_v3(raw)
            finally:
                raw.close()
            real(src, dest)

        with mock.patch.object(storage, "_write_backup", other_process_migrates_first):
            TaskDatabase(path=self.path).close()
        self.assertEqual(stored_version(self.path), "3")
        self.assertEqual(self.backups(), [], "a v3 file must never be left under a pre-v3 name")


if __name__ == "__main__":
    unittest.main()
