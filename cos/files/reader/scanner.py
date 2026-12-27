# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/inventory/scanner.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Bounded, read-only inventory walk.

* Only explicitly allowlisted roots (see paths.validate_root).
* The privacy policy is applied to every entry's NAME before anything about it is recorded:
  restricted directories are never listed, restricted files never indexed; only aggregate
  counts per category are kept (see mfi.privacy).
* Never follows symlinks; records them as symlinks.
* macOS packages (.app, .pages, .photoslibrary, ...) are recorded as one item, not entered.
* Special objects (FIFOs, sockets, devices) are recorded and never opened.
* Dataless cloud files and legacy .icloud stubs are recorded as placeholders and never opened.
* SHA-256 hashing (MFI 0.2.2) is OFF unless requested (hash_files=True, CLI --hash) and then
  only for regular files under a folder the owner approved for content (see _hash_gate).
* A sub-folder that macOS synchronises through File Provider (extended-attribute marker), or
  that is a Git working tree (holds .git), is recorded as skipped and never entered (MFI 0.2).
* Directories are opened with O_DIRECTORY | O_NOFOLLOW and must still be the inode seen when
  they were discovered, so a directory swapped for a symlink mid-scan is not entered.
* Independent ceilings (mfi.config.Limits): recorded files, depth, entries examined (excluded
  ones included), directories listed, entries read from any one directory (the listing is
  read lazily and never materialised beyond the ceiling), stored skip records, and a
  wall-clock budget. Hitting a coverage limit marks the scan PARTIAL; an interruption marks
  it INTERRUPTED. A partial scan is never reported as complete.

Ordering trade-off: each directory listing is read up to max_entries_per_directory and then
sorted by name, so results are deterministic for directories under the ceiling. For a
directory over the ceiling, WHICH entries are examined depends on the filesystem's listing
order; the scan is marked PARTIAL with limit max_entries_per_directory.
"""
from __future__ import annotations

import dataclasses
import hashlib
import itertools
import os
import stat
import time
from typing import Callable, Iterator, Optional

from cos.files.reader.limits import Limits
from cos.files.reader import locations
from cos.files.reader import metadata as md
from cos.files.reader.paths import Allowlist, nfc
from cos.files.classify.privacy import STAGE_PRESCAN_DIRECTORY, STAGE_PRESCAN_FILE, PrivacyPolicy
from cos.files.reader.safety import PlaceholderRefused, ReadOnlyViolation, open_user_file_readonly

EXCLUDED_DIR_NAMES = frozenset({".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
                                ".Trash", ".Trashes", ".fseventsd", ".Spotlight-V100", ".DocumentRevisions-V100"})
NOISE_FILE_NAMES = frozenset({".DS_Store", ".localized", "Icon\r", ".com.apple.timemachine.donotpresent"})

# skip reasons
SKIP_EXCLUDED_DIR = "EXCLUDED_DIRECTORY"
SKIP_NOISE = "SYSTEM_METADATA_FILE"
SKIP_DEPTH = "MAX_DEPTH_REACHED"
SKIP_LIMIT = "MAX_FILES_REACHED"
SKIP_UNREADABLE = "UNREADABLE"
SKIP_OUTSIDE = "OUTSIDE_ALLOWLIST"
SKIP_PACKAGE_CONTENTS = "PACKAGE_NOT_DESCENDED"
SKIP_SYMLINK = "SYMLINK_NOT_FOLLOWED"
SKIP_SPECIAL = "SPECIAL_FILESYSTEM_OBJECT"
SKIP_PLACEHOLDER = "CLOUD_PLACEHOLDER_NOT_HYDRATED"
SKIP_CHANGED = "CHANGED_DURING_SCAN"
SKIP_DIR_TRUNCATED = "DIRECTORY_LISTING_TRUNCATED"
SKIP_CLOUD_SYNC = "CLOUD_SYNC_FOLDER_NOT_ENTERED"
SKIP_REPOSITORY = "DEVELOPMENT_REPOSITORY_NOT_ENTERED"

# limit names (as recorded in scans.limits_reached)
LIMIT_FILES = "max_files"
LIMIT_DEPTH = "max_depth"
LIMIT_ENTRIES = "max_entries_visited"
LIMIT_DIRS = "max_directories_visited"
LIMIT_SKIPPED = "max_skipped_records"
LIMIT_PER_DIR = "max_entries_per_directory"
LIMIT_TIME = "max_scan_seconds"
INTERRUPTED = "interrupted"

COMPLETE, PARTIAL, INTERRUPTED_STATE = "COMPLETE", "PARTIAL", "INTERRUPTED"

# hash statuses (MFI 0.2.2: hashing is opt-in and needs content approval)
HASH_ELIGIBLE = "ELIGIBLE"                   # transient: never stored
HASH_NOT_REQUESTED = "NOT_REQUESTED"         # scan run without --hash
HASH_NOT_AUTHORIZED = "NOT_AUTHORIZED"       # folder not approved for content
HASH_NOT_REGULAR = "NOT_REGULAR_FILE"


@dataclasses.dataclass
class ScanEntry:
    root: str
    rel_path: str
    depth: int
    meta: md.FileMeta
    sha256: Optional[str] = None
    hash_status: str = "NOT_HASHED"


@dataclasses.dataclass
class Skipped:
    path: str
    reason: str
    detail: str = ""


class ScanBudget:
    """Shared counters and wall-clock deadline for one scan (scanner and pipeline)."""

    def __init__(self, limits: Limits, clock: Callable[[], float] = time.monotonic):
        self.limits = limits
        self.clock = clock
        self.started = clock()
        self.deadline = self.started + limits.max_scan_seconds
        self.limits_reached: list[str] = []

    def reach(self, name: str) -> None:
        if name not in self.limits_reached:
            self.limits_reached.append(name)

    def expired(self) -> bool:
        if self.clock() >= self.deadline:
            self.reach(LIMIT_TIME)
            return True
        return False


@dataclasses.dataclass
class ScanResult:
    roots: list[str]
    entries: list[ScanEntry]
    skipped: list[Skipped]
    dirs_visited: int
    entries_visited: int = 0
    limits_reached: list[str] = dataclasses.field(default_factory=list)
    coverage_gaps: int = 0                       # directories that could not be listed
    interrupted: bool = False
    skipped_overflow: dict = dataclasses.field(default_factory=dict)          # reason -> count not stored
    privacy_excluded: dict = dataclasses.field(default_factory=dict)          # (stage, category) -> count

    @property
    def completeness(self) -> str:
        if self.interrupted:
            return INTERRUPTED_STATE
        coverage_limits = [x for x in self.limits_reached if x != LIMIT_SKIPPED]
        return PARTIAL if coverage_limits or self.coverage_gaps else COMPLETE

    @property
    def truncated(self) -> bool:
        return self.completeness != COMPLETE

    def counts(self) -> dict:
        c: dict[str, int] = {}
        for e in self.entries:
            c[e.meta.kind] = c.get(e.meta.kind, 0) + 1
        c["placeholders"] = sum(e.meta.is_placeholder for e in self.entries)
        c["skipped"] = len(self.skipped) + sum(self.skipped_overflow.values())
        c["skipped_records_stored"] = len(self.skipped)
        c["privacy_excluded"] = sum(self.privacy_excluded.values())
        c["entries_visited"] = self.entries_visited
        c["directories_visited"] = self.dirs_visited
        return c


def sha256_file(path: str, max_bytes: int, expect: Optional[tuple[int, int]] = None,
                expired: Optional[Callable[[], bool]] = None) -> tuple[Optional[str], str]:
    try:
        st = os.lstat(path)
    except OSError as e:
        return None, f"ERROR:{type(e).__name__}"
    if st.st_size > max_bytes:
        return None, "SKIPPED_TOO_LARGE"
    h = hashlib.sha256()
    try:
        with open_user_file_readonly(path, expect) as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
                if expired and expired():
                    return None, "SKIPPED_TIME_LIMIT"
    except PlaceholderRefused:
        return None, "SKIPPED_PLACEHOLDER"
    except (OSError, ReadOnlyViolation) as e:
        return None, f"ERROR:{type(e).__name__}"
    return h.hexdigest(), "OK"


class _Stop(Exception):
    pass


class Scanner:
    on_restricted: Optional[Callable[[str, str], None]] = None   # Master Chief addition
    on_entry: Optional[Callable[[], None]] = None                # Master Chief: may raise to stop

    def __init__(self, allowlist: Allowlist, limits: Limits, *, hash_files: bool = False,
                 policy: Optional[PrivacyPolicy] = None, budget: Optional[ScanBudget] = None,
                 allow_repository: bool = False, read_content: bool = False):
        """read_content=False (default): the walk opens no file at all — not even for the alias
        signature — whatever the policy approves. Only a content scan of an approved folder sets it."""
        limits.validate()
        self.read_content = read_content
        self.allow_repository = allow_repository
        self.allow = allowlist
        self.limits = limits
        self.hash_files = hash_files
        if policy is None:
            from cos.files.classify.privacy import load_policy
            policy = load_policy()
        self.policy = policy
        self._excluded_ids = policy.excluded_identities()
        self.budget = budget or ScanBudget(limits)

    # ------------------------------------------------------------------ bookkeeping
    def _skip(self, res: ScanResult, path: str, reason: str, detail: str = "") -> None:
        if len(res.skipped) < self.limits.max_skipped_records:
            res.skipped.append(Skipped(path, reason, detail))
        else:
            self.budget.reach(LIMIT_SKIPPED)
            res.skipped_overflow[reason] = res.skipped_overflow.get(reason, 0) + 1

    def _exclude(self, res: ScanResult, stage: str, category: str) -> None:
        key = (stage, category)
        res.privacy_excluded[key] = res.privacy_excluded.get(key, 0) + 1

    def _hash_gate(self, meta) -> str:
        """MFI 0.2.2: hashing reads a file's bytes, so it needs BOTH the explicit opt-in (--hash)
        and the owner's content approval of the file's folder. Name/path exclusions, cloud
        placeholders and non-regular objects never reach this point (handled above); the size
        ceiling and time budget are checked here; the descriptor is pinned to the inventoried
        inode by sha256_file. Returns HASH_ELIGIBLE or the status explaining why not."""
        if not self.hash_files:
            return HASH_NOT_REQUESTED
        if getattr(meta, "is_alias", False):
            return HASH_NOT_REGULAR
        if not self.policy.content_approved(meta.path):
            return HASH_NOT_AUTHORIZED
        if meta.size > self.limits.hash_max_bytes:
            return "SKIPPED_TOO_LARGE"
        if self.budget.expired():
            return "SKIPPED_TIME_LIMIT"
        return HASH_ELIGIBLE

    # ------------------------------------------------------------------ walk
    def scan(self) -> ScanResult:
        res = ScanResult(list(self.allow.roots), [], [], 0)
        try:
            for root in self.allow.roots:
                try:
                    rst = os.lstat(root)
                except OSError as e:
                    self._skip(res, root, SKIP_UNREADABLE, type(e).__name__)
                    res.coverage_gaps += 1
                    continue
                stack: list[tuple[str, int, tuple[int, int]]] = [(root, 0, (rst.st_dev, rst.st_ino))]
                while stack:
                    d, depth, ident = stack.pop()
                    for sd in reversed(self._list_dir(res, root, d, depth, ident)):
                        stack.append(sd)
        except _Stop:
            pass
        except KeyboardInterrupt:
            res.interrupted = True
            self.budget.reach(INTERRUPTED)
        res.limits_reached = list(self.budget.limits_reached)
        return res

    def _list_dir(self, res: ScanResult, root: str, d: str, depth: int,
                  ident: tuple[int, int]) -> list[tuple[str, int, tuple[int, int]]]:
        if res.dirs_visited >= self.limits.max_directories_visited:
            self.budget.reach(LIMIT_DIRS)
            raise _Stop
        if self.budget.expired():
            raise _Stop
        res.dirs_visited += 1
        try:
            dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
        except OSError as e:
            self._skip(res, d, SKIP_UNREADABLE, type(e).__name__)
            res.coverage_gaps += 1
            return []
        subdirs: list[tuple[str, int, tuple[int, int]]] = []
        try:
            fst = os.fstat(dfd)
            if (fst.st_dev, fst.st_ino) != ident:
                self._skip(res, d, SKIP_CHANGED, "directory replaced after it was discovered; not entered")
                res.coverage_gaps += 1
                return []
            try:
                with os.scandir(dfd) as it:
                    batch = [e.name for e in itertools.islice(it, self.limits.max_entries_per_directory + 1)]
            except OSError as e:
                self._skip(res, d, SKIP_UNREADABLE, type(e).__name__)
                res.coverage_gaps += 1
                return []
            if len(batch) > self.limits.max_entries_per_directory:
                batch = batch[: self.limits.max_entries_per_directory]
                self.budget.reach(LIMIT_PER_DIR)
                self._skip(res, d, SKIP_DIR_TRUNCATED,
                           f"only {self.limits.max_entries_per_directory} entries examined")
            batch.sort()
            for name in batch:
                if res.entries_visited >= self.limits.max_entries_visited:
                    self.budget.reach(LIMIT_ENTRIES)
                    raise _Stop
                if self.budget.expired():
                    raise _Stop
                if len(res.entries) >= self.limits.max_files:
                    self.budget.reach(LIMIT_FILES)
                    self._skip(res, d, SKIP_LIMIT, "max_files reached; remaining entries not examined")
                    raise _Stop
                res.entries_visited += 1
                sub = self._visit(res, dfd, name, os.path.join(d, name), root, depth + 1)
                if sub:
                    subdirs.append(sub)
        finally:
            os.close(dfd)
        return subdirs

    def _visit(self, res: ScanResult, dfd: int, name: str, path: str, root: str,
               depth: int) -> Optional[tuple[str, int, tuple[int, int]]]:
        """Record one entry; return (dir path, depth, identity) to descend into, or None."""
        if self.on_entry:
            self.on_entry()
        try:
            st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        except OSError as e:
            # The name is not known to be safe to record yet: check it first.
            cat = self.policy.check_file_name(name) or self.policy.check_directory_name(name)
            if cat:
                self._exclude(res, STAGE_PRESCAN_FILE, cat)
            else:
                self._skip(res, path, SKIP_UNREADABLE, type(e).__name__)
            return None
        is_dir = stat.S_ISDIR(st.st_mode)
        # 1. privacy: before the name or path is recorded anywhere
        if (st.st_dev, st.st_ino) in self._excluded_ids or self.policy.is_excluded_path(path):
            self._exclude(res, STAGE_PRESCAN_DIRECTORY if is_dir else STAGE_PRESCAN_FILE, "excluded_path")
            return None
        if is_dir:
            cat = self.policy.check_directory_name(name)
            if cat:
                self._exclude(res, STAGE_PRESCAN_DIRECTORY, cat)
                return None
        else:
            stub = md.icloud_stub_original_name(name)
            cat = self.policy.check_file_name(name) or (stub and self.policy.check_file_name(stub))
            if cat:
                self._exclude(res, STAGE_PRESCAN_FILE, cat)
                if self.on_restricted:                 # Master Chief: the protected review list
                    self.on_restricted(path, cat)
                return None
        # 2. containment
        if not self.allow.contains(path):
            self._skip(res, path, SKIP_OUTSIDE)
            return None
        # 3. kind-specific handling
        if is_dir:
            if name in EXCLUDED_DIR_NAMES:
                self._skip(res, path, SKIP_EXCLUDED_DIR)
                return None
            if os.path.splitext(name)[1].lower() not in md.PACKAGE_EXTENSIONS:
                try:
                    synced = locations.is_cloud_sync_folder(path)
                except locations.LocationCheckUnavailable:
                    self._skip(res, path, SKIP_UNREADABLE, "cloud-sync status could not be verified; not entered")
                    res.coverage_gaps += 1
                    return None
                if synced:
                    self._skip(res, path, SKIP_CLOUD_SYNC, "cloud-synchronised folder (File Provider); not entered")
                    return None
                if not self.allow_repository and locations.is_repository(path):
                    self._skip(res, path, SKIP_REPOSITORY, "Git working tree; not entered")
                    return None
                if depth > self.limits.max_depth:
                    self.budget.reach(LIMIT_DEPTH)
                    self._skip(res, path, SKIP_DEPTH)
                    return None
                return path, depth, (st.st_dev, st.st_ino)
        if name in NOISE_FILE_NAMES:
            self._skip(res, path, SKIP_NOISE)
            return None
        try:
            meta = md.read_meta(path, st, content_allowed=self.read_content and self.policy.content_approved(path))
        except OSError as e:
            self._skip(res, path, SKIP_UNREADABLE, type(e).__name__)
            return None
        meta.path = nfc(path)
        meta.name = nfc(name)
        if meta.symlink_target:
            tgt = meta.symlink_target
            abs_tgt = tgt if os.path.isabs(tgt) else os.path.join(os.path.dirname(path), tgt)
            if self.policy.check_stored_path(tgt) or self.policy.is_excluded_path(abs_tgt):
                meta.symlink_target = None  # the target names a restricted location: not recorded
        e = ScanEntry(root=root, rel_path=nfc(os.path.relpath(path, root)), depth=depth, meta=meta)
        if meta.kind == md.KIND_PACKAGE:
            self._skip(res, path, SKIP_PACKAGE_CONTENTS)
        elif meta.kind == md.KIND_SYMLINK:
            self._skip(res, path, SKIP_SYMLINK, "recorded, target not followed")
        elif meta.kind in (md.KIND_FIFO, md.KIND_SOCKET, md.KIND_CHAR, md.KIND_BLOCK, md.KIND_OTHER):
            self._skip(res, path, SKIP_SPECIAL, meta.kind)
        elif meta.is_placeholder:
            self._skip(res, path, SKIP_PLACEHOLDER, meta.availability_state)
            e.hash_status = "SKIPPED_PLACEHOLDER"
        elif meta.kind == md.KIND_FILE:
            e.hash_status = self._hash_gate(meta)
            if e.hash_status == HASH_ELIGIBLE:
                e.sha256, e.hash_status = sha256_file(path, self.limits.hash_max_bytes,
                                                      (meta.device, meta.inode), self.budget.expired)
        res.entries.append(e)
        return None


def iter_duplicates(entries: list[ScanEntry]) -> Iterator[list[ScanEntry]]:
    """Groups of byte-identical files (same SHA-256 and size) among the entries given."""
    groups: dict[tuple[str, int], list[ScanEntry]] = {}
    for e in entries:
        if e.sha256:
            groups.setdefault((e.sha256, e.meta.size), []).append(e)
    for g in groups.values():
        if len(g) > 1:
            yield g
