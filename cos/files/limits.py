"""Limits for file jobs: batch size, run time, pause, the emergency stop, and a heartbeat.

The stop is the same STOP flag the rest of Master Chief obeys (cos.policy.KillSwitch). Pause is a second
flag that holds only file jobs. Both are read before a batch starts and again before every item; tripping
either one mid-batch reverses the batch. Undo counts as a change to files, so it obeys them too.
Crash recovery does not: it only puts files back.

A single system call that hangs cannot be interrupted from inside the job. The heartbeat file shows it:
a running job whose beat is old is reported as stalled.
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import time
from pathlib import Path
from typing import Callable

from cos.config import ensure_private_dir, open_private
from cos.files import journal as J
from cos.policy import KillSwitch


class Halted(J.Refused):
    """A limit, pause or stop ended the job; the message says which."""


@dataclasses.dataclass(frozen=True)
class Limits:
    max_items: int = 200
    max_bytes: int = 20 * 1024 ** 3
    max_seconds: float = 600.0
    stall_seconds: float = 120.0


class JobControl:
    def __init__(self, state_dir: str, limits: Limits = Limits(), *, monotonic: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time):
        self.limits, self.monotonic, self.wall = limits, monotonic, wall
        self.dir = os.path.join(state_dir, "files")
        self.kill = KillSwitch(Path(state_dir))
        self._pause = os.path.join(self.dir, "PAUSE")
        self._beat = os.path.join(self.dir, "job.json")

    # -- pause and stop ------------------------------------------------------------------------------
    def paused(self) -> bool:
        try:
            os.lstat(self._pause)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True      # cannot tell -> treat as paused

    def pause(self) -> None:
        ensure_private_dir(Path(self.dir))
        with open_private(Path(self._pause), "w") as f:
            f.write("paused\n")

    def unpause(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self._pause)

    def may_run(self) -> None:
        if self.kill.is_set():
            raise Halted("stopped by the emergency stop")
        if self.paused():
            raise Halted("file jobs are paused")

    def check_size(self, items: int, total_bytes: int) -> None:
        if items > self.limits.max_items:
            raise Halted(f"batch has {items} items; the limit is {self.limits.max_items}")
        if total_bytes > self.limits.max_bytes:
            raise Halted(f"batch is {total_bytes} bytes; the limit is {self.limits.max_bytes}")

    # -- one running job -----------------------------------------------------------------------------
    @contextlib.contextmanager
    def job(self, batch_id: str, total: int):
        """Yields a function to call before each item: it beats, then raises if the job must end."""
        started = self.monotonic()
        done = 0
        ensure_private_dir(Path(self.dir))

        def beat() -> None:
            nonlocal done
            with contextlib.suppress(OSError):      # a status file must never stop or fail a batch
                with open_private(Path(self._beat), "w") as f:
                    json.dump({"batch_id": batch_id, "item": done, "total": total, "beat": self.wall()}, f)
            self.may_run()
            if self.monotonic() - started > self.limits.max_seconds:
                raise Halted(f"ran longer than {self.limits.max_seconds:.0f} seconds")
            done += 1

        try:
            yield beat
        finally:
            with contextlib.suppress(OSError):
                os.unlink(self._beat)

    def status(self) -> dict:
        out = {"stopped": self.kill.is_set(), "paused": self.paused(), "job": None}
        try:
            with open(self._beat, encoding="utf-8") as f:
                job = json.load(f)
            job["stalled"] = self.wall() - job["beat"] > self.limits.stall_seconds
            out["job"] = job
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            out["job"] = {"unreadable": True, "stalled": True}
        return out
