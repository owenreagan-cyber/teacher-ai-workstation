"""Task dependencies inside one mission: a directed acyclic graph, bounded by the 500-task limit.

An edge ``task_id -> depends_on_task_id`` means "task_id waits for depends_on_task_id". The repository
refuses self-edges, edges that leave the mission (or touch a task that has no mission), duplicate edges
and cycles. The same rules are enforced again by triggers, so a writer that skips this module is still
stopped. Storage only: nothing here schedules or runs a task.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from .repo_common import Refusal, begin_write, enum, now_str, repository_method, req_id

DEPENDENCY_KINDS = frozenset({"finish_to_start", "evidence_required"})
_MISSION_TERMINAL = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_OPEN_TASK_STATES = frozenset({"QUEUED", "BLOCKED"})


def _dep_dict(row) -> dict[str, Any]:
    return {
        "task_id": row["task_id"],
        "depends_on_task_id": row["depends_on_task_id"],
        "dependency_kind": row["dependency_kind"],
        "created_at": row["created_at"],
    }


class DependencyRepository:
    def __init__(self, db):
        self.db = db

    @repository_method
    def add_dependency(self, task_id: str, depends_on_task_id: str, kind: str = "finish_to_start") -> dict[str, Any]:
        task_id = req_id("task_id", task_id)
        depends_on_task_id = req_id("depends_on_task_id", depends_on_task_id)
        if task_id == depends_on_task_id:
            raise Refusal("self_dependency", "a task cannot depend on itself")
        kind = enum("kind", kind, DEPENDENCY_KINDS, code="invalid_dependency_kind")
        with self.db.transaction() as conn:
            begin_write(conn)  # the checks below and the insert are one atomic step
            rows = {
                r["id"]: r
                for r in conn.execute(
                    "SELECT id, mission_id, state FROM tasks WHERE id IN (?, ?)", (task_id, depends_on_task_id)
                )
            }
            if task_id not in rows or depends_on_task_id not in rows:
                raise Refusal("task_not_found", "task not found")
            mission_id = rows[task_id]["mission_id"]
            if mission_id is None or mission_id != rows[depends_on_task_id]["mission_id"]:
                raise Refusal("cross_mission_dependency", "both tasks must belong to the same mission")
            mission = conn.execute("SELECT state FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
            if mission is None or mission["state"] in _MISSION_TERMINAL:
                raise Refusal("mission_closed", "the mission is finished")
            if rows[task_id]["state"] not in _OPEN_TASK_STATES:
                raise Refusal("task_not_pending", "a dependency can only be added to a task that has not started")
            if conn.execute(
                "SELECT 1 FROM task_dependencies WHERE task_id = ? AND depends_on_task_id = ?",
                (task_id, depends_on_task_id),
            ).fetchone():
                raise Refusal("dependency_exists", "that dependency already exists")
            cycle = conn.execute(
                """WITH RECURSIVE reach(id) AS (
                       SELECT ?
                       UNION
                       SELECT d.depends_on_task_id FROM task_dependencies d JOIN reach r ON d.task_id = r.id
                   )
                   SELECT 1 FROM reach WHERE id = ?""",
                (depends_on_task_id, task_id),
            ).fetchone()
            if cycle:
                raise Refusal("dependency_cycle", "that dependency would create a cycle")
            now = now_str()
            try:
                conn.execute(
                    """INSERT INTO task_dependencies(task_id, depends_on_task_id, dependency_kind, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (task_id, depends_on_task_id, kind, now),
                )
            except sqlite3.IntegrityError as exc:  # a trigger or constraint caught what the checks missed
                raise Refusal("dependency_rejected", "the database refused that dependency") from exc
            row = conn.execute(
                "SELECT * FROM task_dependencies WHERE task_id = ? AND depends_on_task_id = ?",
                (task_id, depends_on_task_id),
            ).fetchone()
        return {"ok": True, "dependency": _dep_dict(row)}

    @repository_method
    def list_dependencies(self, task_id: str) -> dict[str, Any]:
        """What this task waits for."""
        task_id = req_id("task_id", task_id)
        if self.db.query_one("SELECT 1 FROM tasks WHERE id = ?", (task_id,)) is None:
            raise Refusal("task_not_found", "task not found")
        rows = self.db.query_all(
            "SELECT * FROM task_dependencies WHERE task_id = ? ORDER BY created_at, depends_on_task_id", (task_id,)
        )
        return {"ok": True, "task_id": task_id, "dependencies": [_dep_dict(r) for r in rows]}

    @repository_method
    def list_dependents(self, task_id: str) -> dict[str, Any]:
        """Which tasks wait for this one."""
        task_id = req_id("task_id", task_id)
        if self.db.query_one("SELECT 1 FROM tasks WHERE id = ?", (task_id,)) is None:
            raise Refusal("task_not_found", "task not found")
        rows = self.db.query_all(
            "SELECT * FROM task_dependencies WHERE depends_on_task_id = ? ORDER BY created_at, task_id", (task_id,)
        )
        return {"ok": True, "task_id": task_id, "dependents": [_dep_dict(r) for r in rows]}
