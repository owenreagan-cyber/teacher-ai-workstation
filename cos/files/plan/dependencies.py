# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/planning/dependencies.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Dependency checks for filing plans (MFI 0.2.5). Metadata only: lstat of a file's own folder
chain, path patterns, and the in-memory relationship / text records MFI already holds. No file is
opened here and nothing is written.

Each check returns findings; an exception inside a check is itself a finding
("dependency analysis incomplete"), because an UNCERTAIN dependency analysis must make an
operation unsafe, never safe.
"""
from __future__ import annotations

import os
import re
import stat
import unicodedata
from typing import Iterable, Optional

from cos.files.classify.naming import is_application_managed
from cos.files.drive import inside

# Folder names whose contents software expects to find where they are
APP_RESOURCE_PARTS = frozenset({"node_modules", ".git", ".svn", ".hg", "__pycache__", "site-packages", ".venv", "venv",
                                "library", "application support", "containers", "group containers", "caches"})
PACKAGE_SUFFIXES = (".app", ".bundle", ".framework", ".plugin", ".kext", ".pkg", ".photoslibrary", ".musiclibrary",
                    ".tvlibrary", ".pages", ".key", ".numbers", ".rtfd", ".xcodeproj", ".xcworkspace", ".lproj",
                    ".sparsebundle", ".band", ".logicx", ".fcpbundle", ".imovielibrary")
CLOUD_MARKERS = ("/library/mobile documents/", "/library/cloudstorage/", "/dropbox/", "/google drive/",
                 "/onedrive", "/box sync/", "/icloud drive/")
REPO_MARKERS = (".git", ".hg", ".svn")
MAX_PARENT_LEVELS = 25

DEP_REPOSITORY = "INSIDE_REPOSITORY"
DEP_APP_RESOURCE = "APPLICATION_RESOURCE_FOLDER"
DEP_PACKAGE = "INSIDE_PACKAGE"
DEP_SYMLINK = "SYMLINK_IN_PATH"
DEP_APP_MANAGED = "APPLICATION_MANAGED_NAME"
DEP_REFERENCED = "REFERENCED_BY_NAME"
DEP_FAMILY_SPLIT = "FAMILY_WOULD_BE_SPLIT"
DEP_DUPLICATE = "DUPLICATE_OR_VERSION_UNRESOLVED"
DEP_LINKED_UNPLACED = "LINKED_RESOURCE_NOT_MOVING_WITH_IT"       # 0.2.6
DEP_CLOUD = "CLOUD_SYNCHRONISED"
DEP_UNCERTAIN = "DEPENDENCY_ANALYSIS_INCOMPLETE"
DEP_BACKUP = "BACKUP_NOT_VERIFIED"

DESCRIPTIONS = {
    DEP_REPOSITORY: "inside a version-control repository: moving it changes the repository",
    DEP_APP_RESOURCE: "inside a folder that applications or tools manage",
    DEP_PACKAGE: "inside a package (an app, library or document bundle): its parts must stay together",
    DEP_SYMLINK: "a symbolic link is part of its path or the item is a link: moving it may break the link",
    DEP_APP_MANAGED: "its name may be referenced by software",
    DEP_REFERENCED: "another document mentions it by file name: moving or renaming it may break that reference",
    DEP_FAMILY_SPLIT: "related documents (a linked pair or a unit family) would end up in different folders",
    DEP_LINKED_UNPLACED: ("it is linked to another resource (answer key, presentation, study guide or "
                          "student/teacher version) that has no grounded destination: moving it alone would "
                          "separate them"),
    DEP_DUPLICATE: "it has an exact, near-duplicate or revision relationship that is not resolved yet",
    DEP_CLOUD: "in a cloud-synchronised folder: a move could start a sync or affect other devices",
    DEP_UNCERTAIN: "the dependency analysis could not be completed: treated as unsafe",
    DEP_BACKUP: "no verified backup exists for it: any future operation would be refused",
}


# 0.2.6: names that software or the operating system create and expect to find where they are.
_LOCK_PREFIXES = ("~$", ".~lock.", ".#")
_OS_METADATA = frozenset({".ds_store", ".localized", ".apdisk", ".volumeicon.icns", ".fseventsd", ".trashes",
                          ".spotlight-v100", ".documentrevisions-v100", ".temporaryitems", ".com.apple.timemachine.donotpresent",
                          "icon\r", "thumbs.db", "desktop.ini"})


def app_managed_reason(name: str) -> Optional[str]:
    """Why a file name belongs to software or the operating system, or None. Wider than
    naming.is_application_managed: also editor lock files ("~$Plans.docx"), sync/OS metadata
    (".DS_Store") and hidden files. Such a name is never renamed, and moving the file may break
    the application that created it."""
    base = os.path.basename(name or "")
    low = base.casefold()
    if is_application_managed(base):
        return "a name or file type that software may reference"
    if low.startswith(_LOCK_PREFIXES):
        return "an editor lock or temporary file: its application deletes it on close"
    if low in _OS_METADATA:
        return "operating-system metadata"
    if base.startswith("."):
        return "a hidden file (usually application or system state)"
    return None


def _norm(p: str) -> str:
    return unicodedata.normalize("NFC", p).casefold()


def path_findings(path: str, root: Optional[str], *, is_symlink: bool = False, lstat=os.lstat,
                  drive_root: str = "") -> list[str]:
    """Checks on a file's own path and folder chain (lstat only, at most MAX_PARENT_LEVELS levels,
    stopping above the scan root's own parent)."""
    out: list[str] = []
    low = _norm(path)
    parts = [x for x in low.split("/") if x]
    if is_symlink:
        out.append(DEP_SYMLINK)
    # drive_root is the owner's configured personal Drive (cos.files.drive); every other cloud folder counts
    if any(m in low for m in CLOUD_MARKERS) and not inside(path, drive_root):
        out.append(DEP_CLOUD)
    if any(p in APP_RESOURCE_PARTS for p in parts[:-1]):
        out.append(DEP_APP_RESOURCE)
    if any(p.endswith(PACKAGE_SUFFIXES) for p in parts[:-1]):
        out.append(DEP_PACKAGE)
    if app_managed_reason(os.path.basename(path)):
        out.append(DEP_APP_MANAGED)
    try:
        d = os.path.dirname(path)
        stop = os.path.dirname(root.rstrip("/")) if root else "/"
        for _ in range(MAX_PARENT_LEVELS):
            if not d or d == "/":
                break
            st = lstat(d)
            if stat.S_ISLNK(st.st_mode) and DEP_SYMLINK not in out:
                out.append(DEP_SYMLINK)
            for m in REPO_MARKERS:
                try:
                    lstat(os.path.join(d, m))
                    if DEP_REPOSITORY not in out:
                        out.append(DEP_REPOSITORY)
                except FileNotFoundError:
                    pass
            if d == stop:
                break
            d = os.path.dirname(d)
    except OSError:
        out.append(DEP_UNCERTAIN)
    return out


_WORD = re.compile(r"[a-z0-9]+")


def referenced_by_name(rows: Iterable[dict], min_chars: int = 8) -> dict[int, list[int]]:
    """{file id: ids of OTHER files whose attached text names it}. A file is 'named' when its
    complete file name (with extension) or its distinctive stem (at least min_chars characters,
    two or more words) appears in another document's text. Text is the in-memory '_text' that only
    content-authorized rows carry."""
    rows = list(rows)
    texts = {r["id"]: " " + " ".join(_WORD.findall((r.get("_text") or "").lower())) + " "
             for r in rows if r.get("_text")}
    out: dict[int, list[int]] = {}
    if not texts:
        return out
    for r in rows:
        name = (r.get("original_filename") or "").lower()
        stem = name.rsplit(".", 1)[0]
        words = _WORD.findall(stem)
        needles = []
        if len(stem) >= min_chars and len(words) >= 2:
            needles.append(" " + " ".join(words) + " ")
        full = _WORD.findall(name)
        if len(full) >= 2:
            needles.append(" " + " ".join(full) + " ")
        if not needles:
            continue
        hits = [oid for oid, t in texts.items() if oid != r["id"] and any(n in t for n in needles)]
        if hits:
            out[r["id"]] = sorted(hits)
    return out
