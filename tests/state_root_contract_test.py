"""Focused state-root contract tests (COS-OPS-01).

Covers the D-027 TAW_STATE_ROOT contract and the Phase 26/23 resolution rules.
All writes use temporary directories; repository .local is never populated.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import importlib  # noqa: E402

configured = importlib.import_module("scripts.canvas_planner.state_root")
from scripts.canvas_planner.state_root import StateRootError, validate_explicit_state_root  # noqa: E402
from scripts.canvas_llm_phase26 import storage  # noqa: E402


def clean_env(**overrides: str) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"TAW_STATE_ROOT", "PHASE26_LOCAL_ROOT", "PHASE23_LOCAL_ROOT"}
    }
    env.update(overrides)
    return env


class ExplicitStateRootValidationTest(unittest.TestCase):
    def test_missing_override_keeps_canonical_default(self) -> None:
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            self.assertEqual(configured.state_root(), configured.DEFAULT_STATE_ROOT)
            self.assertEqual(
                configured.DEFAULT_STATE_ROOT,
                Path("/Users/owen/Projects/teacher-ai-workstation/.local"),
            )

    def test_valid_override_is_accepted_and_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "state-root"
            with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=str(target)), clear=True):
                self.assertEqual(configured.state_root(), target)
                self.assertTrue(target.is_dir())
                self.assertEqual(configured.intake_root(), target / "canvas-llm" / "intake")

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

    def test_filesystem_root_override_is_rejected(self) -> None:
        with self.assertRaisesRegex(StateRootError, "filesystem root"):
            validate_explicit_state_root("/", "TAW_STATE_ROOT")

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


class Phase26StorageRootTest(unittest.TestCase):
    def test_missing_env_uses_unchanged_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            default_root = Path(tmp) / "default-phase26"
            with mock.patch.dict(os.environ, clean_env(), clear=True), mock.patch.object(
                storage, "DEFAULT_LOCAL_ROOT", default_root
            ):
                self.assertEqual(storage.resolve_local_root(), default_root)
                self.assertTrue(default_root.is_dir())

    def test_phase_specific_override_takes_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            phase_root = Path(tmp) / "phase26"
            taw_root = Path(tmp) / "taw"
            env = clean_env(PHASE26_LOCAL_ROOT=str(phase_root), TAW_STATE_ROOT=str(taw_root))
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(storage.resolve_local_root(), phase_root)
                self.assertTrue(phase_root.is_dir())

    def test_canonical_taw_root_is_used_when_phase_override_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            taw_root = Path(tmp) / "taw"
            env = clean_env(TAW_STATE_ROOT=str(taw_root))
            with mock.patch.dict(os.environ, env, clear=True):
                expected = taw_root / "canvas-llm" / "phase-26-unified-weekly-production"
                self.assertEqual(storage.resolve_local_root(), expected)
                self.assertTrue(expected.is_dir())

    def test_empty_and_invalid_overrides_fail_clearly(self) -> None:
        with mock.patch.dict(os.environ, clean_env(PHASE26_LOCAL_ROOT=""), clear=True):
            with self.assertRaisesRegex(StateRootError, "PHASE26_LOCAL_ROOT is set but empty"):
                storage.resolve_local_root()
        with mock.patch.dict(os.environ, clean_env(TAW_STATE_ROOT=""), clear=True):
            with self.assertRaisesRegex(StateRootError, "TAW_STATE_ROOT is set but empty"):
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


if __name__ == "__main__":
    unittest.main()
