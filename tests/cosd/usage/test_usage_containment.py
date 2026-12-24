"""P1-S3b-1: containment. Storage only: no route, CLI command, permission, thread, network, audit writer
or credential code, and every SQL statement parameterized (required tests 13 and 14)."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "storage_v3"))
from test_v3_containment import sql_violations  # noqa: E402  (the scanner the v3 slice already uses)
from v3_support import ROOT, collect_surface  # noqa: E402

USAGE_MODULES = ("migrate_usage", "limit_presets", "usage")
# The only modules that may import each one. Nothing imports `usage` yet: the service layer comes later.
ALLOWED_IMPORTERS = {"migrate_usage": {"usage"}, "limit_presets": {"usage"}, "usage": set()}
BANNED = (
    "threading.Thread", "threading.Timer", "import sched", "asyncio", "concurrent.futures", "subprocess",
    "os.system", "os.popen", "import socket", "urllib", "http.client", "import requests", "ollama", "keychain",
    "Keychain", "canvas_planner", "canvas_llm", "smtplib", "ctypes", "launchctl", "import signal", "os.kill",
    "http.server", "BaseHTTPRequestHandler", "cosd.server", "cosd.cli", "argparse", "task_http", "execution_http",
)
AUDIT_WORDS = ("AuditLog", "TaskAudit", "cos.audit", "audit.jsonl", "task_audit", ".audit.record", "fcntl", "flock")
FLOAT_WORDS = ("float(", " REAL", "NUMERIC", "DECIMAL", "round(", "/ 100")


def _path(name: str) -> Path:
    return ROOT / "cosd" / f"{name}.py"


# The merge commit that brought the S3b-1 slice (limits and usage ledger storage) into main. Pinned so the check never depends on which branch runs it.
SLICE_MERGE = "5c9ecacc0a73e6db1631072fe2d65f857ea07c32"


class SurfaceTests(unittest.TestCase):
    def test_routes_cli_and_permissions_match_the_baseline_snapshot(self):
        expected = json.loads((HERE.parent / "storage_v3" / "surface_baseline.json").read_text(encoding="utf-8"))
        actual = collect_surface()
        for key in ("routes", "cli", "permissions", "profile_permissions"):
            self.assertEqual(actual[key], expected[key], f"{key} changed")

    def test_only_the_expected_modules_import_each_usage_module(self):
        found: dict[str, set[str]] = {name: set() for name in USAGE_MODULES}
        for path in sorted((ROOT / "cosd").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            stem = path.stem if path.parent == ROOT / "cosd" else path.relative_to(ROOT / "cosd").as_posix()
            text = path.read_text(encoding="utf-8")
            for name in USAGE_MODULES:
                if stem != name and re.search(rf"\b(cosd\.|from \.+|import ){name}\b", text):
                    found[name].add(stem)
        for name in USAGE_MODULES:
            self.assertEqual(found[name], ALLOWED_IMPORTERS[name], f"{name} is imported by {sorted(found[name])}")

    def test_existing_files_the_slice_must_not_touch_are_unchanged(self):
        import subprocess

        # This check describes the S3b-1 slice (limits and usage ledger storage), so it reads that slice's own merge commit (first parent to merge),
        # not the current branch. Comparing with origin/main made every later pull request fail it.
        done = subprocess.run(
            ["git", "diff", "--name-status", f"{SLICE_MERGE}^1", SLICE_MERGE], cwd=ROOT, capture_output=True, text=True, check=False, timeout=60
        )
        if done.returncode != 0:
            import os

            if os.environ.get("CI"):
                self.fail("git diff failed in CI: the pinned slice merge commit is missing from this checkout, so the guard cannot run")
            self.skipTest("the slice merge commit is not in this clone; update your branch with main")
        changes = [line.split("\t") for line in done.stdout.splitlines() if line]
        # A wrong pin would otherwise pass quietly on a smaller or empty diff, so prove it is the S3b-1 merge:
        # a merge commit (two parents) whose diff adds this slice's own module.
        parents = subprocess.run(
            ["git", "rev-list", "--parents", "-n", "1", SLICE_MERGE], cwd=ROOT, capture_output=True, text=True, check=False, timeout=60
        )
        self.assertEqual(len(parents.stdout.split()), 3, "the pinned commit is not a two-parent merge commit")
        self.assertIn(["A", "cosd/usage.py"], changes, "the pinned commit does not add cosd/usage.py, so it is not the S3b-1 merge")
        touched = {c[-1] for c in changes}
        for name in ("server", "cli", "task_http", "execution_http", "storage", "tasks"):
            self.assertNotIn(f"cosd/{name}.py", touched)
        self.assertFalse([t for t in touched if t.startswith(("cosd/devices/", "cosd/execution/", ".claude/", ".github/"))])
        self.assertEqual([c for c in changes if c[0] not in ("A", "M")], [], "nothing may be deleted or renamed")
        self.assertFalse([c[-1] for c in changes if c[0] == "A" and not re.match(r"(cosd/[a-z_]+\.py|tests/cosd/usage/.+|docs/DECISIONS\.md)$", c[-1])])


class SourceRuleTests(unittest.TestCase):
    def test_no_thread_network_process_credential_or_server_code(self):
        for name in USAGE_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in BANNED:
                self.assertNotIn(word, text, f"{name}.py: {word}")

    def test_no_audit_writer_was_added(self):
        for name in USAGE_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in AUDIT_WORDS:
                self.assertEqual(text.count(word), 0, f"{name}.py: {word}")

    def test_money_is_never_a_float(self):
        for name in USAGE_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in FLOAT_WORDS:
                self.assertNotIn(word, text, f"{name}.py: {word}")

    def test_every_sql_statement_is_parameterized(self):
        for name in USAGE_MODULES:
            with self.subTest(module=name):
                self.assertEqual(sql_violations(_path(name).read_text(encoding="utf-8")), [])

    def test_the_scanner_would_catch_a_string_built_statement_in_these_modules(self):
        bad = "def f(db, v):\n    db.execute(f\"SELECT * FROM usage_ledger WHERE mission_id = '{v}'\")\n"
        self.assertTrue(sql_violations(bad))

    def test_repository_methods_return_data_and_the_module_writes_no_files(self):
        for name in USAGE_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in ("open(", "write_text", "write_bytes", "os.remove", "shutil", "print("):
                self.assertNotIn(word, text.replace("def open(", ""), f"{name}.py: {word}")


if __name__ == "__main__":
    unittest.main()
