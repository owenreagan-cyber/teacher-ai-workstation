"""The one cloud-folder exception, in a synthetic home. No real Drive is touched."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from cos import egress

from cos.files import drive as D
from cos.files import engine as E
from cos.files import journal as J
from cos.files.config import load_personal_drive
from cos.files.guard import GuardConfig
from cos.files.plan import dependencies


class Base(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="drive-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        cloud = "Library/CloudStorage/"
        self.mine = self.path(cloud + "GoogleDrive-tester@gmail.com")
        self.school = self.path(cloud + "GoogleDrive-teacher@thalesacademy.org")
        self.other = self.path(cloud + "GoogleDrive-someone@gmail.com")
        self.icloud = self.path("Library/Mobile Documents/com~apple~CloudDocs")
        self.dropbox = self.path(cloud + "Dropbox")
        self.local = self.path("Sorting")
        roots = [self.mine + "/My Drive", self.school + "/My Drive", self.other + "/My Drive",
                 self.mine + "/Shared drives", self.icloud, self.dropbox, self.local]
        etc, agents = self.path("etc"), self.path("Library/LaunchAgents")
        for d in (*roots, etc, agents, self.path("Projects"), self.path("Held")):
            os.makedirs(d, exist_ok=True)
        with open(os.path.join(etc, "dev-paths.txt"), "w") as f:
            f.write("/nonexistent\n")
        self.guard = GuardConfig(home=self.home, restic_etc=etc, restic_bin=self.path("nobin"), launch_agents=agents,
                                 projects=self.path("Projects"), home_bin=self.path("bin"),
                                 opencode_db=self.path("no.db"), app_workspace_dirs=(), protected=(),
                                 scan_processes=False)
        self.roots = tuple(roots)
        self.up = True
        self.engine = self.make(self.mine)

    def path(self, rel):
        return os.path.join(self.home, rel)

    def make(self, mount):
        cfg = E.EngineConfig(state_dir=self.path("state"), roots=self.roots, quarantine_root=self.path("Held"),
                             guard=self.guard, personal_drive=mount)
        return E.Engine(cfg, is_open=lambda p: False, drive_online=lambda: self.up)

    def file(self, path):
        with open(path, "w") as f:
            f.write("synthetic " + path)
        return path

    def move(self, folder, engine=None, kind="move", dst_folder=None):
        src = self.file(os.path.join(folder, "a.txt"))
        dst = os.path.join(dst_folder or folder, "b.txt")
        batch = (engine or self.engine).plan(kind, [{"src": src, "dst": dst}])
        return batch, batch["items"][0]


class PersonalDriveTests(Base):
    def test_a_move_and_new_folder_inside_my_drive_work_and_undo(self):
        root = self.mine + "/My Drive"
        folders = self.engine.plan("make_folder", [{"dst": root + "/Math"}])
        self.engine.apply(folders["batch_id"], lambda h: None)
        batch, item = self.move(root, dst_folder=root + "/Math")
        self.assertEqual(item["verdict"], "ALLOW", item["guard"])
        self.assertEqual(self.engine.apply(batch["batch_id"], lambda h: None)["status"], J.APPLIED)
        self.engine.undo(batch["batch_id"])
        self.assertTrue(os.path.exists(root + "/a.txt"))
        self.engine.undo(folders["batch_id"])
        self.assertFalse(os.path.exists(root + "/Math"))

    def test_no_other_cloud_folder_slips_through(self):
        for folder in (self.school + "/My Drive", self.other + "/My Drive", self.mine + "/Shared drives",
                       self.icloud, self.dropbox):
            _, item = self.move(folder)
            self.assertEqual(item["verdict"], "BLOCK", folder)
            self.assertIn("CLOUD_FOLDER", " ".join(item["guard"]), folder)
            made = self.engine.plan("make_folder", [{"dst": folder + "/New"}])["items"][0]
            self.assertEqual(made["verdict"], "BLOCK", folder)

    def test_there_is_no_default(self):
        _, item = self.move(self.mine + "/My Drive", engine=self.make(""))
        self.assertIn("CLOUD_FOLDER", " ".join(item["guard"]))
        self.assertEqual(E.EngineConfig(state_dir="x").personal_drive, "")

    def test_only_an_exact_personal_mount_can_be_configured(self):
        os.symlink(self.school, self.path("Library/CloudStorage/GoogleDrive-link@gmail.com"))
        base = self.path("Library/CloudStorage")
        for real in (self.path("Elsewhere/GoogleDrive-tester@gmail.com"), base + "/GoogleDrive-x@gmail.com.evil.org"):
            os.makedirs(real + "/My Drive")
            self.assertEqual(D.drive_root(real, self.home), "", real)
        for mount in (self.school, base, self.home, self.mine + "/My Drive", self.mine + "/", self.icloud,
                      self.dropbox, base + "/GoogleDrive-link@gmail.com", base + "/GoogleDrive-x@gmail.com.evil.org",
                      "relative/GoogleDrive-tester@gmail.com"):
            self.assertEqual(D.drive_root(mount, self.home), "", mount)
        self.assertEqual(D.drive_root(self.mine, self.home), self.mine + "/My Drive")

    def test_a_link_out_of_the_drive_does_not_count_as_inside(self):
        root = self.mine + "/My Drive"
        os.symlink(self.school + "/My Drive", root + "/shortcut")
        self.assertFalse(D.inside(root + "/shortcut/a.txt", root))
        self.assertFalse(D.inside(root + "/../Shared drives/a.txt", root))
        self.assertFalse(D.inside(root + "/missing/../a.txt", root))

    def test_nothing_crosses_the_drive_boundary_or_is_set_aside(self):
        root = self.mine + "/My Drive"
        _, out = self.move(root, dst_folder=self.local)
        self.assertIn("CROSSES_DRIVE", " ".join(out["guard"]))
        _, into = self.move(self.local, dst_folder=root)
        self.assertIn("CROSSES_DRIVE", " ".join(into["guard"]))
        aside = self.engine.plan("quarantine", [{"src": self.file(root + "/q.txt")}])["items"][0]
        self.assertEqual(aside["verdict"], "BLOCK")
        self.assertIn("DRIVE_NO_QUARANTINE", " ".join(aside["guard"]))

    def test_offline_blocks_planning_applying_and_undo(self):
        root = self.mine + "/My Drive"
        self.up = False
        _, item = self.move(root)
        self.assertIn("DRIVE_OFFLINE", " ".join(item["guard"]))
        self.up = True
        batch, _ = self.move(root)
        self.up = False
        spent = []
        with self.assertRaises(E.NotApplicable):
            self.engine.apply(batch["batch_id"], spent.append)
        self.assertEqual(spent, [])
        self.up = True
        self.engine.apply(batch["batch_id"], lambda h: None)
        self.up = False
        with self.assertRaises(E.NotApplicable):
            self.engine.undo(batch["batch_id"])
        self.assertTrue(os.path.exists(root + "/b.txt"))

    def test_undo_stops_if_the_exception_is_withdrawn(self):
        batch, _ = self.move(self.mine + "/My Drive")
        self.engine.apply(batch["batch_id"], lambda h: None)
        with self.assertRaises(E.NotApplicable):
            self.make("").undo(batch["batch_id"])

    def test_cloud_only_source_or_destination_folder_is_refused(self):
        root = self.mine + "/My Drive"
        os.makedirs(root + "/Online")
        with mock.patch.object(D, "cloud_only", lambda p: p.endswith("a.txt")):
            self.assertIn("CLOUD_ONLY: the file", " ".join(self.move(root)[1]["guard"]))
        os.remove(root + "/a.txt")
        with mock.patch.object(D, "cloud_only", lambda p: p.endswith("Online")):
            self.assertIn("destination folder", " ".join(self.move(root, dst_folder=root + "/Online")[1]["guard"]))

    def test_at_most_twenty_in_the_drive(self):
        root = self.mine + "/My Drive"
        with self.assertRaises(E.NotApplicable):
            self.engine.plan("make_folder", [{"dst": f"{root}/f{i}"} for i in range(21)])
        many = [{"src": self.file(f"{root}/{i}.txt"), "dst": f"{root}/{i}-n.txt"} for i in range(21)]
        with self.assertRaises(E.NotApplicable):
            self.engine.plan("move", many)

    def test_config_and_planner(self):
        d = self.path("cfg")
        os.makedirs(d)
        self.assertEqual(load_personal_drive(d), "")
        with open(d + "/config.json", "w") as f:
            f.write('{"personal_drive": "%s"}' % self.mine)
        self.assertEqual(load_personal_drive(d), self.mine)
        root = self.mine + "/My Drive"
        self.assertNotIn(dependencies.DEP_CLOUD, dependencies.path_findings(root + "/a.txt", root, drive_root=root))
        self.assertIn(dependencies.DEP_CLOUD, dependencies.path_findings(root + "/a.txt", root))
        school = self.school + "/My Drive/a.txt"
        self.assertIn(dependencies.DEP_CLOUD, dependencies.path_findings(school, None, drive_root=root))

    def test_an_odd_spelling_of_a_cloud_path_is_still_cloud(self):
        for spelled in (self.school.replace("/Library/", "/Library/./") + "/My Drive/a.txt",
                        self.icloud.replace("/Library/", "/Library//") + "/a.txt"):
            self.assertTrue(self.engine._cloud_refused(spelled), spelled)

    def test_a_private_address_is_not_google(self):
        for answers, expect in ((["127.0.0.1"], False), (["10.0.0.1"], False), ([], False), (["142.250.0.1"], True)):
            with mock.patch.object(egress, "_resolve", lambda h: answers), \
                    mock.patch.object(egress.socket, "create_connection") as connect:
                self.assertEqual(egress.reachable("www.googleapis.com"), expect, answers)
                self.assertEqual(connect.called, expect)

    def test_online_needs_the_app_and_the_network(self):
        for running, reach, expect in ((True, True, True), (False, True, False), (True, False, False)):
            self.assertEqual(D.online(lambda: running, lambda host: reach), expect)


if __name__ == "__main__":
    unittest.main()
