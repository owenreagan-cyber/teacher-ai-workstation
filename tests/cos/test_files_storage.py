"""Storage screen numbers, on synthetic folders with a fake disk reading."""
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

from cos.files import storage_view as S
from cos.files.reader.limits import Limits
from cos.tools import CmdResult

DF = "Filesystem 1024-blocks Used Available Capacity\n/dev/x 104857600 94371840 10485760 90% /x\n"


def fake_run(argv, timeout=5, cwd=None):
    if argv[0] == "/bin/df":
        return CmdResult(0, DF)
    return CmdResult(1, "")


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="files-storage-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.state = os.path.join(self.tmp, "lib"), os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        self.put("a/small.txt", 10)

    def put(self, rel, size):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * size)

    def take(self, day, **kw):
        return S.measure([self.root], self.state, run=fake_run,
                         now=datetime(2027, 1, day, tzinfo=timezone.utc), **kw)

    def test_reading_and_level(self):
        sample = self.take(1)["sample"]
        self.assertEqual((sample["level"], sample["disk_free_pct"]), ("amber", 10.0))
        self.assertIsNotNone(sample["vm_used_gb"])

    def test_growth_is_between_complete_measurements(self):
        self.take(1)
        self.put("b/big.txt", 5000)
        self.take(2)
        view = S.summary(self.state)
        self.assertEqual(len(view["trend"]), 2)
        self.assertNotIn("folders", view["trend"][0])
        top = {g["folder"]: g["grew_bytes"] for g in view["growth"]}
        self.assertEqual(top[os.path.join(self.root, "b")], 5000)
        self.assertNotIn(os.path.join(self.root, "a"), top)

    def test_a_cut_short_walk_keeps_no_folder_sizes(self):
        self.put("b/two.txt", 1)
        taken = self.take(1, limits=Limits(max_files=1))
        self.assertIn("could not verify", taken["problem"])
        self.assertNotIn("folders", taken["sample"])

    def test_many_skipped_entries_do_not_make_the_walk_unverifiable(self):
        for i in range(3):
            os.symlink("a", os.path.join(self.root, f"link{i}"))
        taken = self.take(1, limits=Limits(max_skipped_records=1))
        self.assertEqual(taken["problem"], "")
        self.assertIn("folders", taken["sample"])

    def test_without_folders_only_the_disk_is_read(self):
        taken = S.measure([], self.state, run=fake_run)
        self.assertEqual(taken["problem"], "")
        self.assertNotIn("folders", taken["sample"])

    def test_an_unreadable_disk_is_said_so(self):
        taken = S.measure([], self.state, run=lambda *a, **k: CmdResult(1, ""))
        self.assertIn("could not verify", taken["problem"])

    def test_history_is_capped(self):
        for _ in range(S.HISTORY_CAP + 3):
            S.measure([], self.state, run=fake_run)
        self.assertEqual(len(S.history(self.state)), S.HISTORY_CAP)


if __name__ == "__main__":
    unittest.main()
