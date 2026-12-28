"""Turn the owner's layout into one approval batch at a time: new folders first, then tidy names and moves.

The layout is <state>/files/layout.json, written by the owner. Nothing here writes it. Only files lying
directly in a `sort_from` folder, or directly in one of the layout's own folders, are looked at: nothing
is walked, so projects and folders Owen made stay as they are. No file is opened.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata

from cos.files import drive as D
from cos.files import engine as E
from cos.files import journal as J
from cos.files.guard import Guard
from cos.files.plan import dependencies

BATCH = 20
MAX_LOOKED_AT = 2000
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class LayoutError(Exception):
    pass


def _folder(value, *, dot: bool = False) -> str:
    if dot and value == ".":
        return "."
    if not (isinstance(value, str) and value and all(_PART.fullmatch(p) for p in value.split("/"))):
        raise LayoutError(f"not a plain folder name: {str(value)[:80]!r}")
    return value


def load(files_dir: str):
    """The layout, or None when there is none. A layout that cannot be read is an error, not "none"."""
    path = os.path.join(files_dir, "layout.json")
    if not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        root, folders = data["root"], data["folders"]
        if not (isinstance(root, str) and os.path.isabs(root) and os.path.normpath(root) == root):
            raise LayoutError("root must be an absolute path")
        by_ext: dict = {}
        for name, extensions in folders.items():
            _folder(name)
            for ext in extensions:
                if by_ext.setdefault(str(ext).lower().lstrip("."), name) != name:
                    raise LayoutError(f"the extension {ext!r} is listed for two folders")
        sources = [_folder(s, dot=True) for s in data.get("sort_from", ["."])]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LayoutError(f"layout.json cannot be read: {type(exc).__name__}") from None
    return {"root": root, "folders": list(folders), "by_ext": by_ext, "sort_from": sources}


def clean_name(name: str) -> str:
    """Plain ASCII, no spaces or odd characters, dates as YYYY-MM-DD, versions as _v2. Nothing is invented:
    a name with nothing left to keep is returned unchanged."""
    stem, ext = os.path.splitext(name)
    text = unicodedata.normalize("NFKD", stem)
    text = "".join(c for c in text if not unicodedata.combining(c))
    if any(c.isalnum() and not c.isascii() for c in text):
        return name                                   # another script: dropping it would lose the meaning
    text = re.sub(r"(?<!\d)(20\d\d)[._ ](0[1-9]|1[0-2])[._ ](0[1-9]|[12]\d|3[01])(?!\d)", r"\1-\2-\3", text)
    text = re.sub(r"\s*\((\d{1,2})\)\s*$", r"_copy\1", text)
    text = re.sub(r"(?i)(?<![A-Za-z])(?:version|ver|v)[ ._-]?(\d{1,3})(?![A-Za-z0-9])", r"_v\1", text)
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text)
    text = re.sub(r"[-_.]*_[-_.]*", "_", text)
    text = re.sub(r"-{2,}", "-", text).strip("-_.")
    return text + ext.lower() if text else name


def _files(folder: str):
    try:
        with os.scandir(folder) as entries:
            found = sorted((e for e in entries), key=lambda e: e.name)
    except OSError:
        return
    for entry in found:
        if entry.is_file(follow_symlinks=False):
            yield entry.path, entry.name


def next_batch(engine: E.Engine, layout: dict) -> tuple[str, list[dict], dict]:
    """(kind, requests, counts). At most 20 requests, every one allowed as things stand now."""
    root = layout["root"]
    if root not in engine._roots():
        raise LayoutError("the layout's root is not one of the approved folders")
    drive = engine.drive_root()
    guard = Guard(engine.cfg.guard)

    wanted = {os.path.join(root, *name.split("/")[:n]) for name in layout["folders"]
              for n in range(1, len(name.split("/")) + 1)}
    missing = sorted((p for p in wanted if not os.path.lexists(p)), key=lambda p: (p.count(os.sep), p))
    held = 0
    folders, planned = [], set()
    for path in missing:
        if len(folders) == BATCH:
            break
        if engine._folder_refusals(guard, path, planned | {path}):
            held += 1
            continue
        planned.add(path)
        folders.append({"dst": path, "reason": "part of your folder layout"})
    if folders:
        return "make_folder", folders, {"held": held, "more": len(missing) - len(folders) - held > 0}

    looked, taken, chosen, more = set(), set(), {"rename": [], "move": []}, False
    sources = [root if s == "." else os.path.join(root, *s.split("/")) for s in layout["sort_from"]]
    for folder in [*sources, *(os.path.join(root, *n.split("/")) for n in layout["folders"])]:
        if folder in looked or os.path.realpath(folder) != folder:
            continue
        looked.add(folder)
        for src, name in _files(folder):
            if len(taken) + held >= MAX_LOOKED_AT:
                more = True
                break
            target = layout["by_ext"].get(os.path.splitext(name)[1].lower().lstrip(".")) if folder in sources else None
            new = clean_name(name)
            dst = os.path.join(root, *target.split("/"), new) if target else os.path.join(folder, new)
            if J.fold(src) == J.fold(dst):
                continue                          # already where and how it should be
            kind = "rename" if os.path.dirname(dst) == folder else "move"
            if (J.fold(dst) in taken or D.cloud_only(src)
                    or dependencies.path_findings(src, root, drive_root=drive)
                    or engine.preview(guard, kind, src, dst)[0] != E.ALLOW):
                held += 1
                continue
            taken.add(J.fold(dst))
            chosen[kind].append({"src": src, "dst": dst, "reason": "your folder layout",
                                 "evidence": "file type and name" if kind == "move" else "name rules"})
    kind = "rename" if chosen["rename"] else "move"
    total = len(chosen["rename"]) + len(chosen["move"])
    requests = chosen[kind][:BATCH]
    return kind, requests, {"held": held, "more": more or total > len(requests)}
