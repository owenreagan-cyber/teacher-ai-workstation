"""The owner's layout turned into batches, in a synthetic home."""
import json
import os
import shutil
import tempfile
import unittest

from cos.files import engine as E
from cos.files import layout as L
from cos.files.guard import GuardConfig

FOLDERS = {"10_Documents": ["pdf", "docx"], "20_Slides": ["pptx"], "30_Media/Images": ["png", "jpg"]}


class CleanNameTests(unittest.TestCase):
    def test_rules(self):
        for before, after in (("Unit 3 Test (2).PDF", "Unit-3-Test_copy2.pdf"), ("Caf\u00e9 menu v 2.docx", "Cafe-menu_v2.docx"),
                              ("Plan 2026.08.14.pdf", "Plan-2026-08-14.pdf"), ("notes__final!!.txt", "notes_final.txt"),
                              ("\u6570\u5b66.pdf", "\u6570\u5b66.pdf"), ("!!!.pdf", "!!!.pdf"), ("Dev3.txt", "Dev3.txt")):
            self.assertEqual(L.clean_name(before), after, before)


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="layout-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.root, etc, agents = (self.path(x) for x in ("Sorting", "etc", "Library/LaunchAgents"))
        for d in (self.root, etc, agents, self.path("Projects"), self.path("cfg"), self.path("Held")):
            os.makedirs(d)
        with open(os.path.join(etc, "dev-paths.txt"), "w") as f:
            f.write("/nonexistent\n")
        guard = GuardConfig(home=self.home, restic_etc=etc, restic_bin=self.path("nobin"), launch_agents=agents,
                            projects=self.path("Projects"), home_bin=self.path("bin"), opencode_db=self.path("no.db"),
                            app_workspace_dirs=(), protected=(), scan_processes=False)
        cfg = E.EngineConfig(state_dir=self.path("state"), roots=(self.root,), quarantine_root=self.path("Held"),
                             guard=guard)
        self.engine = E.Engine(cfg, is_open=lambda p: False)

    def path(self, rel):
        return os.path.join(self.home, rel)

    def write(self, rel):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("synthetic " + rel)
        return p

    def layout(self, **over):
        data = {"root": self.root, "folders": FOLDERS, "sort_from": [".", "Inbox"], **over}
        with open(self.path("cfg/layout.json"), "w") as f:
            json.dump(data, f)
        return L.load(self.path("cfg"))

    def step(self, **over):
        return L.next_batch(self.engine, self.layout(**over))

    def apply(self, kind, requests):
        batch = self.engine.plan(kind, requests)
        self.assertEqual({i["verdict"] for i in batch["items"]}, {"ALLOW"}, batch["items"])
        self.engine.apply(batch["batch_id"], lambda h: None)

    def test_folders_then_renames_then_moves(self):
        self.write("A report.pdf")
        self.write("Inbox/deck one.pptx")
        self.write("10_Documents/old name (1).pdf")
        self.write("unknown.xyz")
        kind, reqs, _ = self.step()
        self.assertEqual(kind, "make_folder")
        self.assertEqual([os.path.relpath(r["dst"], self.root) for r in reqs],
                         ["20_Slides", "30_Media", "30_Media/Images"])   # one exists
        self.apply(kind, reqs)
        kind, reqs, counts = self.step()
        self.assertEqual((kind, [os.path.basename(r["dst"]) for r in reqs]), ("rename", ["old-name_copy1.pdf"]))
        self.assertTrue(counts["more"])
        self.apply(kind, reqs)
        kind, reqs, _ = self.step()
        self.assertEqual((kind, sorted(os.path.relpath(r["dst"], self.root) for r in reqs)),
                         ("move", ["10_Documents/A-report.pdf", "20_Slides/deck-one.pptx"]))
        self.apply(kind, reqs)
        self.assertEqual(self.step()[1], [])
        self.assertTrue(os.path.exists(os.path.join(self.root, "unknown.xyz")))

    def test_at_most_twenty(self):
        for name in FOLDERS:
            os.makedirs(os.path.join(self.root, name), exist_ok=True)
        for i in range(25):
            self.write(f"file {i}.pdf")
        _, reqs, counts = self.step()
        self.assertEqual((len(reqs), counts["more"]), (20, True))
        kind, reqs, _ = self.step(folders={f"f{i}": [] for i in range(25)})
        self.assertEqual((kind, len(reqs)), ("make_folder", 20))

    def test_left_alone(self):
        for name in FOLDERS:
            os.makedirs(os.path.join(self.root, name), exist_ok=True)
        self.write("Project/deep file.pdf")                     # not a sort_from folder: never walked
        self.write(".hidden file.pdf")
        self.write("same.pdf")
        self.write("10_Documents/same.pdf")                     # would collide
        os.symlink(self.write("Project/x.pdf"), os.path.join(self.root, "link file.pdf"))
        self.write("x y.pdf")
        self.write("x-y.pdf")
        _, reqs, counts = self.step()
        self.assertEqual([os.path.basename(r["src"]) for r in reqs], ["x y.pdf", "x-y.pdf"][:len(reqs)])
        self.assertEqual(len(reqs), 1)                          # two names, one destination
        self.assertGreaterEqual(counts["held"], 2)

    def test_what_the_engine_refuses_is_held_not_offered(self):
        import dataclasses
        for name in FOLDERS:
            os.makedirs(os.path.join(self.root, name), exist_ok=True)
        kept = self.write("kept here.pdf")
        cfg = self.engine.cfg
        self.engine.cfg = dataclasses.replace(cfg, guard=dataclasses.replace(cfg.guard, protected=(kept,)))
        _, reqs, counts = self.step()
        self.assertEqual((reqs, counts["held"]), ([], 1))

    def test_the_root_must_be_approved_and_the_file_well_formed(self):
        with self.assertRaises(L.LayoutError):
            self.step(root=self.path("Projects"))
        for over in ({"folders": {"../out": []}}, {"folders": {"a": ["pdf"], "b": ["pdf"]}},
                     {"sort_from": ["/etc"]}, {"root": "relative"}, {"folders": {"has space": []}}):
            with self.assertRaises(L.LayoutError, msg=str(over)):
                self.layout(**over)
        self.assertIsNone(L.load(self.path("nowhere")))


if __name__ == "__main__":
    unittest.main()
