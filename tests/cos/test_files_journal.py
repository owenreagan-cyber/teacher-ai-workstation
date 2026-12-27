"""Journal, rollback and crash recovery. Synthetic files in a temp folder only."""
import errno
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cos.files import journal as J  # noqa: E402


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="cosjournal-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.jdir = os.path.join(self.tmp, "journal")
        self.src = os.path.join(self.tmp, "in")
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.src)
        self.moves = []
        for n in range(3):
            p = os.path.join(self.src, f"f{n}.txt")
            self.write(p, f"file {n}")
            self.moves.append((p, os.path.join(self.out, "new", f"g{n}.txt")))

    def write(self, path, text):
        with open(path, "w") as f:
            f.write(text)

    def text(self, path):
        with open(path) as f:
            return f.read()

    def assertAllHome(self):
        for n, (src, dst) in enumerate(self.moves):
            self.assertEqual(self.text(src), f"file {n}")
            self.assertFalse(os.path.lexists(dst))
        self.assertFalse(os.path.lexists(self.out), "folders the batch made are removed")

    def assertAllMoved(self):
        for n, (src, dst) in enumerate(self.moves):
            self.assertEqual(self.text(dst), f"file {n}")
            self.assertFalse(os.path.lexists(src))

    def fail_at(self, point, index, exc=None):
        def fault(p, i):
            if (p, i) == (point, index):
                raise exc or OSError(errno.EIO, "injected")
        return fault

    def records(self, batch="b1"):
        return J.read(J.journal_path(self.jdir, batch))


class ApplyAndUndo(Fixture):
    def test_apply_then_undo(self):
        self.assertEqual(J.apply(self.jdir, "b1", self.moves)["status"], J.APPLIED)
        self.assertAllMoved()
        result = J.undo(self.jdir, "b1")
        self.assertEqual((result["status"], result["restored"]), (J.UNDONE, 3))
        self.assertAllHome()
        with self.assertRaises(J.Refused):
            J.undo(self.jdir, "b1")

    def test_journal_holds_before_state_before_the_first_move(self):
        seen = {}

        def check(i, src, dst):
            if i == 0:
                seen["ops"] = self.records()[0]["ops"]
                self.assertTrue(os.path.exists(src))
        J.apply(self.jdir, "b1", self.moves, plan_hash="h", check=check)
        self.assertEqual(len(seen["ops"]), 3)
        self.assertEqual(seen["ops"][2]["before"]["size"], 6)
        self.assertEqual(len(seen["ops"][2]["before"]["sha256"]), 64)
        self.assertEqual(self.records()[0]["plan_hash"], "h")
        self.assertEqual(os.stat(J.journal_path(self.jdir, "b1")).st_mode & 0o777, 0o600)

    def test_batch_id_cannot_be_reused_or_escape(self):
        J.apply(self.jdir, "b1", self.moves)
        J.undo(self.jdir, "b1")
        with self.assertRaises(J.Refused):
            J.apply(self.jdir, "b1", self.moves)
        for bad in ("../x", "", "a/b", ".hidden"):
            with self.assertRaises(J.Refused):
                J.apply(self.jdir, bad, self.moves)
        self.assertAllHome()

    def test_undo_reports_a_file_edited_since(self):
        J.apply(self.jdir, "b1", self.moves)
        with open(self.moves[0][1], "a") as f:
            f.write(" edited")
        result = J.undo(self.jdir, "b1")
        self.assertEqual(result["changed_since"], [self.moves[0][0]])
        self.assertEqual(self.text(self.moves[0][0]), "file 0 edited")

    def test_undo_never_overwrites(self):
        J.apply(self.jdir, "b1", self.moves)
        self.write(self.moves[1][0], "newcomer")
        result = J.undo(self.jdir, "b1")
        self.assertEqual(result["status"], J.STUCK)
        self.assertEqual(self.text(self.moves[1][0]), "newcomer")
        self.assertEqual(self.text(self.moves[1][1]), "file 1")
        os.remove(self.moves[1][0])
        self.assertEqual([r["status"] for r in J.recover(self.jdir)], [J.ROLLED_BACK])
        self.assertEqual(self.text(self.moves[1][0]), "file 1")


class Refusals(Fixture):
    def refuse(self, moves, needle):
        contents = [self.text(src) for src, _ in self.moves]
        with self.assertRaises(J.Refused) as cm:
            J.apply(self.jdir, "b1", moves)
        self.assertIn(needle, str(cm.exception))
        self.assertFalse(os.path.lexists(J.journal_path(self.jdir, "b1")))
        self.assertEqual([self.text(src) for src, _ in self.moves], contents, "sources are untouched")

    def test_existing_destination(self):
        os.makedirs(os.path.dirname(self.moves[0][1]))
        self.write(self.moves[0][1], "keep me")
        self.refuse(self.moves, "already exists")
        self.assertEqual(self.text(self.moves[0][1]), "keep me")

    def test_two_files_to_one_name(self):
        same = os.path.join(self.out, "X.txt")
        self.refuse([(self.moves[0][0], same), (self.moves[1][0], same.lower())], "twice")

    def test_chained_moves(self):
        self.refuse([(self.moves[0][0], self.moves[1][0] + "2"),
                     (self.moves[1][0] + "2", os.path.join(self.out, "y"))], "twice")

    def test_case_only_rename(self):
        self.refuse([(self.moves[0][0], self.moves[0][0].replace("f0", "F0"))], "only by case")

    def test_symlink_folder_and_missing_sources(self):
        link = os.path.join(self.src, "link")
        os.symlink(self.moves[0][0], link)
        dst = os.path.join(self.out, "z")
        self.refuse([(link, dst)], "not a regular file")
        self.refuse([(self.src, dst)], "not a regular file")
        self.refuse([(os.path.join(self.src, "none"), dst)], "cannot read")

    def test_relative_and_dotdot_paths(self):
        self.refuse([("in/f0.txt", "/tmp/x")], "absolute")
        self.refuse([(self.moves[0][0], self.out + "/../escape")], "absolute")

    def test_empty_batch(self):
        self.refuse([], "empty")


class Failures(Fixture):
    POINTS = [("before_move", 0), ("before_move", 2), ("after_move", 0), ("after_move", 2),
              ("after_done", 1), ("before_end", 3)]

    def test_every_injected_failure_rolls_the_whole_batch_back(self):
        for n, (point, i) in enumerate(self.POINTS):
            with self.subTest(point=point, i=i):
                with self.assertRaises(J.BatchFailed) as cm:
                    J.apply(self.jdir, f"b{n}", self.moves, fault=self.fail_at(point, i))
                self.assertEqual(cm.exception.result["status"], J.ROLLED_BACK)
                self.assertAllHome()

    def test_interrupt_rolls_back_and_still_propagates(self):
        with self.assertRaises(KeyboardInterrupt):
            J.apply(self.jdir, "b1", self.moves, fault=self.fail_at("after_move", 1, KeyboardInterrupt()))
        self.assertAllHome()

    def test_check_stops_the_batch_before_its_move(self):
        def check(i, src, dst):
            if i == 2:
                raise J.Refused("guard says no")
        with self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", self.moves, check=check)
        self.assertAllHome()

    def test_file_changed_after_the_plan_stops_the_batch(self):
        def check(i, src, dst):
            if i == 1:
                self.write(src, "changed")
        with self.assertRaises(J.BatchFailed) as cm:
            J.apply(self.jdir, "b1", self.moves, check=check)
        self.assertIn("changed since", cm.exception.result["reason"])
        self.assertEqual(self.text(self.moves[1][0]), "changed")
        self.assertEqual(self.text(self.moves[0][0]), "file 0")

    def test_destination_appearing_late_is_not_overwritten(self):
        def check(i, src, dst):
            if i == 1:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                self.write(dst, "late arrival")
        with self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", self.moves, check=check)
        self.assertEqual(self.text(self.moves[1][1]), "late arrival")
        self.assertEqual(self.text(self.moves[1][0]), "file 1")
        self.assertEqual(self.text(self.moves[0][0]), "file 0")

    def test_cross_volume_refuses_and_never_copies(self):
        real = J.rename_exclusive

        def exdev(src, dst):
            if src == self.moves[1][0]:
                raise OSError(errno.EXDEV, "cross-device")
            real(src, dst)
        with mock.patch.object(J, "rename_exclusive", exdev), self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", self.moves)
        self.assertAllHome()

    def test_full_disk_during_rollback_still_restores(self):
        real = J._append

        def append(path, record):
            if record["type"] in ("done", "rolled_back", "end"):
                raise OSError(errno.ENOSPC, "full")
            real(path, record)
        with mock.patch.object(J, "_append", append), self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", self.moves)
        self.assertAllHome()

    def test_short_writes_are_completed(self):
        real = os.write
        with mock.patch.object(J.os, "write", lambda fd, data: real(fd, bytes(data)[:7])):
            J.apply(self.jdir, "b1", self.moves)
        self.assertEqual(J.status(self.records()), J.APPLIED)
        self.assertEqual(J.undo(self.jdir, "b1")["status"], J.UNDONE)
        self.assertAllHome()

    def test_half_written_record_is_removed_and_the_batch_reversed(self):
        real, calls = os.write, []

        def write(fd, data):
            calls.append(1)
            if len(calls) == 6:                      # part of a record lands, then the disk is full
                real(fd, bytes(data)[:5])
                return 0
            return real(fd, data)
        with mock.patch.object(J.os, "write", write), self.assertRaises(J.BatchFailed) as cm:
            J.apply(self.jdir, "b1", self.moves)
        self.assertEqual(cm.exception.result["status"], J.ROLLED_BACK)
        self.assertEqual(J.status(self.records()), J.ROLLED_BACK)
        self.assertAllHome()

    def test_unreadable_journal_during_rollback_still_sends_files_home(self):
        with mock.patch.object(J, "read", side_effect=OSError(errno.EIO, "gone")), \
                self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", self.moves, fault=self.fail_at("after_move", 2))
        for n, (src, dst) in enumerate(self.moves):
            self.assertEqual(self.text(src), f"file {n}")
            self.assertFalse(os.path.lexists(dst))

    def test_symlinked_destination_folder_is_refused(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, self.out)
        with self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", [(self.moves[0][0], os.path.join(self.out, "g"))])
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertEqual(self.text(self.moves[0][0]), "file 0")


class Tampering(Fixture):
    def test_symlink_higher_up_the_path_is_refused(self):
        real = os.path.join(self.tmp, "real", "sub")
        os.makedirs(real)
        link = os.path.join(self.tmp, "alias")
        os.symlink(os.path.join(self.tmp, "real"), link)
        with self.assertRaises(J.BatchFailed):
            J.apply(self.jdir, "b1", [(self.moves[0][0], os.path.join(link, "sub", "g"))])
        self.assertEqual(os.listdir(real), [])
        self.assertEqual(self.text(self.moves[0][0]), "file 0")

    def damage_record_two(self, change):
        J.apply(self.jdir, "b1", self.moves)
        path = J.journal_path(self.jdir, "b1")
        with open(path, "rb") as f:
            lines = f.read().split(b"\n")
        lines[1] = change(lines[1])
        with open(path, "wb") as f:
            f.write(b"\n".join(lines))
        return path

    def test_damage_in_the_middle_is_not_mistaken_for_a_torn_write(self):
        path = self.damage_record_two(lambda line: b"garbage")
        with self.assertRaises(J.JournalCorrupt):
            J.read(path)
        with self.assertRaises(J.JournalCorrupt):
            J.undo(self.jdir, "b1")
        self.assertAllMoved()

    def test_altered_record_that_is_still_valid_json_is_caught(self):
        path = self.damage_record_two(lambda line: line.replace(b'"type":', b'"Type":'))
        with self.assertRaises(J.JournalCorrupt):
            J.read(path)


CRASH = """
import os, sys
sys.path.insert(0, {root!r})
from cos.files import journal as J
def fault(p, i):
    if (p, i) == ({point!r}, {index}):
        os._exit(77)
J.apply({jdir!r}, "crash", {moves!r}, fault=fault)
"""


class Crashes(Fixture):
    def crash(self, point, index):
        code = CRASH.format(root=str(ROOT), point=point, index=index, jdir=self.jdir, moves=self.moves)
        self.assertEqual(subprocess.run([sys.executable, "-B", "-c", code], timeout=60).returncode, 77)

    def test_killed_at_every_point_then_recovered(self):
        for point, i in Failures.POINTS:
            with self.subTest(point=point, i=i):
                shutil.rmtree(self.jdir, ignore_errors=True)
                self.crash(point, i)
                first = J.recover(self.jdir)
                self.assertEqual([r["status"] for r in first], [J.ROLLED_BACK])
                self.assertAllHome()
                self.assertEqual(J.recover(self.jdir), [])

    def test_torn_last_record_is_ignored_and_damage_elsewhere_is_stuck(self):
        self.crash("after_move", 1)
        path = J.journal_path(self.jdir, "crash")
        with open(path, "ab") as f:
            f.write(b"0123 {\"type\":\"do")
        self.assertEqual(J.recover(self.jdir)[0]["status"], J.ROLLED_BACK)
        self.assertAllHome()
        self.assertEqual(J.recover(self.jdir), [], "appending after a torn line must not damage the journal")
        self.assertEqual(J.status(J.read(path)), J.ROLLED_BACK)
        with open(path, "r+b") as f:
            f.write(b"ffffffffffffffff")
        self.assertEqual(J.recover(self.jdir)[0]["status"], J.STUCK)

    def test_new_device_number_after_restart_still_recognises_the_file(self):
        src = self.moves[0][0]
        op = {"src": src, "dst": self.moves[0][1], "before": J.snapshot(src)}
        op["before"]["dev"] += 1
        self.assertEqual(J.where(op), "source")
        self.write(src, "other ")   # same inode, same size, other contents
        self.assertEqual(J.where(op), "unknown")

    def test_file_gone_after_crash_is_reported_not_guessed(self):
        self.crash("after_move", 0)
        os.remove(self.moves[0][1])
        result = J.recover(self.jdir)[0]
        self.assertEqual(result["status"], J.STUCK)
        self.assertIn("cannot find", result["problems"][0])

    def test_only_one_batch_at_a_time(self):
        def check(i, src, dst):
            if i == 0:
                with self.assertRaises(J.Busy):
                    J.recover(self.jdir)
        J.apply(self.jdir, "b1", self.moves, check=check)
        self.assertAllMoved()


if __name__ == "__main__":
    unittest.main()
