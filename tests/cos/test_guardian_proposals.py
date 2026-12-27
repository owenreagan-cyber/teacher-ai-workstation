import os
import tempfile
import time
import unittest
from types import SimpleNamespace

from cos.guardian import proposals as G

DAY = 86400


class ProposalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.later = time.time() + 400 * DAY        # everything written now is old by then

    def put(self, rel, data="x"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data)
        return path

    def names(self, requests):
        return sorted(os.path.relpath(r["src"], self.root) for r in requests)

    def test_downloads_takes_only_old_finished_files_at_the_top(self):
        for rel in ("a.pdf", ".hidden", "b.crdownload", "Folder/c.pdf"):
            self.put(rel)
        os.symlink(self.put("Folder/d.pdf"), os.path.join(self.root, "link.pdf"))
        self.assertEqual(self.names(G.downloads(self.root, self.later)), ["a.pdf"])
        self.assertEqual(G.downloads(self.root, time.time() + 10 * DAY), [])

    def test_an_old_date_on_a_new_arrival_is_not_enough(self):
        os.utime(self.put("new.pdf"), (0, 0))
        self.assertEqual(G.downloads(self.root, time.time() + DAY), [])

    def test_old_files_need_a_last_used_date(self):
        old, unknown, recent = self.put("old.txt"), self.put("unknown.txt"), self.put("recent.txt")
        used = {old: self.later - 400 * DAY, unknown: None, recent: self.later - DAY}
        requests, notes = G.old_files([self.root], self.later, last_used=lambda paths: used)
        self.assertEqual(self.names(requests), ["old.txt"])
        self.assertEqual(notes, {"complete": True, "unknown_last_used": 1})

    def test_code_libraries_quarantine_and_skipped_folders_are_left_alone(self):
        for rel in ("repo/.git/x", "repo/a.txt", "node_modules/b.txt", "Lib.photoslibrary/c.jpg",
                    "99 - Potential Deletion Review/d.txt", "Downloads/e.txt"):
            self.put(rel)
        requests, _ = G.old_files([self.root], self.later, last_used=lambda p: {x: 0.0 for x in p},
                                  skip=(os.path.join(self.root, "Downloads"),))
        self.assertEqual(requests, [])

    def test_school_files_are_marked_for_the_longer_hold(self):
        self.put("Grade 4/quiz.txt")
        self.put("song.mp3")
        flags = {os.path.basename(r["src"]): r["school"] for r in G.old_files(
            [self.root], self.later, last_used=lambda p: {x: 0.0 for x in p})[0]}
        self.assertEqual(flags, {"quiz.txt": True, "song.mp3": False})

    def test_spotlight_answers(self):
        def run(argv, timeout):
            return SimpleNamespace(returncode=0, stdout="2020-01-02 03:04:05 +0000\0(null)")
        found = G.spotlight_last_used(["/a", "/b"], run)
        self.assertEqual((time.gmtime(found["/a"])[:3], found["/b"]), ((2020, 1, 2), None))
        short = G.spotlight_last_used(["/a", "/b"], lambda a, timeout: SimpleNamespace(returncode=0, stdout="x"))
        self.assertEqual(short, {"/a": None, "/b": None})

    def test_one_batch_takes_the_largest_that_fit(self):
        requests = [{"size": s} for s in (5, 50, 20, 30)]
        self.assertEqual([r["size"] for r in G.fit(requests, 2, 75)], [50, 20])


if __name__ == "__main__":
    unittest.main()
