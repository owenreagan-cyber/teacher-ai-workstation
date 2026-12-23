"""Mission limits, model prices and the usage ledger. Storage only (P1-S3b-1).

This module records and checks. It starts nothing, stops nothing and writes no audit log (like the
other repositories). Each mutating method returns a redacted ``event`` dict (ids, kinds and numbers,
never prompt text or secrets) for the service layer to audit.

Every public method returns a dict and never raises (see ``repo_common``). The rules:

* **Limits are required.** A mission can be reserved against only if it has a limits row. The
  database enforces this too (a trigger refuses a reservation for a mission with no limits).
* **Reserve, then settle.** A reservation is a worst-case estimate taken before a call starts. It is
  written in one ``BEGIN IMMEDIATE`` transaction that reads the totals, checks every limit and inserts
  the row, so parallel callers cannot overspend together. A settlement records the actual figures and
  replaces the reservation in the totals. A release frees a reservation for a call that never started.
* **Fail closed.** No limits, an unpriced API model, a passed deadline, or any exhausted limit refuses
  the reservation. Any storage error refuses or fails. Nothing defaults to allow.
* **A stop never hides cost.** A settlement that goes over its reservation is recorded in full and is
  flagged ``overrun``.
* **Money is integer micro-dollars.** API cost is computed from the price table, rounded up.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable

from .limit_presets import PRESETS
from .migrate_usage import apply_usage
from .repo_common import (
    Refusal,
    begin_write,
    enum,
    new_id,
    norm_ts,
    now_str,
    repository_method,
    req_id,
    req_int,
    req_str,
    utc_now,
)

BILLING_MODES = ("subscription", "api", "local")
# A mission set to api may use any billing mode; subscription may use subscription or local; local only local.
ALLOWED_CALL_MODES = {
    "api": ("api", "subscription", "local"),
    "subscription": ("subscription", "local"),
    "local": ("local",),
}
CLOSED_MISSION_STATES = ("COMPLETED", "FAILED", "CANCELLED")
MAX_TOKENS_FIELD = 100_000_000_000
MAX_SECONDS = 2_592_000


def _row(row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _cost(tokens: int, per_mtok: int) -> int:
    """Micro-dollars for ``tokens`` at ``per_mtok`` micro-dollars per million tokens, rounded up."""
    return -(-(tokens * per_mtok) // 1_000_000)


def _event(name: str, **fields: Any) -> dict[str, Any]:
    return {"event": name, **fields}


def ensure_usage_schema(db) -> None:
    """Create the usage tables in ``db`` if they are not there yet (one transaction, idempotent).

    This is called when the service layer sets up the usage repository, not when the task database
    opens, so a database that never uses limits is left exactly as it was. It raises RuntimeError
    for a database written by a newer cosd. Until it has run, every repository method fails closed.
    """
    with db.transaction() as conn:
        apply_usage(conn)


class UsageRepository:
    """``UsageRepository(db)`` expects ``ensure_usage_schema(db)`` to have run; ``open`` does both."""

    def __init__(self, db, clock: Callable[[], Any] | None = None):
        self.db = db
        self._clock = clock

    @classmethod
    def open(cls, db, clock: Callable[[], Any] | None = None) -> "UsageRepository":
        ensure_usage_schema(db)
        return cls(db, clock)

    def _now(self) -> str:
        return now_str(self._clock)

    def _now_dt(self):
        return (self._clock or utc_now)()

    # -- limits ---------------------------------------------------------------------------------
    @repository_method
    def set_initial_limits(
        self,
        mission_id: str,
        billing_mode: str,
        created_by: str,
        preset: str | None = None,
        max_cost_microusd: int | None = None,
        max_tokens: int | None = None,
        max_runtime_seconds: int | None = None,
        max_attempts: int | None = None,
        deadline_at: str | None = None,
        pool: str | None = None,
        pool_share_limit_pct: int | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Give a mission its limits (revision 1). Either a preset name or every number, never both."""
        mission_id = req_id("mission_id", mission_id)
        billing_mode = enum("billing_mode", billing_mode, BILLING_MODES)
        created_by = req_str("created_by", created_by, max_len=200)
        reason = req_str("reason", reason, max_len=2000, min_len=0)
        numbers = (max_cost_microusd, max_tokens, max_runtime_seconds, max_attempts)
        now_dt = self._now_dt()
        if preset is not None:
            preset = enum("preset", preset, PRESETS)
            if any(value is not None for value in numbers):
                raise Refusal("preset_and_numbers", "give a preset or explicit limits, not both")
            spec = PRESETS[preset]
            max_cost_microusd = spec["max_cost_microusd"]
            max_tokens = spec["max_tokens"]
            max_runtime_seconds = spec["max_runtime_seconds"]
            max_attempts = spec["max_attempts"]
            deadline = (
                norm_ts(deadline_at, name="deadline_at")
                if deadline_at is not None
                else now_str(lambda: now_dt + timedelta(hours=spec["deadline_hours"]))
            )
            preset_name = preset
        else:
            if any(value is None for value in numbers) or deadline_at is None:
                raise Refusal(
                    "limits_required",
                    "every limit is required: cost, tokens, runtime, attempts and a deadline (or name a preset)",
                )
            max_cost_microusd = req_int("max_cost_microusd", max_cost_microusd, lo=1, hi=100_000_000_000)
            max_tokens = req_int("max_tokens", max_tokens, lo=1, hi=10_000_000_000)
            max_runtime_seconds = req_int("max_runtime_seconds", max_runtime_seconds, lo=1, hi=MAX_SECONDS)
            max_attempts = req_int("max_attempts", max_attempts, lo=1, hi=10_000)
            deadline = norm_ts(deadline_at, name="deadline_at")
            preset_name = "custom"
        if deadline <= now_str(lambda: now_dt):
            raise Refusal("deadline_in_past", "the deadline must be in the future")
        if pool is not None:
            pool = req_str("pool", pool, max_len=64)
        if pool_share_limit_pct is not None:
            pool_share_limit_pct = req_int("pool_share_limit_pct", pool_share_limit_pct, lo=1, hi=100)
            if pool is None:
                raise Refusal("invalid_field", "pool_share_limit_pct needs a pool")
        now = now_str(lambda: now_dt)
        with self.db.transaction() as conn:
            begin_write(conn)
            if not conn.execute("SELECT 1 FROM missions WHERE mission_id = ?", (mission_id,)).fetchone():
                raise Refusal("mission_not_found", "mission not found")
            if conn.execute("SELECT 1 FROM mission_limits WHERE mission_id = ?", (mission_id,)).fetchone():
                raise Refusal("limits_already_set", "this mission already has limits; a raise needs a sealed approval")
            conn.execute(
                """INSERT INTO mission_limits(mission_id, revision, preset, max_cost_microusd, max_tokens,
                       max_runtime_seconds, max_attempts, deadline_at, billing_mode, pool, pool_share_limit_pct,
                       reason, approval_id, created_by, created_at)
                   VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
                (mission_id, preset_name, max_cost_microusd, max_tokens, max_runtime_seconds, max_attempts,
                 deadline, billing_mode, pool, pool_share_limit_pct, reason, created_by, now),
            )
            row = conn.execute("SELECT * FROM mission_limits_current WHERE mission_id = ?", (mission_id,)).fetchone()
        limits = _row(row)
        return {
            "ok": True,
            "limits": limits,
            "event": _event(
                "usage.limits_set",
                mission_id=mission_id,
                revision=1,
                preset=preset_name,
                billing_mode=billing_mode,
                max_cost_microusd=max_cost_microusd,
                max_tokens=max_tokens,
                max_runtime_seconds=max_runtime_seconds,
                max_attempts=max_attempts,
                deadline_at=deadline,
                actor=created_by,
            ),
        }

    @repository_method
    def get_limits(self, mission_id: str) -> dict[str, Any]:
        mission_id = req_id("mission_id", mission_id)
        row = self.db.query_one("SELECT * FROM mission_limits_current WHERE mission_id = ?", (mission_id,))
        if row is None:
            raise Refusal("no_limits", "this mission has no limits")
        return {"ok": True, "limits": _row(row)}

    # -- prices ---------------------------------------------------------------------------------
    @repository_method
    def add_price(
        self,
        provider: str,
        model: str,
        input_microusd_per_mtok: int,
        output_microusd_per_mtok: int,
        effective_from: str,
        source: str,
        created_by: str,
    ) -> dict[str, Any]:
        provider = req_str("provider", provider, max_len=120)
        model = req_str("model", model, max_len=200)
        price_in = req_int("input_microusd_per_mtok", input_microusd_per_mtok, lo=0, hi=10_000_000_000)
        price_out = req_int("output_microusd_per_mtok", output_microusd_per_mtok, lo=0, hi=10_000_000_000)
        effective = norm_ts(effective_from, name="effective_from")
        source = req_str("source", source, max_len=500)
        created_by = req_str("created_by", created_by, max_len=200)
        price_id, now = new_id(), self._now()
        with self.db.transaction() as conn:
            begin_write(conn)
            if conn.execute(
                "SELECT 1 FROM model_prices WHERE provider = ? AND model = ? AND effective_from = ?",
                (provider, model, effective),
            ).fetchone():
                raise Refusal("price_exists", "a price for this model and date already exists; add a later one")
            conn.execute(
                """INSERT INTO model_prices(price_id, provider, model, input_microusd_per_mtok,
                       output_microusd_per_mtok, effective_from, source, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (price_id, provider, model, price_in, price_out, effective, source, created_by, now),
            )
            row = conn.execute("SELECT * FROM model_prices WHERE price_id = ?", (price_id,)).fetchone()
        return {
            "ok": True,
            "price": _row(row),
            "event": _event(
                "usage.price_added",
                price_id=price_id,
                provider=provider,
                model=model,
                input_microusd_per_mtok=price_in,
                output_microusd_per_mtok=price_out,
                actor=created_by,
            ),
        }

    @repository_method
    def get_price(self, provider: str, model: str, at: str | None = None) -> dict[str, Any]:
        provider = req_str("provider", provider, max_len=120)
        model = req_str("model", model, max_len=200)
        when = norm_ts(at, name="at") if at is not None else self._now()
        row = self.db.query_one(
            """SELECT * FROM model_prices WHERE provider = ? AND model = ? AND effective_from <= ?
               ORDER BY effective_from DESC LIMIT 1""",
            (provider, model, when),
        )
        if row is None:
            raise Refusal("no_price", "no price is on file for this model")
        return {"ok": True, "price": _row(row)}

    # -- reserve / settle / release ---------------------------------------------------------------
    @repository_method
    def reserve(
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
        """Reserve the worst case of one call against the mission's limits, or refuse."""
        mission_id = req_id("mission_id", mission_id)
        agent_slug = req_str("agent_slug", agent_slug, max_len=64)
        provider = req_str("provider", provider, max_len=120)
        model = req_str("model", model, max_len=200)
        billing_mode = enum("billing_mode", billing_mode, BILLING_MODES)
        tokens_in = req_int("worst_case_tokens_in", worst_case_tokens_in, lo=0, hi=MAX_TOKENS_FIELD)
        tokens_out = req_int("worst_case_tokens_out", worst_case_tokens_out, lo=0, hi=MAX_TOKENS_FIELD)
        if tokens_in + tokens_out < 1:
            raise Refusal("invalid_field", "a worst-case token figure is required")
        seconds = req_int("worst_case_seconds", worst_case_seconds, lo=1, hi=MAX_SECONDS)
        task_id = req_id("task_id", task_id) if task_id is not None else None
        attempt_id = req_id("attempt_id", attempt_id) if attempt_id is not None else None
        now = self._now()
        entry_id = new_id()
        with self.db.transaction() as conn:
            begin_write(conn)
            mission = conn.execute("SELECT state FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
            if mission is None:
                raise Refusal("mission_not_found", "mission not found")
            if mission["state"] in CLOSED_MISSION_STATES:
                raise Refusal("mission_closed", "the mission has ended")
            if mission["state"] == "BLOCKED":
                raise Refusal("mission_blocked", "the mission is paused; nothing new may start")
            limits = conn.execute("SELECT * FROM mission_limits_current WHERE mission_id = ?", (mission_id,)).fetchone()
            if limits is None:
                raise Refusal("no_limits", "this mission has no limits, so nothing may be dispatched")
            if billing_mode not in ALLOWED_CALL_MODES[limits["billing_mode"]]:
                raise Refusal("billing_mode_not_allowed", "this mission's billing mode does not allow that call")
            if task_id is not None:
                task = conn.execute("SELECT mission_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
                if task is None:
                    raise Refusal("task_not_found", "task not found")
                if task["mission_id"] != mission_id:
                    raise Refusal("task_not_in_mission", "the task belongs to another mission")
            if now >= limits["deadline_at"]:
                raise Refusal("deadline_passed", "the mission's deadline has passed", limit_name="deadline")
            totals = conn.execute("SELECT * FROM mission_usage_totals WHERE mission_id = ?", (mission_id,)).fetchone()
            if totals["attempts_used"] + 1 > limits["max_attempts"]:
                raise Refusal(
                    "attempts_exhausted", "the attempt limit is used up",
                    limit_name="attempts", limit=limits["max_attempts"], used=totals["attempts_used"], requested=1,
                )
            runtime_used = totals["settled_runtime_seconds"] + totals["reserved_runtime_seconds"]
            if runtime_used + seconds > limits["max_runtime_seconds"]:
                raise Refusal(
                    "runtime_exhausted", "the runtime limit would be passed",
                    limit_name="runtime", limit=limits["max_runtime_seconds"], used=runtime_used, requested=seconds,
                )
            tokens_used = totals["settled_tokens"] + totals["reserved_tokens"]
            if tokens_used + tokens_in + tokens_out > limits["max_tokens"]:
                raise Refusal(
                    "tokens_exhausted", "the token limit would be passed",
                    limit_name="tokens", limit=limits["max_tokens"], used=tokens_used, requested=tokens_in + tokens_out,
                )
            price_id = None
            cost = 0
            if billing_mode == "api":
                price = conn.execute(
                    """SELECT * FROM model_prices WHERE provider = ? AND model = ? AND effective_from <= ?
                       ORDER BY effective_from DESC LIMIT 1""",
                    (provider, model, now),
                ).fetchone()
                if price is None:
                    raise Refusal(
                        "cost_unknown", "no price is on file for this model, so its cost cannot be bounded",
                        limit_name="cost",
                    )
                price_id = price["price_id"]
                cost = _cost(tokens_in, price["input_microusd_per_mtok"]) + _cost(tokens_out, price["output_microusd_per_mtok"])
                cost_used = totals["settled_cost_microusd"] + totals["reserved_cost_microusd"]
                if cost_used + cost > limits["max_cost_microusd"]:
                    raise Refusal(
                        "cost_exhausted", "the cost limit would be passed",
                        limit_name="cost", limit=limits["max_cost_microusd"], used=cost_used, requested=cost,
                    )
                confidence = "estimated"
            else:
                confidence = "unknown" if billing_mode == "subscription" else "measured"
            conn.execute(
                """INSERT INTO usage_ledger(entry_id, kind, reservation_id, mission_id, task_id, attempt_id, agent_slug,
                       provider, model, billing_mode, price_id, tokens_in, tokens_out, cost_microusd, cost_confidence,
                       elapsed_seconds, started_at, ended_at, outcome, overrun, created_at)
                   VALUES (?, 'reservation', NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, '', 0, ?)""",
                (entry_id, mission_id, task_id, attempt_id, agent_slug, provider, model, billing_mode, price_id,
                 tokens_in, tokens_out, cost, confidence, seconds, now),
            )
            row = conn.execute("SELECT * FROM usage_ledger WHERE entry_id = ?", (entry_id,)).fetchone()
        return {
            "ok": True,
            "reservation": _row(row),
            "event": _event(
                "usage.reserved",
                mission_id=mission_id,
                reservation_id=entry_id,
                agent_slug=agent_slug,
                provider=provider,
                model=model,
                billing_mode=billing_mode,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_microusd=cost,
                cost_confidence=confidence,
                worst_case_seconds=seconds,
            ),
        }

    @repository_method
    def settle(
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
        """Record what a call actually used. Allowed once per reservation.

        An API call that reports no token figures is charged its full reserved worst case.
        A settlement larger than its reservation is recorded in full and flagged as an overrun.
        """
        reservation_id = req_id("reservation_id", reservation_id)
        elapsed = req_int("elapsed_seconds", elapsed_seconds, lo=0, hi=MAX_SECONDS)
        if tokens_in is not None:
            tokens_in = req_int("tokens_in", tokens_in, lo=0, hi=MAX_TOKENS_FIELD)
        if tokens_out is not None:
            tokens_out = req_int("tokens_out", tokens_out, lo=0, hi=MAX_TOKENS_FIELD)
        if reported_cost_microusd is not None:
            reported_cost_microusd = req_int("reported_cost_microusd", reported_cost_microusd, lo=0, hi=1_000_000_000_000)
        outcome = req_str("outcome", outcome, max_len=64, min_len=0)
        started = norm_ts(started_at, name="started_at") if started_at is not None else None
        ended = norm_ts(ended_at, name="ended_at") if ended_at is not None else None
        entry_id, now = new_id(), self._now()
        with self.db.transaction() as conn:
            begin_write(conn)
            res = self._open_reservation(conn, reservation_id)
            mode = res["billing_mode"]
            reported = tokens_in is not None or tokens_out is not None
            if mode == "api":
                if reported_cost_microusd is not None:
                    cost, confidence = reported_cost_microusd, "measured"
                    t_in, t_out = (tokens_in or 0, tokens_out or 0) if reported else (res["tokens_in"], res["tokens_out"])
                elif reported:
                    price = conn.execute(
                        "SELECT * FROM model_prices WHERE price_id = ?", (res["price_id"],)
                    ).fetchone()
                    t_in, t_out = tokens_in or 0, tokens_out or 0
                    cost = _cost(t_in, price["input_microusd_per_mtok"]) + _cost(t_out, price["output_microusd_per_mtok"])
                    confidence = "measured"
                else:
                    t_in, t_out, cost, confidence = res["tokens_in"], res["tokens_out"], res["cost_microusd"], "estimated"
            else:
                t_in, t_out = tokens_in or 0, tokens_out or 0
                cost = 0
                confidence = "unknown" if mode == "subscription" else "measured"
            overrun = int(
                cost > res["cost_microusd"]
                or t_in + t_out > res["tokens_in"] + res["tokens_out"]
                or elapsed > res["elapsed_seconds"]
            )
            conn.execute(
                """INSERT INTO usage_ledger(entry_id, kind, reservation_id, mission_id, task_id, attempt_id, agent_slug,
                       provider, model, billing_mode, price_id, tokens_in, tokens_out, cost_microusd, cost_confidence,
                       elapsed_seconds, started_at, ended_at, outcome, overrun, created_at)
                   VALUES (?, 'settlement', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (entry_id, reservation_id, res["mission_id"], res["task_id"], res["attempt_id"], res["agent_slug"],
                 res["provider"], res["model"], mode, res["price_id"], t_in, t_out, cost, confidence, elapsed,
                 started, ended, outcome, overrun, now),
            )
            row = conn.execute("SELECT * FROM usage_ledger WHERE entry_id = ?", (entry_id,)).fetchone()
        return {
            "ok": True,
            "settlement": _row(row),
            "overrun": bool(overrun),
            "event": _event(
                "usage.settled",
                mission_id=res["mission_id"],
                reservation_id=reservation_id,
                settlement_id=entry_id,
                billing_mode=mode,
                tokens_in=t_in,
                tokens_out=t_out,
                cost_microusd=cost,
                cost_confidence=confidence,
                elapsed_seconds=elapsed,
                overrun=bool(overrun),
                outcome=outcome,
            ),
        }

    @repository_method
    def release(self, reservation_id: str, outcome: str = "") -> dict[str, Any]:
        """Free a reservation for a call that never started. Its budget and attempt come back."""
        reservation_id = req_id("reservation_id", reservation_id)
        outcome = req_str("outcome", outcome, max_len=64, min_len=0)
        entry_id, now = new_id(), self._now()
        with self.db.transaction() as conn:
            begin_write(conn)
            res = self._open_reservation(conn, reservation_id)
            conn.execute(
                """INSERT INTO usage_ledger(entry_id, kind, reservation_id, mission_id, task_id, attempt_id, agent_slug,
                       provider, model, billing_mode, price_id, tokens_in, tokens_out, cost_microusd, cost_confidence,
                       elapsed_seconds, started_at, ended_at, outcome, overrun, created_at)
                   VALUES (?, 'release', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, 0, NULL, NULL, ?, 0, ?)""",
                (entry_id, reservation_id, res["mission_id"], res["task_id"], res["attempt_id"], res["agent_slug"],
                 res["provider"], res["model"], res["billing_mode"], res["price_id"], res["cost_confidence"], outcome, now),
            )
            row = conn.execute("SELECT * FROM usage_ledger WHERE entry_id = ?", (entry_id,)).fetchone()
        return {
            "ok": True,
            "release": _row(row),
            "event": _event(
                "usage.released", mission_id=res["mission_id"], reservation_id=reservation_id, release_id=entry_id, outcome=outcome
            ),
        }

    @staticmethod
    def _open_reservation(conn, reservation_id: str):
        res = conn.execute(
            "SELECT * FROM usage_ledger WHERE entry_id = ? AND kind = 'reservation'", (reservation_id,)
        ).fetchone()
        if res is None:
            raise Refusal("reservation_not_found", "reservation not found")
        if conn.execute("SELECT 1 FROM usage_ledger WHERE reservation_id = ?", (reservation_id,)).fetchone():
            raise Refusal("already_closed", "this reservation was already settled or released")
        return res

    # -- read -----------------------------------------------------------------------------------
    @repository_method
    def mission_totals(self, mission_id: str) -> dict[str, Any]:
        """Derived totals for a mission, with the limits and what is left. Read-only."""
        mission_id = req_id("mission_id", mission_id)
        totals = self.db.query_one("SELECT * FROM mission_usage_totals WHERE mission_id = ?", (mission_id,))
        if totals is None:
            raise Refusal("mission_not_found", "mission not found")
        limits = self.db.query_one("SELECT * FROM mission_limits_current WHERE mission_id = ?", (mission_id,))
        out: dict[str, Any] = {"ok": True, "totals": _row(totals), "limits": _row(limits) if limits else None}
        if limits is not None:
            out["remaining"] = {
                "cost_microusd": limits["max_cost_microusd"] - totals["settled_cost_microusd"] - totals["reserved_cost_microusd"],
                "tokens": limits["max_tokens"] - totals["settled_tokens"] - totals["reserved_tokens"],
                "runtime_seconds": limits["max_runtime_seconds"]
                - totals["settled_runtime_seconds"]
                - totals["reserved_runtime_seconds"],
                "attempts": limits["max_attempts"] - totals["attempts_used"],
            }
        return out
