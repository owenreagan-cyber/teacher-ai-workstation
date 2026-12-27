import plistlib
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from cos.guardian import policy as P
from cos.guardian import volumes as V

ON = P.Settings(enabled=True)
SAT = datetime(2027, 1, 9, 18, 0)          # a Saturday after the 17:00 slot
MON_CLASS = datetime(2027, 1, 11, 9, 0)


def vol(free, internal=True, name="Macintosh HD"):
    return V.Volume(name, "/x", 1000, int(free * 10), internal)


def decide(volumes=(vol(50),), settings=ON, **kw):
    args = dict(now=SAT, last_sweep=None, last_auto=None, enabled_at=SAT - timedelta(days=30),
                idle_seconds=3600.0, gate_reason="")
    args.update(kw)
    return P.decide(volumes, settings, **args)


class PolicyTests(unittest.TestCase):
    def test_off_by_default(self):
        d = decide((vol(1),), P.Settings())
        self.assertEqual((d.cards, d.sweep, d.clean_caches), ((), False, False))

    def test_levels(self):
        self.assertEqual([P.level(x, ON) for x in (20, 15, 14.9, 8, 7.9, 2, 1.9)],
                         ["ok", "ok", "amber", "amber", "red", "red", "critical"])

    def test_cards_per_volume_and_offload_only_from_red(self):
        d = decide((vol(10), vol(1, False, "Ext"), vol(60, False, "Fine")))
        self.assertEqual(d.cards, (("Macintosh HD", "amber", False), ("Ext", "critical", True)))

    def test_weekly_sweep_even_with_space(self):
        self.assertTrue(decide().sweep and decide().clean_caches)
        done = decide(last_sweep=SAT - timedelta(minutes=30))
        self.assertFalse(done.sweep or done.clean_caches)
        missed = decide(now=SAT + timedelta(days=2, hours=4), last_sweep=SAT - timedelta(days=7))
        self.assertTrue(missed.sweep)          # asleep over the weekend: still due on Monday evening
        self.assertFalse(decide(enabled_at=SAT).sweep)

    def test_low_internal_space_cleans_at_most_daily(self):
        done = SAT - timedelta(minutes=30)
        self.assertTrue(decide((vol(10),), last_sweep=done).clean_caches)
        self.assertFalse(decide((vol(10),), last_sweep=done, last_auto=SAT - timedelta(hours=2)).clean_caches)
        self.assertFalse(decide((vol(10, False),), last_sweep=done).clean_caches)

    def test_due_work_waits_for_a_quiet_moment(self):
        for kw in (dict(now=MON_CLASS), dict(idle_seconds=60), dict(idle_seconds=None),
                   dict(gate_reason="a call"), dict(halted="stopped")):
            d = decide((vol(1),), **kw)
            self.assertFalse(d.sweep or d.clean_caches, kw)
            self.assertTrue(d.waiting and d.cards, kw)      # the card still shows

    def test_volumes_given_once_still_trigger_the_cleanup(self):
        d = decide(iter([vol(10)]), last_sweep=SAT - timedelta(minutes=30))
        self.assertTrue(d.clean_caches)

    def test_digest_keeps_runs_stamped_with_an_offset(self):
        events = [{"at": SAT.replace(tzinfo=timezone.utc).isoformat(), "freed": 1}]
        self.assertEqual(len(P.digest(events, SAT, 0)["runs"]), 1)

    def test_freed_space_needs_two_readings(self):
        self.assertIsNone(P.freed_bytes(None, 5))
        self.assertIsNone(P.freed_bytes(5, None))
        self.assertEqual(P.freed_bytes(5, 9), 4)

    def test_digest(self):
        events = [{"at": SAT.isoformat(), "tool": "uv", "ok": True, "freed": 10},
                  {"at": SAT.isoformat(), "tool": "npm", "ok": False, "freed": -3},
                  {"at": SAT.isoformat(), "tool": "pip", "ok": True, "freed": None},
                  {"at": (SAT - timedelta(days=8)).isoformat(), "freed": 99}, {"bad": 1}]
        d = P.digest(events, SAT, 2)
        self.assertEqual((d["freed_bytes"], d["unverified_runs"], len(d["runs"]), d["waiting_batches"]),
                         (10, 1, 3, 2))


MOUNT = b"""/dev/disk3s1 on / (apfs, sealed, local, read-only, journaled)
/dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse)
/dev/disk3s6 on /System/Volumes/VM (apfs, local, noexec, nobrowse)
/dev/disk4s1 on /Volumes/Ext Drive (exfat, local, nodev, nosuid)
/dev/disk5s1 on /Volumes/Installer (hfs, local, nodev, read-only)
/dev/disk6s1 on /Volumes/Image (apfs, local, nodev)
/dev/disk7s1 on /Volumes/OldTM (apfs, local)
//u@nas.local/share on /Volumes/share (smbfs, nodev)
/dev/disk8s1 on /Volumes/TM Disk (apfs, local)
"""


class VolumeTests(unittest.TestCase):
    def run_with(self, argv):
        if argv[0] == "/sbin/mount":
            return MOUNT
        if argv[0] == "/usr/bin/tmutil":
            return plistlib.dumps({"Destinations": [{"MountPoint": "/Volumes/TM Disk"}, {"URL": "smb://x"}]})
        return plistlib.dumps({"BusProtocol": "Disk Image" if argv[-1].endswith("Image") else "USB"})

    def listed(self, run):
        stat = SimpleNamespace(f_blocks=100, f_bavail=25, f_frsize=10)
        return V.list_volumes(run, lambda p: stat, lambda p: "OldTM" in p)

    def test_only_local_writable_real_volumes(self):
        found = self.listed(self.run_with)
        self.assertEqual([(v.name, v.internal) for v in found], [("Macintosh HD", True), ("Ext Drive", False)])
        self.assertEqual(found[0].free_percent, 25.0)

    def test_unknown_device_or_backup_list_leaves_external_volumes_out(self):
        for broken in ("/usr/sbin/diskutil", "/usr/bin/tmutil"):
            run = lambda argv: plistlib.dumps({}) if argv[0] == broken == "/usr/sbin/diskutil" else (
                b"junk" if argv[0] == broken else self.run_with(argv))
            self.assertEqual([v.name for v in self.listed(run)], ["Macintosh HD"], broken)

    def test_a_failing_diskutil_alone_leaves_external_volumes_out(self):
        def run(argv):
            if argv[0] == "/usr/sbin/diskutil":
                raise OSError("failed")
            return self.run_with(argv)
        self.assertEqual([v.name for v in self.listed(run)], ["Macintosh HD"])

    def test_a_volume_that_cannot_be_told_is_left_out(self):
        def run(argv):
            if argv[0] == "/sbin/mount":
                return MOUNT
            raise OSError("no diskutil")
        self.assertEqual([v.name for v in self.listed(run)], ["Macintosh HD"])


if __name__ == "__main__":
    unittest.main()
