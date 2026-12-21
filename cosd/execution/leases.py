"""Worker lease ownership."""
from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

LEASE_TTL_S = 30.0  # read at call time, so tests may override it (mock.patch.object)
HEARTBEAT_MIN_S = 0.05
HEARTBEAT_MAX_S = 10.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def heartbeat_interval_s() -> float:
    """How often a running handler renews its lease: a third of the TTL, bounded."""
    return max(HEARTBEAT_MIN_S, min(HEARTBEAT_MAX_S, LEASE_TTL_S / 3.0))


def new_worker_id() -> str:
    return secrets.token_hex(8)


def _expires_from_now() -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=LEASE_TTL_S)).isoformat(timespec="milliseconds")


def lease_expired(expires_at: str) -> bool:
    return datetime.now(timezone.utc) >= _parse(expires_at)


def acquire_lease(conn, *, task_id: str, worker_id: str, attempt_id: int) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM worker_leases WHERE task_id = ? AND state = 'active'", (task_id,)
    ).fetchone()
    if existing and not lease_expired(existing["expires_at"]):
        raise RuntimeError("task already has active lease")
    # worker_leases.task_id is UNIQUE, so a spent (released/expired) lease row must be cleared
    # before a later attempt can claim the task. Attempt history lives in execution_attempts.
    conn.execute("DELETE FROM worker_leases WHERE task_id = ? AND state != 'active'", (task_id,))
    if existing:
        conn.execute("DELETE FROM worker_leases WHERE lease_id = ?", (existing["lease_id"],))
    now = _utc_now()
    exp = _expires_from_now()
    lease_id = secrets.token_hex(12)
    try:
        conn.execute(
            """INSERT INTO worker_leases(
                lease_id, task_id, worker_id, attempt_id, acquired_at, expires_at, heartbeat_at, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
            (lease_id, task_id, worker_id, attempt_id, now, exp, now),
        )
    except sqlite3.IntegrityError:
        # A concurrent claimer won the UNIQUE(task_id) race: report the defined conflict (HTTP 409).
        raise RuntimeError("task already has active lease") from None
    return {"lease_id": lease_id, "worker_id": worker_id, "expires_at": exp}


def renew_lease(conn, *, lease_id: str, worker_id: str) -> None:
    """Extend a lease this worker still holds. One conditional write: an expired, released or
    taken-over lease is never revived. Raises RuntimeError when the lease is lost."""
    now = _utc_now()
    cur = conn.execute(
        """UPDATE worker_leases SET heartbeat_at = ?, expires_at = ?
           WHERE lease_id = ? AND worker_id = ? AND state = 'active' AND expires_at > ?""",
        (now, _expires_from_now(), lease_id, worker_id, now),
    )
    if cur.rowcount != 1:
        raise RuntimeError("lease not owned by worker")


def release_if_live(conn, *, lease_id: str, task_id: str, worker_id: str, attempt_id: int) -> bool:
    """Release the lease iff it is active, unexpired and owned by this worker for this attempt.

    This is the fence for settling a result. It is a single UPDATE, so it is also the first write
    of the settle transaction and takes SQLite's write lock before anything is read. False means
    the caller no longer holds the lease and must not write a result.
    """
    cur = conn.execute(
        """UPDATE worker_leases SET state = 'released'
           WHERE lease_id = ? AND task_id = ? AND worker_id = ? AND attempt_id = ?
             AND state = 'active' AND expires_at > ?""",
        (lease_id, task_id, worker_id, attempt_id, _utc_now()),
    )
    return cur.rowcount == 1


def release_lease(conn, *, lease_id: str, worker_id: str, state: str = "released") -> None:
    row = conn.execute("SELECT * FROM worker_leases WHERE lease_id = ?", (lease_id,)).fetchone()
    if not row:
        return
    if row["worker_id"] != worker_id:
        raise RuntimeError("cannot release another worker's lease")
    conn.execute("UPDATE worker_leases SET state = ? WHERE lease_id = ?", (state, lease_id))


def expire_stale_leases(conn) -> list[str]:
    now = _utc_now()
    rows = conn.execute(
        "SELECT lease_id FROM worker_leases WHERE state = 'active' AND expires_at < ?", (now,)
    ).fetchall()
    ids = [r["lease_id"] for r in rows]
    for lid in ids:
        conn.execute("UPDATE worker_leases SET state = 'expired' WHERE lease_id = ?", (lid,))
    return ids
