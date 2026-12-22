"""Audit S2-8: the database itself allows only the owner or a device to write an 'approved' event."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v3_integrity import IntegrityBase

SQL = """INSERT INTO approval_events(approval_id, event_type, actor, actor_kind, details_json, created_at)
         VALUES (?, 'approved', ?, ?, '{}', '2026-01-02T03:04:05.000+00:00')"""


class ApproverTriggerTests(IntegrityBase):
    def test_raw_approval_by_anyone_else_is_refused(self):
        aid = self.make_packet()["approval_id"]
        for actor, kind in (("agent-7", "system"), ("", "local_owner"), ("  ", "device")):
            with self.subTest(actor=actor, actor_kind=kind):
                self.assertDbRefuses(SQL, (aid, actor, kind))
        self.assertEqual(self.ok(self.approvals().get_approval(aid))["approval"]["status"], "PENDING")

    def test_owner_and_device_are_accepted(self):
        for kind in ("local_owner", "device"):
            aid = self.make_packet()["approval_id"]
            self.raw(SQL, (aid, "owen", kind))
            self.assertEqual(self.ok(self.approvals().get_approval(aid))["approval"]["status"], "APPROVED")


if __name__ == "__main__":
    unittest.main()
