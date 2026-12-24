"""The pause-and-ask decision card (P1-S3b-2). Read-only: it builds data and starts nothing.

When a limit is reached or a loop is suspected, Chief pauses the mission (state BLOCKED with a reason
that starts ``limit:`` or ``loop:``) and shows one card. This module builds that card from the stored
facts. It never continues a mission, never creates or enables an agent, and offers no cloud option
for a mission that holds student data (D-022).

Eligibility rules, from the spec:

* Switches use only agents already **enabled** in the registry and whose stored ``metadata.billing_mode``
  is known. An agent with no billing mode is never offered (fail closed).
* A switch must respect D-010: an implementer is never offered a model family a reviewer on the mission
  already uses, and a reviewer is never offered a family an implementer on the mission uses.
* Student data (D-022): a mission whose data class is ``sensitive`` gets local, stop and diagnose,
  raise and cancel only. Every cloud option is absent.
* Raising a limit is always offered, but only Owen can approve it, on a sealed single-use card. This
  slice shows the option and records nothing for it.

Every number is an integer. Estimates are labelled estimates and come from the mission's own ledger
history and the price table; where there is no basis the estimate is ``None``.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

PAUSE_REASON_PREFIXES = ("limit:", "loop:")
REMINDER_FIRST = timedelta(hours=1)
REMINDER_REPEAT = timedelta(hours=24)
DIAGNOSE_SHARE_PCT = 5
DIAGNOSE_MIN_SECONDS = 60
MAX_CANDIDATES = 5

OPTION_LABELS = {
    "switch_cheaper_model": "Switch to a cheaper model",
    "switch_other_cloud": "Switch to another cloud service",
    "run_local": "Run on a local model",
    "stop_and_diagnose": "Stop and diagnose",
    "raise_limit_once": "Raise the limit once",
    "cancel_mission": "Cancel the mission",
}
OPTION_IDS = tuple(OPTION_LABELS)


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def reminder_times(paused_at: str, now: str) -> dict[str, str]:
    """When the first reminder is due (one hour after the pause) and the next one at or after ``now``.

    After the first hour the reminder repeats every 24 hours. Pure arithmetic on timestamps.
    """
    first = _parse(paused_at) + REMINDER_FIRST
    current = _parse(now)
    if current <= first:
        nxt = first
    else:
        steps = -(-int((current - first).total_seconds()) // int(REMINDER_REPEAT.total_seconds()))
        nxt = first + steps * REMINDER_REPEAT
    return {"first_at": _iso(first), "next_at": _iso(nxt)}


def pause_reason(db, mission_id: str) -> dict[str, Any] | None:
    """The latest move into BLOCKED made by enforcement, or ``None`` if the mission is not so paused."""
    mission = db.query_one("SELECT state FROM missions WHERE mission_id = ?", (mission_id,))
    if mission is None or mission["state"] != "BLOCKED":
        return None
    row = db.query_one(
        """SELECT details_json, created_at FROM mission_events
           WHERE mission_id = ? AND event_type = 'state_changed' AND new_state = 'BLOCKED'
           ORDER BY id DESC LIMIT 1""",
        (mission_id,),
    )
    if row is None:
        return None
    reason = str(json.loads(row["details_json"]).get("reason", ""))
    if not reason.startswith(PAUSE_REASON_PREFIXES):
        return None
    kind, _, code = reason.partition(":")
    return {"kind": kind, "code": code, "paused_at": row["created_at"]}


def _price_rank(db, provider: str, model: str, at: str) -> int | None:
    row = db.query_one(
        """SELECT input_microusd_per_mtok AS i, output_microusd_per_mtok AS o FROM model_prices
           WHERE provider = ? AND model = ? AND effective_from <= ? ORDER BY effective_from DESC LIMIT 1""",
        (provider, model, at),
    )
    return None if row is None else row["i"] + row["o"]


def _agent_view(row) -> dict[str, Any]:
    meta = json.loads(row["metadata_json"])
    mode = meta.get("billing_mode")
    return {
        "slug": row["slug"],
        "role": row["role"],
        "provider": row["provider"],
        "model": row["model"],
        "family": row["model_family"],
        "status": row["status"],
        "billing_mode": mode if mode in ("api", "subscription", "local") else None,
        "data_classes": json.loads(row["data_classes_json"]),
    }


def build_pause_card(db, mission_id: str, now: str) -> dict[str, Any] | None:
    """The decision card for a paused mission, or ``None`` if the mission is not paused by enforcement."""
    reason = pause_reason(db, mission_id)
    if reason is None:
        return None
    mission = db.query_one("SELECT mission_id, state, data_class FROM missions WHERE mission_id = ?", (mission_id,))
    limits = db.query_one("SELECT * FROM mission_limits_current WHERE mission_id = ?", (mission_id,))
    totals = db.query_one("SELECT * FROM mission_usage_totals WHERE mission_id = ?", (mission_id,))
    sensitive = mission["data_class"] == "sensitive"
    counts = db.query_one(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN state = 'COMPLETED' THEN 1 ELSE 0 END) AS done,
                  SUM(CASE WHEN state IN ('QUEUED','RUNNING','BLOCKED') THEN 1 ELSE 0 END) AS open_tasks
           FROM tasks WHERE mission_id = ?""",
        (mission_id,),
    )
    total, done, open_tasks = counts["total"], counts["done"] or 0, counts["open_tasks"] or 0
    spent = None
    if limits is not None and totals is not None:
        spent = {
            "cost_microusd": {"used": totals["settled_cost_microusd"] + totals["reserved_cost_microusd"], "limit": limits["max_cost_microusd"]},
            "tokens": {"used": totals["settled_tokens"] + totals["reserved_tokens"], "limit": limits["max_tokens"]},
            "runtime_seconds": {"used": totals["settled_runtime_seconds"] + totals["reserved_runtime_seconds"], "limit": limits["max_runtime_seconds"]},
            "attempts": {"used": totals["attempts_used"], "limit": limits["max_attempts"]},
            "deadline_at": limits["deadline_at"],
        }
    last = db.query_one(
        "SELECT agent_slug FROM usage_ledger WHERE mission_id = ? AND kind = 'reservation' ORDER BY rowid DESC LIMIT 1",
        (mission_id,),
    )
    agents = [_agent_view(r) for r in db.query_all("SELECT * FROM agents ORDER BY slug", ())]
    current = next((a for a in agents if last is not None and a["slug"] == last["agent_slug"]), None)
    families = _mission_families(db, mission_id, agents)
    avg = db.query_one(
        """SELECT COUNT(*) AS n, COALESCE(SUM(cost_microusd), 0) AS cost FROM usage_ledger
           WHERE mission_id = ? AND kind = 'settlement' AND billing_mode = 'api'""",
        (mission_id,),
    )
    avg_cost = avg["cost"] // avg["n"] if avg["n"] else None
    cur_rank = _price_rank(db, current["provider"], current["model"], now) if current else None

    def estimate(cand_rank: int | None, free: bool = False) -> dict[str, Any]:
        if free:
            return {"estimate": True, "microusd": 0, "basis": "local models have no per-call price"}
        if avg_cost is None or not cur_rank or cand_rank is None:
            return {"estimate": True, "microusd": None, "basis": "no price history to estimate from"}
        return {
            "estimate": True,
            "microusd": avg_cost * open_tasks * cand_rank // cur_rank,
            "basis": "average cost per call so far, times open tasks, scaled by the price ratio",
        }

    def usable(a: dict[str, Any]) -> bool:
        if a["status"] != "enabled" or a["billing_mode"] is None:
            return False
        if mission["data_class"] not in a["data_classes"]:
            return False
        if current is not None and a["role"] != current["role"]:
            return False
        return _independent(a, families)

    options: list[dict[str, Any]] = []
    cheaper: list[tuple[dict[str, Any], int]] = []
    other_cloud: list[dict[str, Any]] = []
    local: list[dict[str, Any]] = []
    for a in agents:
        is_current = current is not None and a["slug"] == current["slug"]
        if is_current or not usable(a):
            continue
        if a["billing_mode"] == "local":
            local.append(a)
        elif not sensitive:
            if current is not None and a["provider"] == current["provider"] and a["billing_mode"] == "api":
                rank = _price_rank(db, a["provider"], a["model"], now)
                if rank is not None and cur_rank is not None and rank < cur_rank:
                    cheaper.append((a, rank))
            if current is None or a["provider"] != current["provider"]:
                other_cloud.append(a)
    if cheaper:
        cheaper.sort(key=lambda pair: (pair[1], pair[0]["slug"]))
        options.append(_option("switch_cheaper_model", [a for a, _ in cheaper], estimate(cheaper[0][1])))
    if other_cloud:
        rank = _price_rank(db, other_cloud[0]["provider"], other_cloud[0]["model"], now)
        options.append(_option("switch_other_cloud", other_cloud, estimate(rank if other_cloud[0]["billing_mode"] == "api" else None)))
    if local:
        options.append(_option("run_local", local, estimate(None, free=True)))
    diagnose = _diagnose_cap(limits)
    options.append(
        {
            **_option("stop_and_diagnose", [], {"estimate": True, "microusd": diagnose["cost_microusd"], "basis": "its own small fixed cap"}),
            "cap": diagnose,
            "read_only": True,
            "runs_on": "local" if sensitive else "any",
        }
    )
    options.append({**_option("raise_limit_once", [], {"estimate": False, "microusd": None, "basis": "set when Owen approves"}), "requires_approval": "owner_sealed_card"})
    options.append(_option("cancel_mission", [], {"estimate": False, "microusd": 0, "basis": "the ledger is kept"}))

    recommended, why = _recommend(reason, done, total, options)
    return {
        "mission_id": mission_id,
        "state": mission["state"],
        "data_class": mission["data_class"],
        "reason": {"kind": reason["kind"], "code": reason["code"]},
        "paused_at": reason["paused_at"],
        "spent": spent,
        "progress": {"tasks_completed": done, "tasks_total": total, "tasks_open": open_tasks},
        "options": options,
        "recommended": recommended,
        "recommended_reason": why,
        "reminders": reminder_times(reason["paused_at"], now),
        "answer_required": True,
        "spending_while_waiting": False,
    }


def _option(option_id: str, candidates: list[dict[str, Any]], est: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": option_id,
        "label": OPTION_LABELS[option_id],
        "candidates": [
            {"slug": a["slug"], "provider": a["provider"], "model": a["model"], "billing_mode": a["billing_mode"]}
            for a in candidates[:MAX_CANDIDATES]
        ],
        "estimate": est,
    }


def _diagnose_cap(limits) -> dict[str, int] | None:
    if limits is None:
        return None
    return {
        "cost_microusd": limits["max_cost_microusd"] * DIAGNOSE_SHARE_PCT // 100,
        "tokens": limits["max_tokens"] * DIAGNOSE_SHARE_PCT // 100,
        "runtime_seconds": max(DIAGNOSE_MIN_SECONDS, limits["max_runtime_seconds"] * DIAGNOSE_SHARE_PCT // 100),
        "attempts": 1,
    }


def _mission_families(db, mission_id: str, agents: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Model families already used on the mission, by role, from its tasks' assigned agents."""
    by_id = {r["agent_id"]: r["slug"] for r in db.query_all("SELECT agent_id, slug FROM agents", ())}
    out: dict[str, set[str]] = {"implementer": set(), "reviewer": set()}
    rows = db.query_all(
        "SELECT DISTINCT agent_id FROM tasks WHERE mission_id = ? AND agent_id IS NOT NULL", (mission_id,)
    )
    slug_view = {a["slug"]: a for a in agents}
    for r in rows:
        agent = slug_view.get(by_id.get(r["agent_id"], ""))
        if agent is not None and agent["role"] in out:
            out[agent["role"]].add(agent["family"])
    return out


def _independent(candidate: dict[str, Any], families: dict[str, set[str]]) -> bool:
    """D-010: reviewer and implementer must come from different model families."""
    if candidate["role"] == "implementer":
        return candidate["family"] not in families["reviewer"]
    if candidate["role"] == "reviewer":
        return candidate["family"] not in families["implementer"]
    return True


def _recommend(reason: dict[str, Any], done: int, total: int, options: list[dict[str, Any]]) -> tuple[str, str]:
    have = {o["id"] for o in options}
    if reason["kind"] == "loop":
        return "stop_and_diagnose", "A suspected loop is cheapest to understand before anything else runs."
    good_progress = total > 0 and done * 2 >= total
    if good_progress and "switch_cheaper_model" in have:
        return "switch_cheaper_model", "Most of the work is done; a cheaper model can finish the rest."
    if good_progress and "run_local" in have:
        return "run_local", "Most of the work is done; a local model can finish it at no per-call cost."
    return "stop_and_diagnose", "Little is finished for the budget spent; find out why before spending more."
