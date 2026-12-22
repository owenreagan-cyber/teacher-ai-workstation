"""P1-S2 schema v3: containment (required tests 15-17).

Storage only: no route, no CLI command, no permission, no thread, no network, no audit writer, and
every SQL statement parameterized. Storage errors are handled exactly as P1-S1 handles them.
"""
from __future__ import annotations

import ast
import inspect
import json
import re
import sqlite3
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import ROOT, V3Test, collect_surface

NEW_MODULES = (
    "canonical_json",
    "repo_common",
    "migrate_v3",
    "projects",
    "agents",
    "missions",
    "completion",
    "dependencies",
    "approvals_storage",
    "reviews",
)
# Existing modules this PR also changed. They are held to the same bans as the new ones; the only
# tokens allowed are ones the module already had, pinned by count so one more of them fails.
MODIFIED_MODULES = ("storage", "tasks")
PREEXISTING_TOKENS = {"tasks": {"TaskAudit": 3, "task_audit": 1, ".audit.record": 3}}
ALL_SCANNED = NEW_MODULES + MODIFIED_MODULES
# The only modules that may import each new module. Anything else importing one fails by name.
ALLOWED_IMPORTERS = {
    "canonical_json": {"repo_common", "tasks"},
    "repo_common": {"projects", "agents", "missions", "dependencies", "approvals_storage", "reviews"},
    "migrate_v3": {"storage"},
    "completion": {"missions"},
    "projects": set(),
    "agents": set(),
    "missions": set(),
    "dependencies": set(),
    "approvals_storage": set(),
    "reviews": set(),
}
SQL_METHODS = {"execute", "executemany", "executescript", "query_one", "query_all"}
SQL_WORDS = ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "CREATE ", "ALTER ", "DROP ", "PRAGMA ")


def _path(name: str) -> Path:
    return ROOT / "cosd" / f"{name}.py"


class SurfaceTests(V3Test):
    """15. No route, CLI command or permission was added."""

    def test_routes_cli_and_permissions_match_the_baseline_snapshot(self):
        expected = json.loads((Path(__file__).resolve().parent / "surface_baseline.json").read_text(encoding="utf-8"))
        actual = collect_surface()
        self.assertEqual(actual["routes"], expected["routes"], "the route table changed")
        self.assertEqual(actual["cli"], expected["cli"], "the CLI changed")
        self.assertEqual(actual["permissions"], expected["permissions"], "a permission was added or removed")
        self.assertEqual(actual["profile_permissions"], expected["profile_permissions"])

    def test_the_snapshot_is_not_vacuous(self):
        expected = json.loads((Path(__file__).resolve().parent / "surface_baseline.json").read_text(encoding="utf-8"))
        self.assertGreater(sum(len(v) for v in expected["routes"].values()), 15)
        self.assertIn("tasks", expected["cli"])
        self.assertIn("tasks.create", expected["permissions"])

    def test_only_the_expected_modules_import_each_new_module(self):
        found: dict[str, set[str]] = {name: set() for name in NEW_MODULES}
        for path in sorted((ROOT / "cosd").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(ROOT / "cosd").as_posix()
            stem = path.stem if path.parent == ROOT / "cosd" else rel  # a subpackage file is named by its path
            text = path.read_text(encoding="utf-8")
            for name in NEW_MODULES:
                if stem != name and re.search(rf"\b(cosd\.|from \.+|import ){name}\b", text):
                    found[name].add(stem)
        for name in NEW_MODULES:
            allowed = ALLOWED_IMPORTERS[name]
            self.assertEqual(found[name], allowed, f"{name} is imported by {sorted(found[name])}, expected {sorted(allowed)}")

    def test_the_storage_layer_pulls_in_no_server_or_cli_code(self):
        for name in ALL_SCANNED:
            text = _path(name).read_text(encoding="utf-8")
            for banned in ("http.server", "BaseHTTPRequestHandler", "cosd.server", "cosd.cli", "argparse", "task_http", "execution_http"):
                self.assertNotIn(banned, text, f"{name}.py mentions {banned}")

    def test_no_thread_scheduler_network_process_model_or_credential_code(self):
        banned = (
            "threading.Thread",
            "threading.Timer",
            "import sched",
            "asyncio",
            "concurrent.futures",
            "subprocess",
            "os.system",
            "os.popen",
            "import socket",
            "urllib",
            "http.client",
            "import requests",
            "ollama",
            "keychain",
            "Keychain",
            "canvas_planner",
            "canvas_llm",
            "smtplib",
            "ctypes",
            "launchctl",
            "import signal",
            "os.kill",
        )
        for name in ALL_SCANNED:
            text = _path(name).read_text(encoding="utf-8")
            for word in banned:
                self.assertNotIn(word, text, f"{name}.py: {word}")

    def test_no_audit_jsonl_writer_was_added(self):
        for name in ALL_SCANNED:
            text = _path(name).read_text(encoding="utf-8")
            pinned = PREEXISTING_TOKENS.get(name, {})
            for word in ("AuditLog", "TaskAudit", "cos.audit", "audit.jsonl", "task_audit", ".audit.record", "fcntl", "flock"):
                self.assertEqual(text.count(word), pinned.get(word, 0), f"{name}.py: {word}")

    def test_server_cli_device_files_and_existing_tests_are_untouched(self):
        import os
        import subprocess

        done = subprocess.run(
            ["git", "diff", "--name-status", "origin/main...HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
                self.fail(f"the base ref cannot be resolved in CI, so the containment guard would be vacuous: {done.stderr.strip()}")
            self.skipTest("no usable origin/main in this local checkout")
        changes = [line.split("\t") for line in done.stdout.splitlines() if line.strip()]
        # an empty diff is the normal state on main after this branch merged; it has nothing to police
        modified = {path for status, *paths in changes for path in paths[-1:] if status[0] != "A"}
        self.assertEqual(
            modified,
            {"cosd/storage.py", "cosd/tasks.py"} & modified,
            "only cosd/storage.py and cosd/tasks.py may be changed, and nothing may be deleted or renamed",
        )
        self.assertFalse([c for c in changes if c[0][0] in "DR"], "a file was deleted or renamed")
        added = [c[-1] for c in changes if c[0][0] == "A"]
        stray = [
            path for path in added
            if not (path.startswith("tests/cosd/storage_v3/") or (path.startswith("cosd/") and path.count("/") == 1))
        ]
        self.assertEqual(stray, [], "new files may only be cosd/*.py modules or tests/cosd/storage_v3/*")
        for name in ("server", "cli", "task_http", "execution_http"):
            self.assertNotIn(f"cosd/{name}.py", {c[-1] for c in changes})
        self.assertFalse([c[-1] for c in changes if c[-1].startswith(("cosd/devices/", "cosd/execution/", ".claude/", ".github/"))])


# ---------------------------------------------------------------------------------------------
# 16. every SQL statement is parameterized
# ---------------------------------------------------------------------------------------------
def _const_value(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(_const_value(e) for e in node.elts)
    return False


def _module_constants(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and _const_value(node.value):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and node.value is not None and _const_value(node.value):
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
    return names


def _target_names(target: ast.AST) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        out: set[str] = set()
        for e in target.elts:
            out |= _target_names(e)
        return out
    return set()


def sql_violations(source: str) -> list[str]:
    """Statements whose text is not a literal (or a loop variable over a module constant), and any
    f-string or %/format/concatenation that carries SQL words."""
    tree = ast.parse(source)
    constants = _module_constants(tree)
    safe_names: set[str] = set(constants)
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.iter, ast.Name) and node.iter.id in constants:
            safe_names |= _target_names(node.target)
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SQL_METHODS:
            if not node.args:
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                continue
            if isinstance(arg, ast.Name) and arg.id in safe_names:
                continue
            problems.append(f"line {node.lineno}: {node.func.attr}({ast.unparse(arg)[:70]})")
        if isinstance(node, ast.JoinedStr):
            literal = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)).upper()
            if any(w in literal for w in SQL_WORDS):
                problems.append(f"line {node.lineno}: f-string with SQL")
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
            for side in (node.left, node.right):
                if isinstance(side, ast.Constant) and isinstance(side.value, str) and any(w in side.value.upper() for w in SQL_WORDS):
                    problems.append(f"line {node.lineno}: SQL text built with an operator")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("format", "join"):
            base = node.func.value
            if isinstance(base, ast.Constant) and isinstance(base.value, str) and any(w in base.value.upper() for w in SQL_WORDS):
                problems.append(f"line {node.lineno}: SQL text built with .{node.func.attr}()")
    return problems


# The dynamic statements the code already had before P1-S2, as the scanner reports them (line
# numbers removed): identifiers joined from fixed fragments (list_tasks, _transition_from), a constant
# PRAGMA, and TaskDatabase's pass-through wrappers. Never values. Anything beyond these counts in
# storage.py or tasks.py is new SQL built from something other than a literal, and fails.
BASELINE_DYNAMIC = {
    "tasks": {
        "query_all(f'SELECT * FROM tasks WHERE {where}\\n                ORDER BY created_)": 1,
        "query_one(f'SELECT COUNT(*) AS c FROM tasks WHERE {where}')": 1,
        "execute(f\"UPDATE tasks SET {', '.join(sets)} WHERE id = ? AND state = ?\")": 1,
        "f-string with SQL": 3,
    },
    "storage": {
        "execute(f'PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}')": 1,
        "f-string with SQL": 1,
        "execute(sql)": 3,
        "executemany(sql)": 1,
    },
}


def _normalized(problems: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for problem in problems:
        key = re.sub(r"^line \d+: ", "", problem)
        out[key] = out.get(key, 0) + 1
    return out


class SqlParameterizationTests(unittest.TestCase):
    def test_new_modules_build_no_sql_from_values(self):
        for name in NEW_MODULES:
            with self.subTest(module=name):
                self.assertEqual(sql_violations(_path(name).read_text(encoding="utf-8")), [])

    def test_storage_and_tasks_add_no_dynamic_sql(self):
        for name, allowed in BASELINE_DYNAMIC.items():
            with self.subTest(module=name):
                found = _normalized(sql_violations(_path(name).read_text(encoding="utf-8")))
                for problem, count in found.items():
                    self.assertLessEqual(count, allowed.get(problem, 0), f"new dynamic SQL in {name}.py: {problem}")

    def test_the_scanner_catches_what_it_should(self):
        bad = (
            "def f(db, v):\n"
            "    db.execute(f\"SELECT * FROM t WHERE a = '{v}'\")\n"
            "    db.execute('SELECT * FROM t WHERE a = ' + v)\n"
            "    db.execute('SELECT %s' % v)\n"
            "    db.query_one(sql)\n"
            "    db.execute('UPDATE t SET a = {}'.format(v))\n"
        )
        self.assertGreaterEqual(len(sql_violations(bad)), 5)
        good = (
            "Q = 'SELECT 1 WHERE a = ?'\nSTEPS = (('a', 'CREATE TABLE x(a)'), ('b', 'CREATE TABLE y(b)'))\n"
            "def f(db, v):\n    db.execute('SELECT 1 WHERE a = ?', (v,))\n    db.query_one(Q, (v,))\n"
            "    for _guard, sql in STEPS:\n        db.execute(sql)\n"
        )
        self.assertEqual(sql_violations(good), [])


class HostileInputTests(V3Test):
    NASTY = "x'); DROP TABLE missions; --"

    def test_hostile_text_is_data(self):
        project = self.ok(self.projects.create_project(self.NASTY, description=self.NASTY, metadata={"k": self.NASTY}))["project"]
        slug = self.NASTY.replace(" ", "-")[:60]
        self.refused(  # a model family is a canonical id (D-010), so hostile text is refused there
            self.agents.create_agent(slug=slug, display_name="n", role="implementer", provider="p", model="m", model_family=self.NASTY),
            "invalid_field",
        )
        agent = self.make_agent(slug)
        mission = self.make_mission(title=self.NASTY, objective=self.NASTY, owner=self.NASTY, project_id=project["project_id"])
        task = self.make_task(mission["mission_id"], title=self.NASTY, task_key=self.NASTY[:60], agent_id=agent)
        self.ok(self.missions.record_evidence(task, self.NASTY[:60], summary=self.NASTY))
        packet = self.ok(
            self.approvals().create_packet(
                kind="write_action",
                subject_type="action",
                subject_id=self.NASTY,
                created_by=self.NASTY,
                expires_at="2999-01-01T00:00:00.000+00:00",
                requested_by_action=self.NASTY,
            )
        )["approval"]
        self.assertEqual(self.ok(self.projects.get_project(project["project_id"]))["project"]["name"], self.NASTY)
        self.assertEqual(self.ok(self.missions.get_mission(mission["mission_id"]))["mission"]["title"], self.NASTY)
        self.assertEqual(self.ok(self.approvals().get_approval(packet["approval_id"]))["approval"]["subject_id"], self.NASTY)
        self.refused(self.missions.get_mission(self.NASTY), "mission_not_found")
        self.refused(self.missions.transition_mission(self.NASTY, "PLANNED", expected_version=1, actor=self.NASTY), "mission_not_found")
        self.assertEqual(self.count("missions"), 1)
        names = {r["name"] for r in self.db.query_all("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertIn("missions", names)


# ---------------------------------------------------------------------------------------------
# 17. storage-error handling matches P1-S1
# ---------------------------------------------------------------------------------------------
OUTAGE = {
    "ok": False,
    "status": "storage_unavailable",
    "reason": "storage_error",
    "error": {"error": "task storage unavailable", "retriable": True},
}


def failed(kind: str) -> dict:
    return {"ok": False, "status": "failed", "error": {"error": kind, "retriable": False}}


class StorageErrorTests(V3Test):
    PERMANENT = (
        ("ProgrammingError", sqlite3.ProgrammingError("no such table: nope")),
        ("IntegrityError", sqlite3.IntegrityError("UNIQUE constraint failed")),
        ("DatabaseError", sqlite3.DatabaseError("database disk image is malformed")),
        ("InterfaceError", sqlite3.InterfaceError("bad parameter")),
        ("NotSupportedError", sqlite3.NotSupportedError("nope")),
    )

    def setUp(self):
        super().setUp()
        from cosd.execution import worker as worker_module

        patcher = mock.patch.object(worker_module, "STORAGE_RETRY_SLEEPS_S", (0.0, 0.0), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mission = self.make_mission()
        self.mid = self.mission["mission_id"]
        self.task = self.make_task(self.mid)
        self.task2 = self.make_task(self.mid)
        self.impl = self.make_agent("impl", family="a")
        self.rev = self.make_agent("rev", role="reviewer", family="b")
        self.packet = self.approvals().create_packet(
            kind="write_action", subject_type="action", subject_id="s", created_by="o", expires_at="2999-01-01T00:00:00.000+00:00"
        )["approval"]

    def calls(self):
        """One call per public repository operation, each reaching storage."""
        a = self.approvals()
        return {
            "create_project": lambda: self.projects.create_project("p2"),
            "get_project": lambda: self.projects.get_project("x"),
            "list_projects": lambda: self.projects.list_projects(),
            "create_agent": lambda: self.agents.create_agent(slug="z", display_name="z", role="general", provider="p", model="m", model_family="f"),
            "get_agent": lambda: self.agents.get_agent(self.impl),
            "list_agents": lambda: self.agents.list_agents(),
            "set_agent_status": lambda: self.agents.set_agent_status(self.impl, "disabled"),
            "create_mission": lambda: self.missions.create_mission(title="t", objective="o", owner="o", completion_criteria={"all_required_tasks_completed": True}),
            "get_mission": lambda: self.missions.get_mission(self.mid),
            "list_missions": lambda: self.missions.list_missions(),
            "transition_mission": lambda: self.missions.transition_mission(self.mid, "PLANNED", expected_version=1, actor="o"),
            "complete_mission": lambda: self.missions.complete_mission(self.mid, expected_version=1, actor="o"),
            "list_mission_events": lambda: self.missions.list_mission_events(self.mid),
            "record_evidence": lambda: self.missions.record_evidence(self.task, "k"),
            "add_dependency": lambda: self.dependencies.add_dependency(self.task, self.task2),
            "list_dependencies": lambda: self.dependencies.list_dependencies(self.task),
            "create_packet": lambda: a.create_packet(kind="write_action", subject_type="action", subject_id="s", created_by="o", expires_at="2999-01-01T00:00:00.000+00:00"),
            "record_event": lambda: a.record_event(self.packet["approval_id"], "submitted", actor="c", actor_kind="system"),
            "get_approval": lambda: a.get_approval(self.packet["approval_id"]),
            "consume": lambda: a.consume(self.packet["approval_id"], consumer_type="action", consumer_id="c", consumed_by="e"),
            "create_review": lambda: self.reviews.create_review(self.mid, self.task, self.rev),
            "get_review": lambda: self.reviews.get_review("x"),
            "list_reviews": lambda: self.reviews.list_reviews(self.mid),
        }

    @contextmanager
    def broken(self, error: Exception):
        """Every storage entry point of the database object raises `error`."""
        with mock.patch.multiple(
            self.db,
            transaction=mock.Mock(side_effect=error),
            query_one=mock.Mock(side_effect=error),
            query_all=mock.Mock(side_effect=error),
            execute=mock.Mock(side_effect=error),
            create=True,
        ):
            yield

    def test_a_transient_error_is_a_retriable_outage_in_the_s1_shape(self):
        for name, call in self.calls().items():
            with self.subTest(op=name):
                with self.broken(sqlite3.OperationalError("database is locked")):
                    out = call()
                self.assertEqual({k: v for k, v in out.items() if k != "stage"}, OUTAGE)
                self.assertEqual(out["stage"], name)

    def test_permanent_errors_are_a_non_retriable_failure_in_the_s1_shape(self):
        for err_name, error in self.PERMANENT:
            for name, call in self.calls().items():
                with self.subTest(error=err_name, op=name):
                    with self.broken(error):
                        out = call()
                    self.assertEqual(out, failed(err_name))

    def test_only_operational_errors_are_retried(self):
        counter = {"n": 0}

        def boom(*a, **k):
            counter["n"] += 1
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(self.db, "query_one", boom, create=True), mock.patch.object(self.db, "query_all", boom, create=True), mock.patch.object(self.db, "transaction", boom, create=True):
            out = self.missions.get_mission(self.mid)
        self.assertEqual(out["status"], "storage_unavailable")
        self.assertEqual(counter["n"], 3, "one try plus the two bounded retries, as in S1")

        for _, error in self.PERMANENT:
            counter["n"] = 0

            def perm(*a, _e=error, **k):
                counter["n"] += 1
                raise _e

            with mock.patch.object(self.db, "query_one", perm, create=True), mock.patch.object(self.db, "query_all", perm, create=True), mock.patch.object(self.db, "transaction", perm, create=True):
                self.missions.get_mission(self.mid)
            self.assertEqual(counter["n"], 1, f"{type(error).__name__} must not be retried")

    def test_a_transient_error_that_clears_is_retried_to_success(self):
        real = self.db.query_one
        state = {"n": 0}

        def flaky(*a, **k):
            state["n"] += 1
            if state["n"] <= 2:
                raise sqlite3.OperationalError("database is locked")
            return real(*a, **k)

        with mock.patch.object(self.db, "query_one", flaky, create=True):
            out = self.missions.get_mission(self.mid)
        self.assertTrue(out["ok"], out)
        self.assertEqual(state["n"], 3)

    def test_a_failure_halfway_through_a_write_leaves_nothing_behind(self):
        """Denying the event insert makes the second statement of create_mission fail: no mission row."""
        before = self.count("missions")

        def deny(action, arg1, arg2, dbname, source):
            if action == 18 and arg1 == "mission_events":  # SQLITE_INSERT
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.db._conn.set_authorizer(deny)
        try:
            out = self.missions.create_mission(
                title="t", objective="o", owner="o", completion_criteria={"all_required_tasks_completed": True}
            )
        finally:
            self.db._conn.set_authorizer(None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "failed")
        self.assertFalse(out["error"]["retriable"])
        self.assertEqual(self.count("missions"), before)

    def test_unexpected_exceptions_do_not_escape_either(self):
        with mock.patch.object(self.db, "query_one", side_effect=RuntimeError("bug"), create=True), mock.patch.object(self.db, "transaction", side_effect=RuntimeError("bug"), create=True):
            out = self.missions.get_mission(self.mid)
        self.assertEqual(out, failed("RuntimeError"))

    def test_garbage_arguments_never_raise(self):
        from cosd.agents import AgentRepository
        from cosd.approvals_storage import ApprovalRepository
        from cosd.dependencies import DependencyRepository
        from cosd.missions import MissionRepository
        from cosd.projects import ProjectRepository
        from cosd.reviews import ReviewRepository

        garbage = (None, 0, -1, 3.5, "", "x" * 10_000, b"bytes", [], {}, object(), float("nan"), ("a",), True)
        for cls in (ProjectRepository, AgentRepository, MissionRepository, DependencyRepository, ApprovalRepository, ReviewRepository):
            repo = cls(self.db)
            for name, fn in inspect.getmembers(repo, inspect.ismethod):
                if name.startswith("_"):
                    continue
                params = [p for p in inspect.signature(fn).parameters.values() if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)]
                required = [p for p in params if p.default is p.empty]
                for g in garbage:
                    with self.subTest(op=f"{cls.__name__}.{name}", arg=repr(g)[:20]):
                        out = fn(**{p.name: g for p in required})
                        self.assertIsInstance(out, dict)
                        if required:
                            self.assertFalse(out.get("ok"), out)
        self.assertEqual(self.db.integrity_check(), "ok")


if __name__ == "__main__":
    unittest.main()
