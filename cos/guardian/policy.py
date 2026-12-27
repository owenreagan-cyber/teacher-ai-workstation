"""What the Guardian should do now. Pure decisions from readings and the clock: no disk, no processes.

The only thing it can decide to run by itself is the cache cleanup; everything else is a proposal.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, time, timedelta
from typing import Iterable, Optional

from cos.files.schedule import CLASS_END, CLASS_START

IDLE_SECONDS = 600
AUTO_GAP = timedelta(hours=24)          # a low volume triggers at most one automatic run a day
LEVELS = ("ok", "amber", "red", "critical")


@dataclasses.dataclass(frozen=True)
class Settings:
    enabled: bool = False               # off until Owen turns it on
    amber: float = 15.0
    red: float = 8.0
    critical: float = 2.0
    weekday: int = 5                    # Monday is 0; Saturday
    at: time = time(17, 0)


def level(free_percent: float, settings: Settings) -> str:
    if free_percent < settings.critical:
        return "critical"
    if free_percent < settings.red:
        return "red"
    return "amber" if free_percent < settings.amber else "ok"


def in_class(now: datetime) -> bool:
    return now.weekday() < 5 and CLASS_START <= now.time() < CLASS_END


def quiet_reason(now: datetime, idle_seconds: Optional[float], gate_reason: str) -> str:
    """Why unattended work must wait, or "". gate_reason is the call and memory check."""
    if in_class(now):
        return "class hours"
    if gate_reason:
        return gate_reason
    if idle_seconds is None:
        return "cannot tell whether the Mac is in use"
    if idle_seconds < IDLE_SECONDS:
        return "the Mac is in use"
    return ""


def last_slot(now: datetime, settings: Settings) -> datetime:
    """The latest scheduled weekly moment at or before now."""
    slot = datetime.combine(now.date() - timedelta(days=(now.weekday() - settings.weekday) % 7), settings.at,
                            tzinfo=now.tzinfo)
    return slot if slot <= now else slot - timedelta(days=7)


def sweep_due(now: datetime, last_sweep: Optional[datetime], enabled_at: datetime, settings: Settings) -> bool:
    """A sweep missed while asleep stays due. Turning the Guardian on does not count an earlier slot."""
    slot = last_slot(now, settings)
    return slot > enabled_at and (last_sweep is None or last_sweep < slot)


@dataclasses.dataclass(frozen=True)
class Decision:
    cards: tuple                # (volume name, level, offload plan wanted); shown at any time
    sweep: bool                 # build the weekly proposals
    clean_caches: bool          # the one automatic action
    waiting: str                # why due work has not started


def decide(volumes: Iterable, settings: Settings, *, now: datetime, last_sweep: Optional[datetime],
           last_auto: Optional[datetime], enabled_at: Optional[datetime], idle_seconds: Optional[float],
           gate_reason: str, halted: str = "") -> Decision:
    if not settings.enabled or enabled_at is None:
        return Decision((), False, False, "the Storage Guardian is off")
    volumes = tuple(volumes)                    # read twice below
    cards = tuple((v.name, level(v.free_percent, settings), level(v.free_percent, settings) in ("red", "critical"))
                  for v in volumes if level(v.free_percent, settings) != "ok")
    sweep = sweep_due(now, last_sweep, enabled_at, settings)
    # caches live on the internal volume, so only its space can trigger a cleanup
    low = any(v.internal and level(v.free_percent, settings) != "ok" for v in volumes)
    clean = sweep or (low and (last_auto is None or now - last_auto >= AUTO_GAP))
    if not (sweep or clean):
        return Decision(cards, False, False, "")
    why = halted or quiet_reason(now, idle_seconds, gate_reason)
    return Decision(cards, sweep and not why, clean and not why, why)


def freed_bytes(before: Optional[int], after: Optional[int]) -> Optional[int]:
    """Measured change in free space, or None. Never an estimate, never one reading."""
    if before is None or after is None:
        return None
    return after - before


def digest(events: Iterable[dict], now: datetime, waiting_batches: int) -> dict:
    """The last seven days: what ran, the space measured as freed, and what waits for Owen."""
    since = now - timedelta(days=7)
    runs = []
    for e in events:
        try:
            at = datetime.fromisoformat(e["at"])
            if at.tzinfo and not now.tzinfo:                # compare like with like
                at = at.astimezone().replace(tzinfo=None)
            elif now.tzinfo and not at.tzinfo:
                at = at.replace(tzinfo=now.tzinfo)
            if at >= since:
                runs.append(e)
        except (KeyError, TypeError, ValueError):
            continue
    measured = [e["freed"] for e in runs if isinstance(e.get("freed"), int)]
    return {"runs": [{"at": e["at"], "tool": str(e.get("tool", "")), "ok": e.get("ok") is True,
                      "freed": e.get("freed") if isinstance(e.get("freed"), int) else None} for e in runs],
            # other programs write while a tool runs, so one run can measure below zero
            "freed_bytes": sum(max(0, f) for f in measured), "unverified_runs": len(runs) - len(measured),
            "waiting_batches": waiting_batches}
