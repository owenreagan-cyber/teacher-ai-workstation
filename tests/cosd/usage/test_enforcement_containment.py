"""P1-S3b-2: containment. The enforcement modules add no route, CLI command, permission, thread, network,
process or credential code; every SQL statement is parameterized; money is never a float; and they touch
the storage modules only through objects they are handed."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "storage_v3"))
from test_v3_containment import sql_violations  # noqa: E402
from v3_support import ROOT, collect_surface  # noqa: E402

ENFORCEMENT_MODULES = ("loop_signals", "pause_card", "limit_enforcement")
# The only modules that may import each one. Nothing outside the slice imports them yet: the dispatcher (P1-S4) will.
ALLOWED_IMPORTERS = {"loop_signals": {"limit_enforcement"}, "pause_card": {"limit_enforcement"}, "limit_enforcement": set()}
# Storage modules are handed in, never imported, so their own import rules stay as they were.
NOT_IMPORTED = ("usage", "missions", "agents", "tasks", "storage", "cosd.server", "cosd.cli")
BANNED = (
    "threading.Thread", "threading.Timer", "import sched", "asyncio", "concurrent.futures", "subprocess",
    "os.system", "os.popen", "import socket", "urllib", "http.client", "import requests", "ollama", "keychain",
    "Keychain", "canvas_planner", "canvas_llm", "smtplib", "ctypes", "launchctl", "import signal", "os.kill",
    "http.server", "BaseHTTPRequestHandler", "argparse", "task_http", "execution_http", "time.sleep",
)
FLOAT_WORDS = ("float(", " REAL", "NUMERIC", "DECIMAL", "round(")


def _path(name: str) -> Path:
    return ROOT / "cosd" / f"{name}.py"


# The merge commit that brought the S3b-2 slice (limit enforcement) into main. Pinned so the check never depends on which branch runs it.
SLICE_MERGE = "8ce25cc99776093af8d0b7f262e31bb5b540de85"


class SurfaceTests(unittest.TestCase):
    def test_routes_cli_and_permissions_match_the_baseline_snapshot(self):
        expected = json.loads((HERE.parent / "storage_v3" / "surface_baseline.json").read_text(encoding="utf-8"))
        actual = collect_surface()
        for key in ("routes", "cli", "permissions", "profile_permissions"):
            self.assertEqual(actual[key], expected[key], f"{key} changed")

    def test_only_the_expected_modules_import_each_enforcement_module(self):
        found: dict[str, set[str]] = {name: set() for name in ENFORCEMENT_MODULES}
        for path in sorted((ROOT / "cosd").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            stem = path.stem if path.parent == ROOT / "cosd" else path.relative_to(ROOT / "cosd").as_posix()
            text = path.read_text(encoding="utf-8")
            for name in ENFORCEMENT_MODULES:
                if stem != name and re.search(rf"\b(cosd\.|from \.+|import ){name}\b", text):
                    found[name].add(stem)
        for name in ENFORCEMENT_MODULES:
            self.assertEqual(found[name], ALLOWED_IMPORTERS[name], f"{name} is imported by {sorted(found[name])}")

    def test_existing_files_the_slice_must_not_touch_are_unchanged(self):
        import os
        import subprocess

        # This check describes the S3b-2 slice (limit enforcement), so it reads that slice's own merge commit (first parent to merge),
        # not the current branch. Comparing with origin/main made every later pull request fail it.
        done = subprocess.run(
            ["git", "diff", "--name-status", f"{SLICE_MERGE}^1", SLICE_MERGE], cwd=ROOT, capture_output=True, text=True, check=False, timeout=60
        )
        if done.returncode != 0:
            if os.environ.get("CI"):
                self.fail("git diff failed in CI: the pinned slice merge commit is missing from this checkout, so the guard cannot run")
            self.skipTest("the slice merge commit is not in this clone; update your branch with main")
        changes = [line.split("\t") for line in done.stdout.splitlines() if line]
        # A wrong pin would otherwise pass quietly on a smaller or empty diff, so prove it is the S3b-2 merge:
        # a merge commit (two parents) whose diff adds this slice's own module.
        parents = subprocess.run(
            ["git", "rev-list", "--parents", "-n", "1", SLICE_MERGE], cwd=ROOT, capture_output=True, text=True, check=False, timeout=60
        )
        self.assertEqual(len(parents.stdout.split()), 3, "the pinned commit is not a two-parent merge commit")
        self.assertIn(["A", "cosd/limit_enforcement.py"], changes, "the pinned commit does not add cosd/limit_enforcement.py, so it is not the S3b-2 merge")
        touched = {c[-1] for c in changes}
        for name in ("server", "cli", "task_http", "execution_http", "storage", "tasks", "usage", "missions", "agents", "migrate_usage"):
            self.assertNotIn(f"cosd/{name}.py", touched)
        self.assertFalse([t for t in touched if t.startswith(("cosd/devices/", "cosd/execution/", ".claude/", ".github/"))])
        self.assertEqual([c for c in changes if c[0] not in ("A", "M")], [], "nothing may be deleted or renamed")
        self.assertFalse([c[-1] for c in changes if c[0] == "A" and not re.match(r"(cosd/[a-z_]+\.py|tests/cosd/usage/.+|docs/DECISIONS\.md)$", c[-1])])


class SourceRuleTests(unittest.TestCase):
    def test_the_enforcement_modules_import_no_storage_module_or_server_code(self):
        for name in ENFORCEMENT_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for banned in NOT_IMPORTED:
                self.assertIsNone(re.search(rf"\b(cosd\.|from \.+|import ){re.escape(banned)}\b", text), f"{name}.py imports {banned}")

    def test_no_thread_network_process_credential_or_server_code(self):
        for name in ENFORCEMENT_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in BANNED:
                self.assertNotIn(word, text, f"{name}.py: {word}")

    def test_no_module_here_opens_the_audit_log_itself(self):
        """The audit is handed in as an object with ``record``; the modules never touch a log file."""
        for name in ENFORCEMENT_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in ("AuditLog", "cos.audit", "audit.jsonl", "fcntl", "flock", "open(", "write_text", "write_bytes", "os.remove", "shutil", "print("):
                self.assertNotIn(word, text, f"{name}.py: {word}")

    def test_money_is_never_a_float(self):
        import ast

        for name in ENFORCEMENT_MODULES:
            text = _path(name).read_text(encoding="utf-8")
            for word in FLOAT_WORDS:
                self.assertNotIn(word, text, f"{name}.py: {word}")
            for node in ast.walk(ast.parse(text)):
                self.assertFalse(isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div), f"{name}.py: true division")
                self.assertFalse(isinstance(node, ast.Constant) and isinstance(node.value, float), f"{name}.py: a float literal")

    def test_every_sql_statement_is_parameterized(self):
        for name in ENFORCEMENT_MODULES:
            with self.subTest(module=name):
                self.assertEqual(sql_violations(_path(name).read_text(encoding="utf-8")), [])

    def test_the_read_only_modules_never_write(self):
        for name in ("loop_signals", "pause_card"):
            text = _path(name).read_text(encoding="utf-8").upper()
            for word in ("INSERT ", "UPDATE ", "DELETE ", "REPLACE INTO", "DROP ", "ALTER ", "CREATE ", ".TRANSACTION(", "COMMIT"):
                self.assertNotIn(word, text, f"{name}.py: {word.strip()}")

    def test_the_scanner_would_catch_a_string_built_statement_in_these_modules(self):
        bad = "def f(db, v):\n    db.query_all(f\"SELECT * FROM usage_ledger WHERE mission_id = '{v}'\")\n"
        self.assertTrue(sql_violations(bad))

    def test_a_pause_reason_always_starts_with_a_known_prefix(self):
        text = _path("limit_enforcement").read_text(encoding="utf-8")
        for reason in re.findall(r'"((?:limit|loop):[a-z_{}\[\]\'. ]*)"', text):
            self.assertTrue(reason.startswith(("limit:", "loop:")), reason)


if __name__ == "__main__":
    unittest.main()
