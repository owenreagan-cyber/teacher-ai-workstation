"""Shared helpers for the P1-S2 schema v3 tests.

Everything runs against a temporary COS_STATE_DIR (see tests/cosd/support.py) and temporary files.
No real database, no network, no subprocess, no daemon.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "cosd"))
from support import CosdStateTest  # noqa: E402


V3_TABLES = (
    "projects",
    "agents",
    "missions",
    "task_dependencies",
    "approval_packets",
    "approval_events",
    "approval_consumptions",
    "reviews",
    "review_findings",
    "mission_events",
    "task_evidence",
)
V3_TASK_COLUMNS = (
    "mission_id",
    "agent_id",
    "role",
    "task_key",
    "contract_json",
    "contract_hash",
    "parent_task_id",
    "due_at",
)
MISSION_STATES = (
    "DRAFT",
    "PLANNED",
    "READY",
    "ACTIVE",
    "BLOCKED",
    "IN_REVIEW",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
)
# The owner-approved lifecycle (P1-S2 spec), written out independently of the implementation.
ALLOWED_MISSION_MOVES = {
    "DRAFT": {"PLANNED", "CANCELLED"},
    "PLANNED": {"READY", "DRAFT", "CANCELLED"},
    "READY": {"ACTIVE", "CANCELLED"},
    "ACTIVE": {"IN_REVIEW", "BLOCKED", "FAILED", "CANCELLED"},
    "BLOCKED": {"ACTIVE", "FAILED", "CANCELLED"},
    "IN_REVIEW": {"COMPLETED", "ACTIVE", "FAILED", "CANCELLED"},
    "COMPLETED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}

TS = "2026-01-02T03:04:05.000+00:00"
V2_BASELINE_SQL = Path(__file__).resolve().parent / "v2_baseline.sql"


# --------------------------------------------------------------------------------------------
# a v2 database, built without the code under test
# --------------------------------------------------------------------------------------------
def build_v2_database(path: Path) -> None:
    """Write a schema-v2 database: tasks in every state, attempts, leases, checkpoints, devices.

    Built from tests/cosd/storage_v3/v2_baseline.sql, a frozen dump of what commit 2c6dc7b created
    (tasks and devices), plus plain INSERTs. It imports nothing from cosd, so the fixture cannot
    drift with the code under test; test_v3_migration pins the file's sha256.
    """
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(V2_BASELINE_SQL.read_text(encoding="utf-8"))
    states = ("QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED")
    for i, state in enumerate(states):
        tid = f"{i:032x}"
        conn.execute(
            """INSERT INTO tasks(id, idempotency_key, kind, title, description, state, priority,
                   payload_json, result_json, error_json, created_at, updated_at, started_at,
                   completed_at, cancelled_at, requested_by, source, schema_version,
                   content_fingerprint, data_class, retry_after_at)
               VALUES (?, ?, 'noop', ?, 'd', ?, ?, '{"n":1}', ?, ?, ?, ?, ?, ?, ?, 'owen', 'api', 2,
                       ?, 'internal', ?)""",
            (
                tid,
                f"idem-{i}",
                f"task {state}",
                state,
                i,
                '{"ok":true}' if state == "COMPLETED" else None,
                '{"error":"x"}' if state == "FAILED" else None,
                TS,
                TS,
                TS if state != "QUEUED" else None,
                TS if state == "COMPLETED" else None,
                TS if state == "CANCELLED" else None,
                f"fp-{i}",
                TS if state == "FAILED" else None,
            ),
        )
        conn.execute(
            """INSERT INTO task_events(task_id, event_type, previous_state, new_state, details_json,
                   created_at) VALUES (?, 'created', NULL, 'QUEUED', '{"title":"t"}', ?)""",
            (tid, TS),
        )
        cur = conn.execute(
            """INSERT INTO execution_attempts(task_id, attempt_number, worker_id, state, started_at,
                   heartbeat_at, finished_at, error_json, result_json)
               VALUES (?, 1, ?, ?, ?, ?, ?, NULL, NULL)""",
            (tid, f"worker{i}", "SUCCEEDED" if state == "COMPLETED" else "CLAIMED", TS, TS, TS),
        )
        attempt_id = cur.lastrowid
        if state == "RUNNING":
            conn.execute(
                """INSERT INTO worker_leases(lease_id, task_id, worker_id, attempt_id, acquired_at,
                       expires_at, heartbeat_at, state)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
                (f"lease{i}", tid, f"worker{i}", attempt_id, TS, "2999-01-01T00:00:00.000+00:00", TS),
            )
        conn.execute(
            """INSERT INTO execution_checkpoints(task_id, attempt_id, checkpoint_key, checkpoint_json,
                   created_at) VALUES (?, ?, 'step', '{"i":1}', ?)""",
            (tid, attempt_id, TS),
        )
    conn.execute(
        "INSERT INTO task_metadata(key, value_json, updated_at) VALUES ('queue_control', '{\"paused\":false}', ?)",
        (TS,),
    )
    conn.execute(
        """INSERT INTO devices(device_id, display_name, device_type, platform, owner_id,
               device_profile, trust_level, status, registered_at, updated_at)
           VALUES ('dev1', 'Test Mac', 'mac', 'macos', 'owen', 'owner', 'owner', 'active', ?, ?)""",
        (TS, TS),
    )
    conn.execute(
        """INSERT INTO device_events(device_id, event_type, result, details_json, created_at)
           VALUES ('dev1', 'registered', 'ok', '{}', ?)""",
        (TS,),
    )
    conn.commit()
    # leave no -wal behind so the file alone is the whole database
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()


def _user_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def table_names(path: Path) -> list[str]:
    """The user tables of the database at ``path`` (opens and closes its own connection)."""
    conn = sqlite3.connect(str(path))
    try:
        return _user_tables(conn)
    finally:
        conn.close()


def row_checksums(path: Path, *, tables: list[str] | None = None) -> dict[str, str]:
    """sha256 over every row of each table (original columns only), ordered by rowid.

    schema_meta's schema_version row is left out: it changes on purpose.
    """
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        out: dict[str, str] = {}
        for table in tables if tables is not None else _user_tables(conn):
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            if table == "tasks":
                cols = [c for c in cols if c not in V3_TASK_COLUMNS]
            where = " WHERE key <> 'schema_version'" if table == "schema_meta" else ""
            select = f"SELECT {', '.join(cols)} FROM {table}{where} ORDER BY rowid"
            digest = hashlib.sha256()
            for row in conn.execute(select):
                digest.update(repr(tuple(row)).encode("utf-8"))
            out[table] = digest.hexdigest()
        return out
    finally:
        conn.close()


def schema_objects(path: Path) -> set[tuple[str, str]]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {(r[0], r[1]) for r in rows}
    finally:
        conn.close()


def schema_definitions(path: Path) -> dict[tuple[str, str], str]:
    """Every object's normalized SQL plus every table's columns and every index's columns, so a
    changed trigger, view, index or column that keeps its name is still a difference."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        defs: dict[tuple[str, str], str] = {}
        for kind, name, sql in conn.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall():
            defs[(kind, name)] = " ".join((sql or "").split())
            if kind == "table":
                cols = conn.execute(f"PRAGMA table_xinfo({name})").fetchall()  # name from sqlite_master
                defs[("columns", name)] = json.dumps([list(c) for c in cols])
            elif kind == "index":
                cols = conn.execute(f"PRAGMA index_xinfo({name})").fetchall()  # name from sqlite_master
                defs[("index_columns", name)] = json.dumps([list(c) for c in cols])
        return defs
    finally:
        conn.close()


def stored_version(path: Path) -> str | None:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def task_columns(path: Path) -> list[str]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return [r[1] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()]
    finally:
        conn.close()


# --------------------------------------------------------------------------------------------
# a migrated database with the repositories on top
# --------------------------------------------------------------------------------------------
class V3Test(CosdStateTest):
    def setUp(self):
        super().setUp()
        from cosd.tasks import TaskRegistry

        self.registry = TaskRegistry.open(self.state)
        self.db = self.registry.db
        self.addCleanup(self._close)

    def _close(self):
        try:
            self.db.close()
        except Exception:  # noqa: BLE001
            pass

    # -- repositories (imported lazily so a missing module fails each test, not collection) ----
    @property
    def projects(self):
        from cosd.projects import ProjectRepository

        return ProjectRepository(self.db)

    @property
    def agents(self):
        from cosd.agents import AgentRepository

        return AgentRepository(self.db)

    @property
    def missions(self):
        from cosd.missions import MissionRepository

        return MissionRepository(self.db)

    @property
    def dependencies(self):
        from cosd.dependencies import DependencyRepository

        return DependencyRepository(self.db)

    @property
    def reviews(self):
        from cosd.reviews import ReviewRepository

        return ReviewRepository(self.db)

    def approvals(self, clock=None):
        from cosd.approvals_storage import ApprovalRepository

        return ApprovalRepository(self.db, clock=clock) if clock else ApprovalRepository(self.db)

    # -- builders -----------------------------------------------------------------------------
    def ok(self, result: dict[str, Any]) -> dict[str, Any]:
        self.assertTrue(result.get("ok"), result)
        return result

    def refused(self, result: dict[str, Any], code: str | None = None) -> dict[str, Any]:
        self.assertFalse(result.get("ok"), result)
        self.assertEqual(result.get("status"), "refused", result)
        if code is not None:
            self.assertEqual(result["error"]["error"], code, result)
        return result

    def make_agent(self, slug: str, *, role: str = "implementer", family: str = "family-a", **kw) -> str:
        res = self.ok(
            self.agents.create_agent(
                slug=slug,
                display_name=slug,
                role=role,
                provider="deterministic-handler",
                model=f"{slug}-model",
                model_family=family,
                **kw,
            )
        )
        return res["agent"]["agent_id"]

    def make_mission(self, **kw) -> dict[str, Any]:
        args = dict(
            title="mission",
            objective="do the thing",
            owner="owen",
            completion_criteria={"all_required_tasks_completed": True},
        )
        args.update(kw)
        return self.ok(self.missions.create_mission(**args))["mission"]

    def make_task(self, mission_id: str | None = None, **kw) -> str:
        task, _ = self.registry.create_task(
            kind=kw.pop("kind", "noop"), title=kw.pop("title", "t"), mission_id=mission_id, **kw
        )
        return task["id"]

    def finish_task(self, task_id: str) -> None:
        self.registry.transition_task(task_id, new_state="RUNNING")
        self.registry.transition_task(task_id, new_state="COMPLETED")

    def advance(self, mission_id: str, *states: str, reason: str = "r") -> dict[str, Any]:
        mission = self.ok(self.missions.get_mission(mission_id))["mission"]
        for state in states:
            mission = self.ok(
                self.missions.transition_mission(
                    mission_id,
                    state,
                    expected_version=mission["version"],
                    actor="owen",
                    reason=reason,
                )
            )["mission"]
        return mission

    def mission_in_state(self, state: str) -> dict[str, Any]:
        """A mission that reached `state` only through allowed moves (COMPLETED via evaluate)."""
        m = self.make_mission()
        mid = m["mission_id"]
        path = {
            "DRAFT": (),
            "PLANNED": ("PLANNED",),
            "READY": ("PLANNED", "READY"),
            "ACTIVE": ("PLANNED", "READY", "ACTIVE"),
            "BLOCKED": ("PLANNED", "READY", "ACTIVE", "BLOCKED"),
            "IN_REVIEW": ("PLANNED", "READY", "ACTIVE", "IN_REVIEW"),
            "FAILED": ("PLANNED", "READY", "ACTIVE", "FAILED"),
            "CANCELLED": ("CANCELLED",),
            "COMPLETED": ("PLANNED", "READY", "ACTIVE", "IN_REVIEW"),
        }[state]
        if state in ("COMPLETED", "IN_REVIEW"):
            # "all required tasks completed" is never vacuously true: a mission needs one finished task
            self.finish_task(self.make_task(mid))
        mission = self.advance(mid, *path) if path else m
        if state == "COMPLETED":
            mission = self.ok(
                self.missions.complete_mission(mid, expected_version=mission["version"], actor="owen")
            )["mission"]
        self.assertEqual(mission["state"], state)
        return mission

    def count(self, table: str) -> int:
        return self.db.query_one(f"SELECT COUNT(*) AS c FROM {table}")["c"]  # test-only, fixed names


# --------------------------------------------------------------------------------------------
# externally reachable surface (routes, CLI, permissions)
# --------------------------------------------------------------------------------------------
_ROUTE_MODULES = (
    "cosd/server.py",
    "cosd/task_http.py",
    "cosd/execution_http.py",
    "cosd/files_http.py",
    "cosd/devices/http.py",
    "cosd/devices/pairing/http.py",
)
_ROUTE_RE = re.compile(r"""["'](/(?:v1/[A-Za-z0-9_/\-{}]*|health))["']""")


def collect_surface() -> dict[str, Any]:
    routes: dict[str, list[str]] = {}
    for rel in _ROUTE_MODULES:
        text = (ROOT / rel).read_text(encoding="utf-8")
        routes[rel] = sorted(set(_ROUTE_RE.findall(text)))
    from cosd import cli
    from cosd.devices.permissions import PERMISSIONS, PROFILE_PERMISSIONS

    return {
        "routes": routes,
        "cli": _cli_tree(cli),
        "permissions": list(PERMISSIONS),
        "profile_permissions": {k: sorted(v) for k, v in sorted(PROFILE_PERMISSIONS.items())},
    }


class _Captured(Exception):
    pass


def _cli_tree(cli_module) -> dict[str, Any]:
    import argparse
    from unittest import mock

    captured: list[argparse.ArgumentParser] = []

    def grab(self, *a, **k):
        captured.append(self)
        raise _Captured

    with mock.patch.object(argparse.ArgumentParser, "parse_args", grab):
        try:
            cli_module.main(["status"])
        except _Captured:
            pass
    return _walk(captured[0])


def _walk(parser) -> dict[str, Any]:
    tree: dict[str, Any] = {}
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict) and hasattr(action, "_name_parser_map"):
            for name, sub in sorted(choices.items()):
                tree[name] = {
                    "flags": sorted(o for a in sub._actions for o in a.option_strings),
                    "sub": _walk(sub),
                }
    return tree


def canonical(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
