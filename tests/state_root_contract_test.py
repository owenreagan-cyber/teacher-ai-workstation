"""Focused state-root contract tests (COS-OPS-01).

Covers the D-027 TAW_STATE_ROOT contract, canonicalization/tilde behavior
cross-checked against scripts/state-root.sh, Phase 26/23 resolution rules, and
Phase 23 CLI error handling. All writes use temporary directories; repository
.local is never populated because every module that initializes storage is
imported only after configuring a temporary state root.
"""
from __future__ import annotations

import atexit
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import importlib  # noqa: E402

# Configure temporary state roots BEFORE importing modules that initialize
# storage at import time (storage.py / phase23_content_engine.py).
_IMPORT_STATE_ROOT = tempfile.TemporaryDirectory(prefix="taw-state-root-contract.")
atexit.register(_IMPORT_STATE_ROOT.cleanup)
_IMPORT_ROOT = Path(_IMPORT_STATE_ROOT.name)
os.environ["TAW_STATE_ROOT"] = str(_IMPORT_ROOT / "taw-import")
os.environ["PHASE26_LOCAL_ROOT"] = str(_IMPORT_ROOT / "phase26-import")
os.environ["PHASE23_LOCAL_ROOT"] = str(_IMPORT_ROOT / "phase23-import")

configured = importlib.import_module("scripts.canvas_planner.state_root")
from scripts.canvas_planner.state_root import StateRootError, validate_explicit_state_root  # noqa: E402
from scripts.canvas_llm_phase26 import storage  # noqa: E402

PHASE23_ENGINE = ROOT / "scripts" / "canvas_llm_phase23" / "phase23_content_engine.py"
STATE_ROOT_SH = ROOT / "scripts" / "state-root.sh"
MANAGED_ENV = ("TAW_STATE_ROOT", "PHASE26_LOCAL_ROOT", "PHASE23_LOCAL_ROOT")


def clean_env(**overrides: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in MANAGED_ENV}
    env.update(overrides)
    return env


def shell_env(**overrides: str | None) -> dict[str, str]:
    env = clean_env()
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def run_shell_resolver(value: str, **env_overrides: str | None) -> subprocess.CompletedProcess[str]:
    env = shell_env(TAW_STATE_ROOT=value, **env_overrides)
    return subprocess.run(
        ["bash", "-c", f'source "{STATE_ROOT_SH}"; taw_resolve_state_root "$PWD"'],
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def run_phase23_cli(env_overrides: dict[str, str], cwd: str) -> subprocess.CompletedProcess[str]:
    env = clean_env()
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(PHASE23_ENGINE), "self-test"],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


class ExplicitStateRootValidationTest(unittest.TestCase):
    def test_missing_override_keeps_canonical_default(self) -> None:
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            self.assertEqual(configured.state_root(), configured.DEFAULT_STATE_ROOT)
            self.assertEqual(
                configured.DEFAULT_STATE_ROOT,
                Path("/Users/owen/Projects/teacher-ai-workstation/.local"),
            )

    def test_valid_override_is_accepted_created_and_canonical(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "state-root"
            expected = target.resolve()
            with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=str(target)), clear=True):
                self.assertEqual(configured.state_root(), expected)
                self.assertTrue(expected.is_dir())
                self.assertEqual(configured.intake_root(), expected / "canvas-llm" / "intake")

    def test_empty_override_is_rejected(self) -> None:
        with self.assertRaisesRegex(StateRootError, "set but empty"):
            validate_explicit_state_root("", "TAW_STATE_ROOT")
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=""), clear=True):
            with self.assertRaisesRegex(StateRootError, "set but empty"):
                configured.state_root()

    def test_relative_override_is_rejected(self) -> None:
        with self.assertRaisesRegex(StateRootError, "absolute path"):
            validate_explicit_state_root("relative/state", "TAW_STATE_ROOT")
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT="relative/state"), clear=True):
            with self.assertRaisesRegex(StateRootError, "absolute path"):
                configured.state_root()

    def test_tilde_override_is_rejected_without_expansion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "fakehome"
            fake_home.mkdir()
            with mock.patch.dict(
                os.environ,
                clean_env(TAW_STATE_ROOT="~/tilde-state", HOME=str(fake_home)),
                clear=True,
            ):
                with self.assertRaisesRegex(StateRootError, "absolute path"):
                    configured.state_root()
                self.assertFalse((fake_home / "tilde-state").exists())

    def test_filesystem_root_override_is_rejected(self) -> None:
        with self.assertRaisesRegex(StateRootError, "filesystem root"):
            validate_explicit_state_root("/", "TAW_STATE_ROOT")
        with self.assertRaisesRegex(StateRootError, "filesystem root"):
            validate_explicit_state_root("/tmp/..", "TAW_STATE_ROOT")
        with self.assertRaisesRegex(StateRootError, "filesystem root"):
            validate_explicit_state_root("/tmp/../tmp/..", "TAW_STATE_ROOT")

    def test_symlink_to_filesystem_root_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "root-link"
            link.symlink_to("/")
            with self.assertRaisesRegex(StateRootError, "filesystem root"):
                validate_explicit_state_root(str(link), "TAW_STATE_ROOT")
            with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=str(link)), clear=True):
                with self.assertRaisesRegex(StateRootError, "filesystem root"):
                    configured.state_root()

    def test_symlinked_directory_is_accepted_and_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "real-state"
            target.mkdir()
            link = Path(tmp) / "state-link"
            link.symlink_to(target)
            resolved = validate_explicit_state_root(str(link), "TAW_STATE_ROOT")
            self.assertEqual(resolved, target.resolve())

    def test_nonexistent_final_components_are_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "missing-a" / "missing-b" / "state root's dir"
            resolved = validate_explicit_state_root(str(target), "TAW_STATE_ROOT")
            self.assertEqual(resolved, target.resolve())
            self.assertTrue(resolved.is_dir())

    def test_file_override_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "not-a-dir"
            blocker.write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(StateRootError, "not a directory"):
                validate_explicit_state_root(str(blocker), "TAW_STATE_ROOT")

    def test_path_under_file_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "not-a-dir"
            blocker.write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(StateRootError, "cannot be created"):
                validate_explicit_state_root(str(blocker / "child"), "TAW_STATE_ROOT")

    def test_unwritable_directory_is_rejected_without_leftovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "readonly"
            target.mkdir()
            target.chmod(0o500)
            try:
                with self.assertRaisesRegex(StateRootError, "not writable"):
                    validate_explicit_state_root(str(target), "TAW_STATE_ROOT")
                self.assertEqual(list(target.iterdir()), [])
            finally:
                target.chmod(0o700)


class CrossImplementationStateRootTest(unittest.TestCase):
    """Shell and Python validators must agree on canonical paths and errors."""

    def assert_shell_python_agree(self, raw: str, **extra_env: str) -> Path:
        proc = run_shell_resolver(raw, **extra_env)
        self.assertEqual(proc.returncode, 0, (raw, proc.stdout, proc.stderr))
        shell_path = Path(proc.stdout.strip())
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=raw, **extra_env), clear=True), mock.patch.dict(
            os.environ, {"HOME": extra_env.get("HOME", os.environ.get("HOME", ""))}
        ):
            python_path = validate_explicit_state_root(raw, "TAW_STATE_ROOT")
        self.assertEqual(shell_path, python_path, raw)
        self.assertEqual(str(shell_path), str(python_path.resolve()), raw)
        return python_path

    def assert_both_reject(self, raw: str, pattern: str, **extra_env: str) -> None:
        proc = run_shell_resolver(raw, **extra_env)
        self.assertNotEqual(proc.returncode, 0, (raw, proc.stdout))
        self.assertRegex(proc.stderr, pattern)
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=raw, **extra_env), clear=True):
            with self.assertRaisesRegex(StateRootError, pattern):
                configured.state_root()

    def test_valid_and_nonexistent_paths_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nested = str(Path(tmp) / "cross" / "missing" / "state root's dir")
            resolved = self.assert_shell_python_agree(nested)
            self.assertTrue(resolved.is_dir())
            self.assertEqual(self.assert_shell_python_agree(nested + "/"), resolved)
            existing = Path(tmp) / "already-there"
            existing.mkdir()
            self.assert_shell_python_agree(str(existing))

    def test_symlink_resolution_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target-dir"
            target.mkdir()
            link = Path(tmp) / "link-dir"
            link.symlink_to(target)
            resolved = self.assert_shell_python_agree(str(link))
            self.assertEqual(resolved, target.resolve())

    def test_tilde_is_rejected_by_both(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "fakehome"
            fake_home.mkdir()
            self.assert_both_reject("~/tilde-state", "absolute path", HOME=str(fake_home))
            self.assertFalse((fake_home / "tilde-state").exists())

    def test_filesystem_root_paths_are_rejected_by_both(self) -> None:
        self.assert_both_reject("/", "filesystem root")
        self.assert_both_reject("/tmp/..", "filesystem root")
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "root-link"
            link.symlink_to("/")
            self.assert_both_reject(str(link), "filesystem root")
            self.assert_both_reject("relative/root", "absolute path")


class Phase26StorageRootTest(unittest.TestCase):
    def test_missing_env_uses_unchanged_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            default_root = Path(tmp) / "default-phase26"
            with mock.patch.dict(os.environ, clean_env(), clear=True), mock.patch.object(
                storage, "DEFAULT_LOCAL_ROOT", default_root
            ):
                self.assertEqual(storage.resolve_local_root(), default_root.resolve())
                self.assertTrue(default_root.is_dir())

    def test_phase_specific_override_takes_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            phase_root = Path(tmp) / "phase26"
            taw_root = Path(tmp) / "taw"
            env = clean_env(PHASE26_LOCAL_ROOT=str(phase_root), TAW_STATE_ROOT=str(taw_root))
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(storage.resolve_local_root(), phase_root.resolve())
                self.assertTrue(phase_root.is_dir())
                self.assertFalse(taw_root.exists())

    def test_canonical_taw_root_is_used_when_phase_override_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            taw_root = Path(tmp) / "taw"
            env = clean_env(TAW_STATE_ROOT=str(taw_root))
            with mock.patch.dict(os.environ, env, clear=True):
                expected = taw_root.resolve() / "canvas-llm" / "phase-26-unified-weekly-production"
                self.assertEqual(storage.resolve_local_root(), expected)
                self.assertTrue(expected.is_dir())

    def test_empty_and_invalid_overrides_fail_clearly(self) -> None:
        with mock.patch.dict(os.environ, clean_env(PHASE26_LOCAL_ROOT=""), clear=True):
            with self.assertRaisesRegex(StateRootError, "PHASE26_LOCAL_ROOT is set but empty"):
                storage.resolve_local_root()
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=""), clear=True):
            with self.assertRaisesRegex(StateRootError, "TAW_STATE_ROOT is set but empty"):
                storage.resolve_local_root()
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT="/tmp/.."), clear=True):
            with self.assertRaisesRegex(StateRootError, "filesystem root"):
                storage.resolve_local_root()
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("x", encoding="utf-8")
            with mock.patch.dict(
                os.environ, clean_env(PHASE26_LOCAL_ROOT=str(blocker / "child")), clear=True
            ):
                with self.assertRaisesRegex(StateRootError, "cannot be created"):
                    storage.resolve_local_root()

    def test_quarantine_stays_inside_configured_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "phase26"
            root.mkdir()
            corrupt = root / "workstation.db"
            corrupt.write_text("not-a-sqlite-db", encoding="utf-8")
            with mock.patch.object(storage, "LOCAL_ROOT", root):
                moved = storage.quarantine_db(corrupt, "corrupt-db")
            self.assertFalse(corrupt.exists())
            self.assertTrue(moved.exists())
            self.assertTrue(str(moved).startswith(str(root / "quarantine" / "")))
            self.assertEqual(list((root / "quarantine").rglob("workstation-corrupt-db.sqlite3")), [moved])


class Phase23ResolutionAndCliTest(unittest.TestCase):
    def _import_phase23_root(self, **env_overrides: str) -> str:
        env = clean_env()
        env.update(env_overrides)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "from scripts.canvas_llm_phase23 import phase23_content_engine as p; print(p.LOCAL_ROOT)",
            ],
            cwd=str(ROOT),
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        return proc.stdout.strip()

    def test_phase23_precedence_and_defaults(self) -> None:
        expected_default = ROOT / ".local" / "canvas-llm" / "phase-23-weekly-content-production"
        self.assertEqual(Path(self._import_phase23_root()), expected_default)
        with tempfile.TemporaryDirectory() as tmp:
            taw_root = Path(tmp) / "taw"
            expected = taw_root.resolve() / "canvas-llm" / "phase-23-weekly-content-production"
            self.assertEqual(Path(self._import_phase23_root(TAW_STATE_ROOT=str(taw_root))), expected)
            self.assertTrue(expected.is_dir())
            phase_root = Path(tmp) / "phase23"
            self.assertEqual(
                Path(
                    self._import_phase23_root(
                        PHASE23_LOCAL_ROOT=str(phase_root), TAW_STATE_ROOT=str(taw_root)
                    )
                ),
                phase_root.resolve(),
            )
            self.assertTrue(phase_root.is_dir())

    def test_phase23_cli_invalid_roots_fail_cleanly_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cases = [
                ({"PHASE23_LOCAL_ROOT": ""}, "PHASE23_LOCAL_ROOT is set but empty"),
                ({"TAW_STATE_ROOT": ""}, "TAW_STATE_ROOT is set but empty"),
                ({"PHASE23_LOCAL_ROOT": "relative/path"}, "absolute path"),
                ({"TAW_STATE_ROOT": "relative/path"}, "absolute path"),
                ({"PHASE23_LOCAL_ROOT": "~/tilde-state"}, "absolute path"),
                ({"TAW_STATE_ROOT": "~/tilde-state"}, "absolute path"),
                ({"PHASE23_LOCAL_ROOT": "/"}, "filesystem root"),
                ({"TAW_STATE_ROOT": "/"}, "filesystem root"),
                ({"TAW_STATE_ROOT": "/tmp/.."}, "filesystem root"),
            ]
            link = tmp_path / "root-link"
            link.symlink_to("/")
            cases.append(({"PHASE23_LOCAL_ROOT": str(link)}, "filesystem root"))
            cases.append(({"TAW_STATE_ROOT": str(link)}, "filesystem root"))
            readonly = tmp_path / "readonly"
            readonly.mkdir()
            readonly.chmod(0o500)
            empty_home = tmp_path / "fakehome"
            empty_home.mkdir()
            try:
                cases.append(({"PHASE23_LOCAL_ROOT": str(readonly)}, "not writable"))
                cases.append(({"TAW_STATE_ROOT": str(readonly)}, "not writable"))
                for overrides, message in cases:
                    with self.subTest(overrides=overrides):
                        before = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
                        proc = run_phase23_cli({**overrides, "HOME": str(empty_home)}, cwd=str(tmp_path))
                        self.assertEqual(proc.returncode, 2, (overrides, proc.stdout, proc.stderr))
                        self.assertIn("FAIL:", proc.stderr)
                        self.assertIn(message, proc.stderr)
                        self.assertNotIn("Traceback", proc.stderr + proc.stdout)
                        after = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
                        self.assertEqual(before, after, overrides)
                self.assertFalse((empty_home / "tilde-state").exists())
            finally:
                readonly.chmod(0o700)

    def test_phase23_derived_subdir_failure_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base"
            base.mkdir()
            (base / "canvas-llm").write_text("blocker", encoding="utf-8")
            proc = run_phase23_cli({"TAW_STATE_ROOT": str(base)}, cwd=tmp)
            self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
            self.assertIn("FAIL:", proc.stderr)
            self.assertIn("cannot be created", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr + proc.stdout)
            self.assertEqual(list(base.iterdir()), [base / "canvas-llm"])

    def test_validate_phase23_packet_cli_invalid_root(self) -> None:
        validator = ROOT / "scripts" / "canvas_llm_phase23" / "validate_phase23_packet.py"
        with tempfile.TemporaryDirectory() as tmp:
            env = clean_env(PHASE23_LOCAL_ROOT="")
            proc = subprocess.run(
                [sys.executable, str(validator)],
                cwd=tmp,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("FAIL:", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()
