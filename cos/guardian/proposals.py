"""What the Guardian would ask Owen to set aside: stale Downloads and files not used for a long time.

Read-only. Every proposal is a quarantine request that goes to the approval card; nothing here moves.
The Trash and Xcode build folders are measured only: the file engine cannot yet act on them.
"""
from __future__ import annotations

import os
import stat
import subprocess
import time
from typing import Callable, Optional

from cos.tools import run_cmd

DOWNLOAD_AGE_DAYS = 30
UNUSED_DAYS = 365
MAX_CANDIDATES = 2000
MAX_ENTRIES = 100_000
MAX_SECONDS = 60.0
PARTIAL = (".crdownload", ".part", ".partial", ".download")
SCHOOL_WORDS = ("school", "thales", "class", "grade", "student", "lesson", "iep")
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "Library", "99 - Potential Deletion Review"}
SKIP_SUFFIXES = (".app", ".photoslibrary", ".musiclibrary", ".tvlibrary", ".bundle")
SF_DATALESS = 0x40000000


def _request(path: str, size: int, reason: str, evidence: str) -> dict:
    return {"src": path, "size": size, "reason": reason, "evidence": evidence,
            # held 90 days instead of 14; guessing "school" too often only keeps a file longer
            "school": any(w in path.lower() for w in SCHOOL_WORDS)}


def _regular(path: str) -> Optional[os.stat_result]:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    # not a link, and not a cloud-only file whose content is elsewhere
    return st if stat.S_ISREG(st.st_mode) and not getattr(st, "st_flags", 0) & SF_DATALESS else None


def downloads(folder: str, now: float) -> list[dict]:
    """Files directly in Downloads that arrived and were last changed over a month ago."""
    out = []
    try:
        names = sorted(os.listdir(folder))[:MAX_ENTRIES]
    except OSError:
        return []
    for name in names:
        if name.startswith(".") or name.lower().endswith(PARTIAL):
            continue
        path = os.path.join(folder, name)
        st = _regular(path)
        # ctime moves when a file arrives, even if it kept an old modification date
        if st and now - max(st.st_mtime, st.st_ctime) > DOWNLOAD_AGE_DAYS * 86400:
            out.append(_request(path, st.st_size, "In Downloads for over a month",
                                f"last changed {time.strftime('%Y-%m-%d', time.localtime(st.st_mtime))}"))
    return out


def spotlight_last_used(paths: list[str], run: Callable = run_cmd) -> dict[str, Optional[float]]:
    """Spotlight's last-used time per path; None where it has none or cannot be asked."""
    out: dict[str, Optional[float]] = {p: None for p in paths}
    for start in range(0, len(paths), 100):
        chunk = paths[start:start + 100]
        try:
            result = run(["/usr/bin/mdls", "-raw", "-name", "kMDItemLastUsedDate", *chunk], timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        values = result.stdout.split("\0")
        if result.returncode != 0 or len(values) != len(chunk):
            continue
        for path, value in zip(chunk, values):
            try:
                out[path] = time.mktime(time.strptime(value[:19], "%Y-%m-%d %H:%M:%S")) - time.timezone
            except ValueError:
                pass
    return out


def old_files(roots: list, now: float, last_used: Callable = spotlight_last_used,
              skip: tuple = ()) -> tuple[list[dict], dict]:
    """(proposals, notes). A file with no last-used date is counted as unknown, never proposed."""
    found, seen, deadline, complete = [], 0, time.monotonic() + MAX_SECONDS, True
    stack = [r for r in roots if r not in skip]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            complete = False
            continue
        for entry in entries:
            seen += 1
            if seen > MAX_ENTRIES or time.monotonic() > deadline:
                complete, stack = False, []
                break
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in SKIP_DIRS and not entry.name.lower().endswith(SKIP_SUFFIXES) \
                        and entry.path not in skip and not os.path.lexists(os.path.join(entry.path, ".git")):
                    stack.append(entry.path)
                continue
            st = _regular(entry.path)
            if st and now - st.st_mtime > UNUSED_DAYS * 86400:
                found.append((st.st_size, entry.path))
    found.sort(reverse=True)
    found = found[:MAX_CANDIDATES]
    used = last_used([p for _, p in found])
    requests = [_request(p, size, "Not opened for over a year",
                         f"last used {time.strftime('%Y-%m-%d', time.localtime(used[p]))}")
                for size, p in found if used.get(p) is not None and now - used[p] > UNUSED_DAYS * 86400]
    return requests, {"complete": complete, "unknown_last_used": sum(1 for _, p in found if used.get(p) is None)}


def fit(requests: list[dict], max_items: int, max_bytes: int) -> list[dict]:
    """The largest files that fit in one batch."""
    out, total = [], 0
    for r in sorted(requests, key=lambda r: -r["size"]):
        if len(out) < max_items and total + r["size"] <= max_bytes:
            out.append(r)
            total += r["size"]
    return out
