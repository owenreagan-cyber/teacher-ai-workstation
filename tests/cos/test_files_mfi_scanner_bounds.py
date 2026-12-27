# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): tests/test_scanner_bounds.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Independent traversal limits, partial-scan reporting and concurrent-change behaviour.

All tests are bounded: the largest on-disk fixture is 1,500 empty files; very large
directories are simulated with a lazy fake listing instead of being created.
"""
import itertools
import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cos.files.reader.limits import HARD_MAX_SCAN_SECONDS, Limits
from cos.files.reader import scanner as sc
from cos.files.reader.paths import Allowlist
from cos.files.reader.scanner import ScanBudget, Scanner
from cos.files.classify.privacy import load_policy

POLICY = load_policy()


class Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="mfi-bounds-")
        self.root = Path(os.path.realpath(self._tmp)) / "root"
        self.root.mkdir()

    def tearDown(self):
        for dirpath, dirnames, _ in os.walk(self._tmp):
            for d in dirnames:
                p = os.path.join(dirpath, d)
                if not os.path.islink(p):
                    os.chmod(p, 0o700)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def touch(self, rel: str, data: str = "") -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data)
        return p

    def scan(self, budget=None, hash_files=False, **kw):
        lim = Limits(**kw)
        pol = POLICY if not hash_files else load_policy(
            None, extra_docs=[({"content": {"approved_roots": [str(self.root)]}}, "test")])
        return Scanner(Allowlist([self.root]), lim, policy=pol, budget=budget, hash_files=hash_files).scan()


class LimitTests(Tree):
    def test_complete_scan_is_complete(self):
        for i in range(5):
            self.touch(f"d{i}/f{i}.txt")
        res = self.scan()
        self.assertEqual(res.completeness, "COMPLETE")
        self.assertEqual(res.limits_reached, [])
        self.assertFalse(res.truncated)

    def test_max_files(self):
        for i in range(20):
            self.touch(f"f{i:02}.txt")
        res = self.scan(max_files=7)
        self.assertEqual(len(res.entries), 7)
        self.assertEqual((res.completeness, res.limits_reached), ("PARTIAL", ["max_files"]))

    def test_max_depth_marks_partial(self):
        self.touch("a/b/c/d/e/deep.txt")
        res = self.scan(max_depth=2)
        self.assertNotIn("a/b/c/d/e/deep.txt", {e.rel_path for e in res.entries})
        self.assertIn("max_depth", res.limits_reached)
        self.assertEqual(res.completeness, "PARTIAL")

    def test_max_entries_visited_counts_excluded_entries(self):
        # 1,500 entries the scanner examines but never records (restricted names)
        for i in range(1500):
            self.touch(f"roster {i:04}.txt")
        self.touch("zz real.txt")
        res = self.scan(max_entries_visited=300)
        self.assertEqual(res.entries_visited, 300)
        self.assertEqual(len(res.entries), 0)
        self.assertEqual(sum(res.privacy_excluded.values()), 300)
        self.assertEqual((res.completeness, res.limits_reached), ("PARTIAL", ["max_entries_visited"]))

    def test_max_directories_visited(self):
        for i in range(30):
            self.touch(f"dir{i:02}/x.txt")
        res = self.scan(max_directories_visited=5)
        self.assertEqual(res.dirs_visited, 5)
        self.assertIn("max_directories_visited", res.limits_reached)
        self.assertEqual(res.completeness, "PARTIAL")

    def test_max_skipped_records_bounds_storage_not_coverage(self):
        target = self.touch("target.txt")
        for i in range(60):
            os.symlink(target, self.root / f"link{i:02}")
        res = self.scan(max_skipped_records=10)
        self.assertEqual(len(res.skipped), 10)
        self.assertEqual(res.skipped_overflow, {"SYMLINK_NOT_FOLLOWED": 50})
        self.assertEqual(len(res.entries), 61)                 # every item still inventoried
        self.assertIn("max_skipped_records", res.limits_reached)
        self.assertEqual(res.completeness, "COMPLETE")         # detail truncated, coverage complete
        self.assertEqual(res.counts()["skipped"], 60)

    def test_max_entries_per_directory_on_disk(self):
        for i in range(1200):
            self.touch(f"flat/f{i:04}.txt")
        res = self.scan(max_entries_per_directory=100, max_files=5000)
        self.assertEqual(sum(1 for e in res.entries if e.rel_path.startswith("flat/")), 100)
        self.assertIn("max_entries_per_directory", res.limits_reached)
        self.assertTrue(any(s.reason == sc.SKIP_DIR_TRUNCATED for s in res.skipped))
        self.assertEqual(res.completeness, "PARTIAL")

    def test_huge_directory_listing_is_never_materialised(self):
        """A simulated directory with 10 million entries: only max_entries_per_directory + 1 are pulled."""
        consumed = itertools.count()

        class FakeEntry:
            def __init__(self, n):
                self.name = f"ghost{n:08}.txt"

        class FakeIter:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def __iter__(self):
                for n in range(10_000_000):
                    next(consumed)
                    yield FakeEntry(n)

        real_scandir = os.scandir
        with mock.patch.object(sc.os, "scandir", side_effect=lambda fd: FakeIter() if isinstance(fd, int)
                               else real_scandir(fd)):
            res = self.scan(max_entries_per_directory=50)
        self.assertEqual(next(consumed), 51)
        self.assertIn("max_entries_per_directory", res.limits_reached)
        self.assertEqual(res.entries, [])          # ghosts do not exist: recorded as unreadable, never crash

    def test_time_limit_with_fake_clock(self):
        for i in range(50):
            self.touch(f"f{i:02}.txt", "x")
        ticks = itertools.count()
        budget = ScanBudget(Limits(max_scan_seconds=10), clock=lambda: next(ticks) * 1.0)
        res = self.scan(budget=budget, max_scan_seconds=10)
        self.assertLess(len(res.entries), 50)
        self.assertIn("max_scan_seconds", res.limits_reached)
        self.assertEqual(res.completeness, "PARTIAL")

    def test_interrupted_scan_keeps_partial_results(self):
        for i in range(20):
            self.touch(f"f{i:02}.txt")
        real_visit = Scanner._visit
        calls = itertools.count()

        def visit(self_, *a, **kw):
            if next(calls) == 8:
                raise KeyboardInterrupt
            return real_visit(self_, *a, **kw)

        with mock.patch.object(Scanner, "_visit", visit):
            res = self.scan()
        self.assertTrue(res.interrupted)
        self.assertEqual(res.completeness, "INTERRUPTED")
        self.assertEqual(len(res.entries), 8)

    def test_limits_validated_with_hard_maxima(self):
        for bad in ({"max_entries_visited": 0}, {"max_entries_visited": 10**9}, {"max_directories_visited": 0},
                    {"max_skipped_records": -1}, {"max_entries_per_directory": 0},
                    {"max_scan_seconds": HARD_MAX_SCAN_SECONDS + 1}, {"max_files": True}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Limits(**bad).validate()


class ChangeDuringScanTests(Tree):
    def test_unreadable_directory_is_a_coverage_gap(self):
        self.touch("open/a.txt")
        self.touch("locked/b.txt")
        os.chmod(self.root / "locked", 0)
        res = self.scan()
        self.assertTrue(any(s.reason == sc.SKIP_UNREADABLE for s in res.skipped))
        self.assertEqual(res.coverage_gaps, 1)
        self.assertEqual(res.completeness, "PARTIAL")

    def test_directory_swapped_for_symlink_after_discovery_is_not_entered(self):
        self.touch("sub/inside.txt")
        outside = Path(self._tmp) / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("never read")
        real_visit = Scanner._visit

        def visit(self_, res, dfd, name, path, root, depth):
            out = real_visit(self_, res, dfd, name, path, root, depth)
            if name == "sub" and out:
                os.rename(path, path + "-old")
                os.symlink(outside, path)
            return out

        with mock.patch.object(Scanner, "_visit", visit):
            res = self.scan()
        names = {e.meta.name for e in res.entries}
        self.assertNotIn("secret.txt", names)
        self.assertNotIn("inside.txt", names)
        self.assertEqual(res.completeness, "PARTIAL")

    def test_directory_replaced_by_another_directory_is_not_entered(self):
        self.touch("sub/inside.txt")
        real_visit = Scanner._visit

        def visit(self_, res, dfd, name, path, root, depth):
            out = real_visit(self_, res, dfd, name, path, root, depth)
            if name == "sub" and out:
                os.rename(path, path + "-old")
                os.mkdir(path)
                Path(path, "planted.txt").write_text("planted")
            return out

        with mock.patch.object(Scanner, "_visit", visit):
            res = self.scan()
        self.assertTrue(any(s.reason == sc.SKIP_CHANGED for s in res.skipped))
        self.assertNotIn("planted.txt", {e.meta.name for e in res.entries})

    def test_files_vanishing_and_appearing_mid_scan(self):
        for i in range(10):
            self.touch(f"f{i}.txt", "x")
        real_visit = Scanner._visit

        def visit(self_, res, dfd, name, path, root, depth):
            if name == "f3.txt":
                for j in (4, 5, 6):
                    os.remove(self.root / f"f{j}.txt")
                (self.root / "late.txt").write_text("new")
            return real_visit(self_, res, dfd, name, path, root, depth)

        with mock.patch.object(Scanner, "_visit", visit):
            res = self.scan()
        names = {e.meta.name for e in res.entries}
        self.assertTrue({"f0.txt", "f3.txt", "f9.txt"} <= names)
        self.assertFalse({"f4.txt", "f5.txt", "f6.txt"} & names)
        self.assertEqual(sum(s.reason == sc.SKIP_UNREADABLE for s in res.skipped), 3)

    def test_file_replaced_before_hashing_is_not_hashed(self):
        f = self.touch("a.txt", "original")
        real_read_meta = sc.md.read_meta

        def read_meta(path, st=None, **kw):
            m = real_read_meta(path, st, **kw)
            if path.endswith("a.txt"):
                os.rename(f, str(f) + ".old")
                f.write_text("replacement")
            return m

        with mock.patch.object(sc.md, "read_meta", read_meta):
            res = self.scan(hash_files=True)
        e = next(e for e in res.entries if e.meta.name == "a.txt")
        self.assertIsNone(e.sha256)
        self.assertTrue(e.hash_status.startswith("ERROR"))

    def test_cloud_placeholder_never_opened(self):
        self.touch(".Lesson.pdf.icloud", "stub")
        with mock.patch.object(sc, "open_user_file_readonly", side_effect=AssertionError("opened")) as m1, \
                mock.patch.object(sc.md, "open_user_file_readonly", side_effect=AssertionError("opened")) as m2:
            res = Scanner(Allowlist([self.root]), Limits(), policy=POLICY, hash_files=True).scan()
        self.assertTrue(all(e.meta.is_placeholder for e in res.entries) and res.entries)
        self.assertEqual(res.entries[0].hash_status, "SKIPPED_PLACEHOLDER")
        m1.assert_not_called()
        m2.assert_not_called()



class StatSanity(unittest.TestCase):
    def test_fixture_dirs_restored(self):
        self.assertTrue(stat.S_ISDIR(os.stat(tempfile.gettempdir()).st_mode))


if __name__ == "__main__":
    unittest.main()
