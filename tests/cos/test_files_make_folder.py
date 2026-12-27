"""Creating folders through the engine, in a synthetic home. Nothing real is touched."""
import os
import shutil
import tempfile
import unittest

from cos.files import engine as E
from cos.files import journal as J
from cos.files.guard import GuardConfig


class MakeFolderTests(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="mkfolder-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.root, etc, agents = (self.path(x) for x in ("Sorting", "etc", "Library/LaunchAgents"))
        for d in (self.root, etc, agents, self.path("Projects"), self.path("Sorting/Protected"), self.path("Held")):
            os.makedirs(d)
        with open(os.path.join(etc, "dev-paths.txt"), "w") as f:
            f.write("/nonexistent\n")
        guard = GuardConfig(home=self.home, restic_etc=etc, restic_bin=self.path("nobin"), launch_agents=agents,
                            projects=self.path("Projects"), home_bin=self.path("bin"), opencode_db=self.path("no.db"),
                            app_workspace_dirs=(), protected=(self.path("Sorting/Protected"),), scan_processes=False)
        self.cfg = E.EngineConfig(state_dir=self.path("state"), roots=(self.root,), quarantine_root=self.path("Held"),
                                  guard=guard)
        self.engine = E.Engine(self.cfg, is_open=lambda p: False)
        self.spent = []

    def path(self, rel):
        return os.path.join(self.home, rel)

    def plan(self, *rels):
        return self.engine.plan("make_folder", [{"dst": p if p.startswith("/") else self.path(p)} for p in rels])

    def apply(self, batch, **kw):
        return self.engine.apply(batch["batch_id"], self.spent.append, **kw)

    def test_a_tree_is_made_parents_first_and_undone(self):
        batch = self.plan("Sorting/Math/Grade 4", "Sorting/Math")
        self.assertEqual([i["verdict"] for i in batch["items"]], ["ALLOW", "ALLOW"])
        self.assertEqual(self.apply(batch)["status"], J.APPLIED)
        self.assertTrue(os.path.isdir(self.path("Sorting/Math/Grade 4")))
        self.assertEqual(self.engine.undo(batch["batch_id"])["restored"], 2)
        self.assertFalse(os.path.exists(self.path("Sorting/Math")))

    def test_undo_keeps_a_folder_that_holds_something_and_blocks_nothing(self):
        batch = self.plan("Sorting/Math")
        self.apply(batch)
        with open(self.path("Sorting/Math/note.txt"), "w") as f:
            f.write("x")
        out = self.engine.undo(batch["batch_id"])
        self.assertEqual((out["status"], out["kept"]), (J.UNDONE, [self.path("Sorting/Math")]))
        self.assertTrue(os.path.exists(self.path("Sorting/Math/note.txt")))
        self.assertEqual(self.apply(self.plan("Sorting/Next"))["status"], J.APPLIED)

    def test_each_refusal(self):
        os.makedirs(self.path("Sorting/Old"))
        os.makedirs(self.path("Sorting/repo/.git"))
        os.makedirs(self.path("Elsewhere"))
        os.symlink(self.path("Elsewhere"), self.path("Sorting/link"))
        for rel, code in (("Elsewhere/new", "OUTSIDE_APPROVED_ROOTS"), ("Sorting", "OUTSIDE_APPROVED_ROOTS"),
                          ("Sorting/Old", "EXISTS"), ("Sorting/a/b", "NO_PARENT"), ("Sorting/link/new", "LINKED_PARENT"),
                          ("Sorting/.env", "SECRET_NAMED"), ("Sorting/repo/new", "INSIDE_REPOSITORY"),
                          ("Sorting/Protected/new", "PROTECTED")):
            item = self.plan(rel)["items"][0]
            self.assertEqual(item["verdict"], "BLOCK", rel)
            self.assertIn(code, " ".join(item["guard"]), rel)
        with self.assertRaises(E.NotApplicable):
            self.apply(self.plan("Elsewhere/new"))
        self.assertEqual(self.spent, [])
        self.assertFalse(os.path.exists(self.path("Elsewhere/new")))

    def test_at_most_twenty(self):
        with self.assertRaises(E.NotApplicable):
            self.plan(*[f"Sorting/f{i}" for i in range(21)])

    def test_something_appearing_after_approval_is_never_taken_over(self):
        batch = self.plan("Sorting/A", "Sorting/B")

        def intrude(point, i):
            if point == "before_mkdir" and i == 1:
                os.mkdir(self.path("Sorting/B"))
        with self.assertRaises(J.BatchFailed):
            self.apply(batch, fault=intrude)
        self.assertTrue(os.path.isdir(self.path("Sorting/B")))        # someone else's: kept
        self.assertFalse(os.path.exists(self.path("Sorting/A")))      # ours: removed

    def test_a_crash_is_recovered(self):
        class Killed(BaseException):
            pass

        def die(point, i):
            if point == "after_mkdir":
                raise Killed()
        batch = self.plan("Sorting/A")
        jdir = self.cfg.journals
        with self.assertRaises(Killed):
            self.apply(batch, fault=die)
        J.recover(jdir)
        self.assertFalse(os.path.exists(self.path("Sorting/A")))

    def test_stop_between_folders_rolls_back(self):
        batch = self.plan("Sorting/A", "Sorting/B")

        def check():
            if os.path.exists(self.path("Sorting/A")):
                raise E.NotApplicable("stopped")
        with self.assertRaises(J.BatchFailed):
            self.apply(batch, check=check)
        self.assertFalse(os.path.exists(self.path("Sorting/A")))


if __name__ == "__main__":
    unittest.main()
