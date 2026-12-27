"""The cache cleaner with fake tools: no real program is run except a harmless shell for the process test."""
import os
import tempfile
import time
import unittest
from datetime import datetime

from cos.guardian import cleaner as C

ALL = [t.name for t in C.TOOLS]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.folders = {"uv": ".cache/uv", "pip": "Library/Caches/pip", "npm": ".npm",
                        "homebrew": "Library/Caches/Homebrew"}
        for rel in self.folders.values():
            os.makedirs(os.path.join(self.home, rel))
            with open(os.path.join(self.home, rel, "blob"), "w") as f:
                f.write("x" * 5000)
        self.calls, self.audits, self.free, self.where, self.fail = [], [], 1000, {}, set()

    def run_fake(self, argv, env, timeout, may_run):
        name = {"uv": "uv", "pip3": "pip", "npm": "npm", "brew": "homebrew"}[os.path.basename(argv[0])]
        self.calls.append((argv, env))
        tool = next(t for t in C.TOOLS if t.name == name)
        if tuple(argv[1:]) == tool.where:
            return 0, "warning\n" + self.where.get(name, os.path.join(self.home, self.folders[name])) + "\n"
        self.free += 100
        return (1 if name in self.fail else 0), ""

    def cleaner(self, **kw):
        args = dict(home=self.home, run=self.run_fake, exists=lambda p: p.startswith("/opt/"),
                    measure=lambda: {"data_free": self.free},
                    audit=lambda kind, **f: self.audits.append((kind, f)), now=lambda: datetime(2027, 1, 9))
        args.update(kw)
        return C.Cleaner(os.path.join(self.home, "state"), **args)

    def cleaned(self):
        return [a[0].rsplit("/", 1)[1] for a, _ in self.calls if tuple(a[1:]) in {t.clean for t in C.TOOLS}]


class CleanerTests(Base):
    def test_dry_run_changes_nothing(self):
        rows = self.cleaner().dry_run()
        self.assertEqual([r["status"] for r in rows], ["ready"] * 4)
        self.assertTrue(all(r["estimate_bytes"] >= 5000 for r in rows))
        self.assertEqual(self.cleaned(), [])

    def test_only_enabled_tools_with_fixed_arguments_and_offline(self):
        results = self.cleaner().clean(["uv", "npm"])
        self.assertEqual([r["status"] for r in results], ["cleaned", "cleaned"])
        cleans = [(a, e) for a, e in self.calls if a[-1] in ("prune", "verify")]
        self.assertEqual([a for a, _ in cleans],
                         [["/opt/homebrew/bin/uv", "cache", "prune"], ["/opt/homebrew/bin/npm", "cache", "verify"]])
        self.assertEqual(cleans[0][1]["UV_OFFLINE"], "1")
        self.assertEqual(sorted(cleans[0][1]), ["HOME", "LANG", "PATH", "UV_OFFLINE"])

    def test_homebrew_is_off_by_default(self):
        self.assertEqual([t.name for t in C.TOOLS if not t.default_on], ["homebrew"])

    def test_a_cache_in_the_wrong_place_is_skipped(self):
        outside = os.path.join(self.home, "Documents")
        os.makedirs(outside)
        link = os.path.join(self.home, ".cache", "link")
        os.symlink(outside, link)
        caches = os.path.join(self.home, "Library", "Caches")
        for bad in (outside, link, caches, self.home, "relative", caches + "/../../Documents", ""):
            self.where = {"uv": bad}
            self.assertNotEqual(self.cleaner().clean(["uv"])[0]["status"], "cleaned", bad)
        self.assertEqual(self.cleaned(), [])

    def test_an_unknown_size_means_no_run(self):
        self.assertIsNone(C.folder_bytes(os.path.join(self.home, ".npm"), max_entries=0))
        self.assertIsNone(C.folder_bytes(os.path.join(self.home, "missing")))
        original = C.folder_bytes
        C.folder_bytes = lambda folder: None
        self.addCleanup(setattr, C, "folder_bytes", original)
        self.assertEqual(self.cleaner().clean(["uv"])[0]["status"], "could not measure its cache")
        self.assertEqual(self.cleaned(), [])

    def test_caps(self):
        r = self.cleaner().clean(ALL, C.Caps(max_tools=2))
        self.assertEqual(len(self.cleaned()), 2)
        self.assertEqual([x["status"] for x in r][2:], ["over the limit for one run"] * 2)
        self.calls.clear()
        self.cleaner().clean(ALL, C.Caps(max_bytes=100))
        self.assertEqual(self.cleaned(), [])

    def test_freed_is_measured_and_logged_without_paths(self):
        self.fail = {"npm"}
        cleaner = self.cleaner()
        results = cleaner.clean(["uv", "npm"])
        self.assertEqual([(x["status"], x["freed"]) for x in results], [("cleaned", 100), ("failed", 100)])
        self.assertEqual([(e["tool"], e["ok"], e["freed"]) for e in cleaner.events()],
                         [("uv", True, 100), ("npm", False, 100)])
        self.assertNotIn(self.home, str(self.audits) + str(cleaner.events()))
        blind = self.cleaner(measure=lambda: {}).clean(["uv"])
        self.assertIsNone(blind[0]["freed"])

    def test_stop_before_the_next_tool_and_a_stopped_run_is_recorded(self):
        def stop():
            if self.cleaned():
                raise RuntimeError("stopped")
        cleaner = self.cleaner(may_run=stop)
        with self.assertRaises(RuntimeError):
            cleaner.clean(ALL)
        self.assertEqual(self.cleaned(), ["uv"])
        self.assertEqual(len(cleaner.events()), 1)

    def test_a_run_stopped_midway_is_still_recorded(self):
        def run(argv, env, timeout, may_run):
            if argv[-1] == "prune":
                raise RuntimeError("stopped")
            return self.run_fake(argv, env, timeout, may_run)
        cleaner = self.cleaner(run=run)
        with self.assertRaises(RuntimeError):
            cleaner.clean(["uv"])
        self.assertEqual([(e["tool"], e["ok"]) for e in cleaner.events()], [("uv", False)])

    def test_one_run_at_a_time(self):
        inner = []

        def run(argv, env, timeout, may_run):
            if argv[-1] == "prune" and not inner:
                inner.extend(self.cleaner().clean(["uv"]))
            return self.run_fake(argv, env, timeout, may_run)
        self.cleaner(run=run).clean(["uv"])
        self.assertEqual(inner[0]["status"], "a cleanup is already running")


class ProcessTests(unittest.TestCase):
    ENV = {"PATH": "/usr/bin:/bin"}

    def test_time_limit_and_stop_kill_the_whole_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            mark = os.path.join(tmp, "late")
            argv = ["/bin/sh", "-c", f"(sleep 1; echo x > '{mark}') & wait"]

            def stop():
                raise RuntimeError("stop")
            with self.assertRaises(TimeoutError):
                C.run_tool_process(argv, self.ENV, 0.2, lambda: None, poll=0.05)
            with self.assertRaises(RuntimeError):
                C.run_tool_process(argv, self.ENV, 30, stop, poll=0.05)
            time.sleep(1.3)
            self.assertFalse(os.path.exists(mark))

    def test_output_and_exit_code(self):
        self.assertEqual(C.run_tool_process(["/bin/sh", "-c", "echo hi; exit 3"], self.ENV, 5, lambda: None),
                         (3, "hi\n"))


if __name__ == "__main__":
    unittest.main()
