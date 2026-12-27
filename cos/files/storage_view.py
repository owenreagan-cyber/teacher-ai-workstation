"""Numbers for the Storage screen: disk readings over time, the folders that grew, and nothing else.

A measurement reads sizes only, never file contents. Disk, swap and memory are read together at
each checkpoint so two readings compare like with like. A walk that hits a ceiling or cannot read
something is reported as "could not verify" and its folder sizes are not kept.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Callable, Optional

from cos.files.index import IndexRefused, policy_for, save_json
from cos.files.reader import paths
from cos.files.reader.limits import Limits
from cos.files.reader.scanner import Scanner
from cos.tools import ToolContext, run_cmd
from cos.tools.storage import measure as read_disk
from cos.tools.storage import parse_data_volume

HISTORY_CAP = 200
FOLDER_DEPTH = 2
TOP = 5
VM_VOLUME = "/System/Volumes/VM"
LIMITS = Limits(max_files=10_000, max_entries_visited=100_000, max_scan_seconds=60)


def disk_reading(run: Callable = run_cmd) -> dict:
    out = read_disk(ToolContext(config=None, run=run), {})
    try:
        vm = parse_data_volume(run(["/bin/df", "-k", VM_VOLUME], timeout=5).stdout)
        out["vm_used_gb"] = vm.get("disk_used_gb")
    except Exception:  # noqa: BLE001 - a missing VM figure must not lose the rest
        out["vm_used_gb"] = None
    return out


def folder_sizes(roots: list, files_dir: str, *, limits: Limits = LIMITS,
                 beat: Callable[[], None] = lambda: None) -> tuple[dict, bool]:
    """({folder: bytes}, complete). Each file counts toward its folders, two levels deep."""
    policy = policy_for(roots, files_dir)
    try:
        checked = [paths.validate_root(r, allow_broad=True, policy=policy) for r in roots]
    except paths.RootRefused as exc:
        raise IndexRefused(str(exc)) from None
    scanner = Scanner(paths.Allowlist(checked), limits, policy=policy, read_content=False)
    scanner.on_entry = beat
    result = scanner.scan()
    sizes: dict = {}
    for entry in result.entries:
        beat()
        if entry.meta.kind != "file" or entry.meta.is_placeholder:
            continue
        parts = entry.rel_path.split("/")[:-1][:FOLDER_DEPTH]
        for depth in range(len(parts) + 1):
            folder = os.path.join(entry.root, *parts[:depth])
            sizes[folder] = sizes.get(folder, 0) + entry.meta.size
    # the scanner's own definition: a full list of skip notes is not a cut-short walk
    complete = result.completeness == "COMPLETE"
    return sizes, complete


def history(files_dir: str) -> list:
    try:
        with open(os.path.join(files_dir, "storage-history.json"), encoding="utf-8") as f:
            data = json.load(f)
        return [s for s in data if isinstance(s, dict) and isinstance(s.get("at"), str)]
    except (OSError, ValueError, TypeError):
        return []


def growth(samples: list) -> list:
    """The folders that grew most between the oldest and newest complete folder measurements."""
    sized = [s for s in samples if isinstance(s.get("folders"), dict)]
    if len(sized) < 2:
        return []
    old, new = sized[0]["folders"], sized[-1]["folders"]
    grown = [{"folder": folder, "grew_bytes": size - old.get(folder, 0), "size_bytes": size,
              "since": sized[0]["at"]} for folder, size in new.items() if size > old.get(folder, 0)]
    return sorted(grown, key=lambda g: -g["grew_bytes"])[:TOP]


def measure(roots: list, files_dir: str, *, run: Callable = run_cmd, limits: Limits = LIMITS,
            now: Optional[datetime] = None, beat: Callable[[], None] = lambda: None) -> dict:
    reading = disk_reading(run)
    sample = {"at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
              **{k: reading.get(k) for k in ("level", "disk_total_gb", "disk_free_gb", "disk_free_pct",
                                             "vm_used_gb", "swap_used_gb", "memory_free_pct")}}
    problem = "" if reading.get("disk_free_gb") is not None else "could not verify the disk reading"
    if roots:
        try:
            sizes, complete = folder_sizes(roots, files_dir, limits=limits, beat=beat)
            if complete:
                sample["folders"] = sizes
            else:
                problem = problem or "could not verify folder sizes: the walk was cut short"
        except IndexRefused as exc:
            problem = problem or f"could not verify folder sizes: {exc}"
    save_json(os.path.join(files_dir, "storage-history.json"), (history(files_dir) + [sample])[-HISTORY_CAP:])
    return {"sample": sample, "problem": problem}


def summary(files_dir: str) -> dict:
    samples = history(files_dir)
    trend = [{k: v for k, v in s.items() if k != "folders"} for s in samples[-60:]]
    return {"trend": trend, "growth": growth(samples)}
