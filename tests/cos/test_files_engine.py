"""Operation engine on a synthetic home folder. No real file is read or moved."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cos.files import journal as J  # noqa: E402
from cos.files.engine import Engine, EngineConfig, NotApplicable, open_files  # noqa: E402
from cos.files.guard import GuardConfig  # noqa: E402


class Fixture(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="cosengine-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.etc, la = self.path("etc"), self.path("Library/LaunchAgents")
        self.root, self.held = self.path("Sorting"), self.path("Held")
        for d in (self.etc, la, self.root, self.held, self.path("Projects")):
            os.makedirs(d)
        self.write("etc/dev-paths.txt", "/nonexistent/source\n")
        self.files = [self.write(f"Sorting/doc{n}.txt", f"doc {n}") for n in range(3)]
        self.guard_cfg = GuardConfig(
            home=self.home, restic_etc=self.etc, restic_bin=self.path("nobin"), launch_agents=la,
            projects=self.path("Projects"), home_bin=self.path("bin"), opencode_db=self.path("no.db"),
            app_workspace_dirs=(), protected=(self.path("Sorting/keep"),), scan_processes=False)
        self.now = datetime(2027, 1, 10, tzinfo=timezone.utc)
        self.open_paths: set = set()
        self.spent: list = []
        self.engine = self.make()

    def make(self, **kw):
        base = dict(state_dir=self.path("state"), roots=(self.root,), quarantine_root=self.held,
                    guard=self.guard_cfg)
        base.update(kw)
        return Engine(EngineConfig(**base), is_open=lambda p: p in self.open_paths, clock=lambda: self.now)

    def path(self, rel):
        return os.path.join(self.home, rel)

    def write(self, rel, text):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def text(self, p):
        with open(p) as f:
            return f.read()

    def approve(self, batch):
        def consume(plan_hash):
            assert plan_hash == batch["plan_hash"]
            self.spent.append(plan_hash)
        return consume

    def moves(self, folder="Sorting/sorted"):
        return [{"src": p, "dst": self.path(f"{folder}/{os.path.basename(p)}"), "reason": "tidy"}
                for p in self.files]

    def assertUntouched(self):
        for n, p in enumerate(self.files):
            self.assertEqual(self.text(p), f"doc {n}")

    def assertBlocked(self, request, needle, kind="move", engine=None):
        engine = engine or self.engine
        batch = engine.plan(kind, [request])
        item = batch["items"][0]
        self.assertNotEqual(item["verdict"], "ALLOW", item)
        self.assertTrue(any(needle in r for r in item["guard"]), item["guard"])
        with self.assertRaises(NotApplicable):
            engine.apply(batch["batch_id"], self.approve(batch))
        self.assertEqual(self.spent, [])


class Operations(Fixture):
    def test_plan_moves_nothing(self):
        batch = self.engine.plan("move", self.moves())
        self.assertEqual([i["verdict"] for i in batch["items"]], ["ALLOW"] * 3)
        self.assertUntouched()
        self.assertEqual(os.stat(self.engine._batch_path(batch["batch_id"])).st_mode & 0o777, 0o600)

    def test_move_then_undo(self):
        batch = self.engine.plan("move", self.moves())
        self.assertEqual(self.engine.apply(batch["batch_id"], self.approve(batch))["status"], J.APPLIED)
        self.assertEqual(self.text(self.path("Sorting/sorted/doc1.txt")), "doc 1")
        self.assertEqual(self.spent, [batch["plan_hash"]])
        self.assertEqual(self.engine.undo(batch["batch_id"])["status"], J.UNDONE)
        self.assertUntouched()

    def test_rename(self):
        new = self.path("Sorting/Unit 1 v2.txt")
        batch = self.engine.plan("rename", [{"src": self.files[0], "dst": new}])
        self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertEqual(self.text(new), "doc 0")

    def test_quarantine_lists_days_left_and_restores(self):
        batch = self.engine.plan("quarantine", [{"src": self.files[0]}, {"src": self.files[1], "school": True}])
        self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertFalse(os.path.exists(self.files[0]))
        self.now += timedelta(days=4)
        held = sorted(self.engine.quarantined(), key=lambda e: e["origin"])
        self.assertEqual([e["days_left"] for e in held], [10, 86])
        self.assertIn("/99 - Potential Deletion Review/2027-01/", held[0]["held"])
        self.now += timedelta(days=400)
        self.assertEqual([e["days_left"] for e in self.engine.quarantined()], [0, 0])
        self.assertTrue(os.path.exists(held[0]["held"]), "an expired hold is never deleted by itself")
        restore = self.engine.plan_restore([e["held"] for e in held])
        self.engine.apply(restore["batch_id"], self.approve(restore))
        self.assertUntouched()
        self.assertEqual(self.engine.quarantined(), [])

    def test_restore_only_takes_quarantined_files(self):
        with self.assertRaises(NotApplicable):
            self.engine.plan_restore([self.files[0]])


class Approval(Fixture):
    def test_no_approval_no_move(self):
        batch = self.engine.plan("move", self.moves())

        def refuse(plan_hash):
            raise NotApplicable("not approved")
        with self.assertRaises(NotApplicable):
            self.engine.apply(batch["batch_id"], refuse)
        self.assertUntouched()

    def test_edited_batch_file_is_refused(self):
        batch = self.engine.plan("move", self.moves())
        path = self.engine._batch_path(batch["batch_id"])
        data = json.loads(self.text(path))
        data["items"][0]["dst"] = self.path("Sorting/elsewhere.txt")
        with open(path, "w") as f:
            json.dump(data, f)
        with self.assertRaises(NotApplicable):
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertEqual(self.spent, [])
        self.assertUntouched()

    def test_applied_batch_cannot_run_twice(self):
        batch = self.engine.plan("move", self.moves())
        self.engine.apply(batch["batch_id"], self.approve(batch))
        self.engine.undo(batch["batch_id"])
        with self.assertRaises(NotApplicable):
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertEqual(len(self.spent), 1)

    def test_one_bad_item_stops_the_whole_batch_before_approval_is_spent(self):
        batch = self.engine.plan("move", self.moves())
        self.open_paths.add(self.files[2])
        with self.assertRaises(NotApplicable) as cm:
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertIn("open in another program", cm.exception.blocked[0]["why"][0])
        self.assertEqual(self.spent, [])
        self.assertUntouched()

    def test_unknown_activity_and_changed_file_stop_the_batch(self):
        batch = self.engine.plan("move", self.moves())
        self.engine.is_open = lambda p: None
        with self.assertRaises(NotApplicable):
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.engine.is_open = lambda p: False
        self.write("Sorting/doc2.txt", "new words")
        with self.assertRaises(NotApplicable):
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertEqual(self.spent, [])

    def test_guard_is_reloaded_at_apply_time(self):
        batch = self.engine.plan("move", self.moves())
        self.write("etc/dev-paths.txt", self.files[1] + "\n")     # now a backup source
        with self.assertRaises(NotApplicable):
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertUntouched()

    def test_something_opening_a_file_mid_batch_reverses_it(self):
        batch = self.engine.plan("move", self.moves())
        with self.assertRaises(J.BatchFailed):
            self.engine.apply(batch["batch_id"], self.approve(batch),
                              check=lambda: self.open_paths.add(self.files[1]) if os.path.exists(
                                  self.path("Sorting/sorted/doc0.txt")) else None)
        self.assertUntouched()

    def test_injected_failure_reverses(self):
        batch = self.engine.plan("quarantine", [{"src": p} for p in self.files])

        def fault(point, i):
            if (point, i) == ("after_move", 1):
                raise OSError("boom")
        with self.assertRaises(J.BatchFailed):
            self.engine.apply(batch["batch_id"], self.approve(batch), fault=fault)
        self.assertUntouched()
        self.assertEqual(self.engine.quarantined(), [])

    def test_stuck_batch_blocks_new_ones(self):
        J.apply(self.engine.cfg.journals, "old", [(self.files[0], self.path("Sorting/x"))])
        J.undo(self.engine.cfg.journals, "old")
        records = J.journal_path(self.engine.cfg.journals, "old")
        J._append(records, {"type": "end", "status": J.STUCK})
        os.remove(self.files[0])
        os.rename(self.files[1], self.files[0])
        J._append(records, {"type": "intent", "i": 0})
        batch = self.engine.plan("move", self.moves()[2:])
        with self.assertRaises(NotApplicable) as cm:
            self.engine.apply(batch["batch_id"], self.approve(batch))
        self.assertIn("needs attention", str(cm.exception))


class Boundaries(Fixture):
    def dst(self, rel):
        return self.path(rel)

    def test_no_roots_means_nothing_may_move(self):
        self.assertBlocked(self.moves()[0], "OUTSIDE_APPROVED_ROOTS", engine=self.make(roots=()))

    def test_home_itself_is_never_a_root(self):
        self.assertBlocked(self.moves()[0], "OUTSIDE_APPROVED_ROOTS", engine=self.make(roots=(self.home,)))

    def test_outside_the_roots(self):
        outside = self.write("Other/o.txt", "o")
        self.assertBlocked({"src": outside, "dst": self.dst("Sorting/o.txt")}, "source")
        self.assertBlocked({"src": self.files[0], "dst": self.dst("Other/d.txt")}, "destination")

    def test_quarantine_is_only_reachable_by_quarantine(self):
        self.assertBlocked({"src": self.files[0], "dst": self.dst("Held/99 - Potential Deletion Review/d")},
                           "destination")

    def test_rename_may_not_change_folder(self):
        self.assertBlocked(self.moves()[0], "NOT_A_RENAME", kind="rename")

    def test_secret_named_file(self):
        secret = self.write("Sorting/client_secret.json", "{}")
        self.assertBlocked({"src": secret, "dst": self.dst("Sorting/a/x.json")}, "SECRET_NAMED")

    def test_repository_contents(self):
        os.makedirs(self.path("Sorting/repo/.git"))
        f = self.write("Sorting/repo/a.py", "x")
        self.assertBlocked({"src": f, "dst": self.dst("Sorting/a.py")}, "INSIDE_REPOSITORY")

    def test_cloud_folder(self):
        cloud = self.path("Library/Mobile Documents/notes")
        os.makedirs(cloud)
        f = self.write("Library/Mobile Documents/notes/n.txt", "n")
        self.assertBlocked({"src": f, "dst": os.path.join(cloud, "m.txt")}, "CLOUD_FOLDER",
                           engine=self.make(roots=(cloud,)))

    def test_protected_path_collision_and_symlink(self):
        kept = self.write("Sorting/keep/k.txt", "k")
        self.assertBlocked({"src": kept, "dst": self.dst("Sorting/k.txt")}, "PROTECTED_PATH")
        self.assertBlocked({"src": self.files[0], "dst": self.files[1]}, "NAME_COLLISION")
        link = self.path("Sorting/link")
        os.symlink(self.files[0], link)
        self.assertBlocked({"src": link, "dst": self.dst("Sorting/l2")}, "not a regular file")

    def test_backed_up_file_may_not_leave_backup(self):
        self.write("etc/dev-paths.txt", self.root + "\n")
        self.assertBlocked({"src": self.files[0]}, "COVERAGE_CHANGE", kind="quarantine")

    def test_unreadable_required_source_blocks(self):
        shutil.rmtree(self.etc)
        self.assertBlocked(self.moves()[0], "UNKNOWN_DEPENDENCY_STATE")

    def test_engine_contains_no_delete(self):
        source = Path(sys.modules[Engine.__module__].__file__).read_text()
        for word in ("os.remove", "unlink", "rmtree", "rmdir", "os.replace"):
            self.assertNotIn(word, source)


class OpenFileCheck(unittest.TestCase):
    def test_answers(self):
        with tempfile.NamedTemporaryFile() as f:
            self.assertIsNone(open_files(f.name, lsof="/nonexistent/lsof"))
            self.assertIsNone(open_files(f.name, lsof="/bin/cat"))   # an error message is not an answer
            if sys.platform == "darwin":
                self.assertTrue(open_files(f.name))
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.close()
            self.addCleanup(os.remove, f.name)
            if sys.platform == "darwin":
                self.assertFalse(open_files(f.name))


if __name__ == "__main__":
    unittest.main()
