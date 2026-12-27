# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/planning/collisions.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Destination-collision detection for filing plans and the synthetic simulator (MFI 0.2.6).

Two names collide when a case-insensitive, Unicode-normalisation-insensitive volume (APFS, as
macOS ships it) would treat them as the SAME directory entry:

    "Math 5 - Worksheet.pdf"   vs  "MATH 5 - worksheet.PDF"          letter case
    "Caf\u00e9 notes.pdf" (NFC)    vs  "Cafe\u0301 notes.pdf" (NFD)           canonical equivalence
    "Math\u200b 5.pdf"             vs  "Math 5.pdf"                       invisible format characters

Detection is deliberately a little MORE eager than the file system (full case folding makes "\u00df"
and "ss" collide), because a missed collision could overwrite a file and a false one only asks a
person to look. Pure functions on strings: no file is opened, listed or touched.
"""
from __future__ import annotations

import unicodedata
from typing import Iterable, Optional

IDENTICAL = "identical name"
NORMALISATION = "differs only by Unicode normalisation (NFC/NFD)"
CASE = "differs only by letter case"
FOLDED = "differs only by case, Unicode normalisation or invisible characters"
KIND_PROPOSAL = "proposal"           # another document is proposed for the same folder and name
KIND_EXISTING = "existing_file"      # another scanned file already has that folder and name


def fold(text: str) -> str:
    """Canonical caseless form (Unicode canonical caseless matching, invisible characters dropped)."""
    nfd = unicodedata.normalize("NFD", text or "")
    nfd = "".join(ch for ch in nfd if unicodedata.category(ch) != "Cf")
    return unicodedata.normalize("NFD", nfd.casefold())


def key(folder: Optional[str], name: Optional[str]) -> Optional[str]:
    """Collision key of a folder + file name, or None when either is missing (nothing proposed)."""
    if not folder or not name:
        return None
    parts = [p for p in f"{folder}/{name}".split("/") if p]
    return "/".join(fold(p).rstrip(" .") for p in parts)


def folder_key(folder: Optional[str]) -> Optional[str]:
    if not folder:
        return None
    return "/".join(fold(p).rstrip(" .") for p in folder.split("/") if p)


def path_key(path: str) -> str:
    """Collision key of a single relative path ("folder/sub/name.ext")."""
    return "/".join(fold(p).rstrip(" .") for p in (path or "").split("/") if p)


def how(a: str, b: str) -> str:
    """Why two different-looking strings collide (a human-readable reason)."""
    if a == b:
        return IDENTICAL
    na, nb = unicodedata.normalize("NFC", a), unicodedata.normalize("NFC", b)
    if na == nb:
        return NORMALISATION
    if na.casefold() == nb.casefold():
        return CASE
    return FOLDED


def find(proposals: dict, existing: Optional[dict] = None) -> dict:
    """proposals: {id: (folder, name)} of the proposed destinations; existing: {id: (folder, name)} of
    where every scanned file is NOW. Returns {id: [{"other", "kind", "how"}]} for each proposal that
    collides with another proposal or with ANOTHER file's current location (a file never collides with
    itself: a case-only rename of one file is not a collision, though it needs care on APFS)."""
    by_key: dict[str, list[int]] = {}
    for fid, (folder, name) in proposals.items():
        k = key(folder, name)
        if k:
            by_key.setdefault(k, []).append(fid)
    now: dict[str, list[int]] = {}
    for fid, (folder, name) in (existing or {}).items():
        k = key(folder, name)
        if k:
            now.setdefault(k, []).append(fid)
    out: dict[int, list[dict]] = {}
    for fid, (folder, name) in proposals.items():
        k = key(folder, name)
        if not k:
            continue
        mine = f"{folder}/{name}"
        for other in by_key.get(k, []):
            if other != fid:
                of, on = proposals[other]
                out.setdefault(fid, []).append({"other": other, "kind": KIND_PROPOSAL, "how": how(mine, f"{of}/{on}")})
        for other in now.get(k, []):
            if other != fid and not any(c["other"] == other and c["kind"] == KIND_PROPOSAL for c in out.get(fid, [])):
                of, on = existing[other]
                out.setdefault(fid, []).append({"other": other, "kind": KIND_EXISTING, "how": how(mine, f"{of}/{on}")})
    return out


def clashes(names: Iterable[str]) -> list[list[str]]:
    """Groups of 2+ names in ONE folder that a case/normalisation-insensitive volume would merge."""
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(fold(n).rstrip(" ."), []).append(n)
    return [sorted(g) for g in groups.values() if len(g) > 1]
