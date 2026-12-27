"""The one thing the Guardian does by itself: ask a package tool to clean its own regenerable cache.

Fixed programs and arguments, no shell, a minimal environment, a time limit and the Stop and Pause flags
while a tool runs. A tool is skipped unless its cache is where caches belong and its size is known. Freed
space is what two readings show, never the estimate. Deletions made here cannot be undone, so the list is
limited to caches. Nothing here handles file names.
"""
from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import os
import signal
import subprocess
import time
from datetime import datetime
from typing import Callable, Iterable, Optional

from cos.config import ensure_private_dir, open_private
from cos.files.index import save_json
from cos.guardian.policy import freed_bytes

MAX_ENTRIES = 300_000
MAX_WALK_SECONDS = 60.0
TOOL_SECONDS = 600.0
EVENTS_KEPT = 200


@dataclasses.dataclass(frozen=True)
class CacheTool:
    name: str
    programs: tuple             # absolute paths, first that exists
    where: tuple                # arguments that print the cache folder
    clean: tuple                # arguments that clean it
    env: tuple = ()
    default_on: bool = True


TOOLS = (
    CacheTool("uv", ("/opt/homebrew/bin/uv", "/usr/local/bin/uv"), ("cache", "dir"), ("cache", "prune"),
              (("UV_OFFLINE", "1"),)),
    CacheTool("pip", ("/opt/homebrew/bin/pip3", "/usr/local/bin/pip3"), ("cache", "dir"), ("cache", "purge"),
              (("PIP_NO_INPUT", "1"), ("PIP_DISABLE_PIP_VERSION_CHECK", "1"))),
    CacheTool("npm", ("/opt/homebrew/bin/npm", "/usr/local/bin/npm"), ("config", "get", "cache"),
              ("cache", "verify"), (("npm_config_offline", "true"), ("npm_config_update_notifier", "false"))),
    # also removes old versions of installed formulae, so it stays off until Owen chooses it
    CacheTool("homebrew", ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"), ("--cache",), ("cleanup",),
              (("HOMEBREW_NO_AUTO_UPDATE", "1"), ("HOMEBREW_NO_ANALYTICS", "1")), default_on=False),
)


@dataclasses.dataclass(frozen=True)
class Caps:
    max_tools: int = 4
    max_bytes: int = 50 * 1024 ** 3


def run_tool_process(argv: list, env: dict, timeout: float, may_run: Callable[[], None],
                     poll: float = 0.5) -> tuple[int, str]:
    """(exit code, output). Stop, Pause or the time limit kill the tool and everything it started."""
    import tempfile
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    proc.wait(poll)
                    break
                except subprocess.TimeoutExpired:
                    may_run()
                    if time.monotonic() > deadline:
                        raise TimeoutError("the tool ran too long") from None
        finally:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        out.seek(0)
        return proc.returncode, out.read(20_000).decode("utf-8", "replace")


def safe_cache_dir(path: str, home: str) -> bool:
    """A real folder (no link anywhere on the way) in one of the places caches belong."""
    if not os.path.isabs(path) or os.path.realpath(path) != path:
        return False
    under = any(path.startswith(os.path.join(home, *base) + os.sep) for base in (("Library", "Caches"), (".cache",)))
    npm = os.path.join(home, ".npm")
    return os.path.isdir(path) and (under or path == npm or path.startswith(npm + os.sep))


def folder_bytes(root: str, *, max_entries: int = MAX_ENTRIES, seconds: float = MAX_WALK_SECONDS) -> Optional[int]:
    """Bytes held in a folder, or None when the walk could not finish."""
    total, seen, deadline, stack = 0, 0, time.monotonic() + seconds, [root]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    seen += 1
                    if seen > max_entries or time.monotonic() > deadline:
                        return None
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_blocks * 512
        except OSError:
            return None
    return total


def checkpoint(statvfs: Callable = os.statvfs) -> dict:
    """Free space of the container and data volume and the VM volume's use, read together."""
    def read(path: str, used: bool = False) -> Optional[int]:
        try:
            v = statvfs(path)
        except OSError:
            return None
        return (v.f_blocks - v.f_bfree if used else v.f_bavail) * v.f_frsize
    swap = None
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError, IndexError):
        text = subprocess.run(["/usr/sbin/sysctl", "-n", "vm.swapusage"], capture_output=True, text=True,
                              timeout=5, check=True).stdout
        swap = int(float(text.split("used =")[1].split("M")[0]) * 1024 ** 2)
    return {"data_free": read("/System/Volumes/Data"), "container_free": read("/"),
            "vm_used": read("/System/Volumes/VM", used=True), "swap_used": swap}


class Cleaner:
    def __init__(self, state_dir: str, *, home: Optional[str] = None, may_run: Callable[[], None] = lambda: None,
                 run: Callable = run_tool_process, exists: Callable = os.path.exists,
                 measure: Callable[[], dict] = checkpoint, audit: Optional[Callable] = None,
                 now: Callable[[], datetime] = datetime.now):
        self.home = os.path.realpath(home or os.path.expanduser("~"))
        self.dir = os.path.join(state_dir, "guardian")
        self.may_run, self.run, self.exists, self.measure, self.audit, self.now = may_run, run, exists, measure, audit, now

    def _env(self, tool: CacheTool) -> dict:
        return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin", "LANG": "en_US.UTF-8",
                "HOME": self.home, **dict(tool.env)}

    def estimate(self, tool: CacheTool) -> dict:
        """What a run would touch. Changes nothing. The size is the whole cache: an upper bound."""
        out = {"tool": tool.name, "status": "ready", "estimate_bytes": None, "program": None}
        program = next((p for p in tool.programs if self.exists(p)), None)
        if program is None:
            return {**out, "status": "not installed"}
        try:
            code, text = self.run([program, *tool.where], self._env(tool), 30.0, self.may_run)
        except (OSError, TimeoutError):
            return {**out, "status": "could not find its cache folder"}
        folder = text.strip().splitlines()[-1].strip() if code == 0 and text.strip() else ""
        if not safe_cache_dir(folder, self.home):
            return {**out, "status": "its cache folder is not where caches belong"}
        size = folder_bytes(folder)
        if size is None:
            return {**out, "status": "could not measure its cache"}
        return {**out, "program": program, "estimate_bytes": size}

    def dry_run(self) -> list:
        rows = []
        for tool in TOOLS:
            row = self.estimate(tool)
            row.pop("program")
            rows.append({**row, "on_by_default": tool.default_on})
        return rows

    def events(self) -> list:
        try:
            with open(os.path.join(self.dir, "events.json"), encoding="utf-8") as f:
                data = json.load(f)
            return [e for e in data if isinstance(e, dict)]
        except (OSError, ValueError, TypeError):
            return []

    def _record(self, event: dict) -> None:
        save_json(os.path.join(self.dir, "events.json"), (self.events() + [event])[-EVENTS_KEPT:])
        if self.audit:
            self.audit("guardian_clean", tool=event["tool"], ok=event["ok"], freed=event["freed"])

    def clean(self, enabled: Iterable[str], caps: Caps = Caps()) -> list:
        """Clean the enabled tools' caches within the caps. One run at a time."""
        enabled = set(enabled)
        ensure_private_dir(self.dir)
        results, ran, planned = [], 0, 0
        with open_private(os.path.join(self.dir, "lock"), "a") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return [{"tool": "", "status": "a cleanup is already running"}]
            for tool in TOOLS:
                if tool.name not in enabled:
                    continue
                self.may_run()
                found = self.estimate(tool)
                size = found["estimate_bytes"]
                if found["status"] != "ready":
                    results.append({"tool": tool.name, "status": found["status"]})
                    continue
                if ran >= caps.max_tools or planned + size > caps.max_bytes:
                    results.append({"tool": tool.name, "status": "over the limit for one run"})
                    continue
                ran, planned = ran + 1, planned + size
                before, ok, status = self.measure(), False, "failed"
                try:
                    code, _ = self.run([found["program"], *tool.clean], self._env(tool), TOOL_SECONDS, self.may_run)
                    ok, status = code == 0, "cleaned" if code == 0 else "failed"
                except (OSError, TimeoutError):
                    pass
                except BaseException:
                    status = "stopped"
                    raise
                finally:                          # a stopped run is recorded too
                    after = self.measure()
                    event = {"at": self.now().isoformat(timespec="seconds"), "tool": tool.name, "ok": ok,
                             "freed": freed_bytes(before.get("data_free"), after.get("data_free")),
                             "estimate": size, "before": before, "after": after}
                    self._record(event)
                results.append({"tool": tool.name, "status": status, "freed": event["freed"]})
        return results
