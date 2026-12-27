# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/inventory/paths.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Scan-root allowlisting.

Rules (MFI 0.1.1, extended in 0.2):
  * roots must be supplied explicitly and must be existing, real directories;
  * the filesystem root, the home directory itself, system locations, ~/Library
    and every cloud-sync root are refused outright — including folders that macOS
    synchronises through File Provider (e.g. iCloud "Desktop & Documents"), detected from
    extended-attribute names on the root and every ancestor (MFI 0.2);
  * a root inside a Git working tree is refused unless allow_repository is given;
  * the top level of Desktop, Downloads and Documents needs --allow-broad-root,
    so they are never scanned by accident;
  * containment is checked on the real path of the parent directory plus the
    entry name, so a symlink can never smuggle the scan outside a root.
"""
from __future__ import annotations

import os
import unicodedata
from pathlib import Path


class RootRefused(ValueError):
    pass


HOME = Path.home()

_SYSTEM_PREFIXES = ("/System", "/Library", "/usr", "/bin", "/sbin", "/private", "/etc",
                    "/var", "/Applications", "/opt", "/cores", "/dev", "/Volumes/Recovery")

# Cloud-sync roots: no cloud access in 0.1 (Google Drive, iCloud Drive, OneDrive, Dropbox, ...).
CLOUD_ROOTS = (
    HOME / "Library" / "CloudStorage",
    HOME / "Library" / "Mobile Documents",
    HOME / "Google Drive",
    HOME / "Dropbox",
)

BROAD_ROOTS = (HOME / "Desktop", HOME / "Downloads", HOME / "Documents")


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _within(child: str, parent: str) -> bool:
    c, p = child.casefold(), parent.rstrip("/").casefold()
    return c == p or c.startswith(p + "/")


def validate_root(raw: str, *, allow_broad: bool = False, extra_tmp_ok: tuple[str, ...] = (),
                  policy=None, allow_repository: bool = False) -> Path:
    """Return the resolved root or raise RootRefused with a reason.

    With a privacy policy, a root that lies inside an exclusion path, or whose path contains a
    restricted directory name (e.g. a student-records folder), is refused before any listing.
    """
    if not raw or not raw.strip():
        raise RootRefused("empty root")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    if not os.path.lexists(p):
        raise RootRefused(f"root does not exist: {p}")
    if os.path.islink(p):
        raise RootRefused("root is a symlink; pass the real directory")
    real = Path(os.path.realpath(p))
    if not real.is_dir():
        raise RootRefused("root is not a directory")
    r = nfc(str(real))
    home = nfc(os.path.realpath(HOME))

    if r == "/":
        raise RootRefused("refusing to scan the filesystem root")
    if r.casefold() == home.casefold():
        raise RootRefused("refusing unrestricted home-directory traversal; choose a specific folder")
    if _within(home, r):
        raise RootRefused("root contains the home directory")
    for cloud in CLOUD_ROOTS:
        c = nfc(os.path.realpath(cloud))
        if _within(r, c) or _within(c, r):
            raise RootRefused("cloud-sync locations are out of scope in MFI 0.1 (no cloud access)")
    from cos.files.reader import locations
    try:
        synced = locations.cloud_sync_ancestor(str(real))
    except locations.LocationCheckUnavailable as e:
        raise RootRefused(f"cannot verify that the root is not cloud-synchronised ({e}); refused") from None
    if synced:
        raise RootRefused("root is inside a cloud-synchronised folder (File Provider, e.g. iCloud Desktop & "
                          "Documents); cloud content is out of scope")
    if not allow_repository and locations.repository_ancestor(str(real)):
        raise RootRefused("root is inside a Git working tree (development repository); pass --allow-repository "
                          "only if the owner approves")
    if _within(r, nfc(os.path.realpath(HOME / "Library"))):
        raise RootRefused("~/Library is application state, not user documents")
    is_tmp = any(_within(r, nfc(os.path.realpath(t))) for t in ("/tmp", "/private/tmp", "/private/var/folders", *extra_tmp_ok))
    if not is_tmp:
        for sp in _SYSTEM_PREFIXES:
            if _within(r, sp):
                raise RootRefused(f"system location refused: {sp}")
    for broad in BROAD_ROOTS:
        if r.casefold() == nfc(os.path.realpath(broad)).casefold() and not allow_broad:
            raise RootRefused(f"{broad.name} top level needs --allow-broad-root (explicit owner approval)")
    from cos.files.reader.limits import app_dir
    state = nfc(os.path.realpath(app_dir()))
    if _within(r, state) or _within(state, r):
        raise RootRefused("root overlaps MFI's own application-state directory")
    if policy is not None:
        cat = policy.check_root(str(real))
        if cat:
            # The category is reported; the restricted path itself is not echoed back.
            raise RootRefused(f"root is restricted by the privacy policy ({cat}); it will not be traversed")
    return real


class Allowlist:
    """Containment test for entries found during a scan."""

    def __init__(self, roots: list[Path]):
        if not roots:
            raise RootRefused("at least one --root is required")
        self.roots = [nfc(str(r)) for r in roots]

    def contains(self, path: str) -> bool:
        """True if path (whose final component is NOT resolved) lies inside a root."""
        parent, name = os.path.split(os.path.abspath(path))
        real_parent = nfc(os.path.realpath(parent))
        candidate = nfc(os.path.join(real_parent, name))
        return any(_within(candidate, root) for root in self.roots)

    def root_for(self, path: str) -> str | None:
        parent, name = os.path.split(os.path.abspath(path))
        candidate = nfc(os.path.join(os.path.realpath(parent), name))
        hits = [r for r in self.roots if _within(candidate, r)]
        return max(hits, key=len) if hits else None
