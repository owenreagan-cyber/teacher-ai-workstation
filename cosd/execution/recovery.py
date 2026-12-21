"""Reconciliation of interrupted executions.

Run at startup, and lazily (no background loop, thread or scheduler) when a task is claimed or
executed and when runtime status is read. It is idempotent and never resurrects a terminal task:

* a RUNNING task whose attempt is unfinished and whose lease is gone or expired is repaired
  according to its handler's recovery policy (requeue, or block for a human);
* a COMPLETED or CANCELLED task that still has an unfinished attempt or an active lease (for
  example a worker that was mid-run when the task was cancelled) has the attempt finished and the
  lease expired. Its task state is never touched.
"""
from __future__ import annotations

from typing import Any

from cosd.tasks import TERMINAL_STATES, TaskRegistry, TaskState, _json_dumps, _utc_now, guard_transition

from .checkpoints import latest_checkpoint_db
from .dispatcher import HandlerRegistry
from .leases import expire_stale_leases, lease_expired

_TERMINAL = tuple(sorted(TERMINAL_STATES))


class Recovery:
    def __init__(self, registry: TaskRegistry, handlers: HandlerRegistry):
        self.registry = registry
        self.handlers = handlers

    # -- public ---------------------------------------------------------------------------
    def run(self) -> dict[str, Any]:
        repaired: list[dict[str, str]] = []
        with self.registry.db.transaction() as conn:
            expire_stale_leases(conn)
            for task_id in self._candidates(conn):
                action = self._reconcile_task(conn, task_id)
                if action:
                    repaired.append({"task_id": task_id, "action": action})
        if repaired:
            self.registry.audit.record("cosd_recovery_scan", count=len(repaired))
        return {"ok": True, "repaired": repaired}

    def reconcile_task(self, task_id: str) -> str | None:
        """Reconcile one task (used by a worker that has just lost its lease). Idempotent."""
        with self.registry.db.transaction() as conn:
            action = self._reconcile_task(conn, task_id)
        if action:
            self.registry.audit.record("cosd_recovery_scan", count=1)
        return action

    # -- internals ------------------------------------------------------------------------
    def _candidates(self, conn) -> list[str]:
        placeholders = ",".join("?" for _ in _TERMINAL)
        unfinished = "EXISTS (SELECT 1 FROM execution_attempts a WHERE a.task_id = t.id AND a.finished_at IS NULL)"
        active_lease = "EXISTS (SELECT 1 FROM worker_leases l WHERE l.task_id = t.id AND l.state = 'active')"
        rows = conn.execute(
            f"""SELECT t.id FROM tasks t
                WHERE (t.state = ? AND {unfinished})
                   OR (t.state IN ({placeholders}) AND ({unfinished} OR {active_lease}))
                ORDER BY t.created_at ASC, t.id ASC""",
            (TaskState.RUNNING.value, *_TERMINAL),
        ).fetchall()
        return [r["id"] for r in rows]

    def _reconcile_task(self, conn, task_id: str) -> str | None:
        task = conn.execute("SELECT id, state, kind FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            return None
        attempts = conn.execute(
            "SELECT id FROM execution_attempts WHERE task_id = ? AND finished_at IS NULL ORDER BY id ASC",
            (task_id,),
        ).fetchall()
        lease = conn.execute("SELECT * FROM worker_leases WHERE task_id = ?", (task_id,)).fetchone()
        lease_active = lease is not None and lease["state"] == "active"
        state = task["state"]
        now = _utc_now()

        if state in TERMINAL_STATES:
            if not attempts and not lease_active:
                return None
            self._finish(conn, attempts, lease if lease_active else None, now, {"interrupted": True, "reason": "task_terminal"})
            self._event(conn, task_id, "recovery", state, None, {"policy": "none", "action": "terminal_reconciled"}, now)
            return "terminal_reconciled"

        if state != TaskState.RUNNING.value or not attempts:
            return None
        if lease_active and not lease_expired(lease["expires_at"]):
            return None  # a live worker still holds it

        policy = "block_on_interrupt"
        try:
            policy = self.handlers.get(task["kind"]).recovery_policy
        except Exception:  # noqa: BLE001 - an unknown handler is blocked for a human, never replayed
            pass
        cp = latest_checkpoint_db(self.registry.db, attempt_id=attempts[-1]["id"], checkpoint_key="progress")
        if policy == "safe_replay":
            new_state, action = TaskState.QUEUED.value, "requeued"
        elif policy == "checkpoint_resume" and cp:
            new_state, action = TaskState.BLOCKED.value, "blocked_checkpoint"
        else:
            new_state, action = TaskState.BLOCKED.value, "blocked_uncertain"
        prev = state
        guard_transition(prev, new_state, recovery=True)
        # Conditional on RUNNING: if anything moved the task meanwhile, leave it exactly as it is.
        moved = conn.execute(
            "UPDATE tasks SET state = ?, updated_at = ? WHERE id = ? AND state = ?",
            (new_state, now, task_id, TaskState.RUNNING.value),
        )
        if moved.rowcount != 1:
            return None
        self._finish(conn, attempts, lease if lease_active else None, now, {"interrupted": True})
        self._event(conn, task_id, "recovery", prev, new_state, {"policy": policy}, now)
        return action

    @staticmethod
    def _finish(conn, attempts, lease, now: str, error: dict) -> None:
        if lease is not None:
            conn.execute("UPDATE worker_leases SET state = 'expired' WHERE lease_id = ?", (lease["lease_id"],))
        for attempt in attempts:
            conn.execute(
                """UPDATE execution_attempts SET state = 'RECOVERING', finished_at = ?, heartbeat_at = ?,
                   error_json = ? WHERE id = ? AND finished_at IS NULL""",
                (now, now, _json_dumps(error), attempt["id"]),
            )

    @staticmethod
    def _event(conn, task_id: str, event_type: str, prev: str | None, new: str | None, details: dict, now: str) -> None:
        conn.execute(
            """INSERT INTO task_events(task_id, event_type, previous_state, new_state, details_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (task_id, event_type, prev, new, _json_dumps(details), now),
        )
