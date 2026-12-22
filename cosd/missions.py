"""Missions: a durable goal with a lifecycle, a task set and completion criteria. Storage only.

* A mission is never deleted and has no state setter. A caller asks for a *named move* and the move
  must be in ``_ALLOWED``; anything else is refused. Every move is one conditional write
  (``UPDATE ... WHERE mission_id = ? AND state = ? AND version = ?``) plus its event row in the same
  transaction, so two racing moves have exactly one winner and the other gets a clean refusal.
* COMPLETED is reachable only through :meth:`MissionRepository.complete_mission`, which runs the pure
  ``evaluate_completion`` over the mission's facts inside the same transaction and records the passing
  evaluation. The database refuses a COMPLETED update that is not preceded by that record.
* History goes into ``mission_events`` (append-only). Nothing here writes the audit log.
"""
from __future__ import annotations

import json
from typing import Any

from .completion import ALLOWED_PREDICATES, evaluate_completion, load_snapshot, requested_predicates
from .repo_common import (
    Refusal,
    begin_write,
    enum,
    json_hash,
    new_id,
    norm_ts,
    now_str,
    page,
    repository_method,
    req_id,
    req_int,
    req_json,
    req_str,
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

# The only moves. Terminal states have none. IN_REVIEW -> COMPLETED is listed because it is the one
# legal way to reach COMPLETED, but it is only ever taken by complete_mission().
_ALLOWED: dict[str, frozenset[str]] = {
    "DRAFT": frozenset({"PLANNED", "CANCELLED"}),
    "PLANNED": frozenset({"READY", "DRAFT", "CANCELLED"}),
    "READY": frozenset({"ACTIVE", "CANCELLED"}),
    "ACTIVE": frozenset({"IN_REVIEW", "BLOCKED", "FAILED", "CANCELLED"}),
    "BLOCKED": frozenset({"ACTIVE", "FAILED", "CANCELLED"}),
    "IN_REVIEW": frozenset({"COMPLETED", "ACTIVE", "FAILED", "CANCELLED"}),
    "COMPLETED": frozenset(),
    "FAILED": frozenset(),
    "CANCELLED": frozenset(),
}
DATA_CLASSES = frozenset({"public", "internal", "sensitive"})
MAX_REASON_LEN = 2000


def mission_dict(row) -> dict[str, Any]:
    return {
        "mission_id": row["mission_id"],
        "title": row["title"],
        "objective": row["objective"],
        "scope": json.loads(row["scope_json"]),
        "project_id": row["project_id"],
        "owner": row["owner"],
        "priority": row["priority"],
        "state": row["state"],
        "state_reason": row["state_reason"],
        "deadline_at": row["deadline_at"],
        "completion_criteria": json.loads(row["completion_criteria_json"]),
        "authority": json.loads(row["authority_json"]),
        "data_class": row["data_class"],
        "content_fingerprint": row["content_fingerprint"],
        "version": row["version"],
        "created_by": row["created_by"],
        "source": row["source"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "cancelled_at": row["cancelled_at"],
    }


def _task_dict(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "state": row["state"],
        "priority": row["priority"],
        "mission_id": row["mission_id"],
        "agent_id": row["agent_id"],
        "role": row["role"],
        "task_key": row["task_key"],
        "contract": json.loads(row["contract_json"] or "{}"),
        "contract_hash": row["contract_hash"],
        "parent_task_id": row["parent_task_id"],
        "due_at": row["due_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _event_dict(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "mission_id": row["mission_id"],
        "event_type": row["event_type"],
        "previous_state": row["previous_state"],
        "new_state": row["new_state"],
        "actor": row["actor"],
        "details": json.loads(row["details_json"] or "{}"),
        "created_at": row["created_at"],
    }


def _criteria(value: Any) -> dict[str, Any]:
    """Validate completion criteria: only allowlisted predicates, with well-formed values."""
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise Refusal("invalid_json", "completion_criteria must be a JSON object")
    for name, setting in value.items():
        if not isinstance(name, str) or name not in ALLOWED_PREDICATES:
            raise Refusal("unknown_completion_predicate", "completion_criteria may only name allowed predicates")
        if name == "required_evidence":
            ok = isinstance(setting, list) and 0 < len(setting) <= 32
            if not ok or not all(isinstance(k, str) and 0 < len(k) <= 64 for k in setting):
                raise Refusal("invalid_field", "required_evidence must list 1 to 32 evidence kinds")
        elif not isinstance(setting, bool):
            raise Refusal("invalid_field", f"{name} must be true or false")
    return value


def _actor(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise Refusal("actor_required", "actor must be 1 to 200 characters")
    return value.strip()


def _reason(value: Any) -> str:
    if not isinstance(value, str) or len(value) > MAX_REASON_LEN:
        raise Refusal("invalid_field", f"reason must be text of at most {MAX_REASON_LEN} characters")
    return value.strip()


def _version(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Refusal("invalid_version", "expected_version must be a positive integer")
    return value


class MissionRepository:
    def __init__(self, db):
        self.db = db

    # -- create / read -------------------------------------------------------------------------
    @repository_method
    def create_mission(
        self,
        title: str,
        objective: str,
        owner: str,
        scope: dict | None = None,
        project_id: str | None = None,
        priority: int = 0,
        deadline_at: str | None = None,
        completion_criteria: dict | None = None,
        authority: dict | None = None,
        data_class: str = "internal",
        created_by: str = "",
        source: str = "api",
    ) -> dict[str, Any]:
        title = req_str("title", title, max_len=500)
        objective = req_str("objective", objective, max_len=16384)
        owner = req_str("owner", owner, max_len=200)
        priority = req_int("priority", priority, lo=-1_000_000, hi=1_000_000)
        data_class = enum("data_class", data_class, DATA_CLASSES)
        created_by = req_str("created_by", created_by, max_len=200, min_len=0)
        source = req_str("source", source, max_len=64)
        deadline = norm_ts(deadline_at, name="deadline_at") if deadline_at is not None else None
        project_id = req_id("project_id", project_id) if project_id is not None else None
        scope_json = req_json("scope", scope)
        authority_json = req_json("authority", authority)
        criteria = _criteria(completion_criteria)
        if not criteria:
            raise Refusal(
                "no_completion_criteria",
                "a mission needs a clear end point: name at least one completion criterion "
                "(for example all_required_tasks_completed)",
            )
        criteria_json = req_json("completion_criteria", criteria)
        fingerprint = json_hash(
            req_json(
                "mission",
                {
                    "title": title,
                    "objective": objective,
                    "owner": owner,
                    "project_id": project_id,
                    "priority": priority,
                    "deadline_at": deadline,
                    "data_class": data_class,
                    "scope": json.loads(scope_json),
                    "authority": json.loads(authority_json),
                    "completion_criteria": json.loads(criteria_json),
                },
            )
        )
        mission_id, now = new_id(), now_str()
        with self.db.transaction() as conn:
            begin_write(conn)
            if project_id is not None and not conn.execute(
                "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone():
                raise Refusal("project_not_found", "project not found")
            conn.execute(
                """INSERT INTO missions(mission_id, title, objective, scope_json, project_id, owner, priority,
                       state, state_reason, deadline_at, completion_criteria_json, authority_json, data_class,
                       content_fingerprint, version, created_by, source, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'DRAFT', '', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
                (mission_id, title, objective, scope_json, project_id, owner, priority, deadline, criteria_json,
                 authority_json, data_class, fingerprint, created_by, source, now, now),
            )
            self._event(conn, mission_id, "created", None, "DRAFT", created_by or owner, {}, now)
            row = conn.execute("SELECT * FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        return {"ok": True, "mission": mission_dict(row)}

    @repository_method
    def get_mission(self, mission_id: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        row = self.db.query_one("SELECT * FROM missions WHERE mission_id = ?", (mission_id,))
        if row is None:
            raise Refusal("mission_not_found", "mission not found")
        return {"ok": True, "mission": mission_dict(row)}

    @repository_method
    def list_missions(self, state: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        limit, offset = page(limit, offset)
        if state is not None:
            state = enum("state", state, MISSION_STATES, code="invalid_state")
        rows = self.db.query_all(
            """SELECT * FROM missions WHERE (? IS NULL OR state = ?)
               ORDER BY priority DESC, created_at DESC, mission_id LIMIT ? OFFSET ?""",
            (state, state, limit, offset),
        )
        total = self.db.query_one("SELECT COUNT(*) AS c FROM missions WHERE (? IS NULL OR state = ?)", (state, state))["c"]
        return {"ok": True, "missions": [mission_dict(r) for r in rows], "total": total, "limit": limit, "offset": offset}

    @repository_method
    def list_mission_events(self, mission_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        limit, offset = page(limit, offset)
        if self.db.query_one("SELECT 1 FROM missions WHERE mission_id = ?", (mission_id,)) is None:
            raise Refusal("mission_not_found", "mission not found")
        rows = self.db.query_all(
            "SELECT * FROM mission_events WHERE mission_id = ? ORDER BY id LIMIT ? OFFSET ?", (mission_id, limit, offset)
        )
        total = self.db.query_one("SELECT COUNT(*) AS c FROM mission_events WHERE mission_id = ?", (mission_id,))["c"]
        return {"ok": True, "mission_id": mission_id, "events": [_event_dict(r) for r in rows],
                "total": total, "limit": limit, "offset": offset}

    @repository_method
    def list_mission_tasks(self, mission_id: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        if self.db.query_one("SELECT 1 FROM missions WHERE mission_id = ?", (mission_id,)) is None:
            raise Refusal("mission_not_found", "mission not found")
        rows = self.db.query_all("SELECT * FROM tasks WHERE mission_id = ? ORDER BY created_at, id", (mission_id,))
        return {"ok": True, "mission_id": mission_id, "tasks": [_task_dict(r) for r in rows]}

    # -- lifecycle -----------------------------------------------------------------------------
    @repository_method
    def transition_mission(
        self, mission_id: str, to_state: str, *, expected_version: int, actor: str, reason: str = ""
    ) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        to_state = enum("to_state", to_state, MISSION_STATES, code="invalid_state")
        expected_version = _version(expected_version)
        actor = _actor(actor)
        reason = _reason(reason)
        if to_state == "COMPLETED":
            raise Refusal("completion_requires_evaluation", "COMPLETED is reached only through complete_mission")
        with self.db.transaction() as conn:
            begin_write(conn)
            row = self._current(conn, mission_id, expected_version)
            prev = row["state"]
            if to_state not in _ALLOWED[prev]:
                raise Refusal("invalid_transition", f"a {prev} mission cannot move to {to_state}")
            if prev == "BLOCKED" and not reason:
                raise Refusal("reason_required", "a reason is required to leave BLOCKED")
            self._move(conn, mission_id, prev, to_state, expected_version, actor, reason)
            updated = conn.execute("SELECT * FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        return {"ok": True, "mission": mission_dict(updated)}

    @repository_method
    def complete_mission(self, mission_id: str, *, expected_version: int, actor: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        expected_version = _version(expected_version)
        actor = _actor(actor)
        with self.db.transaction() as conn:
            begin_write(conn)
            row = self._current(conn, mission_id, expected_version)
            if row["state"] != "IN_REVIEW":
                raise Refusal("invalid_transition", f"a {row['state']} mission cannot be completed")
            snapshot = load_snapshot(conn, mission_id)
            result = evaluate_completion(snapshot)
            if not result.met:
                if result.unmet and result.unmet[0]["code"] == "no_completion_criteria":
                    raise Refusal("no_completion_criteria", "the mission has no completion criteria to meet")
                raise Refusal("completion_criteria_not_met", "completion criteria are not met", unmet=list(result.unmet))
            details = {
                "met": True,
                "predicates": requested_predicates(snapshot.criteria),
                "criteria_hash": json_hash(req_json("criteria", dict(snapshot.criteria))),
            }
            self._event(conn, mission_id, "completion_evaluated", None, None, actor, details, now_str())
            self._move(conn, mission_id, "IN_REVIEW", "COMPLETED", expected_version, actor, "")
            updated = conn.execute("SELECT * FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        return {"ok": True, "mission": mission_dict(updated)}

    # -- evidence ------------------------------------------------------------------------------
    @repository_method
    def record_evidence(
        self, task_id: str, kind: str, summary: str = "", payload: dict | None = None, attempt_id: int | None = None
    ) -> dict[str, Any]:
        task_id = req_id("task_id", task_id)
        kind = req_str("kind", kind, max_len=64)
        summary = req_str("summary", summary, max_len=4096, min_len=0)
        payload_json = req_json("payload", payload)
        if attempt_id is not None:
            attempt_id = req_int("attempt_id", attempt_id, lo=1, hi=2**62)
        content_hash = json_hash(
            req_json("evidence", {"kind": kind, "summary": summary, "payload": json.loads(payload_json)})
        )
        evidence_id, now = new_id(), now_str()
        with self.db.transaction() as conn:
            begin_write(conn)
            if not conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone():
                raise Refusal("task_not_found", "task not found")
            if attempt_id is not None and not conn.execute(
                "SELECT 1 FROM execution_attempts WHERE id = ? AND task_id = ?", (attempt_id, task_id)
            ).fetchone():
                raise Refusal("attempt_not_found", "attempt not found for this task")
            conn.execute(
                """INSERT INTO task_evidence(evidence_id, task_id, attempt_id, kind, summary, payload_json,
                       content_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (evidence_id, task_id, attempt_id, kind, summary, payload_json, content_hash, now),
            )
        return {
            "ok": True,
            "evidence": {
                "evidence_id": evidence_id,
                "task_id": task_id,
                "attempt_id": attempt_id,
                "kind": kind,
                "summary": summary,
                "payload": json.loads(payload_json),
                "content_hash": content_hash,
                "created_at": now,
            },
        }

    # -- internals -----------------------------------------------------------------------------
    @staticmethod
    def _current(conn, mission_id: str, expected_version: int):
        row = conn.execute("SELECT state, version FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        if row is None:
            raise Refusal("mission_not_found", "mission not found")
        if row["version"] != expected_version:
            raise Refusal("stale_version", "the mission changed since it was read", current_version=row["version"])
        return row

    @staticmethod
    def _event(conn, mission_id, event_type, previous_state, new_state, actor, details, now) -> None:
        conn.execute(
            """INSERT INTO mission_events(mission_id, event_type, previous_state, new_state, actor, details_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (mission_id, event_type, previous_state, new_state, actor, req_json("details", details), now),
        )

    def _move(self, conn, mission_id: str, prev: str, new: str, version: int, actor: str, reason: str) -> None:
        now = now_str()
        cur = conn.execute(
            """UPDATE missions SET state = ?, state_reason = ?, version = version + 1, updated_at = ?,
                   started_at = CASE WHEN ? = 'ACTIVE' AND started_at IS NULL THEN ? ELSE started_at END,
                   completed_at = CASE WHEN ? = 'COMPLETED' THEN ? ELSE completed_at END,
                   cancelled_at = CASE WHEN ? = 'CANCELLED' THEN ? ELSE cancelled_at END
               WHERE mission_id = ? AND state = ? AND version = ?""",
            (new, reason, now, new, now, new, now, new, now, mission_id, prev, version),
        )
        if cur.rowcount != 1:  # another writer moved it between the read and this write
            raise Refusal("stale_version", "the mission changed since it was read")
        self._event(conn, mission_id, "state_changed", prev, new, actor, {"reason": reason} if reason else {}, now)
