"""Mission completion: a pure function over allowlisted predicates.

``evaluate_completion`` looks only at the ``Snapshot`` it is given. It reads no storage, no clock, no
environment and runs no model, so the same snapshot always gives the same answer. A mission's
``completion_criteria`` can only *request* predicates from ``ALLOWED_PREDICATES``; an unknown name is
never evaluated, it is an unmet requirement.

Two predicates are a floor and always run: every required task is COMPLETED (and there is at least
one), and no blocking finding is open. The other two run when the criteria ask for them:
``required_reviews_accepted`` and ``required_evidence``. A mission whose criteria ask for nothing can
never complete.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

ALLOWED_PREDICATES = frozenset(
    {
        "all_required_tasks_completed",
        "required_reviews_accepted",
        "no_open_blocking_findings",
        "required_evidence",
    }
)
BLOCKING_SEVERITIES = frozenset({"blocker", "major"})


@dataclass(frozen=True)
class TaskFact:
    task_id: str
    state: str
    required: bool
    role: str = "general"


@dataclass(frozen=True)
class ReviewFact:
    review_id: str
    subject_task_id: str
    state: str
    seq: int  # creation order: a higher seq is a later review of the same task


@dataclass(frozen=True)
class FindingFact:
    finding_id: str
    severity: str
    status: str


@dataclass(frozen=True)
class Snapshot:
    criteria: Mapping[str, Any]
    tasks: tuple[TaskFact, ...]
    reviews: tuple[ReviewFact, ...]
    findings: tuple[FindingFact, ...]
    evidence_kinds: frozenset[str]


@dataclass(frozen=True)
class CompletionResult:
    met: bool
    unmet: tuple[dict[str, Any], ...]


def requested_predicates(criteria: Mapping[str, Any]) -> list[str]:
    """The allowlisted predicates the criteria actually ask for (a False or empty value asks for nothing)."""
    return [name for name in sorted(criteria) if name in ALLOWED_PREDICATES and criteria[name]]


def _tasks_completed(snapshot: Snapshot) -> dict[str, Any] | None:
    required = [t for t in snapshot.tasks if t.required]
    if not required:
        return {"code": "all_required_tasks_completed", "message": "the mission has no required tasks", "refs": []}
    open_ids = [t.task_id for t in required if t.state != "COMPLETED"]
    if open_ids:
        return {"code": "all_required_tasks_completed", "message": "required tasks are not completed", "refs": open_ids}
    return None


def _reviews_accepted(snapshot: Snapshot) -> dict[str, Any] | None:
    latest: dict[str, ReviewFact] = {}
    for review in snapshot.reviews:
        current = latest.get(review.subject_task_id)
        if current is None or review.seq > current.seq:
            latest[review.subject_task_id] = review
    # reviewer tasks are not themselves subject to review
    subjects = [t.task_id for t in snapshot.tasks if t.required and t.role != "reviewer"]
    lacking = [tid for tid in subjects if tid not in latest or latest[tid].state != "ACCEPTED"]
    if not subjects or lacking:
        return {"code": "required_reviews_accepted", "message": "required tasks lack an accepted review", "refs": lacking}
    return None


def _no_blocking_findings(snapshot: Snapshot) -> dict[str, Any] | None:
    blocking = [f.finding_id for f in snapshot.findings if f.status == "open" and f.severity in BLOCKING_SEVERITIES]
    if blocking:
        return {"code": "no_open_blocking_findings", "message": "blocking findings are still open", "refs": blocking}
    return None


def _evidence_present(snapshot: Snapshot) -> dict[str, Any] | None:
    wanted = snapshot.criteria.get("required_evidence")
    kinds = list(wanted) if isinstance(wanted, (list, tuple)) else []
    if not kinds or not all(isinstance(k, str) and k for k in kinds):
        return {"code": "required_evidence_present", "message": "required_evidence must list evidence kinds", "missing": []}
    missing = [k for k in kinds if k not in snapshot.evidence_kinds]
    if missing:
        return {"code": "required_evidence_present", "message": "required evidence is missing", "missing": missing}
    return None


def evaluate_completion(snapshot: Snapshot) -> CompletionResult:
    """Whether the mission may be COMPLETED, and if not, exactly which requirements are unmet."""
    criteria = snapshot.criteria
    if not requested_predicates(criteria):
        return CompletionResult(False, ({"code": "no_completion_criteria", "message": "the mission asks for no criteria"},))
    unmet: list[dict[str, Any]] = []
    checks = [_tasks_completed(snapshot)]
    if criteria.get("required_reviews_accepted"):
        checks.append(_reviews_accepted(snapshot))
    checks.append(_no_blocking_findings(snapshot))
    if criteria.get("required_evidence"):
        checks.append(_evidence_present(snapshot))
    unmet.extend(c for c in checks if c is not None)
    for name in sorted(criteria):
        if name not in ALLOWED_PREDICATES:
            unmet.append({"code": "unknown_predicate", "message": "criteria name a predicate that is not allowed", "name": name})
    return CompletionResult(not unmet, tuple(unmet))


def load_snapshot(conn: Any, mission_id: str) -> Snapshot:
    """Read the facts ``evaluate_completion`` needs for one mission, inside the caller's transaction."""
    import json

    mission = conn.execute(
        "SELECT completion_criteria_json FROM missions WHERE mission_id = ?", (mission_id,)
    ).fetchone()
    criteria = json.loads(mission["completion_criteria_json"]) if mission else {}
    tasks = []
    for row in conn.execute("SELECT id, state, role, contract_json FROM tasks WHERE mission_id = ? ORDER BY id", (mission_id,)):
        contract = json.loads(row["contract_json"] or "{}")
        tasks.append(TaskFact(row["id"], row["state"], contract.get("required", True) is not False, row["role"]))
    reviews = tuple(
        ReviewFact(r["review_id"], r["subject_task_id"], r["state"], r["seq"])
        for r in conn.execute(
            "SELECT review_id, subject_task_id, state, rowid AS seq FROM reviews WHERE mission_id = ? ORDER BY rowid",
            (mission_id,),
        )
    )
    findings = tuple(
        FindingFact(f["finding_id"], f["severity"], f["status"])
        for f in conn.execute(
            """SELECT f.finding_id, f.severity, f.status FROM review_findings f
               JOIN reviews r ON r.review_id = f.review_id WHERE r.mission_id = ? ORDER BY f.finding_id""",
            (mission_id,),
        )
    )
    kinds = frozenset(
        r["kind"]
        for r in conn.execute(
            """SELECT DISTINCT e.kind FROM task_evidence e JOIN tasks t ON t.id = e.task_id WHERE t.mission_id = ?""",
            (mission_id,),
        )
    )
    return Snapshot(criteria, tuple(tasks), reviews, findings, kinds)
