"""The Guardian's settings, state and one tick of its clock. Off until Owen turns it on.

A tick reads the volumes, asks the policy what is due and then does at most two things: run the allowed
cache cleanups, and ask the file bridge to put proposals on the approval card. It runs inside cosd.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, time
from typing import Callable, Optional

from cos.config import ensure_private_dir
from cos.files.index import save_json
from cos.files.schedule import Gate
from cos.guardian import policy as P
from cos.guardian.cleaner import TOOLS, Cleaner
from cos.guardian.volumes import list_volumes
from cos.tools import run_cmd

TICK_SECONDS = 300.0
TOOL_NAMES = tuple(t.name for t in TOOLS)
DEFAULTS = {"enabled": False, "amber": 15.0, "red": 8.0, "critical": 2.0, "weekday": 5, "at": "17:00",
            "tools": [t.name for t in TOOLS if t.default_on]}


class SettingsError(ValueError):
    pass


def validate(values: dict) -> dict:
    """A complete, sane set of settings, or SettingsError."""
    if set(values) != set(DEFAULTS):
        raise SettingsError("unknown or missing setting")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)      # noqa: E731
    if not isinstance(values["enabled"], bool):
        raise SettingsError("enabled must be on or off")
    if not (all(number(values[k]) for k in ("amber", "red", "critical"))
            and 0 < values["critical"] < values["red"] < values["amber"] <= 50):
        raise SettingsError("thresholds must run critical below red below amber, up to 50% free")
    if not (type(values["weekday"]) is int and 0 <= values["weekday"] <= 6):
        raise SettingsError("pick a day of the week")
    if not (isinstance(values["at"], str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", values["at"])):
        raise SettingsError("give the time as HH:MM")
    if not (isinstance(values["tools"], list) and all(t in TOOL_NAMES for t in values["tools"])):
        raise SettingsError("unknown cache tool")
    return {**values, "tools": sorted(set(values["tools"]))}


def idle_seconds(run: Callable = run_cmd) -> Optional[float]:
    """Seconds since the keyboard or mouse was touched, or None."""
    try:
        result = run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4", "-r"], timeout=10)
    except Exception:  # noqa: BLE001 - "cannot tell" means wait
        return None
    found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', result.stdout or "")
    return int(found.group(1)) / 1e9 if result.returncode == 0 and found else None


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _moment(value) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


class Guardian:
    def __init__(self, state_dir: str, *, now: Callable[[], datetime] = datetime.now,
                 volumes: Callable = list_volumes, idle: Callable = idle_seconds,
                 gate_reason: Callable[[], str] = lambda: Gate().reason(),
                 may_run: Callable[[], None] = lambda: None, cleaner: Optional[Cleaner] = None,
                 propose: Callable[[], dict] = lambda: {}, waiting_batches: Callable[[], int] = lambda: 0):
        self.dir = os.path.join(state_dir, "guardian")
        self.now, self.volumes, self.idle, self.gate_reason, self.may_run = now, volumes, idle, gate_reason, may_run
        self.cleaner = cleaner or Cleaner(state_dir, may_run=may_run)
        self.propose, self.waiting_batches = propose, waiting_batches

    def settings(self) -> dict:
        """Stored settings; anything unreadable or wrong means the defaults, which are off."""
        try:
            return validate({**DEFAULTS, **_read(os.path.join(self.dir, "settings.json"))})
        except SettingsError:
            return dict(DEFAULTS)

    def change(self, patch: dict) -> dict:
        new = validate({**self.settings(), **patch})
        old = self.settings()
        ensure_private_dir(self.dir)
        save_json(os.path.join(self.dir, "settings.json"), new)
        if new["enabled"] and not old["enabled"]:
            self._save_state(enabled_at=self.now().isoformat(timespec="seconds"))
        return new

    def _state(self) -> dict:
        return _read(os.path.join(self.dir, "state.json"))

    def _save_state(self, **values) -> None:
        ensure_private_dir(self.dir)
        save_json(os.path.join(self.dir, "state.json"), {**self._state(), **values})

    def _volumes(self) -> Optional[list]:
        """The volumes, or None when they cannot be read (a disk tool missing or failing)."""
        try:
            return list(self.volumes())
        except Exception:  # noqa: BLE001 - "cannot tell" is an answer, never a crash
            return None

    def tick(self) -> dict:
        s = self.settings()
        if not s["enabled"]:
            return {"ran": False, "waiting": "the Storage Guardian is off"}
        state, now = self._state(), self.now()
        halted = ""
        try:
            self.may_run()
        except Exception as e:  # noqa: BLE001 - Stop and Pause raise; their wording is fixed
            halted = str(e)
        rules = P.Settings(True, s["amber"], s["red"], s["critical"], s["weekday"], time.fromisoformat(s["at"]))
        volumes = self._volumes()
        if volumes is None:
            self._save_state(checked_at=now.isoformat(timespec="seconds"), waiting="could not read the volumes")
            return {"ran": False, "waiting": "could not read the volumes"}
        decision = P.decide(volumes, rules, now=now, last_sweep=_moment(state.get("last_sweep")),
                            last_auto=_moment(state.get("last_auto")), enabled_at=_moment(state.get("enabled_at")),
                            idle_seconds=self.idle(), gate_reason=self.gate_reason(), halted=halted)
        self._save_state(checked_at=now.isoformat(timespec="seconds"), waiting=decision.waiting)
        # stamped before anything runs: a run that fails must not be retried every five minutes
        stamp = now.isoformat(timespec="seconds")
        if decision.clean_caches:
            self._save_state(last_auto=stamp)
        if decision.sweep:
            self._save_state(last_sweep=stamp)
        if decision.clean_caches:
            try:
                self.cleaner.clean(s["tools"])
            except Exception:  # noqa: BLE001 - already recorded by the cleaner; proposals still follow
                self._save_state(waiting="the last cleanup did not finish")
        if decision.sweep:
            self.propose()
        return {"ran": decision.clean_caches or decision.sweep, "waiting": decision.waiting}

    def status(self) -> dict:
        s, state = self.settings(), self._state()
        rules = P.Settings(s["enabled"], s["amber"], s["red"], s["critical"])
        found = self._volumes()
        volumes = [{"name": v.name, "free_bytes": v.free, "total_bytes": v.total,
                    "level": P.level(v.free_percent, rules)} for v in found or []]
        return {"settings": s, "tools": list(TOOL_NAMES), "volumes": volumes,
                "checked_at": state.get("checked_at", ""), "waiting": "could not read the volumes" if found is None else state.get("waiting", ""),
                "digest": P.digest(self.cleaner.events(), self.now(), self.waiting_batches())}
