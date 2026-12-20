"""Concurrency and failure-cleanup regression tests for state-root writability probes.

Covers both ``scripts/canvas_llm_phase26/storage.py`` (Python) and
``scripts/state-root.sh`` (shell):
  - 8 concurrent threads
  - multiple concurrent processes
  - at least 100 repeated validations
  - interrupted/failed cleanup (no probe files left behind)
  - read-only/unwritable directory
  - directory removed or changed during probe
"""
from __future__ import annotations

import concurrent.futures
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Configure a temporary root before importing storage (its import resolves the root).
_IMPORT_ROOT = tempfile.TemporaryDirectory(prefix="taw-concurrency-import.")
os.environ["PHASE26_LOCAL_ROOT"] = str(Path(_IMPORT_ROOT.name) / "phase26-import")
os.environ.pop("TAW_STATE_ROOT", None)
os.environ.pop("PHASE23_LOCAL_ROOT", None)

import importlib  # noqa: E402

state_root_module = importlib.import_module("scripts.canvas_planner.state_root")
from scripts.canvas_planner.state_root import StateRootError, validate_explicit_state_root  # noqa: E402
from scripts.canvas_llm_phase26 import storage  # noqa: E402

STATE_ROOT_SH = ROOT / "scripts" / "state-root.sh"


def base_env(**overrides: str | None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"TAW_STATE_ROOT", "PHASE26_LOCAL_ROOT", "PHASE23_LOCAL_ROOT"}
    }
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def probe_leftovers(root: Path) -> list[Path]:
    pattern_a = ".write-check"
    pattern_b = ".taw-state-root-write-check"
    return [
        path
        for path in root.rglob("*")
        if pattern_a in path.name or pattern_b in path.name
    ]


def run_shell_resolve(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f'source "{STATE_ROOT_SH}"; taw_resolve_state_root "$PWD"'],
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


class StorageConcurrencyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="taw-p26-concurrency.")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "phase26-root"
        self.root.mkdir()
        self.env_patch = mock.patch.dict(
            os.environ, base_env(PHASE26_LOCAL_ROOT=str(self.root)), clear=True
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_eight_concurrent_threads(self) -> None:
        expected = self.root.resolve()

        def worker(_: int) -> list[str]:
            failures: list[str] = []
            for _ in range(100):
                try:
                    resolved = storage.resolve_local_root()
                    if resolved != expected:
                        failures.append(f"unexpected root {resolved!r}")
                except Exception as exc:  # noqa: BLE001
                    failures.append(repr(exc))
            return failures

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(8)))
        failures = [item for group in results for item in group]
        self.assertEqual(failures, [], failures[:5])
        self.assertEqual(probe_leftovers(self.root), [])

    def test_multiple_concurrent_processes(self) -> None:
        env = base_env(PHASE26_LOCAL_ROOT=str(self.root))
        snippet = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from scripts.canvas_llm_phase26 import storage; "
            "from pathlib import Path; "
            "[storage.resolve_local_root() for _ in range(40)]"
        )

        def run_one() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-c", snippet, str(ROOT)],
                cwd=str(ROOT),
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: run_one(), range(6)))
        for proc in results:
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertEqual(probe_leftovers(self.root), [])

    def test_repeated_root_validation_hundred_times(self) -> None:
        expected = self.root.resolve()
        for index in range(100):
            with self.subTest(index=index):
                self.assertEqual(validate_explicit_state_root(str(self.root), "PHASE26_LOCAL_ROOT"), expected)
                self.assertEqual(storage.resolve_local_root(), expected)
        self.assertEqual(probe_leftovers(self.root), [])

    def test_interrupted_probe_cleanup_removes_partial_file(self) -> None:
        with mock.patch.object(storage.os, "fdopen", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(StateRootError, "not writable"):
                storage.resolve_local_root()
        self.assertEqual(probe_leftovers(self.root), [])

        with mock.patch.object(state_root_module.os, "fdopen", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(StateRootError, "not writable"):
                validate_explicit_state_root(str(self.root), "TAW_STATE_ROOT")
        self.assertEqual(probe_leftovers(self.root), [])

    def test_unwritable_directory_fails_explicitly(self) -> None:
        readonly = Path(self.tmp.name) / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        self.addCleanup(lambda: readonly.chmod(0o700))
        with mock.patch.dict(os.environ, base_env(PHASE26_LOCAL_ROOT=str(readonly)), clear=True):
            with self.assertRaisesRegex(StateRootError, "not writable"):
                storage.resolve_local_root()
        self.assertEqual(list(readonly.iterdir()), [])

    def test_directory_removed_during_probe_fails_explicitly(self) -> None:
        real_mkstemp = tempfile.mkstemp

        def remove_then_mkstemp(*args, **kwargs):
            shutil.rmtree(self.root)
            return real_mkstemp(*args, **kwargs)

        with mock.patch.object(storage.tempfile, "mkstemp", side_effect=remove_then_mkstemp):
            with self.assertRaisesRegex(StateRootError, "not writable"):
                storage.resolve_local_root()
        self.assertFalse(self.root.exists())


class ShellConcurrencyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="taw-shell-concurrency.")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "shell-root"
        self.root.mkdir()

    def test_hundred_repeated_validations(self) -> None:
        env = base_env(TAW_STATE_ROOT=str(self.root))
        script = (
            f'source "{STATE_ROOT_SH}"; '
            'for _ in $(seq 1 100); do taw_resolve_state_root "$PWD" >/dev/null || exit 1; done'
        )
        proc = subprocess.run(
            ["bash", "-c", script], cwd=str(ROOT), env=env, text=True, capture_output=True, check=False
        )
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertEqual(probe_leftovers(self.root), [])

    def test_concurrent_shell_processes(self) -> None:
        env = base_env(TAW_STATE_ROOT=str(self.root))
        script = (
            f'source "{STATE_ROOT_SH}"; '
            'for _ in $(seq 1 40); do taw_resolve_state_root "$PWD" >/dev/null || exit 1; done'
        )

        def run_one() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", "-c", script],
                cwd=str(ROOT),
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: run_one(), range(8)))
        for proc in results:
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertEqual(probe_leftovers(self.root), [])

    def test_unwritable_directory_fails_explicitly(self) -> None:
        readonly = Path(self.tmp.name) / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        self.addCleanup(lambda: readonly.chmod(0o700))
        proc = run_shell_resolve(base_env(TAW_STATE_ROOT=str(readonly)))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("not writable", proc.stderr)
        self.assertEqual(list(readonly.iterdir()), [])

    def test_directory_removed_during_probe_fails_explicitly(self) -> None:
        real_mktemp = shutil.which("mktemp")
        assert real_mktemp is not None
        fake_bin = Path(self.tmp.name) / "fakebin"
        fake_bin.mkdir()
        fake_mktemp = fake_bin / "mktemp"
        fake_mktemp.write_text(
            "#!/usr/bin/env bash\n"
            f'rmdir "{self.root}" 2>/dev/null || true\n'
            f'exec "{real_mktemp}" "$@"\n',
            encoding="utf-8",
        )
        fake_mktemp.chmod(0o700)
        env = base_env(TAW_STATE_ROOT=str(self.root))
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
        proc = run_shell_resolve(env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("not writable", proc.stderr)
        self.assertFalse(self.root.exists())

    def test_interrupted_probe_write_failure_reports_error(self) -> None:
        # Simulate a mid-probe interruption by making the write probe location
        # unusable right before mktemp runs (root changed during probe).
        fake_bin = Path(self.tmp.name) / "fakebin2"
        fake_bin.mkdir()
        fake_mktemp = fake_bin / "mktemp"
        fake_mktemp.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
        fake_mktemp.chmod(0o700)
        env = base_env(TAW_STATE_ROOT=str(self.root))
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
        proc = run_shell_resolve(env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("not writable", proc.stderr)
        self.assertEqual(probe_leftovers(self.root), [])


if __name__ == "__main__":
    unittest.main()
