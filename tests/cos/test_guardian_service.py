import os
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from cos.guardian import service as S
from cos.guardian.volumes import Volume

START = datetime(2027, 1, 4, 12, 0)          # Monday
SATURDAY = datetime(2027, 1, 9, 18, 0)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.now, self.free, self.halt = tmp.name, START, 500, ""
        self.cleaned, self.proposed = [], []

    def guardian(self, **kw):
        def may_run():
            if self.halt:
                raise RuntimeError(self.halt)
        cleaner = SimpleNamespace(clean=self.cleaned.append, events=lambda: [])
        args = dict(now=lambda: self.now, volumes=lambda: [Volume("Macintosh HD", "/x", 1000, self.free, True)],
                    idle=lambda: 3600.0, gate_reason=lambda: "", may_run=may_run, cleaner=cleaner,
                    propose=lambda: self.proposed.append(1))
        args.update(kw)
        return S.Guardian(self.dir, **args)

    def test_off_by_default_and_reads_nothing(self):
        def boom():
            raise AssertionError("read")
        self.assertFalse(self.guardian(volumes=boom, idle=boom).tick()["ran"])
        self.assertFalse(self.guardian().settings()["enabled"])
        self.assertNotIn("homebrew", self.guardian().settings()["tools"])

    def test_weekly_sweep_once_and_only_after_turning_on(self):
        self.guardian().change({"enabled": True})
        self.assertFalse(self.guardian().tick()["ran"])
        self.now = SATURDAY
        self.assertTrue(self.guardian().tick()["ran"])
        self.now += timedelta(minutes=5)
        self.assertFalse(self.guardian().tick()["ran"])
        self.assertEqual((len(self.cleaned), len(self.proposed)), (1, 1))
        self.assertEqual(self.cleaned[0], ["npm", "pip", "uv"])

    def test_stop_holds_the_sweep_until_it_is_lifted(self):
        self.guardian().change({"enabled": True})
        self.now, self.halt = SATURDAY, "stopped"
        self.assertEqual(self.guardian().tick(), {"ran": False, "waiting": "stopped"})
        self.halt = ""
        self.assertTrue(self.guardian().tick()["ran"])

    def test_a_failing_cleanup_is_not_retried_at_once(self):
        def fail(tools):
            self.cleaned.append(tools)
            raise OSError("x")
        self.guardian().change({"enabled": True})
        self.free, self.now = 100, SATURDAY
        broken = SimpleNamespace(clean=fail, events=lambda: [])
        self.guardian(cleaner=broken).tick()
        self.assertEqual(self.guardian(cleaner=broken).status()["waiting"], "the last cleanup did not finish")
        self.guardian(cleaner=broken).tick()
        self.assertEqual((len(self.cleaned), len(self.proposed)), (1, 1))

    def test_unreadable_volumes_mean_wait(self):
        def broken():
            raise OSError("x")
        self.guardian().change({"enabled": True})
        self.now = SATURDAY
        self.assertEqual(self.guardian(volumes=broken).tick()["waiting"], "could not read the volumes")
        self.assertEqual((self.cleaned, self.proposed), ([], []))
        self.assertTrue(self.guardian().tick()["ran"])          # the sweep is still due

    def test_settings_are_checked(self):
        for patch in ({"amber": 5}, {"critical": 0}, {"amber": 90}, {"weekday": 7}, {"at": "25:00"},
                      {"tools": ["rm"]}, {"enabled": "yes"}, {"extra": 1}, {"red": True}):
            with self.assertRaises(S.SettingsError, msg=patch):
                self.guardian().change(patch)
        os.makedirs(os.path.join(self.dir, "guardian"), exist_ok=True)
        with open(os.path.join(self.dir, "guardian", "settings.json"), "w") as f:
            f.write('{"enabled": true, "amber": -1}')
        self.assertFalse(self.guardian().settings()["enabled"])

    def test_status_and_idle_time(self):
        self.free = 10
        status = self.guardian().status()
        self.assertEqual([v["level"] for v in status["volumes"]], ["critical"])
        self.assertEqual(status["digest"]["freed_bytes"], 0)
        run = lambda argv, timeout: SimpleNamespace(returncode=0, stdout='  "HIDIdleTime" = 2000000000\n')
        self.assertEqual(S.idle_seconds(run), 2.0)
        self.assertIsNone(S.idle_seconds(lambda a, timeout: SimpleNamespace(returncode=0, stdout="")))


if __name__ == "__main__":
    unittest.main()
