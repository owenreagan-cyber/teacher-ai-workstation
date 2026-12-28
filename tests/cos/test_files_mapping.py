"""Read-only storage maps. Every file here is synthetic, in a temporary home."""
import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

from cos.files import mapping as M

NOW = 1_800_000_000.0


def go():
    pass


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.drive = os.path.join(self.home, "Library", "Mobile Documents", "com~apple~CloudDocs")
        os.makedirs(self.drive)

    def put(self, rel, data="x", base=None):
        path = os.path.join(base or self.drive, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data)
        return path

    def run_map(self, place="icloud", **kw):
        return M.run(place, home=self.home, beat=kw.pop("beat", go), now=NOW, protect=go, **kw)

    def report(self, out):
        with open(out["report"]) as f:
            return f.read()

    def evict(self, *names):
        inodes = {os.lstat(n).st_ino for n in names}
        patch = mock.patch.object(M, "is_dataless", lambda st: st.st_ino in inodes)
        patch.start()
        self.addCleanup(patch.stop)


class ICloudTests(Base):
    def test_cloud_only_files_are_recorded_and_never_opened(self):
        gone = self.put("away.pdf", "secret body")
        self.put("here.pdf", "local body")
        self.evict(gone)
        real_open, opened = os.open, []

        def spy(path, *a, **kw):
            opened.append(str(path))
            return real_open(path, *a, **kw)
        with mock.patch.object(os, "open", spy):
            out = self.run_map()
        self.assertEqual((out["files"], out["cloud_only_files"], out["hashed_files"]), (2, 1, 1))
        self.assertNotIn(gone, opened)

    def test_a_cloud_only_folder_is_not_listed(self):
        self.put("away/inside.txt")
        self.evict(os.path.join(self.drive, "away"))
        out = self.run_map()
        self.assertEqual((out["files"], out["unlisted_count"], out["state"]), (0, 1, "PARTIAL"))

    def test_the_old_placeholder_counts_as_cloud_only(self):
        self.put(".Plan.pdf.icloud")
        out = self.run_map()
        self.assertEqual((out["cloud_only_files"], out["hashed_files"]), (1, 0))

    def test_nothing_is_listed_if_downloads_cannot_be_forbidden(self):
        self.put("a.txt")

        def refuse():
            raise M.MapError("no")
        with mock.patch.object(os, "scandir", side_effect=AssertionError("listed")), self.assertRaises(M.MapError):
            M.run("icloud", home=self.home, beat=go, protect=refuse)
        with mock.patch.object(M.sys, "platform", "linux"), self.assertRaises(M.MapError):
            M.forbid_downloads()

    def test_duplicates_are_by_content(self):
        for rel in ("a/one.txt", "b/two.txt"):
            self.put(rel, "same content")
        self.put("c/three.txt", "other words!")
        out = self.run_map()
        self.assertEqual((out["duplicate_sets"], out["duplicate_extra_bytes"]), (1, 12))

    def test_large_files_and_the_run_cap_are_not_hashed(self):
        self.put("big.bin", "x" * 10)
        self.put("small.bin", "x" * 3)
        self.assertEqual(self.run_map(budget=M.Budget(hash_max_file=10))["hashed_files"], 1)
        out = self.run_map(budget=M.Budget(hash_max_total=2))
        self.assertEqual((out["hashed_files"], out["state"]), (0, "PARTIAL"))

    def test_limits_report_partial(self):
        for i in range(5):
            self.put(f"d/e/f{i}.txt")
        for budget in (M.Budget(max_entries=2), M.Budget(max_depth=1), M.Budget(max_seconds=-1)):
            self.assertEqual(self.run_map(budget=budget)["state"], "PARTIAL", budget)

    def test_links_and_photo_libraries_are_not_entered(self):
        outside = os.path.join(self.home, "outside")
        self.put("private.txt", base=outside)
        os.symlink(outside, os.path.join(self.drive, "link"))
        self.put("Pictures.photoslibrary/database/db.sqlite")
        out = self.run_map()
        self.assertEqual((out["files"], out["libraries_count"]), (0, 1))

    def test_desktop_and_documents_only_when_synced(self):
        for name in ("Desktop", "Documents"):
            self.put("local.txt", base=os.path.join(self.home, name))
        self.assertEqual(self.run_map()["files"], 0)
        os.symlink(os.path.join(self.home, "Desktop"), os.path.join(self.drive, "Desktop"))
        self.assertEqual(self.run_map()["files"], 1)

    def test_names_stay_in_the_owner_only_report(self):
        os.utime(self.put("Jordan Example IEP/notes `x`\nfake.txt"), (0, 0))     # old, so it is listed
        out = self.run_map()
        self.assertNotIn("Jordan", json.dumps(out))
        text = self.report(out)
        self.assertIn("Jordan Example IEP", text)
        self.assertIn("notes 'x'?fake.txt", text)
        for path in (out["report"], os.path.join(self.home, "ChiefReports", "data", "phase6-icloud.json")):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(out["report"])).st_mode), 0o700)

    def test_an_open_reports_folder_is_closed_to_others(self):
        os.mkdir(os.path.join(self.home, "ChiefReports"), 0o755)
        os.chmod(os.path.join(self.home, "ChiefReports"), 0o755)
        self.run_map()
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.home, "ChiefReports")).st_mode), 0o700)

    def test_stop_is_checked_at_every_folder(self):
        os.makedirs(os.path.join(self.drive, "empty", "folders"))
        calls = []
        self.run_map(beat=lambda: calls.append(1))
        self.assertEqual(len(calls), 4)      # before the run, then each of the three folders

    def test_a_linked_reports_folder_is_refused(self):
        os.symlink(self.drive, os.path.join(self.home, "ChiefReports"))
        with self.assertRaises(M.MapError):
            self.run_map()

    def test_stop_ends_the_walk_and_writes_nothing(self):
        self.put("a.txt")

        def stop():
            raise RuntimeError("stopped")
        with self.assertRaises(RuntimeError):
            self.run_map(beat=stop)
        self.assertFalse(os.path.exists(os.path.join(self.home, "ChiefReports")))


class GDriveTests(Base):
    def mount(self, account):
        path = os.path.join(self.home, "Library", "CloudStorage", "GoogleDrive-" + account)
        os.makedirs(path)
        return path

    def test_contents_are_never_read(self):
        self.put("a.txt", base=self.mount("someone@example.com"))
        with mock.patch.object(M, "hash_local", side_effect=AssertionError("read")):
            out = self.run_map("gdrive")
        self.assertEqual((out["files"], out["hashed_files"]), (1, 0))
        self.assertNotIn("example.com", json.dumps(out) + self.report(out))

    def test_two_mounts_need_an_answer_and_school_is_refused(self):
        self.mount("me@example.com")
        school = "teacher@" + M.SCHOOL_DOMAINS[0]
        self.mount(school)
        for account in (None, school, "nobody@example.com"):
            with self.assertRaises(M.MapError) as caught:
                self.run_map("gdrive", account=account)
            self.assertNotIn("@", str(caught.exception))
        self.assertEqual(self.run_map("gdrive", account="me@example.com")["files"], 0)


class NasTests(Base):
    MOUNTS = ("//me@nas.local/Media on /Volumes/Media (smbfs, nodev, nosuid)\n"
              "//me@far.example.com/x on /Volumes/x (smbfs)\n"
              "192.168.1.9:/vol on /Volumes/vol (nfs)\n"
              "//me@nas.local/tm on /Volumes/.timemachine/nas.local/tm (smbfs)\n"
              "/dev/disk1 on / (apfs, local)\n")

    def test_only_home_shares_are_used(self):
        points = M.network_shares(lambda argv: self.MOUNTS, lambda host: host != "far.example.com")
        self.assertEqual(points, ["/Volumes/Media", "/Volumes/vol"])

    def test_a_vpn_or_public_address_is_not_home(self):
        resolve = lambda ip: (lambda host: ip)
        wifi = lambda argv: "  interface: en0\n"
        self.assertTrue(M.on_home_network("nas", wifi, resolve("192.168.1.9")))
        self.assertFalse(M.on_home_network("nas", lambda argv: "  interface: utun4\n", resolve("192.168.1.9")))
        for address in ("100.101.1.1", "8.8.8.8", "127.0.0.1"):
            self.assertFalse(M.on_home_network("nas", wifi, resolve(address)), address)

    def test_sizes_capacity_and_backup_without_names_in_the_summary(self):
        share = os.path.join(self.home, "SecretShare")
        self.put("Folder/a.bin", "abc", base=share)
        snap = M.map_nas(M.Budget(), go, NOW, shares=lambda: [share],
                         backup=lambda: {"ok": True, "repos": [{"repo": "r", "result": "SUCCESS"}]})
        out = M.summary(snap)
        self.assertEqual((out["files"], out["bytes"], out["backup_repos_successful"]), (1, 3, 1))
        self.assertNotIn("SecretShare", json.dumps(out))
        self.assertIn("SecretShare", M.render({"nas": snap}, NOW))

    def test_no_share_and_unknown_backup(self):
        with self.assertRaises(M.MapError):
            M.map_nas(M.Budget(), go, NOW, shares=lambda: [])
        snap = M.map_nas(M.Budget(), go, NOW, shares=lambda: [self.drive], backup=lambda: {"ok": False})
        self.assertEqual(snap["state"], "PARTIAL")


class CommandTests(Base):
    def cli(self, *argv):
        from cos import cli
        out, err = io.StringIO(), io.StringIO()
        env = {"HOME": self.home}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["files", *argv])
        return code, out.getvalue() + err.getvalue()

    def test_an_unexpected_error_shows_no_name(self):
        with mock.patch.object(M, "run", side_effect=OSError("/x/Jordan Example.pdf")):
            code, text = self.cli("map", "icloud")
        self.assertEqual(code, 1)
        self.assertIn("OSError", text)
        self.assertNotIn("Jordan", text)

    def test_the_map_and_guardian_commands_both_exist(self):
        from cos import cli
        parser = cli.parser()
        self.assertIs(parser.parse_args(["files", "map", "nas"]).func, cli.cmd_files)
        self.assertIs(parser.parse_args(["guardian", "dry-run"]).func, cli.cmd_guardian)

    def test_stop_and_pause_are_obeyed(self):
        from cos.config import load_config
        with mock.patch.dict(os.environ, {"HOME": self.home}):
            state = str(load_config().state_dir)
        os.makedirs(os.path.join(state, "files"), exist_ok=True)
        with mock.patch.object(M, "forbid_downloads", side_effect=AssertionError("went on")):
            for flag, expected in ((os.path.join(state, "files", "PAUSE"), 1), (os.path.join(state, "STOP"), 3)):
                with open(flag, "w") as f:
                    f.write("x")
                code, text = self.cli("map", "icloud")
                self.assertEqual(code, expected, text)


if __name__ == "__main__":
    unittest.main()
