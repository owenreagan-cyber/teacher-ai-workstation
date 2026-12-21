"""PR 510 round-2 audit R2-3: the outer sqlite3.Error catch must tell transient from permanent errors.

Only a transient storage error (OperationalError: busy, locked, I/O) is a retriable storage outage.
ProgrammingError, IntegrityError and the other permanent classes are code or schema problems that a
retry cannot fix, so they come back as a non-retriable failure in the existing failure result shape
(ok, status "failed", error, retry_after_at). Neither is ever raised.
"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_storage_errors import StorageErrorTest


class OuterCatchClassificationTests(StorageErrorTest):
    PERMANENT = (
        ("ProgrammingError", sqlite3.ProgrammingError("no such table: nope")),
        ("IntegrityError", sqlite3.IntegrityError("UNIQUE constraint failed")),
        ("DatabaseError", sqlite3.DatabaseError("database disk image is malformed")),
        ("InterfaceError", sqlite3.InterfaceError("bad parameter")),
    )

    def _claimed(self, ran: list):
        self.add_handler("ok", lambda payload, checkpoint: ran.append(1) or {"v": 1})
        tid = self.new_task("ok")
        return tid, self.claim(tid)

    def _execute_with_read_error(self, tid: str, c: dict, error: Exception) -> dict:
        with mock.patch.object(self.db, "query_one", side_effect=error, create=True):
            return self.execute(tid, c)

    def test_permanent_errors_are_a_non_retriable_failure_in_the_existing_shape(self):
        for name, error in self.PERMANENT:
            with self.subTest(error=name):
                ran: list = []
                tid, c = self._claimed(ran)
                out = self._execute_with_read_error(tid, c, error)
                self.assertEqual(
                    out,
                    {
                        "ok": False,
                        "status": "failed",
                        "error": {"error": name, "retriable": False},
                        "retry_after_at": None,
                    },
                )
                self.assertEqual(ran, [], "the handler never ran")

    def test_the_shape_matches_an_ordinary_failed_result(self):
        def boom(payload, checkpoint):
            raise RuntimeError("handler failed")

        self.add_handler("boom", boom, retryable=False, max_attempts=1)
        ordinary = self.engine.execute_task(self.new_task("boom"))
        tid, c = self._claimed([])
        permanent = self._execute_with_read_error(tid, c, sqlite3.ProgrammingError("x"))
        self.assertEqual(set(permanent), set(ordinary))

    def test_permanent_errors_are_not_reported_as_a_storage_outage(self):
        for name, error in self.PERMANENT:
            with self.subTest(error=name):
                tid, c = self._claimed([])
                out = self._execute_with_read_error(tid, c, error)
                self.assertNotEqual(out["status"], "storage_unavailable")
                self.assertNotIn("result_saved", out)
                self.assertIs(out["error"]["retriable"], False)

    def test_a_transient_error_is_still_a_retriable_storage_outage(self):
        tid, c = self._claimed([])
        out = self._execute_with_read_error(tid, c, sqlite3.OperationalError("database is locked"))
        self.assert_unavailable(out, "execute")

    def test_nothing_is_written_and_reconciliation_still_repairs_the_task(self):
        tid, c = self._claimed([])
        self._execute_with_read_error(tid, c, sqlite3.ProgrammingError("no such table: nope"))
        self.assert_left_for_reconciliation(tid, c)
        self.assert_repaired_lazily(tid, c, None)


if __name__ == "__main__":
    unittest.main()
