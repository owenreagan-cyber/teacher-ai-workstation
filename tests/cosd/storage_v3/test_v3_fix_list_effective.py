"""Audit S2-9: list_approvals(status=...) filters on the clock-effective status."""
from __future__ import annotations

import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v3_integrity import Clock, IntegrityBase, iso


class ListByEffectiveStatusTests(IntegrityBase):
    def test_expiry_moves_an_approval_between_filters(self):
        clock = Clock()
        repo = self.approvals(clock)
        aid = self.make_packet(repo, clock, expires_at=iso(clock.now + timedelta(seconds=60)))["approval_id"]
        self.approve(repo, aid)

        def ids(status):
            return [a["approval_id"] for a in self.ok(repo.list_approvals(status=status))["approvals"]]

        self.assertEqual((ids("APPROVED"), ids("EXPIRED")), ([aid], []))
        clock.advance(seconds=61)
        self.assertEqual((ids("APPROVED"), ids("EXPIRED")), ([], [aid]))
        self.assertEqual(ids(None), [aid])


if __name__ == "__main__":
    unittest.main()
