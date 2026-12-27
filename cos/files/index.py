"""files.index: a bounded, read-only, hash-cached list of the files in approved folders.

The walk is the ported MFI scanner: it never follows links, never enters repositories or cloud
folders, never opens a placeholder, and stops at hard ceilings. Restricted names (student records,
credentials and so on) are only counted; credential and certificate paths also go to a protected
review list. No file is changed.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

from cos.files.classify import privacy
from cos.files.reader import paths, safety
from cos.files.reader.limits import PRIVACY_FILENAME, Limits, app_dir
from cos.files.reader.scanner import Scanner

SECRET_CATEGORIES = ("credentials", "private_certificates")
PROTECTED_CAP = 500


class IndexRefused(ValueError):
    pass


def policy_for(roots: list, files_dir: str) -> privacy.PrivacyPolicy:
    """The committed privacy rules plus the owner's additions. Content may be read only inside
    the approved roots."""
    policy = privacy.load_policy(Path(files_dir) / PRIVACY_FILENAME)
    return dataclasses.replace(policy, content_roots=list(roots))


def _load_cache(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path: str, value) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    # a new owner-only file with a random name, so nothing planted at a fixed name is followed
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(tmp, path)


def _sha256(meta) -> str:
    digest = hashlib.sha256()
    with safety.open_user_file_readonly(meta.path, expect=(meta.device, meta.inode)) as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_index(roots: list, *, limits: Limits = Limits(), files_dir: Optional[str] = None,
                beat: Callable[[], None] = lambda: None) -> dict:
    """`beat` is called once per file and may raise to stop the job."""
    if not roots:
        raise IndexRefused("no folder is approved")
    files_dir = files_dir or str(app_dir())
    policy = policy_for(roots, files_dir)
    try:
        # a folder listed by hand in the config is the owner's approval, Desktop-like ones included
        checked = [paths.validate_root(r, allow_broad=True, policy=policy) for r in roots]
    except paths.RootRefused as e:
        raise IndexRefused(str(e)) from None
    protected: list = []
    scanner = Scanner(paths.Allowlist(checked), limits, policy=policy, read_content=True)

    def restricted(path: str, category: str) -> None:
        if category in SECRET_CATEGORIES and len(protected) < PROTECTED_CAP:
            protected.append({"path": path, "why": category})

    scanner.on_restricted = restricted
    scanner.on_entry = beat                     # Stop and Pause apply during the walk too
    result = scanner.scan()
    cache_path = os.path.join(files_dir, "hash-cache.json")
    old, new, hashed, reused = _load_cache(cache_path), {}, 0, 0
    deadline = time.monotonic() + limits.max_scan_seconds
    reached = list(result.limits_reached)
    files = []
    for entry in result.entries:
        m = entry.meta
        if m.kind != "file" or m.is_placeholder or m.is_alias:
            continue
        beat()
        ident = [m.device, m.inode, m.size, m.mtime_ns, m.ctime_ns]
        cached = old.get(m.path)
        sha = ""
        if isinstance(cached, list) and cached[:5] == ident:
            sha, reused = cached[5], reused + 1
        elif m.size <= limits.hash_max_bytes and time.monotonic() < deadline:
            try:
                sha, hashed = _sha256(m), hashed + 1
            except (OSError, safety.ReadOnlyViolation, safety.PlaceholderRefused):
                sha = ""
        elif time.monotonic() >= deadline and "max_scan_seconds" not in reached:
            reached.append("max_scan_seconds")
        if sha:
            new[m.path] = ident + [sha]
        files.append({"root": entry.root, "path": m.path, "rel": entry.rel_path, "name": m.name,
                      "size": m.size, "sha256": sha, "meta": m})
    save_json(cache_path, new)
    counts: dict = {}
    for item in result.skipped:
        counts[item.reason] = counts.get(item.reason, 0) + 1
    return {"complete": not reached and not result.interrupted and not result.coverage_gaps,
            "limits_reached": reached, "files": files, "protected": protected, "skipped": counts,
            "hashed": hashed, "reused": reused, "policy": policy}
