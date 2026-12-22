"""Audit S2-6: the consumption trigger refuses a consumed_at it cannot safely compare as text."""
from __future__ import annotations

import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v3_integrity import Clock, IntegrityBase, iso

SQL = """INSERT INTO approval_consumptions(approval_id, consumer_type, consumer_id, consumed_by, consumed_at)
         VALUES (?, 'action', 'raw', 'x', ?)"""


class ConsumedAtShapeTests(IntegrityBase):
    def test_unnormalized_consumed_at_is_refused(self):
        clock = Clock()
        repo = self.approvals(clock)
        aid = self.make_packet(repo, clock, expires_at=iso(clock.now + timedelta(seconds=60)))["approval_id"]
        self.approve(repo, aid)
        good = iso(clock.now)
        clock.advance(seconds=120)  # expired: only a lying timestamp could get through
        for bad in (
            "0",
            "",
            good[:19],
            good.replace("+00:00", "Z"),
            good.replace("T", " "),
            good.replace("+00:00", "+05:00"),
            good + "x",
            good + "\x00x",
            good.encode("ascii"),
        ):
            with self.subTest(consumed_at=repr(bad)):
                self.assertDbRefuses(SQL, (aid, bad))
        self.assertEqual(self.count("approval_consumptions"), 0)

    def test_the_repository_shape_is_accepted(self):
        aid = self.make_packet()["approval_id"]
        self.approve(self.approvals(), aid)
        self.ok(self.approvals().consume(aid, consumer_type="action", consumer_id="a", consumed_by="e"))


if __name__ == "__main__":
    unittest.main()
