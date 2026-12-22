"""Reviews and findings. Storage only: no reviewer is started and no model is called.

* D-010: the reviewer agent's ``model_family`` must differ from the implementer's, checked here when a
  review is created and again by a database trigger. Families are stored as canonical ids (see
  ``agents.normalize_family``; a CHECK refuses anything else), so the trigger compares them as they are.
  A task with no assigned agent has an unknown family, so it fails closed (``implementer_unknown``).
* A review moves PENDING -> IN_PROGRESS -> one decision (ACCEPTED, CHANGES_REQUESTED, REJECTED), or is
  CANCELLED from PENDING / IN_PROGRESS. A decided review never changes. Reviews and findings are never
  deleted. A finding is opened, then resolved exactly once.
* Review events are written to ``mission_events``; there is no separate review event table.
"""
from __future__ import annotations

import json
from typing import Any

from .repo_common import (
    Refusal,
    begin_write,
    enum,
    new_id,
    now_str,
    page,
    repository_method,
    req_id,
    req_json,
    req_str,
)

SEVERITIES = frozenset({"blocker", "major", "minor", "info"})
RESOLUTIONS = frozenset({"resolved", "accepted", "deferred", "wont_fix"})
DECISIONS = frozenset({"ACCEPTED", "CHANGES_REQUESTED", "REJECTED"})
REVIEW_STATES = frozenset({"PENDING", "IN_PROGRESS", "ACCEPTED", "CHANGES_REQUESTED", "REJECTED", "CANCELLED"})
_OPEN_REVIEW_STATES = frozenset({"PENDING", "IN_PROGRESS"})
SYSTEM_ACTOR = "system"  # recorded when no agent performed the step (e.g. a cancel)


def _family(value: str) -> str:
    return value.strip().casefold()


def review_dict(row) -> dict[str, Any]:
    return {
        "review_id": row["review_id"],
        "mission_id": row["mission_id"],
        "subject_task_id": row["subject_task_id"],
        "reviewer_agent_id": row["reviewer_agent_id"],
        "reviewer_task_id": row["reviewer_task_id"],
        "state": row["state"],
        "summary": row["summary"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "decided_at": row["decided_at"],
    }


def finding_dict(row) -> dict[str, Any]:
    return {
        "finding_id": row["finding_id"],
        "review_id": row["review_id"],
        "severity": row["severity"],
        "status": row["status"],
        "title": row["title"],
        "evidence": json.loads(row["evidence_json"]),
        "resolution_task_id": row["resolution_task_id"],
        "resolved_by": row["resolved_by"],
        "resolution_note": row["resolution_note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class ReviewRepository:
    def __init__(self, db):
        self.db = db

    # -- create ------------------------------------------------------------------------------------
    @repository_method
    def create_review(self, mission_id: str, subject_task_id: str, reviewer_agent_id: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        subject_task_id = req_id("subject_task_id", subject_task_id)
        reviewer_agent_id = req_id("reviewer_agent_id", reviewer_agent_id)
        review_id, now = new_id(), now_str()
        with self.db.transaction() as conn:
            begin_write(conn)
            if not conn.execute("SELECT 1 FROM missions WHERE mission_id = ?", (mission_id,)).fetchone():
                raise Refusal("mission_not_found", "mission not found")
            task = conn.execute("SELECT mission_id, agent_id FROM tasks WHERE id = ?", (subject_task_id,)).fetchone()
            if task is None:
                raise Refusal("task_not_found", "task not found")
            if task["mission_id"] != mission_id:
                raise Refusal("task_not_in_mission", "the task belongs to another mission")
            reviewer = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (reviewer_agent_id,)).fetchone()
            if reviewer is None:
                raise Refusal("agent_not_found", "reviewer agent not found")
            if reviewer["role"] != "reviewer":
                raise Refusal("reviewer_not_a_reviewer", "the agent is not a reviewer")
            if reviewer["status"] != "enabled":
                raise Refusal("reviewer_unavailable", "the reviewer agent is not enabled")
            if task["agent_id"] is None:
                raise Refusal("implementer_unknown", "the task has no implementer, so its model family is unknown")
            implementer = conn.execute("SELECT model_family FROM agents WHERE agent_id = ?", (task["agent_id"],)).fetchone()
            if implementer is None:
                raise Refusal("implementer_unknown", "the task's implementer is unknown")
            if _family(implementer["model_family"]) == _family(reviewer["model_family"]):
                raise Refusal(
                    "reviewer_same_model_family",
                    "the reviewer must come from a different model family than the implementer",
                )
            conn.execute(
                """INSERT INTO reviews(review_id, mission_id, subject_task_id, reviewer_agent_id, state, summary,
                       created_at, updated_at) VALUES (?, ?, ?, ?, 'PENDING', '', ?, ?)""",
                (review_id, mission_id, subject_task_id, reviewer_agent_id, now, now),
            )
            self._event(conn, mission_id, "review_created", None, reviewer_agent_id,
                        {"review_id": review_id, "subject_task_id": subject_task_id}, now)
            row = conn.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
        return {"ok": True, "review": review_dict(row)}

    # -- state -------------------------------------------------------------------------------------
    @repository_method
    def start_review(self, review_id: str) -> dict[str, Any]:
        review_id = req_id("review_id", review_id)
        return self._move(review_id, "IN_PROGRESS", from_states={"PENDING"}, event="review_started")

    @repository_method
    def decide_review(self, review_id: str, decision: str, summary: str = "") -> dict[str, Any]:
        review_id = req_id("review_id", review_id)
        decision = enum("decision", decision, DECISIONS, code="invalid_review_decision")
        summary = req_str("summary", summary, max_len=8192, min_len=0)
        return self._move(review_id, decision, from_states={"IN_PROGRESS"}, event="review_decided", summary=summary)

    @repository_method
    def cancel_review(self, review_id: str) -> dict[str, Any]:
        review_id = req_id("review_id", review_id)
        return self._move(review_id, "CANCELLED", from_states=_OPEN_REVIEW_STATES, event="review_cancelled")

    # -- findings ----------------------------------------------------------------------------------
    @repository_method
    def add_finding(
        self, review_id: str, severity: str, title: str, evidence: list | None = None
    ) -> dict[str, Any]:
        review_id = req_id("review_id", review_id)
        severity = enum("severity", severity, SEVERITIES)
        title = req_str("title", title, max_len=300)
        evidence_json = req_json("evidence", evidence, kind=list)
        finding_id, now = new_id(), now_str()
        with self.db.transaction() as conn:
            begin_write(conn)
            review = conn.execute(
                "SELECT mission_id, state, reviewer_agent_id FROM reviews WHERE review_id = ?", (review_id,)
            ).fetchone()
            if review is None:
                raise Refusal("review_not_found", "review not found")
            if review["state"] not in _OPEN_REVIEW_STATES:
                raise Refusal("review_closed", "a decided or cancelled review takes no new findings")
            conn.execute(
                """INSERT INTO review_findings(finding_id, review_id, severity, status, title, evidence_json,
                       created_at, updated_at) VALUES (?, ?, ?, 'open', ?, ?, ?, ?)""",
                (finding_id, review_id, severity, title, evidence_json, now, now),
            )
            self._event(conn, review["mission_id"], "finding_added", None, review["reviewer_agent_id"],
                        {"review_id": review_id, "finding_id": finding_id, "severity": severity}, now)
            row = conn.execute("SELECT * FROM review_findings WHERE finding_id = ?", (finding_id,)).fetchone()
        return {"ok": True, "finding": finding_dict(row)}

    @repository_method
    def resolve_finding(
        self, finding_id: str, status: str, resolved_by: str, note: str = "", resolution_task_id: str | None = None
    ) -> dict[str, Any]:
        finding_id = req_id("finding_id", finding_id)
        status = enum("status", status, RESOLUTIONS, code="invalid_finding_status")
        if not isinstance(resolved_by, str) or not resolved_by.strip() or len(resolved_by) > 200:
            raise Refusal("actor_required", "resolved_by must be 1 to 200 characters")
        resolved_by = resolved_by.strip()
        note = req_str("note", note, max_len=4096, min_len=0)
        if resolution_task_id is not None:
            resolution_task_id = req_id("resolution_task_id", resolution_task_id)
        now = now_str()
        with self.db.transaction() as conn:
            begin_write(conn)
            finding = conn.execute(
                """SELECT f.status, r.mission_id, r.review_id FROM review_findings f
                   JOIN reviews r ON r.review_id = f.review_id WHERE f.finding_id = ?""",
                (finding_id,),
            ).fetchone()
            if finding is None:
                raise Refusal("finding_not_found", "finding not found")
            if finding["status"] != "open":
                raise Refusal("invalid_finding_transition", "the finding has already been resolved")
            if resolution_task_id is not None:
                task = conn.execute("SELECT mission_id FROM tasks WHERE id = ?", (resolution_task_id,)).fetchone()
                if task is None:
                    raise Refusal("task_not_found", "resolution task not found")
                if task["mission_id"] != finding["mission_id"]:
                    raise Refusal("task_not_in_mission", "the resolution task must belong to the review's mission")
            cur = conn.execute(
                """UPDATE review_findings SET status = ?, resolved_by = ?, resolution_note = ?,
                       resolution_task_id = ?, updated_at = ?
                   WHERE finding_id = ? AND status = 'open'""",
                (status, resolved_by, note, resolution_task_id, now, finding_id),
            )
            if cur.rowcount != 1:
                raise Refusal("invalid_finding_transition", "the finding has already been resolved")
            self._event(conn, finding["mission_id"], "finding_resolved", None, resolved_by,
                        {"review_id": finding["review_id"], "finding_id": finding_id, "status": status}, now)
            row = conn.execute("SELECT * FROM review_findings WHERE finding_id = ?", (finding_id,)).fetchone()
        return {"ok": True, "finding": finding_dict(row)}

    # -- read --------------------------------------------------------------------------------------
    @repository_method
    def get_review(self, review_id: str) -> dict[str, Any]:
        review_id = req_id("review_id", review_id)
        row = self.db.query_one("SELECT * FROM reviews WHERE review_id = ?", (review_id,))
        if row is None:
            raise Refusal("review_not_found", "review not found")
        findings = self.db.query_all(
            "SELECT * FROM review_findings WHERE review_id = ? ORDER BY created_at, finding_id", (review_id,)
        )
        review = review_dict(row)
        review["findings"] = [finding_dict(f) for f in findings]
        return {"ok": True, "review": review}

    @repository_method
    def list_reviews(self, mission_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        limit, offset = page(limit, offset)
        rows = self.db.query_all(
            "SELECT * FROM reviews WHERE mission_id = ? ORDER BY rowid LIMIT ? OFFSET ?", (mission_id, limit, offset)
        )
        return {"ok": True, "mission_id": mission_id, "reviews": [review_dict(r) for r in rows], "limit": limit, "offset": offset}

    # -- internals ---------------------------------------------------------------------------------
    def _move(self, review_id: str, new_state: str, *, from_states, event: str, summary: str | None = None) -> dict[str, Any]:
        now = now_str()
        decided = new_state in DECISIONS or new_state == "CANCELLED"
        with self.db.transaction() as conn:
            begin_write(conn)
            row = conn.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
            if row is None:
                raise Refusal("review_not_found", "review not found")
            prev = row["state"]
            if prev not in from_states:
                raise Refusal("invalid_review_transition", f"a {prev} review cannot become {new_state}", state=prev)
            cur = conn.execute(
                """UPDATE reviews SET state = ?, summary = ?, updated_at = ?,
                       decided_at = CASE WHEN ? THEN ? ELSE decided_at END
                   WHERE review_id = ? AND state = ?""",
                (new_state, row["summary"] if summary is None else summary, now, int(decided), now, review_id, prev),
            )
            if cur.rowcount != 1:
                raise Refusal("invalid_review_transition", "the review changed since it was read")
            actor = row["reviewer_agent_id"] if event in ("review_started", "review_decided") else SYSTEM_ACTOR
            self._event(conn, row["mission_id"], event, prev, actor, {"review_id": review_id, "state": new_state}, now,
                        new_state=new_state)
            updated = conn.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
        return {"ok": True, "review": review_dict(updated)}

    @staticmethod
    def _event(
        conn, mission_id: str, event_type: str, previous_state, actor: str, details: dict, now: str, new_state=None
    ) -> None:
        conn.execute(
            """INSERT INTO mission_events(mission_id, event_type, previous_state, new_state, actor, details_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (mission_id, event_type, previous_state, new_state, actor or SYSTEM_ACTOR,
             req_json("details", details), now),
        )
