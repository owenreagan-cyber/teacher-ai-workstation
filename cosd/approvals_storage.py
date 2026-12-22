"""Approval packets: sealed requests, an append-only event history, and single-use consumption. Storage only.

* A packet is sealed at creation (canonical JSON, SHA-256 ``canonical_hash``, random nonce) and the
  database refuses to change or delete it. Its status is never stored: the ``approval_status`` view
  derives it from the latest state-bearing event, so there is nothing mutable to tamper with.
* Approving needs the owner or a paired device. An agent or the system cannot approve.
* Consuming is single-use (``UNIQUE(approval_id)`` on ``approval_consumptions``). The consumption row
  and its ``consumed`` event are written in one ``BEGIN IMMEDIATE`` transaction, so of N racing
  consumers exactly one wins and the others get a clean ``approval_not_consumable`` refusal. An
  expired approval can never be consumed, whatever its stored events say.
* Nothing here calls a model, signs anything or reaches the network, and nothing writes the audit log.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Callable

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
    req_json,
    req_str,
    str_list,
    utc_now,
)

APPROVAL_KINDS = frozenset({"task_dispatch", "write_action", "mission_completion"})
SUBJECT_TYPES = frozenset({"mission", "task", "action"})
CONSUMER_TYPES = frozenset({"task_attempt", "action"})
ACTOR_KINDS = frozenset({"local_owner", "device", "system"})
APPROVER_KINDS = frozenset({"local_owner", "device"})
RECORDABLE_EVENTS = frozenset({"submitted", "approved", "rejected", "expired", "revoked"})
ALL_EVENTS = RECORDABLE_EVENTS | {"created", "consumed", "consumption_denied"}

# event -> the statuses it may follow. 'created' is only ever the first event; 'consumed' only follows
# a successful consume().
_FROM: dict[str, frozenset[str]] = {
    "submitted": frozenset({"PENDING"}),
    "approved": frozenset({"PENDING", "SUBMITTED"}),
    "rejected": frozenset({"PENDING", "SUBMITTED"}),
    "revoked": frozenset({"PENDING", "SUBMITTED", "APPROVED"}),
    "expired": frozenset({"PENDING", "SUBMITTED", "APPROVED"}),
}
_LIVE = frozenset({"PENDING", "SUBMITTED", "APPROVED"})

# Whole-statement literals (never built from parts): a packet joined to its derived status.
_PACKET_BY_ID_SQL = """SELECT p.*, s.status AS status FROM approval_packets p
    JOIN approval_status s ON s.approval_id = p.approval_id
    WHERE p.approval_id = ?"""
_PACKET_LIST_SQL = """SELECT p.*, s.status AS status FROM approval_packets p
    JOIN approval_status s ON s.approval_id = p.approval_id
    WHERE (? IS NULL OR CASE WHEN s.status IN ('PENDING','SUBMITTED','APPROVED') AND p.expires_at <= ?
                             THEN 'EXPIRED' ELSE s.status END = ?)
    ORDER BY p.created_at DESC, p.approval_id LIMIT ? OFFSET ?"""


def _approval_dict(row, now: str) -> dict[str, Any]:
    status = row["status"]
    effective = "EXPIRED" if status in _LIVE and row["expires_at"] <= now else status
    return {
        "approval_id": row["approval_id"],
        "kind": row["kind"],
        "subject_type": row["subject_type"],
        "subject_id": row["subject_id"],
        "mission_id": row["mission_id"],
        "task_id": row["task_id"],
        "packet": json.loads(row["packet_json"]),
        "canonical_hash": row["canonical_hash"],
        "plan_hash": row["plan_hash"],
        "content_hash": row["content_hash"],
        "target_before_state": json.loads(row["target_before_state_json"]),
        "scope": json.loads(row["scope_json"]),
        "permissions": json.loads(row["permissions_json"]),
        "nonce": row["nonce"],
        "expires_at": row["expires_at"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "requested_by_action": row["requested_by_action"],
        "status": status,
        "effective_status": effective,
    }


def _event_dict(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "approval_id": row["approval_id"],
        "event_type": row["event_type"],
        "actor": row["actor"],
        "actor_kind": row["actor_kind"],
        "details": json.loads(row["details_json"] or "{}"),
        "created_at": row["created_at"],
    }


class ApprovalRepository:
    def __init__(self, db, clock: Callable[[], datetime] | None = None):
        self.db = db
        self._clock = clock or utc_now

    def _now(self) -> str:
        return now_str(self._clock)

    # -- create ------------------------------------------------------------------------------------
    @repository_method
    def create_packet(
        self,
        kind: str,
        subject_type: str,
        subject_id: str,
        created_by: str,
        expires_at: str,
        mission_id: str | None = None,
        task_id: str | None = None,
        scope: dict | None = None,
        permissions: list | None = None,
        target_before_state: list | None = None,
        plan_hash: str = "",
        content_hash: str = "",
        requested_by_action: str = "",
    ) -> dict[str, Any]:
        kind = enum("kind", kind, APPROVAL_KINDS)
        subject_type = enum("subject_type", subject_type, SUBJECT_TYPES)
        subject_id = req_str("subject_id", subject_id, max_len=256)
        created_by = req_str("created_by", created_by, max_len=200)
        plan_hash = req_str("plan_hash", plan_hash, max_len=128, min_len=0)
        content_hash = req_str("content_hash", content_hash, max_len=128, min_len=0)
        requested_by_action = req_str("requested_by_action", requested_by_action, max_len=256, min_len=0)
        mission_id = req_id("mission_id", mission_id) if mission_id is not None else None
        task_id = req_id("task_id", task_id) if task_id is not None else None
        expires = norm_ts(expires_at, code="invalid_expiry", name="expires_at")
        scope_json = req_json("scope", scope)
        permissions_json = req_json("permissions", str_list("permissions", permissions), kind=list)
        before_json = req_json("target_before_state", target_before_state, kind=list)
        approval_id, nonce, now = new_id(), new_id(), self._now()
        if expires <= now:
            raise Refusal("invalid_expiry", "expires_at must be in the future")
        packet_json = req_json(
            "packet",
            {
                "kind": kind,
                "subject_type": subject_type,
                "subject_id": subject_id,
                "mission_id": mission_id,
                "task_id": task_id,
                "scope": json.loads(scope_json),
                "permissions": json.loads(permissions_json),
                "target_before_state": json.loads(before_json),
                "plan_hash": plan_hash,
                "content_hash": content_hash,
                "requested_by_action": requested_by_action,
                "nonce": nonce,
                "expires_at": expires,
                "created_by": created_by,
            },
        )
        canonical_hash = json_hash(packet_json)
        with self.db.transaction() as conn:
            begin_write(conn)
            if mission_id is not None and not conn.execute(
                "SELECT 1 FROM missions WHERE mission_id = ?", (mission_id,)
            ).fetchone():
                raise Refusal("mission_not_found", "mission not found")
            if task_id is not None:
                task = conn.execute("SELECT mission_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
                if task is None:
                    raise Refusal("task_not_found", "task not found")
                if mission_id is not None and task["mission_id"] != mission_id:
                    raise Refusal("task_not_in_mission", "the task belongs to another mission")
            conn.execute(
                """INSERT INTO approval_packets(approval_id, kind, subject_type, subject_id, mission_id, task_id,
                       packet_json, canonical_hash, plan_hash, content_hash, target_before_state_json, scope_json,
                       permissions_json, nonce, expires_at, created_by, created_at, requested_by_action)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (approval_id, kind, subject_type, subject_id, mission_id, task_id, packet_json, canonical_hash,
                 plan_hash, content_hash, before_json, scope_json, permissions_json, nonce, expires, created_by, now,
                 requested_by_action),
            )
            self._event(conn, approval_id, "created", created_by, "system", {}, now)
            row = conn.execute(_PACKET_BY_ID_SQL, (approval_id,)).fetchone()
        return {"ok": True, "approval": _approval_dict(row, now)}

    # -- read --------------------------------------------------------------------------------------
    @repository_method
    def get_approval(self, approval_id: str) -> dict[str, Any]:
        approval_id = req_id("approval_id", approval_id)
        row = self.db.query_one(_PACKET_BY_ID_SQL, (approval_id,))
        if row is None:
            raise Refusal("approval_not_found", "approval not found")
        return {"ok": True, "approval": _approval_dict(row, self._now())}

    @repository_method
    def list_approvals(self, status: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        limit, offset = page(limit, offset)
        if status is not None:
            status = enum("status", status, {"PENDING", "SUBMITTED", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"})
        now = self._now()  # one instant for the filter and for effective_status
        rows = self.db.query_all(_PACKET_LIST_SQL, (status, now, status, limit, offset))
        return {"ok": True, "approvals": [_approval_dict(r, now) for r in rows], "limit": limit, "offset": offset}

    @repository_method
    def list_events(self, approval_id: str) -> dict[str, Any]:
        approval_id = req_id("approval_id", approval_id)
        if self.db.query_one("SELECT 1 FROM approval_packets WHERE approval_id = ?", (approval_id,)) is None:
            raise Refusal("approval_not_found", "approval not found")
        rows = self.db.query_all("SELECT * FROM approval_events WHERE approval_id = ? ORDER BY id", (approval_id,))
        return {"ok": True, "approval_id": approval_id, "events": [_event_dict(r) for r in rows]}

    # -- events ------------------------------------------------------------------------------------
    @repository_method
    def record_event(
        self,
        approval_id: str,
        event_type: str,
        actor: str = "",
        actor_kind: str = "system",
        details: dict | None = None,
    ) -> dict[str, Any]:
        approval_id = req_id("approval_id", approval_id)
        event_type = enum("event_type", event_type, ALL_EVENTS)
        actor_kind = enum("actor_kind", actor_kind, ACTOR_KINDS)
        actor = req_str("actor", actor, max_len=200, min_len=0)
        details_json = req_json("details", details)
        if event_type not in RECORDABLE_EVENTS:
            raise Refusal("invalid_approval_transition", f"'{event_type}' cannot be recorded directly")
        if event_type == "approved" and (actor_kind not in APPROVER_KINDS or not actor):
            raise Refusal("approval_actor_not_allowed", "only the owner or a paired device can approve")
        with self.db.transaction() as conn:
            begin_write(conn)
            row = conn.execute(_PACKET_BY_ID_SQL, (approval_id,)).fetchone()
            if row is None:
                raise Refusal("approval_not_found", "approval not found")
            status = row["status"]
            if status not in _FROM[event_type]:
                raise Refusal("invalid_approval_transition", f"a {status} approval cannot be {event_type}", status=status)
            now = self._now()
            if event_type == "approved" and row["expires_at"] <= now:
                raise Refusal("approval_expired", "the approval request has expired")
            event_id = self._event(conn, approval_id, event_type, actor, actor_kind, json.loads(details_json), now)
            event = conn.execute("SELECT * FROM approval_events WHERE id = ?", (event_id,)).fetchone()
            updated = conn.execute(_PACKET_BY_ID_SQL, (approval_id,)).fetchone()
        return {"ok": True, "event": _event_dict(event), "approval": _approval_dict(updated, now)}

    # -- consume -----------------------------------------------------------------------------------
    @repository_method
    def consume(
        self,
        approval_id: str,
        consumer_type: str,
        consumer_id: str,
        consumed_by: str,
        expected_hash: str | None = None,
    ) -> dict[str, Any]:
        """Spend an approved approval exactly once. Everything else is a refusal (and is recorded)."""
        approval_id = req_id("approval_id", approval_id)
        consumer_type = enum("consumer_type", consumer_type, CONSUMER_TYPES)
        consumer_id = req_str("consumer_id", consumer_id, max_len=128)
        consumed_by = req_str("consumed_by", consumed_by, max_len=200)
        if expected_hash is not None:
            expected_hash = req_str("expected_hash", expected_hash, max_len=64, min_len=64)
        denial: Refusal | None = None
        result: dict[str, Any] | None = None
        with self.db.transaction() as conn:
            begin_write(conn)  # one writer at a time: the status check and the spend cannot interleave
            row = conn.execute(_PACKET_BY_ID_SQL, (approval_id,)).fetchone()
            if row is None:
                raise Refusal("approval_not_found", "approval not found")
            now = self._now()
            if row["status"] != "APPROVED" or row["expires_at"] <= now:
                denial = Refusal(
                    "approval_not_consumable",
                    "the approval is not approved, or has expired, been revoked or already been used",
                    status=row["status"],
                )
            elif expected_hash is not None and expected_hash != row["canonical_hash"]:
                denial = Refusal("approval_hash_mismatch", "the approval does not match what is being executed")
            if denial is not None:
                self._event(
                    conn, approval_id, "consumption_denied", consumed_by, "system",
                    {"code": denial.code, "consumer_type": consumer_type, "consumer_id": consumer_id}, now,
                )
            else:
                try:
                    conn.execute(
                        """INSERT INTO approval_consumptions(approval_id, consumer_type, consumer_id, consumed_by, consumed_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (approval_id, consumer_type, consumer_id, consumed_by, now),
                    )
                except sqlite3.IntegrityError:  # UNIQUE or the trigger: the database is the last backstop
                    raise Refusal("approval_not_consumable", "the approval has already been used") from None
                self._event(
                    conn, approval_id, "consumed", consumed_by, "system",
                    {"consumer_type": consumer_type, "consumer_id": consumer_id}, now,
                )
                result = {
                    "approval_id": approval_id,
                    "consumer_type": consumer_type,
                    "consumer_id": consumer_id,
                    "consumed_by": consumed_by,
                    "consumed_at": now,
                    "canonical_hash": row["canonical_hash"],
                }
        if denial is not None:  # raised after the commit so the denial record is kept
            raise denial
        return {"ok": True, "consumption": result}

    # -- internals -------------------------------------------------------------------------------
    @staticmethod
    def _event(conn, approval_id: str, event_type: str, actor: str, actor_kind: str, details: dict, now: str) -> int:
        cur = conn.execute(
            """INSERT INTO approval_events(approval_id, event_type, actor, actor_kind, details_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (approval_id, event_type, actor, actor_kind, req_json("details", details), now),
        )
        return cur.lastrowid
