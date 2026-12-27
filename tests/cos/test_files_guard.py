"""Dependency guard tests, ported from mac-storage-optimization/cleanup36/tests/test_dependency_guard.py
(workspace commit ca34ac8) with generic names. Everything happens inside a temp fixture home.
The four guarded-fileops tests in the source belong to the operation engine and arrive with it."""
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cos.files.guard import Guard, GuardConfig  # noqa: E402

MACOS_ONLY = unittest.skipUnless(sys.platform == "darwin", "needs APFS name folding or /usr/sbin/lsof")
APOS = "’"  # curly apostrophe, as macOS writes it in a computer name


def tree_digest(root):
    h = hashlib.sha256()
    for dp, dns, fns in sorted(os.walk(root)):
        dns.sort()
        for n in sorted(fns + dns):
            p = os.path.join(dp, n)
            h.update(p.encode())
            if os.path.islink(p):
                h.update(os.readlink(p).encode())
            elif os.path.isfile(p):
                h.update(open(p, "rb").read())
    return h.hexdigest()


class GuardFixture(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="cosguard-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        H = self.home
        self.etc = os.path.join(H, ".local/share/restic-nas/etc"); os.makedirs(self.etc)
        self.la = os.path.join(H, "Library/LaunchAgents"); os.makedirs(self.la)
        self.projects = os.path.join(H, "Projects"); os.makedirs(self.projects)
        # iCloud-style Documents folders with curly apostrophes (the 3.1 regression)
        self.docs = os.path.join(H, "Documents")
        self.merge1 = os.path.join(self.docs, f"Documents - Sam{APOS}s MacBook Pro")
        self.merge2 = os.path.join(self.docs, f"Documents - Sam{APOS}s MacBook Pro - 2")
        for d in (os.path.join(self.merge1, "Writing Units"), os.path.join(self.merge1, "Grammar"),
                  os.path.join(self.merge2, "Saxon Math Renderer", "Lesson Packages")):
            os.makedirs(d)
            open(os.path.join(d, "a.txt"), "w").close()
        self.covered = os.path.join(H, "Projects", "covered-root"); os.makedirs(os.path.join(self.covered, "sub"))
        open(os.path.join(self.covered, "sub", "file.txt"), "w").close()
        self.covered2 = os.path.join(H, "Projects", "covered-two"); os.makedirs(self.covered2)
        self.uncovered = os.path.join(H, "Review"); os.makedirs(self.uncovered)
        # manifests (NFC, as written by the backup tooling)
        self.cur_manifest = os.path.join(self.etc, "curriculum-paths.txt")
        lines = ["/nonexistent/placeholder"] * 14 + [
            os.path.join(self.merge1, "Writing Units"), os.path.join(self.merge1, "Grammar"),
            os.path.join(self.merge2, "Saxon Math Renderer", "Lesson Packages")]
        open(self.cur_manifest, "w").write("\n".join(unicodedata.normalize("NFC", l) for l in lines) + "\n")
        open(os.path.join(self.etc, "dev-paths.txt"), "w").write(f"{self.covered}\n{self.covered2}\n")
        # a scheduled job and the script it runs
        self.jobdir = os.path.join(H, "Tools", "job"); os.makedirs(self.jobdir)
        self.data = os.path.join(H, "Data", "inputs"); os.makedirs(self.data)
        self.script = os.path.join(self.jobdir, "run.sh")
        open(self.script, "w").write(f"#!/bin/bash\ncd \"$HOME/Data/inputs\" && ls {self.data}/x\nfind $HOME/Vague/$NAME/stuff\n")
        os.chmod(self.script, 0o755)
        with open(os.path.join(self.la, "com.test.job.plist"), "wb") as f:
            plistlib.dump({"Label": "com.test.job", "ProgramArguments": ["/bin/bash", self.script],
                           "WorkingDirectory": self.jobdir}, f)
        self.protected = os.path.join(H, "Projects", "protected-project"); os.makedirs(self.protected)

    def cfg(self, **kw):
        base = dict(home=self.home, restic_etc=self.etc, restic_bin=os.path.join(self.home, "nobin"),
                    launch_agents=self.la, projects=self.projects, home_bin=os.path.join(self.home, "bin"),
                    opencode_db=os.path.join(self.home, "none.db"), app_workspace_dirs=(),
                    protected=(self.protected,), scan_processes=False)
        base.update(kw)
        return GuardConfig(**base)

    def guard(self, **kw):
        return Guard(self.cfg(**kw)).load()

    def assertVerdict(self, dec, verdict, needle=None):
        self.assertEqual(dec.verdict, verdict, dec.summary())
        if needle:
            self.assertTrue(any(needle in r for r in dec.reasons), dec.summary())


class TestBackupManifestProtection(GuardFixture):
    def test_regression_31_replay_blocks_both_merge_folders(self):
        g = self.guard()
        for folder in (self.merge1, self.merge2):
            dec = g.check("move", folder, os.path.join(self.uncovered, os.path.basename(folder)))
            self.assertVerdict(dec, "BLOCK", "BACKUP_SOURCE_ANCESTOR")
            self.assertTrue(any("curriculum-paths.txt:1" in r for r in dec.reasons))

    def test_exact_backup_source_root(self):
        self.assertVerdict(self.guard().check("move", self.covered, os.path.join(self.uncovered, "x")),
                           "BLOCK", "BACKUP_SOURCE_EXACT")
        self.assertVerdict(self.guard().check("delete", self.covered), "BLOCK", "BACKUP_SOURCE_EXACT")

    def test_parent_directory_of_source(self):
        self.assertVerdict(self.guard().check("delete", self.docs), "BLOCK", "BACKUP_SOURCE_ANCESTOR")

    def test_child_moved_within_covered_root_is_safe(self):
        dec = self.guard().check("move", os.path.join(self.covered, "sub", "file.txt"),
                                 os.path.join(self.covered, "file.txt"))
        self.assertVerdict(dec, "ALLOW")

    def test_child_moved_to_other_covered_root_is_safe(self):
        dec = self.guard().check("move", os.path.join(self.covered, "sub"), os.path.join(self.covered2, "sub"))
        self.assertVerdict(dec, "ALLOW")

    def test_child_moved_out_of_coverage_needs_review(self):
        dec = self.guard().check("move", os.path.join(self.covered, "sub"), os.path.join(self.uncovered, "sub"))
        self.assertVerdict(dec, "REVIEW", "COVERAGE_CHANGE")


class TestNormalization(GuardFixture):
    @MACOS_ONLY
    def test_unicode_nfd_input_matches_nfc_manifest(self):
        nfd = unicodedata.normalize("NFD", self.merge1)
        self.assertVerdict(self.guard().check("delete", nfd), "BLOCK", "BACKUP_SOURCE_ANCESTOR")

    def test_curly_apostrophe_not_confused_with_straight(self):
        straight = os.path.join(self.docs, "Documents - Sam's MacBook Pro")
        os.makedirs(straight)
        self.assertVerdict(self.guard().check("move", straight, os.path.join(self.uncovered, "s")), "ALLOW")

    @MACOS_ONLY
    def test_case_insensitive_match(self):
        upper = self.covered.replace("covered-root", "COVERED-ROOT")
        self.assertVerdict(self.guard().check("delete", upper), "BLOCK", "BACKUP_SOURCE_EXACT")

    def test_manifest_with_tilde_and_home_var(self):
        open(os.path.join(self.etc, "extra-paths.txt"), "w").write("~/Review\n$HOME/Data\n")
        g = self.guard()
        self.assertVerdict(g.check("delete", self.uncovered), "BLOCK", "BACKUP_SOURCE_EXACT")
        self.assertVerdict(g.check("delete", os.path.join(self.home, "Data")), "BLOCK", "BACKUP_SOURCE_EXACT")


class TestSymlinks(GuardFixture):
    def test_manifest_entry_through_symlink_resolves(self):
        link = os.path.join(self.home, "linked-covered")
        os.symlink(self.covered, link)
        open(os.path.join(self.etc, "dev-paths.txt"), "w").write(f"{link}\n")
        self.assertVerdict(self.guard().check("move", self.covered, os.path.join(self.uncovered, "c")),
                           "BLOCK", "BACKUP_SOURCE_EXACT")

    def test_source_reached_through_symlinked_parent_blocked(self):
        link = os.path.join(self.home, "via-link")
        os.symlink(self.uncovered, link)
        os.makedirs(os.path.join(self.uncovered, "item"))
        self.assertVerdict(self.guard().check("move", os.path.join(link, "item"), os.path.join(self.home, "item")),
                           "BLOCK", "UNSAFE_SYMLINK_TRAVERSAL")

    def test_destination_through_symlink_blocked(self):
        link = os.path.join(self.home, "dest-link"); os.symlink(self.uncovered, link)
        os.makedirs(os.path.join(self.home, "free"))
        self.assertVerdict(self.guard().check("move", os.path.join(self.home, "free"), os.path.join(link, "free")),
                           "BLOCK", "UNSAFE_SYMLINK_TRAVERSAL")

    def test_symlink_object_evaluated_by_its_location(self):
        link = os.path.join(self.uncovered, "shortcut-to-covered"); os.symlink(self.covered, link)
        self.assertVerdict(self.guard().check("move", link, os.path.join(self.home, "shortcut")), "ALLOW")


class TestStructuralRejections(GuardFixture):
    def test_source_equals_destination(self):
        self.assertVerdict(self.guard().check("move", self.uncovered, self.uncovered), "BLOCK", "SOURCE_EQUALS_DESTINATION")

    def test_destination_inside_source(self):
        self.assertVerdict(self.guard().check("move", self.uncovered, os.path.join(self.uncovered, "deeper", "x")),
                           "BLOCK", "DESTINATION_INSIDE_SOURCE")

    def test_name_collision_is_review_not_dup(self):
        a = os.path.join(self.home, "a"); os.makedirs(a)
        os.makedirs(os.path.join(self.uncovered, "a"))
        self.assertVerdict(self.guard().check("move", a, os.path.join(self.uncovered, "a")), "REVIEW", "NAME_COLLISION")

    def test_protected_paths(self):
        g = self.guard()
        self.assertVerdict(g.check("delete", self.protected), "BLOCK", "PROTECTED_PATH")
        self.assertVerdict(g.check("delete", self.projects), "BLOCK", "PROTECTED_PATH")

    def test_missing_source(self):
        self.assertVerdict(self.guard().check("delete", os.path.join(self.home, "nope")), "BLOCK", "SOURCE_MISSING")


class TestFailClosed(GuardFixture):
    def test_missing_manifest_directory(self):
        shutil.rmtree(self.etc)
        self.assertVerdict(Guard(self.cfg()).check("delete", self.uncovered), "BLOCK", "UNKNOWN_DEPENDENCY_STATE")

    def test_no_manifests(self):
        for f in os.listdir(self.etc):
            os.remove(os.path.join(self.etc, f))
        self.assertVerdict(Guard(self.cfg()).check("delete", self.uncovered), "BLOCK", "UNKNOWN_DEPENDENCY_STATE")

    def test_unreadable_manifest(self):
        os.chmod(self.cur_manifest, 0)
        self.addCleanup(os.chmod, self.cur_manifest, 0o644)
        self.assertVerdict(Guard(self.cfg()).check("delete", self.uncovered), "BLOCK", "manifest unreadable")

    def test_undecodable_manifest(self):
        open(os.path.join(self.etc, "bad-paths.txt"), "wb").write(b"\xff\xfe/Users/x\n")
        self.assertVerdict(Guard(self.cfg()).check("delete", self.uncovered), "BLOCK", "UNKNOWN_DEPENDENCY_STATE")

    def test_corrupt_launch_agent(self):
        open(os.path.join(self.la, "com.broken.plist"), "w").write("<plist><dict><key>")
        self.assertVerdict(Guard(self.cfg()).check("delete", self.uncovered), "BLOCK", "LaunchAgent unreadable")

    def test_unreadable_launch_agents_dir(self):
        os.chmod(self.la, 0)
        self.addCleanup(os.chmod, self.la, 0o755)
        self.assertVerdict(Guard(self.cfg()).check("delete", self.uncovered), "BLOCK", "UNKNOWN_DEPENDENCY_STATE")

    def test_optional_source_failure_downgrades_allow_to_review(self):
        g = self.guard()
        g.warnings.append("simulated optional failure")
        self.assertVerdict(g.check("move", os.path.join(self.covered, "sub", "file.txt"),
                                   os.path.join(self.covered, "f2.txt")), "REVIEW", "INCOMPLETE_DEPENDENCY_SCAN")


class TestScheduledAndGit(GuardFixture):
    def test_launch_agent_script_and_workdir(self):
        g = self.guard()
        self.assertVerdict(g.check("move", self.jobdir, os.path.join(self.uncovered, "job")), "BLOCK", "LAUNCH_AGENT_EXACT")
        self.assertVerdict(g.check("delete", os.path.join(self.home, "Tools")), "BLOCK", "LAUNCH_AGENT_ANCESTOR")

    def test_path_used_inside_scheduled_script(self):
        g = self.guard()
        self.assertVerdict(g.check("move", os.path.join(self.home, "Data"), os.path.join(self.uncovered, "Data")),
                           "BLOCK", "SCHEDULED_SCRIPT_ANCESTOR")

    def test_uncertain_variable_path_needs_review(self):
        vague = os.path.join(self.home, "Vague"); os.makedirs(vague)
        self.assertVerdict(self.guard().check("delete", vague), "REVIEW", "UNCERTAIN_REFERENCE")

    def _git(self, *a, cwd):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                       env={"PATH": "/usr/bin:/bin", "HOME": self.home, "GIT_CONFIG_NOSYSTEM": "1",
                            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})

    def test_git_worktrees(self):
        repo = os.path.join(self.projects, "repo"); os.makedirs(repo)
        self._git("init", "-q", cwd=repo)
        open(os.path.join(repo, "f.txt"), "w").write("x")
        self._git("add", ".", cwd=repo); self._git("commit", "-qm", "c", cwd=repo)
        wt = os.path.join(self.projects, "repo-wt")
        self._git("worktree", "add", "-q", wt, cwd=repo)
        g = self.guard()
        self.assertVerdict(g.check("move", wt, os.path.join(self.uncovered, "wt")), "BLOCK", "GIT_WORKTREE")
        self.assertVerdict(g.check("move", repo, os.path.join(self.uncovered, "repo")), "BLOCK", "GIT_WORKTREE")
        # a worktree whose gitdir record lives in an unscanned repo is still caught by its .git file
        lone = os.path.join(self.uncovered, "lone"); os.makedirs(lone)
        open(os.path.join(lone, ".git"), "w").write("gitdir: /elsewhere/.git/worktrees/lone\n")
        self.assertVerdict(g.check("delete", self.uncovered), "BLOCK", "GIT_WORKTREE_LINK")
        # moving a file inside the repo, staying inside it, is fine
        os.makedirs(os.path.join(repo, "docs"))
        self.assertVerdict(g.check("move", os.path.join(repo, "f.txt"), os.path.join(repo, "docs", "f.txt")), "ALLOW")

    @MACOS_ONLY
    def test_process_working_directory(self):
        busy = os.path.join(self.home, "Busy"); os.makedirs(busy)
        p = subprocess.Popen(["/bin/sleep", "20"], cwd=busy)
        self.addCleanup(p.kill)
        time.sleep(0.3)
        self.assertVerdict(self.guard(scan_processes=True).check("move", busy, os.path.join(self.uncovered, "Busy")),
                           "BLOCK", "PROCESS_CWD_EXACT")


class TestNoSideEffectsAndFileOps(GuardFixture):
    def test_checks_never_modify_files(self):
        before = tree_digest(self.home)
        g = self.guard()
        for p in (self.merge1, self.covered, self.uncovered, self.jobdir, self.docs):
            g.check("move", p, os.path.join(self.uncovered, "zz"))
            g.check("delete", p)
        self.assertEqual(before, tree_digest(self.home))


class TestPortChanges(GuardFixture):
    def _move_inside_covered(self, g):
        return g.check("move", os.path.join(self.covered, "sub", "file.txt"), os.path.join(self.covered, "f2.txt"))

    def test_lsof_that_lists_nothing_downgrades_to_review(self):
        for tool in ("/usr/bin/false", "/usr/bin/true", os.path.join(self.home, "no-lsof")):
            with self.subTest(tool=tool):
                g = self.guard(scan_processes=True, lsof=tool)
                self.assertVerdict(self._move_inside_covered(g), "REVIEW", "INCOMPLETE_DEPENDENCY_SCAN")

    def test_extra_protected_file_blocks(self):
        extra = os.path.join(self.home, "protected-paths.txt")
        open(extra, "w").write("# mine\n~/Review\n")
        g = self.guard(extra_protected_file=extra)
        self.assertVerdict(g.check("delete", self.uncovered), "BLOCK", "PROTECTED_PATH")

    def test_absent_extra_protected_file_is_fine(self):
        g = self.guard(extra_protected_file=os.path.join(self.home, "none.txt"))
        self.assertVerdict(self._move_inside_covered(g), "ALLOW")

    def test_unreadable_extra_protected_file_blocks_everything(self):
        extra = os.path.join(self.home, "protected-paths.txt")
        open(extra, "w").write("~/Review\n")
        os.chmod(extra, 0)
        self.addCleanup(os.chmod, extra, 0o644)
        dec = Guard(self.cfg(extra_protected_file=extra)).check("delete", self.uncovered)
        self.assertVerdict(dec, "BLOCK", "protected-paths file unreadable")

    def test_launch_agent_script_written_with_home_var_is_read(self):
        with open(os.path.join(self.la, "com.test.tilde.plist"), "wb") as f:
            plistlib.dump({"Label": "t", "ProgramArguments": ["/bin/bash", "$HOME/Tools/other/go.sh"]}, f)
        other = os.path.join(self.home, "Tools", "other")
        needed = os.path.join(self.home, "Needed")
        os.makedirs(other)
        os.makedirs(needed)
        open(os.path.join(other, "go.sh"), "w").write(f"ls {needed}/x\n")
        self.assertVerdict(self.guard().check("delete", needed), "BLOCK", "SCHEDULED_SCRIPT_ANCESTOR")


if __name__ == "__main__":
    unittest.main(verbosity=2)
