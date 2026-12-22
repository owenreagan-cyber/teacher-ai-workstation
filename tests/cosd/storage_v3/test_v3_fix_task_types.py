"""Audit S2-5: a wrongly typed optional create_task argument is a usage error, never a TypeError."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test

from cosd.tasks import TaskError


class CreateTaskTypeTests(V3Test):
    def test_bad_types_raise_usage(self):
        mid = self.make_mission()["mission_id"]
        for name in ("mission_id", "agent_id", "role", "task_key", "contract", "parent_task_id", "due_at"):
            for bad in ([], ["x"], {1}, 7, b"x"):
                with self.subTest(argument=name, value=repr(bad)):
                    kwargs = {"mission_id": mid, name: bad}
                    with self.assertRaises(TaskError) as cm:
                        self.registry.create_task(kind="noop", title="t", **kwargs)
                    self.assertEqual(cm.exception.kind, "usage")
        with self.assertRaises(TaskError):
            self.registry.create_task(kind="noop", title="t", role={})


if __name__ == "__main__":
    unittest.main()
