"""Stop, pause, batch limits, run time and heartbeat for file jobs. Synthetic files only."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_files_engine import Fixture  # noqa: E402  (also puts the repository on the path)

from cos.files import journal as J  # noqa: E402
from cos.files.limits import Halted, JobControl, Limits  # noqa: E402


class Control(Fixture):
    def batch(self):
        return self.engine.plan("move", self.moves())

    def assertHaltsBeforeApproval(self, batch, needle):
        with self.assertRaises(Halted) as cm:
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertIn(needle, str(cm.exception))
        self.assertEqual(self.spent, [])
        self.assertUntouched()

    def test_stop_and_pause_hold_a_batch_before_approval_is_spent(self):
        batch = self.batch()
        self.engine.control.kill.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine.control.kill.stop("test")
        self.assertHaltsBeforeApproval(batch, "emergency stop")
        self.engine.control.kill.resume()
        self.engine.control.pause()
        self.assertHaltsBeforeApproval(batch, "paused")
        self.engine.control.unpause()
        self.engine.apply(batch["batch_id"], self.approve(batch))

    def test_stop_pressed_during_the_checks_does_not_spend_the_approval(self):
        batch = self.batch()
        self.engine.is_open = lambda p: self.engine.control.pause() or False
        self.assertHaltsBeforeApproval(batch, "paused")

    def test_stop_in_the_middle_reverses_the_batch(self):
        for flag in (lambda: self.engine.control.kill.stop("now"), self.engine.control.pause):
            batch = self.batch()

            def check():
                if os.path.exists(self.path("Sorting/sorted/doc0.txt")):
                    flag()
            with self.assertRaises(J.BatchFailed) as cm:
                self.engine.apply(batch["batch_id"], self.approve(batch), check=check)
            self.assertIn("Halted", cm.exception.result["reason"])
            self.assertUntouched()
            self.engine.control.kill.resume()
            self.engine.control.unpause()

    def test_stop_holds_undo_but_not_recovery(self):
        batch = self.batch()
        self.engine.apply(batch["batch_id"], self.approve(batch))
        self.engine.control.pause()
        with self.assertRaises(Halted):
            self.engine.undo(batch["batch_id"])
        self.assertEqual(J.recover(self.engine.cfg.journals), [])

    def test_item_and_size_limits(self):
        with self.assertRaises(Halted):
            self.make(limits=Limits(max_items=2)).plan("move", self.moves())
        with self.assertRaises(Halted):
            self.make(limits=Limits(max_bytes=10)).plan("move", self.moves())
        batch = self.batch()
        for limits in (Limits(max_items=2), Limits(max_bytes=10)):
            with self.assertRaises(Halted):                 # limits tightened after planning
                self.make(limits=limits).apply(batch["batch_id"], self.approve(batch))
        self.assertEqual(self.spent, [])
        self.assertUntouched()

    def test_a_job_that_runs_too_long_ends_itself(self):
        clock = [0.0]
        self.engine.control = JobControl(self.path("state"), Limits(max_seconds=10), monotonic=lambda: clock[0])
        batch = self.batch()

        def check():
            clock[0] += 6
        with self.assertRaises(J.BatchFailed) as cm:
            self.engine.apply(batch["batch_id"], self.approve(batch), check=check)
        self.assertIn("ran longer than 10 seconds", cm.exception.result["reason"])
        self.assertUntouched()

    def test_heartbeat_shows_progress_and_stalls_then_clears(self):
        now = [1000.0]
        control = JobControl(self.path("state"), Limits(stall_seconds=30), wall=lambda: now[0])
        with control.job("b1", 3) as beat:
            beat()
            beat()
            job = control.status()["job"]
            self.assertEqual((job["batch_id"], job["item"], job["total"], job["stalled"]), ("b1", 1, 3, False))
            now[0] += 31
            self.assertTrue(control.status()["job"]["stalled"])
        self.assertIsNone(control.status()["job"])


if __name__ == "__main__":
    unittest.main()
