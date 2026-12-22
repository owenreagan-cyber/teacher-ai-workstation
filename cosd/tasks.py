"""Task registry service (persistence only — no execution)."""
from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from .canonical_json import MAX_JSON_BYTES, JsonError, canonical_json, json_hash
from .storage import SCHEMA_VERSION, TaskDatabase
from .task_audit import TaskAudit, audit_path_for_db

MAX_LIST_LIMIT = 100
MAX_TITLE_LEN = 500
MAX_KIND_LEN = 64
MAX_IDEMPOTENCY_LEN = 128
MAX_TASK_KEY_LEN = 64
MAX_MISSION_TASKS = 500  # the 500-task bound per mission (also enforced by a trigger)
TASK_ROLES = frozenset({"coordinator", "implementer", "reviewer", "scanner", "general"})
_MISSION_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})

TERMINAL_STATES = frozenset({"COMPLETED", "CANCELLED"})


class TaskState(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class TaskError(Exception):
    def __init__(self, message: str, *, kind: str = "usage", http_status: int = 400):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status


# Central transition model (service-only paths; not arbitrary API).
_ALLOWED: dict[str, frozenset[str]] = {
    TaskState.QUEUED.value: frozenset({TaskState.RUNNING.value, TaskState.CANCELLED.value}),
    TaskState.RUNNING.value: frozenset(
        {TaskState.COMPLETED.value, TaskState.FAILED.value, TaskState.BLOCKED.value, TaskState.CANCELLED.value}
    ),
    TaskState.FAILED.value: frozenset({TaskState.QUEUED.value}),
    TaskState.BLOCKED.value: frozenset({TaskState.QUEUED.value, TaskState.CANCELLED.value}),
    TaskState.COMPLETED.value: frozenset(),
    TaskState.CANCELLED.value: frozenset(),
}


# Transitions made only by the execution layer's recovery, deliberately outside the public model
# above: an interrupted RUNNING task whose handler is safe to replay goes back to QUEUED.
_RECOVERY_EXTRA: frozenset[tuple[str, str]] = frozenset(
    {(TaskState.RUNNING.value, TaskState.QUEUED.value)}
)


def guard_transition(prev: str, new: str, *, recovery: bool = False) -> None:
    """Refuse any state change the central model does not allow. Terminal states have no exits."""
    if new in _ALLOWED.get(prev, frozenset()):
        return
    if recovery and (prev, new) in _RECOVERY_EXTRA:
        return
    raise TaskError(f"invalid transition {prev} -> {new}", kind="conflict", http_status=409)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True)


def _validate_json_field(name: str, value: Any, *, required_object: bool = True) -> str:
    if value is None:
        value = {}
    if not isinstance(value, (dict, list)) if not required_object else not isinstance(value, dict):
        raise TaskError(f"{name} must be a JSON object", kind="usage")
    raw = _json_dumps(value)
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise TaskError(f"{name} too large", kind="usage", http_status=413)
    return raw


def content_fingerprint(
    *,
    kind: str,
    title: str,
    description: str,
    payload: dict[str, Any],
    v3: dict[str, Any] | None = None,
) -> str:
    body: dict[str, Any] = {"kind": kind, "title": title, "description": description, "payload": payload}
    if v3:  # only when a mission binding is requested, so every legacy fingerprint is unchanged
        body["v3"] = v3
    return hashlib.sha256(_json_dumps(body).encode("utf-8")).hexdigest()


def _normalize_due_at(value: Any) -> str:
    """due_at as UTC ISO with milliseconds, or a usage error. Naive timestamps are refused."""
    try:
        if not isinstance(value, str):
            raise ValueError
        parsed = datetime.fromisoformat(value.strip())
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except (ValueError, OverflowError):
        raise TaskError("due_at must be an ISO timestamp with a timezone", kind="usage") from None


def _v3_fields(
    *, mission_id, agent_id, role, task_key, contract, parent_task_id, due_at
) -> dict[str, Any] | None:
    """Validate the optional mission fields of create_task. None means a legacy task."""
    for name, value in (("mission_id", mission_id), ("agent_id", agent_id), ("parent_task_id", parent_task_id)):
        if value is not None and (not isinstance(value, str) or not 0 < len(value) <= 128):
            raise TaskError(f"invalid {name}", kind="usage")
    if not isinstance(role, str) or role not in TASK_ROLES:
        raise TaskError("invalid role", kind="usage")
    if task_key is not None:
        if mission_id is None:
            raise TaskError("task_key requires a mission_id", kind="usage")
        if not isinstance(task_key, str) or not 0 < len(task_key) <= MAX_TASK_KEY_LEN:
            raise TaskError("task_key must be 1 to 64 characters", kind="usage")
    contract_json = None
    if contract is not None:
        try:
            contract_json = canonical_json(contract, name="contract")
        except JsonError as exc:
            raise TaskError(str(exc), kind="usage", http_status=413 if exc.code == "json_too_large" else 400) from None
    due = _normalize_due_at(due_at) if due_at is not None else None
    if all(v is None for v in (mission_id, agent_id, task_key, contract_json, parent_task_id, due)) and role == "general":
        return None
    return {
        "mission_id": mission_id,
        "agent_id": agent_id,
        "role": role,
        "task_key": task_key,
        "contract_json": contract_json if contract_json is not None else "{}",
        "contract_hash": json_hash(contract_json) if contract_json is not None else None,
        "parent_task_id": parent_task_id,
        "due_at": due,
    }


def _row_to_task(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "idempotency_key": row["idempotency_key"],
        "kind": row["kind"],
        "title": row["title"],
        "description": row["description"],
        "state": row["state"],
        "priority": row["priority"],
        "payload": json.loads(row["payload_json"] or "{}"),
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "error": json.loads(row["error_json"]) if row["error_json"] else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "cancelled_at": row["cancelled_at"],
        "requested_by": row["requested_by"],
        "source": row["source"],
        "schema_version": row["schema_version"],
        "data_class": row["data_class"],
    }


@dataclass
class TaskRegistry:
    db: TaskDatabase
    audit: TaskAudit = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.audit = TaskAudit(audit_path_for_db(self.db.path))

    @classmethod
    def open(cls, base: Path | None = None) -> TaskRegistry:
        return cls(TaskDatabase(base))

    def _append_event(
        self,
        conn,
        *,
        task_id: str,
        event_type: str,
        previous_state: str | None,
        new_state: str | None,
        details: dict | None = None,
    ) -> None:
        conn.execute(
            """INSERT INTO task_events(task_id, event_type, previous_state, new_state, details_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                event_type,
                previous_state,
                new_state,
                _json_dumps(details or {}),
                _utc_now(),
            ),
        )
        try:
            from .event_bus import get_event_bus

            title = (details or {}).get("title")
            bus = get_event_bus()
            etype = f"task.{event_type}"
            if new_state:
                etype = f"task.state.{new_state.lower()}"
            bus.publish(
                etype,
                task_id=task_id,
                title=str(title)[:200] if title else None,
                detail={
                    "previous_state": previous_state,
                    "new_state": new_state,
                    **({} if not details else {k: v for k, v in details.items() if k != "title"}),
                },
            )
        except Exception:  # noqa: BLE001
            pass

    def create_task(
        self,
        *,
        kind: str,
        title: str,
        description: str = "",
        payload: dict | None = None,
        priority: int = 0,
        idempotency_key: str | None = None,
        requested_by: str = "",
        source: str = "api",
        data_class: str = "internal",
        mission_id: str | None = None,
        agent_id: str | None = None,
        role: str = "general",
        task_key: str | None = None,
        contract: dict | None = None,
        parent_task_id: str | None = None,
        due_at: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        kind = (kind or "").strip()
        title = (title or "").strip()
        if not kind or len(kind) > MAX_KIND_LEN:
            raise TaskError("kind required (max 64 chars)", kind="usage")
        if not title or len(title) > MAX_TITLE_LEN:
            raise TaskError("title required (max 500 chars)", kind="usage")
        if idempotency_key is not None:
            idempotency_key = idempotency_key.strip()
            if not idempotency_key or len(idempotency_key) > MAX_IDEMPOTENCY_LEN:
                raise TaskError("invalid idempotency_key", kind="usage")
        if data_class not in ("public", "internal", "sensitive"):
            raise TaskError("data_class must be public, internal, or sensitive", kind="usage")
        payload = payload if payload is not None else {}
        payload_json = _validate_json_field("payload", payload)
        v3 = _v3_fields(
            mission_id=mission_id,
            agent_id=agent_id,
            role=role,
            task_key=task_key,
            contract=contract,
            parent_task_id=parent_task_id,
            due_at=due_at,
        )
        fp = content_fingerprint(
            kind=kind,
            title=title,
            description=description,
            payload=payload,
            v3=None if v3 is None else {k: v for k, v in v3.items() if k != "contract_json"},
        )

        if idempotency_key:
            existing = self.db.query_one(
                "SELECT * FROM tasks WHERE idempotency_key = ?", (idempotency_key,)
            )
            if existing:
                if existing["content_fingerprint"] != fp:
                    raise TaskError(
                        "idempotency_key reused with different task content",
                        kind="conflict",
                        http_status=409,
                    )
                return _row_to_task(existing), True

        task_id = secrets.token_hex(16)
        now = _utc_now()
        bound = v3 or {
            "mission_id": None,
            "agent_id": None,
            "role": "general",
            "task_key": None,
            "contract_json": "{}",
            "contract_hash": None,
            "parent_task_id": None,
            "due_at": None,
        }
        with self.db.transaction() as conn:
            if v3 is not None:
                self._check_mission_binding(conn, v3)
            conn.execute(
                """INSERT INTO tasks(
                    id, idempotency_key, kind, title, description, state, priority,
                    payload_json, created_at, updated_at, requested_by, source,
                    schema_version, content_fingerprint, data_class,
                    mission_id, agent_id, role, task_key, contract_json, contract_hash,
                    parent_task_id, due_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    idempotency_key,
                    kind,
                    title,
                    description,
                    TaskState.QUEUED.value,
                    int(priority),
                    payload_json,
                    now,
                    now,
                    requested_by,
                    source,
                    SCHEMA_VERSION,
                    fp,
                    data_class,
                    bound["mission_id"],
                    bound["agent_id"],
                    bound["role"],
                    bound["task_key"],
                    bound["contract_json"],
                    bound["contract_hash"],
                    bound["parent_task_id"],
                    bound["due_at"],
                ),
            )
            self._append_event(
                conn,
                task_id=task_id,
                event_type="created",
                previous_state=None,
                new_state=TaskState.QUEUED.value,
                details={"source": source, "title": title}
                | ({"mission_id": bound["mission_id"]} if bound["mission_id"] else {}),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        self.audit.record("cosd_task_created", task_id=task_id, state=TaskState.QUEUED.value)
        return _row_to_task(row), False

    @staticmethod
    def _check_mission_binding(conn, v3: dict[str, Any]) -> None:
        """Validate the mission, agent and parent a new task points at, under the write lock."""
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")  # the checks and the insert are one atomic step
        mission_id = v3["mission_id"]
        if mission_id is not None:
            mission = conn.execute("SELECT state FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
            if not mission:
                raise TaskError("mission not found", kind="usage")
            if mission["state"] in _MISSION_TERMINAL_STATES:
                raise TaskError("mission is finished and takes no new tasks", kind="conflict", http_status=409)
            held = conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE mission_id = ?", (mission_id,)).fetchone()["c"]
            if held >= MAX_MISSION_TASKS:
                raise TaskError(f"a mission holds at most {MAX_MISSION_TASKS} tasks", kind="conflict", http_status=409)
            if v3["task_key"] is not None and conn.execute(
                "SELECT 1 FROM tasks WHERE mission_id = ? AND task_key = ?", (mission_id, v3["task_key"])
            ).fetchone():
                raise TaskError("task_key already used in this mission", kind="conflict", http_status=409)
        if v3["agent_id"] is not None and not conn.execute(
            "SELECT 1 FROM agents WHERE agent_id = ?", (v3["agent_id"],)
        ).fetchone():
            raise TaskError("agent not found", kind="usage")
        if v3["parent_task_id"] is not None:
            parent = conn.execute("SELECT mission_id FROM tasks WHERE id = ?", (v3["parent_task_id"],)).fetchone()
            if not parent:
                raise TaskError("parent task not found", kind="usage")
            if parent["mission_id"] != mission_id:  # both None (two legacy tasks) is a match
                raise TaskError("parent task belongs to another mission", kind="usage")

    def get_task(self, task_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if not row:
            raise TaskError("task not found", kind="not_found", http_status=404)
        return _row_to_task(row)

    def is_cancelled(self, task_id: str) -> bool:
        """Read-only cancel signal: true once the task row is CANCELLED. Unknown task: false."""
        row = self.db.query_one("SELECT state FROM tasks WHERE id = ?", (task_id,))
        return bool(row) and row["state"] == TaskState.CANCELLED.value

    def list_tasks(
        self,
        *,
        state: str | None = None,
        kind: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        offset = max(0, int(offset))
        clauses = ["1=1"]
        params: list[Any] = []
        if state:
            if state not in TaskState._value2member_map_:
                raise TaskError("invalid state filter", kind="usage")
            clauses.append("state = ?")
            params.append(state)
        if kind:
            clauses.append("kind = ?")
            params.append(kind.strip())
        where = " AND ".join(clauses)
        total = self.db.query_one(f"SELECT COUNT(*) AS c FROM tasks WHERE {where}", params)["c"]
        rows = self.db.query_all(
            f"""SELECT * FROM tasks WHERE {where}
                ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return {
            "ok": True,
            "tasks": [_row_to_task(r) for r in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def _transition(self, task_id: str, **kw: Any) -> dict[str, Any]:
        return self._transition_from(task_id, **kw)[0]

    def _transition_from(
        self,
        task_id: str,
        *,
        new_state: str,
        event_type: str,
        details: dict | None = None,
        started_at: bool = False,
        completed_at: bool = False,
        cancelled_at: bool = False,
        result: dict | None = None,
        error: dict | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Move a task along the central model; returns (updated task, the state it left)."""
        now = _utc_now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                raise TaskError("task not found", kind="not_found", http_status=404)
            prev = row["state"]
            guard_transition(prev, new_state)
            sets = ["state = ?", "updated_at = ?"]
            vals: list[Any] = [new_state, now]
            if started_at:
                sets.append("started_at = ?")
                vals.append(now)
            if completed_at:
                sets.append("completed_at = ?")
                vals.append(now)
            if cancelled_at:
                sets.append("cancelled_at = ?")
                vals.append(now)
            if result is not None:
                sets.append("result_json = ?")
                vals.append(_validate_json_field("result", result))
            if error is not None:
                sets.append("error_json = ?")
                vals.append(_validate_json_field("error", error))
            vals.extend([task_id, prev])
            # Conditional on the state that was validated: a concurrent writer (another connection)
            # that moved the task meanwhile must not be overwritten.
            cur = conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ? AND state = ?", vals)
            if cur.rowcount != 1:
                raise TaskError("task state changed concurrently", kind="conflict", http_status=409)
            self._append_event(
                conn,
                task_id=task_id,
                event_type=event_type,
                previous_state=prev,
                new_state=new_state,
                details=details,
            )
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return _row_to_task(updated), prev

    def transition_task(
        self,
        task_id: str,
        *,
        new_state: str,
        event_type: str = "transition",
        details: dict | None = None,
    ) -> dict[str, Any]:
        """Internal transition hook (e.g. future executor)."""
        extra: dict[str, Any] = {}
        if new_state == TaskState.RUNNING.value:
            extra["started_at"] = True
        if new_state == TaskState.COMPLETED.value:
            extra["completed_at"] = True
        if new_state == TaskState.CANCELLED.value:
            extra["cancelled_at"] = True
        return self._transition(task_id, new_state=new_state, event_type=event_type, details=details, **extra)

    def cancel_task(self, task_id: str, *, reason: str = "") -> dict[str, Any]:
        row = self.get_task(task_id)
        if row["state"] in TERMINAL_STATES:
            raise TaskError("task already terminal", kind="conflict", http_status=409)
        if row["state"] not in (
            TaskState.QUEUED.value,
            TaskState.RUNNING.value,
            TaskState.BLOCKED.value,
        ):
            raise TaskError("task cannot be cancelled", kind="conflict", http_status=409)
        updated, prev = self._transition_from(
            task_id,
            new_state=TaskState.CANCELLED.value,
            event_type="cancelled",
            details={"reason": reason} if reason else {},
            cancelled_at=True,
        )
        self.audit.record(
            "cosd_task_cancelled", task_id=task_id, previous_state=prev, new_state=TaskState.CANCELLED.value
        )
        return updated

    def retry_task(self, task_id: str) -> dict[str, Any]:
        row = self.get_task(task_id)
        if row["state"] not in (TaskState.FAILED.value, TaskState.BLOCKED.value):
            raise TaskError("only FAILED or BLOCKED tasks may be retried", kind="conflict", http_status=409)
        updated, prev = self._transition_from(
            task_id,
            new_state=TaskState.QUEUED.value,
            event_type="retry",
            details={},
        )
        self.audit.record(
            "cosd_task_retried", task_id=task_id, previous_state=prev, new_state=TaskState.QUEUED.value
        )
        return updated

    def get_task_history(self, task_id: str) -> dict[str, Any]:
        self.get_task(task_id)
        rows = self.db.query_all(
            """SELECT id, task_id, event_type, previous_state, new_state, details_json, created_at
               FROM task_events WHERE task_id = ? ORDER BY id ASC""",
            (task_id,),
        )
        events = [
            {
                "id": r["id"],
                "task_id": r["task_id"],
                "event_type": r["event_type"],
                "previous_state": r["previous_state"],
                "new_state": r["new_state"],
                "details": json.loads(r["details_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        return {"ok": True, "task_id": task_id, "events": events}

    def get_task_counts(self) -> dict[str, int]:
        rows = self.db.query_all("SELECT state, COUNT(*) AS c FROM tasks GROUP BY state")
        counts = {s.value: 0 for s in TaskState}
        for r in rows:
            counts[r["state"]] = r["c"]
        return counts
