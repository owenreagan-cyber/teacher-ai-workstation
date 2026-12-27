"""When the classifier may run: not in class hours, not on a call, not under memory pressure, and
never beside another loaded model. Anything that cannot be told counts as "wait".
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import re
import time
from datetime import datetime
from datetime import time as clock_time
from typing import Callable, Optional

from cos.files.journal import Refused
from cos.tools import run_cmd

CLASS_START, CLASS_END = clock_time(7, 30), clock_time(15, 30)
RECHECK_SECONDS = 30.0
PRESSURE_NORMAL = "1"           # kern.memorystatus_vm_pressure_level: 1 normal, 2 warning, 4 critical
# A microphone in use, or a calling app keeping the Mac awake.
CALL_SIGNS = re.compile(r"audio-in|\bzoom\.us\b|\bFaceTime\b|avconferenced|Microsoft Teams|\bWebex\b", re.I)


class Deferred(Refused):
    """Not now; the message says why."""


class Gate:
    def __init__(self, *, run: Callable = run_cmd, now: Callable[[], datetime] = datetime.now,
                 monotonic: Callable[[], float] = time.monotonic,
                 may_run: Callable[[], None] = lambda: None):
        self.run, self.now, self.monotonic, self.may_run = run, now, monotonic, may_run
        self._checked: Optional[float] = None

    def _output(self, argv: list) -> Optional[str]:
        try:
            result = self.run(argv, timeout=5)
        except Exception:  # noqa: BLE001 - a probe that fails is "cannot tell"
            return None
        return result.stdout if result.returncode == 0 else None

    def reason(self) -> str:
        """Why the classifier must wait, or "" when it may run."""
        now = self.now()
        if now.weekday() < 5 and CLASS_START <= now.time() < CLASS_END:
            return "class hours: sorting waits until 3:30"
        level = self._output(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
        if level is None:
            return "cannot tell the memory pressure"
        if level.strip() != PRESSURE_NORMAL:
            return "memory is under pressure"
        assertions = self._output(["/usr/bin/pmset", "-g", "assertions"])
        if assertions is None:
            return "cannot tell whether a call is on"
        if CALL_SIGNS.search(assertions):
            return "a call or recording seems to be on"
        return ""

    def check(self) -> None:
        self.may_run()                      # the emergency stop and pause come first
        why = self.reason()
        if why:
            raise Deferred(why)
        self._checked = self.monotonic()

    def beat(self) -> None:
        """Called per file: stop at once on Stop, re-probe the Mac twice a minute."""
        self.may_run()
        if self._checked is None or self.monotonic() - self._checked >= RECHECK_SECONDS:
            self.check()


@contextlib.contextmanager
def model_slot(files_dir: str, wanted: str, loaded: Callable[[], list]):
    """One large model at a time: one job holds the slot, and nothing else may be loaded."""
    os.makedirs(files_dir, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(files_dir, "model.lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Deferred("another sorting job is using the model") from None
        try:
            others = [name for name in loaded() if name != wanted]
        except Exception:  # noqa: BLE001
            raise Deferred("cannot tell which models are loaded") from None
        if others:
            raise Deferred("another model is loaded")
        yield
    finally:
        os.close(fd)
