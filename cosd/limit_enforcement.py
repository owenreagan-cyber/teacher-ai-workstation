"""Limit enforcement service (P1-S3b-2). The hooks P1-S4 dispatch will call; nothing calls them yet.

``LimitEnforcer`` sits between a dispatcher and three things it is handed (no imports of them, so the
storage modules keep their import rules):

* ``usage``: a ``UsageRepository`` (reserve, settle, release, totals)
* ``missions``: a ``MissionRepository`` (the BLOCKED move and the CANCELLED move)
* ``audit``: any object with ``record(kind, **fields) -> bool`` (the daemon passes ``TaskAudit``)

What it adds on top of the storage layer:

* ``begin_call``: checks loop signals, reserves against the limits, and pauses the mission when a
  limit or a loop stops the call. A refused call never runs.
* ``end_call``: settles, computes threshold crossings (50, 80 and 100 percent), and pauses the mission
  on 100 percent, an overrun, or a loop signal.
* the pause-and-ask card, Owen's decision on it, and dismissal of a false-alarm loop signal.
* a hash-chained audit entry for every limit, price, reservation, settlement, release, pause,
  decision and dismissal. Entries hold ids, names and integers only, never prompt text or secrets.

A pause is the mission state BLOCKED with a reason that starts ``limit:`` or ``loop:``. Nothing here
resumes spending by itself; a mission stays paused until Owen answers.

This slice starts no process, adds no route and keeps no clock of its own: reminders are data
(``due_reminders``) for a later scheduler to send.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable

from .loop_signals import DEFAULT_THRESHOLDS, SIGNALS, detect_loop_signals
from .pause_card import (
    OPTION_IDS,
    PAUSE_REASON_PREFIXES,
    REMINDER_FIRST,
    REMINDER_REPEAT,
    build_pause_card,
    pause_reason,
    reminder_times,
)
from .repo_common import (
    Refusal,
    begin_write,
    enum,
    failure_result,
    outage_result,
    refusal_result,
    req_id,
    req_str,
    utc_now,
)

BANDS = (50, 80, 100)
LIMIT_NAMES = ("cost", "tokens", "runtime", "attempts")
# Refusal codes from the ledger that stop the call and pause the mission.
PAUSE_ON = frozenset(
    {"attempts_exhausted", "runtime_exhausted", "tokens_exhausted", "cost_exhausted", "deadline_passed", "cost_unknown"}
)
ACTOR_KINDS = ("local_owner", "device", "system")
SWITCH_OPTIONS = ("switch_cheaper_model", "switch_other_cloud", "run_local")
MAX_REASON = 500


def _guard(fn):
    """Nothing raises past the service boundary, and a storage error is not retried here: a retry could repeat a write.

    (The one deliberate second attempt is in ``_pause``, which re-reads the mission version after a stale write.)
    """

    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except Refusal as exc:
            return refusal_result(exc)
        except sqlite3.OperationalError:
            return outage_result(fn.__name__)
        except sqlite3.Error:
            return failure_result("sqlite_error")
        except Exception as exc:  # noqa: BLE001
            return failure_result(type(exc).__name__)

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _error_code(result: dict[str, Any]) -> str:
    error = result.get("error")
    return error.get("error", "") if isinstance(error, dict) else str(error or "")


def _pct(used: int, limit: int) -> int:
    return used * 100 // limit if limit > 0 else 100


def _usage_pcts(limits, totals) -> dict[str, int]:
    return {
        "cost": _pct(totals["settled_cost_microusd"] + totals["reserved_cost_microusd"], limits["max_cost_microusd"]),
        "tokens": _pct(totals["settled_tokens"] + totals["reserved_tokens"], limits["max_tokens"]),
        "runtime": _pct(totals["settled_runtime_seconds"] + totals["reserved_runtime_seconds"], limits["max_runtime_seconds"]),
        "attempts": _pct(totals["attempts_used"], limits["max_attempts"]),
    }


class LimitEnforcer:
    def __init__(
        self,
        db,
        usage,
        missions,
        audit=None,
        clock: Callable[[], datetime] | None = None,
        loop_thresholds: dict[str, int] | None = None,
    ):
        self.db = db
        self.usage = usage
        self.missions = missions
        self._audit = audit
        self._clock = clock
        self._thresholds = dict(DEFAULT_THRESHOLDS)
        self._thresholds.update(loop_thresholds or {})

    # -- time and audit ---------------------------------------------------------------------------
    def _now_dt(self) -> datetime:
        return (self._clock or utc_now)().astimezone(timezone.utc)

    def _now(self) -> str:
        return self._now_dt().isoformat(timespec="milliseconds")

    def _record(self, kind: str, **fields: Any) -> bool:
        """Best effort and never raises: an audit problem must not change what a caller sees."""
        if self._audit is None:
            return False
        try:
            return bool(self._audit.record(kind, **fields))
        except Exception:  # noqa: BLE001
            return False

    def _record_event(self, result: dict[str, Any]) -> None:
        event = dict(result.get("event") or {})
        name = event.pop("event", None)
        if name:
            self._record(name, **event)

    # -- setup ------------------------------------------------------------------------------------
    @_guard
    def set_limits(self, mission_id: str, billing_mode: str, created_by: str, **limits: Any) -> dict[str, Any]:
        result = self.usage.set_initial_limits(mission_id, billing_mode, created_by, **limits)
        if result.get("ok"):
            self._record_event(result)
        return result

    @_guard
    def add_price(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        result = self.usage.add_price(*args, **kwargs)
        if result.get("ok"):
            self._record_event(result)
        return result

    # -- the call hooks ---------------------------------------------------------------------------
    @_guard
    def begin_call(
        self,
        mission_id: str,
        agent_slug: str,
        provider: str,
        model: str,
        billing_mode: str,
        worst_case_tokens_in: int,
        worst_case_tokens_out: int,
        worst_case_seconds: int,
        task_id: str | None = None,
        attempt_id: str | None = None,
    ) -> dict[str, Any]:
        """Reserve one call, or refuse it. A refusal for a limit or a loop also pauses the mission."""
        mission_id = req_id("mission_id", mission_id)
        try:
            signals = self._live_signals(mission_id)
        except Exception:  # noqa: BLE001 - an unreadable monitor must not let the call run unmetered
            self._pause(mission_id, "limit:ledger_unreadable")
            return refusal_result(Refusal("monitor_unreadable", "the usage monitor could not be read, so nothing may start"))
        if signals:
            first = signals[0]
            paused = self._pause(mission_id, f"loop:{first['signal']}")
            self._record("usage.loop_signal", mission_id=mission_id, signal=first["signal"], cause=first["cause"], paused=paused["paused"])
            return self._refused(mission_id, "suspected_loop", "a loop is suspected, so the mission is paused", paused, signals=[s["signal"] for s in signals])
        result = self.usage.reserve(
            mission_id,
            agent_slug,
            provider,
            model,
            billing_mode,
            worst_case_tokens_in,
            worst_case_tokens_out,
            worst_case_seconds,
            task_id=task_id,
            attempt_id=attempt_id,
        )
        if result.get("ok"):
            self._record_event(result)
            return result
        code = _error_code(result)
        if code in PAUSE_ON:
            paused = self._pause(mission_id, f"limit:{code}")
            error = result["error"]
            self._record(
                "usage.refused",
                mission_id=mission_id,
                code=code,
                limit_name=str(error.get("limit_name", "")),
                limit=error.get("limit"),
                used=error.get("used"),
                requested=error.get("requested"),
                paused=paused["paused"],
            )
            return {**result, "paused": paused["paused"], "card": self._card_or_none(mission_id)}
        if code == "mission_blocked":
            return {**result, "paused": True, "card": self._card_or_none(mission_id)}
        return result

    @_guard
    def end_call(
        self,
        reservation_id: str,
        elapsed_seconds: int,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        reported_cost_microusd: int | None = None,
        outcome: str = "",
        started_at: str | None = None,
        ended_at: str | None = None,
    ) -> dict[str, Any]:
        """Settle a call, report any threshold it crossed, and pause the mission if it must stop."""
        reservation_id = req_id("reservation_id", reservation_id)
        res = self.db.query_one(
            """SELECT mission_id, tokens_in, tokens_out, cost_microusd, elapsed_seconds FROM usage_ledger
               WHERE entry_id = ? AND kind = 'reservation'""",
            (reservation_id,),
        )
        # "Before" means before this call started: the totals with this call's own reservation taken out.
        before = self._pcts(res["mission_id"], minus=res) if res else None
        result = self.usage.settle(
            reservation_id,
            elapsed_seconds,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            reported_cost_microusd=reported_cost_microusd,
            outcome=outcome,
            started_at=started_at,
            ended_at=ended_at,
        )
        if not result.get("ok"):
            return result
        self._record_event(result)
        mission_id = res["mission_id"]
        after = self._pcts(mission_id)
        crossed: list[dict[str, Any]] = []
        if before is not None and after is not None:
            for name in LIMIT_NAMES:
                for band in BANDS:
                    if before[name] < band <= after[name]:
                        crossed.append({"limit": name, "band": band, "pct": after[name]})
                        self._record("usage.threshold", mission_id=mission_id, limit=name, band=band, pct=after[name])
        why = self._stop_reason(mission_id, bool(result.get("overrun")), after)
        paused = {"paused": False}
        if why is not None:
            paused = self._pause(mission_id, why)
            if why.startswith("loop:"):
                self._record("usage.loop_signal", mission_id=mission_id, signal=why[5:], paused=paused["paused"])
        return {
            **result,
            "crossed": crossed,
            "paused": paused["paused"],
            "pause_reason": why if paused["paused"] else None,
            "still_running": self._open_reservations(mission_id) if paused["paused"] else [],
            "card": self._card_or_none(mission_id) if paused["paused"] else None,
        }

    @_guard
    def release_call(self, reservation_id: str, outcome: str = "") -> dict[str, Any]:
        result = self.usage.release(reservation_id, outcome=outcome)
        if result.get("ok"):
            self._record_event(result)
        return result

    # -- the card and the decision ------------------------------------------------------------------
    @_guard
    def pause_card(self, mission_id: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        card = build_pause_card(self.db, mission_id, self._now())
        if card is None:
            raise Refusal("not_paused", "this mission is not paused by a limit or a loop")
        return {"ok": True, "card": card}

    @_guard
    def decide(
        self,
        mission_id: str,
        option: str,
        actor: str,
        actor_kind: str,
        reason: str = "",
        candidate_slug: str | None = None,
    ) -> dict[str, Any]:
        """Record Owen's choice on a pause card. Only the local owner may choose.

        Cancelling ends the mission. Every other choice is recorded and the mission stays paused: a
        switch is carried out by the dispatcher (P1-S4), and a limit raise needs a sealed approval.
        """
        mission_id = req_id("mission_id", mission_id)
        option = enum("option", option, OPTION_IDS)
        actor = req_str("actor", actor, max_len=200)
        actor_kind = enum("actor_kind", actor_kind, ACTOR_KINDS)
        reason = req_str("reason", reason, max_len=MAX_REASON, min_len=0)
        if actor_kind != "local_owner":
            raise Refusal("owner_only", "only the local owner may answer a pause card")
        card = build_pause_card(self.db, mission_id, self._now())
        if card is None:
            raise Refusal("not_paused", "this mission is not paused by a limit or a loop")
        chosen = next((o for o in card["options"] if o["id"] == option), None)
        if chosen is None:
            raise Refusal("option_not_offered", "that option is not offered for this mission")
        if option == "raise_limit_once":
            raise Refusal("approval_required", "raising a limit needs a sealed single-use approval, which this slice does not provide")
        if option in SWITCH_OPTIONS:
            if candidate_slug is None or candidate_slug not in {c["slug"] for c in chosen["candidates"]}:
                raise Refusal("candidate_not_offered", "name one of the agents the card offered for that option")
        elif candidate_slug is not None:
            raise Refusal("invalid_field", "that option takes no agent")
        applied = False
        if option == "cancel_mission":
            version = self._version(mission_id)
            done = self.missions.transition_mission(
                mission_id, "CANCELLED", expected_version=version, actor=actor, reason="cancelled after a limit pause"
            )
            if not done.get("ok"):
                return done
            applied = True
        self._write_event(
            mission_id,
            "limit_decision",
            actor,
            {"option": option, "candidate_slug": candidate_slug, "reason": reason, "pause_reason": f"{card['reason']['kind']}:{card['reason']['code']}", "applied": applied},
        )
        self._record(
            "usage.decision",
            mission_id=mission_id,
            option=option,
            candidate_slug=candidate_slug or "",
            actor=actor,
            applied=applied,
        )
        return {"ok": True, "decision": {"option": option, "candidate_slug": candidate_slug, "applied": applied}}

    @_guard
    def dismiss_signal(
        self, mission_id: str, signal: str, cause: str, actor: str, actor_kind: str, reason: str
    ) -> dict[str, Any]:
        """Owen judges a loop signal a false alarm. Allowed once per signal per mission, for the cause shown.

        A paused mission goes back to ACTIVE. The same signal firing again for a new cause pauses it
        again and cannot be dismissed a second time.
        """
        mission_id = req_id("mission_id", mission_id)
        signal = enum("signal", signal, SIGNALS)
        cause = req_str("cause", cause, max_len=300)
        actor = req_str("actor", actor, max_len=200)
        actor_kind = enum("actor_kind", actor_kind, ACTOR_KINDS)
        reason = req_str("reason", reason, max_len=MAX_REASON)
        if actor_kind != "local_owner":
            raise Refusal("owner_only", "only the local owner may dismiss a loop signal")
        if any(d["signal"] == signal for d in self._dismissals(mission_id)):
            raise Refusal("already_dismissed_once", "this signal was already dismissed once on this mission")
        firing = [s for s in detect_loop_signals(self.db, mission_id, self._thresholds) if s["signal"] == signal and s["cause"] == cause]
        if not firing:
            raise Refusal("signal_not_firing", "that signal is not firing for that cause")
        self._write_event(mission_id, "loop_dismissed", actor, {"signal": signal, "cause": cause, "reason": reason})
        resumed = False
        info = pause_reason(self.db, mission_id)
        if info is not None and info["kind"] == "loop" and info["code"] == signal:
            moved = self.missions.transition_mission(
                mission_id, "ACTIVE", expected_version=self._version(mission_id), actor=actor, reason=f"loop signal dismissed: {signal}"
            )
            resumed = bool(moved.get("ok"))
        self._record("usage.loop_dismissed", mission_id=mission_id, signal=signal, cause=cause, actor=actor, resumed=resumed)
        return {"ok": True, "dismissed": {"signal": signal, "cause": cause}, "resumed": resumed}

    # -- reminders ----------------------------------------------------------------------------------
    @_guard
    def due_reminders(self) -> dict[str, Any]:
        """Paused missions that still have no answer and whose hourly-then-daily reminder is due. Read-only."""
        now = self._now_dt()
        due: list[dict[str, Any]] = []
        rows = self.db.query_all("SELECT mission_id FROM missions WHERE state = 'BLOCKED' ORDER BY mission_id", ())
        for row in rows:
            info = pause_reason(self.db, row["mission_id"])
            if info is None or self._answered_since(row["mission_id"], info["paused_at"]):
                continue
            slot = self._latest_slot(info["paused_at"], now)
            if slot is None:
                continue
            last = self.db.query_one(
                "SELECT MAX(created_at) AS at FROM mission_events WHERE mission_id = ? AND event_type = 'pause_reminder'",
                (row["mission_id"],),
            )
            if last["at"] is None or last["at"] < slot:
                due.append({"mission_id": row["mission_id"], "reason": f"{info['kind']}:{info['code']}", "slot_at": slot, **reminder_times(info["paused_at"], self._now())})
        return {"ok": True, "due": due}

    @_guard
    def mark_reminded(self, mission_id: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        if pause_reason(self.db, mission_id) is None:
            raise Refusal("not_paused", "this mission is not paused by a limit or a loop")
        self._write_event(mission_id, "pause_reminder", "system", {})
        return {"ok": True}

    # -- internals ----------------------------------------------------------------------------------
    @staticmethod
    def _latest_slot(paused_at: str, now: datetime) -> str | None:
        first = datetime.fromisoformat(paused_at.replace("Z", "+00:00")) + REMINDER_FIRST
        if now < first:
            return None
        steps = int((now - first).total_seconds()) // int(REMINDER_REPEAT.total_seconds())
        return (first + steps * REMINDER_REPEAT).astimezone(timezone.utc).isoformat(timespec="milliseconds")

    def _answered_since(self, mission_id: str, paused_at: str) -> bool:
        row = self.db.query_one(
            "SELECT 1 AS x FROM mission_events WHERE mission_id = ? AND event_type = 'limit_decision' AND created_at >= ?",
            (mission_id, paused_at),
        )
        return row is not None

    def _dismissals(self, mission_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT details_json FROM mission_events WHERE mission_id = ? AND event_type = 'loop_dismissed' ORDER BY id",
            (mission_id,),
        )
        return [json.loads(r["details_json"]) for r in rows]

    def _live_signals(self, mission_id: str) -> list[dict[str, Any]]:
        mission = self.db.query_one("SELECT state FROM missions WHERE mission_id = ?", (mission_id,))
        if mission is None or mission["state"] != "ACTIVE":
            return []
        dismissed = {(d["signal"], d["cause"]) for d in self._dismissals(mission_id)}
        return [s for s in detect_loop_signals(self.db, mission_id, self._thresholds) if (s["signal"], s["cause"]) not in dismissed]

    def _stop_reason(self, mission_id: str, overrun: bool, pcts: dict[str, int] | None) -> str | None:
        if overrun:
            return "limit:overrun"
        if pcts is not None:
            for name in LIMIT_NAMES:
                if pcts[name] >= 100:
                    return f"limit:{name}_reached"
        try:
            signals = self._live_signals(mission_id)
        except Exception:  # noqa: BLE001
            return "limit:ledger_unreadable"
        return f"loop:{signals[0]['signal']}" if signals else None

    def _pcts(self, mission_id: str, minus=None) -> dict[str, int] | None:
        limits = self.db.query_one("SELECT * FROM mission_limits_current WHERE mission_id = ?", (mission_id,))
        totals = self.db.query_one("SELECT * FROM mission_usage_totals WHERE mission_id = ?", (mission_id,))
        if limits is None or totals is None:
            return None
        totals = dict(totals)
        if minus is not None:
            totals["reserved_cost_microusd"] -= minus["cost_microusd"]
            totals["reserved_tokens"] -= minus["tokens_in"] + minus["tokens_out"]
            totals["reserved_runtime_seconds"] -= minus["elapsed_seconds"]
            totals["attempts_used"] -= 1
        return _usage_pcts(limits, totals)

    def _version(self, mission_id: str) -> int:
        row = self.db.query_one("SELECT version FROM missions WHERE mission_id = ?", (mission_id,))
        if row is None:
            raise Refusal("mission_not_found", "mission not found")
        return row["version"]

    def _pause(self, mission_id: str, reason: str) -> dict[str, Any]:
        """Move an ACTIVE mission to BLOCKED with ``reason``. Any other state cannot be paused this way."""
        assert reason.startswith(PAUSE_REASON_PREFIXES)
        try:
            row = self.db.query_one("SELECT state, version FROM missions WHERE mission_id = ?", (mission_id,))
            if row is None or row["state"] != "ACTIVE":
                return {"paused": False, "why": f"state_{row['state'] if row else 'missing'}"}
            moved = self.missions.transition_mission(
                mission_id, "BLOCKED", expected_version=row["version"], actor="chief-limits", reason=reason
            )
            if not moved.get("ok") and _error_code(moved) == "stale_version":
                row = self.db.query_one("SELECT state, version FROM missions WHERE mission_id = ?", (mission_id,))
                if row is not None and row["state"] == "ACTIVE":
                    moved = self.missions.transition_mission(
                        mission_id, "BLOCKED", expected_version=row["version"], actor="chief-limits", reason=reason
                    )
        except Exception:  # noqa: BLE001
            return {"paused": False, "why": "error"}
        paused = bool(moved.get("ok"))
        if paused:
            kind, _, code = reason.partition(":")
            self._record("usage.mission_paused", mission_id=mission_id, reason_kind=kind, reason_code=code)
        return {"paused": paused, "why": "" if paused else _error_code(moved)}

    def _refused(self, mission_id: str, code: str, message: str, paused: dict[str, Any], **extra: Any) -> dict[str, Any]:
        result = refusal_result(Refusal(code, message, **extra))
        result["paused"] = paused["paused"]
        result["card"] = self._card_or_none(mission_id)
        return result

    def _card_or_none(self, mission_id: str) -> dict[str, Any] | None:
        try:
            return build_pause_card(self.db, mission_id, self._now())
        except Exception:  # noqa: BLE001 - the card is a convenience; the pause already holds
            return None

    def _open_reservations(self, mission_id: str) -> list[str]:
        rows = self.db.query_all(
            """SELECT r.entry_id AS entry_id FROM usage_ledger r
               WHERE r.mission_id = ? AND r.kind = 'reservation'
                 AND NOT EXISTS (SELECT 1 FROM usage_ledger c WHERE c.reservation_id = r.entry_id)
               ORDER BY r.created_at, r.entry_id""",
            (mission_id,),
        )
        return [r["entry_id"] for r in rows]

    def _write_event(self, mission_id: str, event_type: str, actor: str, details: dict[str, Any]) -> None:
        with self.db.transaction() as conn:
            begin_write(conn)
            conn.execute(
                """INSERT INTO mission_events(mission_id, event_type, previous_state, new_state, actor, details_json, created_at)
                   VALUES (?, ?, NULL, NULL, ?, ?, ?)""",
                (mission_id, event_type, actor, json.dumps(details, sort_keys=True, separators=(",", ":")), self._now()),
            )
