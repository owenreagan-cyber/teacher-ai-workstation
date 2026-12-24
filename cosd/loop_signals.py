"""Loop signals for one mission (P1-S3b-2). Read-only plain code on the task and ledger tables.

No model is involved and nothing here writes. ``detect_loop_signals`` returns the signals that hold
right now, each with a stable ``cause`` string. The cause changes when the underlying data changes, so
a signal Owen dismissed once for one cause fires again when a new cause appears (see limit_enforcement).

Thresholds are the proposed defaults from the spec and can be overridden per call.
Money is integer micro-dollars; no floats anywhere.
"""
from __future__ import annotations

from typing import Any

SIGNALS = (
    "same_work_repeated",
    "retry_churn",
    "no_progress",
    "spend_spike",
    "task_fan_out",
    "ping_pong",
)

DEFAULT_THRESHOLDS: dict[str, int] = {
    "same_work_attempts": 3,  # attempts on one task kind + input fingerprint with none completed
    "churn_tasks": 2,  # tasks that used up their retries
    "no_progress_attempts": 5,  # settled calls in a row with no new evidence
    "spike_factor": 3,  # latest cost rate vs the median of the calls before it
    "spike_window": 10,  # how many earlier calls the median covers
    "spike_min_samples": 5,  # fewer earlier calls than this and the spike check stays quiet
    "fan_out_ratio": 2,  # open tasks per completed task
    "fan_out_min_open": 3,  # and at least this many open tasks
    "chain_depth": 5,  # parent-to-child levels
    "alternation": 6,  # last tasks handed A, B, A, B, ...
}
# Mirrors cosd.execution.retry.MAX_ATTEMPTS_DEFAULT; a test keeps the two equal.
RETRY_CAP = 3
OPEN_TASK_STATES = ("QUEUED", "RUNNING", "BLOCKED")
_MAX_CHAIN = 50  # recursion guard for the parent chain query


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) // 2


def _merged(overrides: dict[str, int] | None) -> dict[str, int]:
    merged = dict(DEFAULT_THRESHOLDS)
    for key, value in (overrides or {}).items():
        if key not in DEFAULT_THRESHOLDS or isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"bad loop threshold {key!r}")
        merged[key] = value
    return merged


def _signal(name: str, cause: str, **detail: int) -> dict[str, Any]:
    return {"signal": name, "cause": cause, "detail": detail}


def detect_loop_signals(db, mission_id: str, thresholds: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Every loop signal that holds for ``mission_id`` now. Read-only. Raises on a storage error."""
    t = _merged(thresholds)
    found: list[dict[str, Any]] = []
    for check in (_same_work, _retry_churn, _no_progress, _spend_spike, _fan_out, _ping_pong):
        found.extend(check(db, mission_id, t))
    return found


def _same_work(db, mission_id, t):
    rows = db.query_all(
        """SELECT t.kind AS kind, t.content_fingerprint AS fp, COUNT(a.id) AS attempts,
                  SUM(CASE WHEN t.state = 'COMPLETED' THEN 1 ELSE 0 END) AS done
           FROM tasks t JOIN execution_attempts a ON a.task_id = t.id
           WHERE t.mission_id = ?
           GROUP BY t.kind, t.content_fingerprint
           HAVING COUNT(a.id) >= ? AND SUM(CASE WHEN t.state = 'COMPLETED' THEN 1 ELSE 0 END) = 0
           ORDER BY t.kind, t.content_fingerprint""",
        (mission_id, t["same_work_attempts"]),
    )
    return [
        _signal("same_work_repeated", f"{r['kind']}:{r['fp']}:{r['attempts']}", attempts=r["attempts"]) for r in rows
    ]


def _retry_churn(db, mission_id, t):
    row = db.query_one(
        """SELECT COUNT(*) AS c FROM tasks t
           WHERE t.mission_id = ? AND t.state = 'FAILED'
             AND (SELECT COUNT(*) FROM execution_attempts a WHERE a.task_id = t.id) >= ?""",
        (mission_id, RETRY_CAP),
    )
    if row["c"] >= t["churn_tasks"]:
        return [_signal("retry_churn", f"failed_at_cap:{row['c']}", tasks=row["c"])]
    return []


def _no_progress(db, mission_id, t):
    n = t["no_progress_attempts"]
    last = db.query_all(
        """SELECT entry_id, created_at FROM usage_ledger
           WHERE mission_id = ? AND kind = 'settlement' ORDER BY rowid DESC LIMIT ?""",
        (mission_id, n),
    )
    if len(last) < n:
        return []
    since = last[-1]["created_at"]
    evidence = db.query_one(
        """SELECT COUNT(*) AS c FROM task_evidence e JOIN tasks t ON t.id = e.task_id
           WHERE t.mission_id = ? AND e.created_at >= ?""",
        (mission_id, since),
    )
    if evidence["c"] == 0:
        return [_signal("no_progress", f"settled_through:{last[0]['entry_id']}", settled_calls=n)]
    return []


def _spend_spike(db, mission_id, t):
    window = t["spike_window"]
    rows = db.query_all(
        """SELECT entry_id, cost_microusd, elapsed_seconds FROM usage_ledger
           WHERE mission_id = ? AND kind = 'settlement' AND billing_mode = 'api'
           ORDER BY rowid DESC LIMIT ?""",
        (mission_id, window + 1),
    )
    if len(rows) < t["spike_min_samples"] + 1:
        return []

    def rate(r) -> int:  # micro-dollars per minute, integer
        return r["cost_microusd"] * 60 // max(r["elapsed_seconds"], 1)

    latest, earlier = rows[0], rows[1:]
    median = _median([rate(r) for r in earlier])
    if median > 0 and rate(latest) > t["spike_factor"] * median:
        return [
            _signal("spend_spike", f"call:{latest['entry_id']}", rate_microusd_per_min=rate(latest), median_microusd_per_min=median)
        ]
    return []


def _fan_out(db, mission_id, t):
    limits = db.query_one("SELECT max_attempts FROM mission_limits_current WHERE mission_id = ?", (mission_id,))
    totals = db.query_one("SELECT attempts_used FROM mission_usage_totals WHERE mission_id = ?", (mission_id,))
    if limits is None or totals is None:
        return []
    counts = db.query_one(
        """SELECT SUM(CASE WHEN state IN ('QUEUED','RUNNING','BLOCKED') THEN 1 ELSE 0 END) AS open_tasks,
                  SUM(CASE WHEN state = 'COMPLETED' THEN 1 ELSE 0 END) AS done
           FROM tasks WHERE mission_id = ?""",
        (mission_id,),
    )
    open_tasks, done = counts["open_tasks"] or 0, counts["done"] or 0
    if (
        open_tasks >= t["fan_out_min_open"]
        and open_tasks > t["fan_out_ratio"] * done
        and totals["attempts_used"] * 2 > limits["max_attempts"]
    ):
        return [_signal("task_fan_out", f"open:{open_tasks}:done:{done}", open_tasks=open_tasks, completed_tasks=done)]
    return []


def _ping_pong(db, mission_id, t):
    depth_row = db.query_one(
        """WITH RECURSIVE chain(id, depth) AS (
               SELECT id, 1 FROM tasks WHERE mission_id = ? AND parent_task_id IS NULL
               UNION ALL
               SELECT c.id, ch.depth + 1 FROM tasks c JOIN chain ch ON c.parent_task_id = ch.id
               WHERE ch.depth < ? AND c.mission_id = ?
           ) SELECT COALESCE(MAX(depth), 0) AS d FROM chain""",
        (mission_id, _MAX_CHAIN, mission_id),
    )
    if depth_row["d"] > t["chain_depth"]:
        return [_signal("ping_pong", f"depth:{depth_row['d']}", chain_depth=depth_row["d"])]
    n = t["alternation"]
    agents = [
        r["agent_id"]
        for r in db.query_all(
            """SELECT agent_id FROM tasks WHERE mission_id = ? AND agent_id IS NOT NULL
               ORDER BY rowid DESC LIMIT ?""",
            (mission_id, n),
        )
    ]
    if len(agents) == n and len(set(agents)) == 2 and all(agents[i] != agents[i + 1] for i in range(n - 1)):
        return [_signal("ping_pong", f"handoffs:{n}:{agents[0]}:{agents[1]}", handoffs=n)]
    return []
