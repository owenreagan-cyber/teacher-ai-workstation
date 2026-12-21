"""P1-S1 F-06: the runtime monitor reports the real task database and WAL sizes.

Required test 11.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cos.config import load_config
from cosd.monitor import _db_sizes, runtime_snapshot
from cosd.storage import DB_FILENAME, database_path


class MonitorSizeTests(HardeningTest):
    def _db_and_wal(self) -> tuple[Path, Path]:
        db = self.state / "cosd" / DB_FILENAME
        return db, db.with_name(db.name + "-wal")

    def test_db_sizes_report_the_real_database_and_wal_files(self):
        for i in range(8):
            self.new_task("noop", title=f"t{i}")
        db, wal = self._db_and_wal()
        self.assertEqual(db, database_path(self.state))
        self.assertTrue(db.is_file())
        self.assertTrue(wal.is_file(), "the database is in WAL mode, so the -wal file exists while it is open")
        sizes = _db_sizes(self.state)
        self.assertIsNotNone(sizes["tasks_db_bytes"])
        self.assertIsNotNone(sizes["wal_bytes"])
        self.assertEqual(sizes["tasks_db_bytes"], db.stat().st_size)
        self.assertEqual(sizes["wal_bytes"], wal.stat().st_size)
        self.assertGreater(sizes["tasks_db_bytes"] + sizes["wal_bytes"], 0)

    def test_sizes_follow_the_files_as_they_grow(self):
        _, wal = self._db_and_wal()
        before = _db_sizes(self.state)["wal_bytes"]
        for i in range(30):
            self.new_task("noop", title=f"grow-{i}")
        after = _db_sizes(self.state)["wal_bytes"]
        self.assertEqual(after, wal.stat().st_size)
        self.assertGreaterEqual(after, before)

    def test_runtime_snapshot_exposes_them(self):
        self.new_task("noop")
        body = runtime_snapshot(
            registry=self.registry, engine=self.engine, cfg=load_config(), state_base=self.state
        )
        db, wal = self._db_and_wal()
        self.assertEqual(body["storage"]["tasks_db_bytes"], db.stat().st_size)
        self.assertEqual(body["storage"]["wal_bytes"], wal.stat().st_size)

    def test_missing_files_report_none(self):
        empty = self.state / "elsewhere"
        empty.mkdir()
        self.assertEqual(_db_sizes(empty), {"tasks_db_bytes": None, "wal_bytes": None})


if __name__ == "__main__":
    unittest.main()
