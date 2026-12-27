# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/analysis/duplicates.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Exact-duplicate groups (MFI 0.2).

Only a verified SHA-256 content hash (computed by the scanner from a descriptor pinned to the
inventoried inode, within hash_max_bytes and the scan time budget) establishes byte identity.
A matching name or size is never enough. Files that were not hashed (cloud placeholders, too
large, time limit, error) are never grouped as duplicates; same-size, same-type files where at
least one could not be hashed are reported separately as UNVERIFIED candidates.

No copy is declared canonical or unnecessary: every group says "canonical: NOT ESTABLISHED".
MFI 0.2.6: a file whose content was withheld, a placeholder, or a hash that is missing, partial or
inconsistent with the recorded size takes no part; identical bytes never prove the two files are
meant to be filed together or that one may be removed (a group is information, not advice).
"""
from __future__ import annotations

from typing import Iterable

VERIFIED = "VERIFIED_SHA256_IDENTICAL"
UNVERIFIED = "UNVERIFIED_NOT_HASHED"
CANONICAL_NOT_ESTABLISHED = "NOT ESTABLISHED"


NOTE = ("byte-identical copies; MFI does not choose which to keep and proposes no deletion, "
        "move or quarantine")


def _allowed(r: dict) -> bool:
    """Withheld content takes no part, whatever else is stored about the file."""
    return r.get("privacy_state") not in ("CONTENT_WITHHELD", "EXCLUDED") and r.get("content_mode") != "WITHHELD"


def _hashed(r: dict) -> bool:
    return (r.get("kind") == "file" and not r.get("is_placeholder") and r.get("hash_status") == "OK"
            and bool(r.get("sha256")) and _allowed(r))


def exact_groups(rows: Iterable[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if _hashed(r):
            groups.setdefault((r["sha256"], r.get("size_bytes")), []).append(r)
    out = []
    for (digest, size), members in groups.items():
        if len(members) < 2:
            continue
        out.append({"file_ids": sorted(m["id"] for m in members), "copies": len(members), "note": NOTE,
                    "empty_files": not size,
                    "file_types": sorted({(m.get("extension") or "").lower() or "(none)" for m in members}),
                    "size_bytes": size, "verification": VERIFIED, "sha256_prefix": digest[:12],
                    "canonical": CANONICAL_NOT_ESTABLISHED})
    out.sort(key=lambda g: (-g["copies"], -(g["size_bytes"] or 0), g["file_ids"]))
    for i, g in enumerate(out, 1):
        g["group"] = f"D{i:03d}"
    return out


def unverified_candidates(rows: Iterable[dict]) -> list[dict]:
    """Same size and type where at least one member could not be hashed: NOT duplicates, only
    candidates whose identity is unknown."""
    by: dict[tuple, list[dict]] = {}
    for r in rows:
        if r.get("kind") != "file" or not r.get("size_bytes") or not _allowed(r):
            continue
        by.setdefault((r.get("size_bytes"), (r.get("extension") or "").lower()), []).append(r)
    out = []
    for (size, ext), members in by.items():
        if len(members) > 1 and any(not _hashed(m) for m in members):
            out.append({"file_ids": sorted(m["id"] for m in members), "copies": len(members), "file_types": [ext],
                        "size_bytes": size, "verification": UNVERIFIED,
                        "hash_status": sorted({m.get("hash_status") or "NOT_HASHED" for m in members}),
                        "canonical": CANONICAL_NOT_ESTABLISHED})
    for i, g in enumerate(out, 1):
        g["group"] = f"U{i:03d}"
    return out
