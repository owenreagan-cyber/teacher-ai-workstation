"""Journaled file moves: write the plan down first, move without overwriting, undo anything.

One batch is one append-only journal file. Its header (every source, destination and before-state) is on
disk before the first file moves. A move is a single atomic rename that refuses to replace anything and
refuses to cross volumes; nothing is ever copied or deleted here. Any failure reverses the whole batch.
After a crash, recover() reverses unfinished batches, deciding what happened from the files themselves
(device and inode), not from how far the journal got.

Limits on purpose: regular files only (no folders, symlinks or cloud placeholders), and no rename that
changes only letter case or Unicode form, because the filesystem cannot tell those two names apart.
"""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import errno
import fcntl
import functools
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

APPLIED, ROLLED_BACK, UNDONE, STUCK = "applied", "rolled_back", "undone", "stuck"
SF_DATALESS = 0x40000000
BATCH_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class Refused(Exception):
    """Nothing was changed."""


class Busy(Refused):
    """Another batch holds the journal lock."""


class JournalCorrupt(Exception):
    pass


class BatchFailed(Exception):
    """A batch stopped part way. `result` says whether it was fully reversed."""

    def __init__(self, message: str, result: dict):
        super().__init__(message)
        self.result = result


# --------------------------------------------------------------------------- the one syscall that moves

@functools.lru_cache(maxsize=1)
def _load_rename():
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    try:
        if sys.platform == "darwin":
            fn, flag = libc.renameatx_np, 0x00000004      # RENAME_EXCL
        else:
            fn, flag = libc.renameat2, 0x00000001         # RENAME_NOREPLACE
    except AttributeError:
        raise Refused("this system has no rename that refuses to overwrite")
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    return fn, flag


def _open_dir(path: str) -> int:
    """A handle on a folder reached without any symlink, so it cannot be swapped under the rename."""
    if os.path.realpath(path) != path:
        raise Refused(f"folder is reached through a symlink: {path}")
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def rename_exclusive(src: str, dst: str) -> None:
    """Atomically rename src to dst. Never replaces an existing dst, never copies across volumes."""
    fn, flag = _load_rename()
    src_fd = _open_dir(os.path.dirname(src))
    try:
        dst_fd = _open_dir(os.path.dirname(dst))
        try:
            if fn(src_fd, os.fsencode(os.path.basename(src)), dst_fd, os.fsencode(os.path.basename(dst)), flag):
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code), src, None, dst)
            os.fsync(src_fd)
            os.fsync(dst_fd)
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


# --------------------------------------------------------------------------- identity

def fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def snapshot(path: str) -> dict:
    """Before-state of one regular file, hashed through the same handle that was checked."""
    try:
        st = os.lstat(path)
    except OSError as e:
        raise Refused(f"cannot read {path}: {type(e).__name__}")
    if not stat.S_ISREG(st.st_mode):
        raise Refused(f"not a regular file: {path}")
    flags = getattr(st, "st_flags", 0)
    if flags & SF_DATALESS:
        raise Refused(f"cloud placeholder, not downloaded: {path}")
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        opened = os.fstat(f.fileno())
        if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
            raise Refused(f"file changed while being read: {path}")
        read_bytes = 0
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
            read_bytes += len(chunk)
        after = os.fstat(f.fileno())
    if (read_bytes != opened.st_size or after.st_size != opened.st_size
            or after.st_mtime_ns != opened.st_mtime_ns):
        raise Refused(f"file changed while being read: {path}")
    return {"dev": opened.st_dev, "ino": opened.st_ino, "size": opened.st_size, "mtime_ns": opened.st_mtime_ns,
            "mode": stat.S_IMODE(opened.st_mode), "flags": flags, "sha256": digest.hexdigest()}


def _same_content(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in ("dev", "ino", "size", "sha256"))


def _is_file(path: str, before: dict) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_ino != before["ino"]:
        return False
    if st.st_dev == before["dev"]:
        return True
    # A volume can get a new device number after a restart; then the contents have to prove it.
    try:
        return snapshot(path)["sha256"] == before["sha256"]
    except (Refused, OSError):
        return False


def where(op: dict) -> str:
    """'source', 'destination' or 'unknown': where the file this op describes is now."""
    at_src, at_dst = _is_file(op["src"], op["before"]), _is_file(op["dst"], op["before"])
    if at_src and not at_dst:
        return "source"
    if at_dst and not at_src:
        return "destination"
    return "unknown"


# --------------------------------------------------------------------------- the journal file

def _line(record: dict) -> bytes:
    body = json.dumps(record, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return f"{hashlib.sha256(body.encode()).hexdigest()[:16]} {body}\n".encode()


def _sync(fd: int) -> None:
    os.fsync(fd)
    if sys.platform == "darwin":
        with contextlib.suppress(OSError):   # not every volume supports it; fsync already ran
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)


def _write_all(fd: int, data: bytes) -> None:
    """os.write may write only part of the data without raising."""
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise OSError(errno.ENOSPC, "journal write made no progress")
        view = view[n:]


def journal_path(journal_dir: str, batch_id: str) -> str:
    if not BATCH_ID.match(batch_id or ""):
        raise Refused(f"bad batch id: {batch_id!r}")
    return os.path.join(journal_dir, batch_id + ".journal")


def _create(path: str, header: dict) -> None:
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        _write_all(fd, _line(header))
        _sync(fd)
    finally:
        os.close(fd)
    rename_exclusive(tmp, path)


def _append(path: str, record: dict) -> None:
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW)
    try:
        end = os.fstat(fd).st_size
        if end and os.pread(fd, 1, end - 1) != b"\n":       # cut off a torn record before adding one
            end = os.pread(fd, end, 0).rfind(b"\n") + 1
            os.ftruncate(fd, end)
        _write_all(fd, _line(record))        # a torn one is cut off by the next append
        _sync(fd)
    finally:
        os.close(fd)


def read(path: str) -> list[dict]:
    """Every record. Text after the last newline is a write that never finished and is ignored; a damaged
    complete line is an error."""
    with open(path, "rb") as f:
        lines = f.read().split(b"\n")
    lines.pop()                      # empty after a complete write, otherwise the torn remainder
    records = []
    for n, raw in enumerate(lines):
        try:
            check, body = raw.decode().split(" ", 1)
            if hashlib.sha256(body.encode()).hexdigest()[:16] != check:
                raise ValueError("checksum")
            records.append(json.loads(body))
        except (ValueError, UnicodeDecodeError):
            raise JournalCorrupt(f"{path}: record {n + 1} is damaged")
    if not records or records[0].get("type") != "header":
        raise JournalCorrupt(f"{path}: no header")
    return records


def status(records: list[dict]) -> Optional[str]:
    """The last recorded outcome, or None for a batch that never finished."""
    for r in reversed(records):
        if r["type"] == "end":
            return r["status"]
        if r["type"] == "reopen":
            return None
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextlib.contextmanager
def locked(journal_dir: str):
    """One batch, rollback, undo or recovery at a time, across processes."""
    os.makedirs(journal_dir, mode=0o700, exist_ok=True)
    real = os.path.realpath(journal_dir)
    fd = os.open(os.path.join(real, ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy("another file batch is running")
        yield real
    finally:
        os.close(fd)


# --------------------------------------------------------------------------- apply, reverse, recover

def _plan(moves: Iterable[tuple[str, str]]) -> list[dict]:
    ops, seen = [], set()
    for src, dst in moves:
        for p in (src, dst):
            if not os.path.isabs(p) or os.path.normpath(p) != p:
                raise Refused(f"path must be absolute and normalised: {p}")
        if fold(src) == fold(dst):
            raise Refused(f"source and destination differ only by case or not at all: {src}")
        for p in (src, dst):
            if fold(p) in seen:
                raise Refused(f"path appears twice in the batch: {p}")
            seen.add(fold(p))
        if os.path.lexists(dst):
            raise Refused(f"destination already exists: {dst}")
        ops.append({"src": src, "dst": dst, "before": snapshot(src)})
    if not ops:
        raise Refused("empty batch")
    return ops


def _missing_dirs(path: str) -> list[str]:
    out = []
    while not os.path.lexists(path):
        out.append(path)
        path = os.path.dirname(path)
    return out[::-1]


def make_folders(journal_dir: str, batch_id: str, paths: Iterable[str], *, plan_hash: str = "", at: str = "",
                 check: Optional[Callable[[int, str, str], None]] = None,
                 fault: Optional[Callable[[str, int], None]] = None) -> dict:
    """Create every folder or none, parents first. Never takes over a folder that already exists. Undo and
    rollback remove a folder only while it is empty."""
    fault = fault or (lambda point, i: None)
    with locked(journal_dir) as jdir:
        path = journal_path(jdir, batch_id)
        if os.path.lexists(path):
            raise Refused(f"batch {batch_id} was already used")
        folders = sorted(paths, key=lambda p: p.count(os.sep))
        if not folders or len({fold(p) for p in folders}) != len(folders):
            raise Refused("empty batch, or a folder appears twice")
        ops = [{"src": p, "dst": p} for p in folders]
        _create(path, {"type": "header", "batch_id": batch_id, "plan_hash": plan_hash, "kind": "make_folder",
                       "at": at or _now(), "ops": ops})
        try:
            for i, p in enumerate(folders):
                if check:
                    check(i, p, p)
                _append(path, {"type": "intent", "i": i})
                fault("before_mkdir", i)
                try:
                    os.mkdir(p, 0o700)
                except OSError as e:
                    _append(path, {"type": "not_made", "i": i})       # whatever is there is not ours
                    raise Refused(f"could not create the folder: {type(e).__name__}")
                fault("after_mkdir", i)
                st = os.lstat(p)
                _append(path, {"type": "made", "i": i, "dev": st.st_dev, "ino": st.st_ino})
            _append(path, {"type": "end", "status": APPLIED, "at": _now()})
        except BaseException as exc:
            try:
                result = _reverse(path, ROLLED_BACK)
            except Exception as again:  # noqa: BLE001 - report it; do not hide why the batch failed
                result = {"batch_id": batch_id, "status": STUCK, "restored": 0, "changed_since": [],
                          "problems": [f"rollback failed: {type(again).__name__}"]}
            if not isinstance(exc, Exception):
                raise
            reason = f"{type(exc).__name__}: {exc}"
            raise BatchFailed(reason, {**result, "reason": reason}) from exc
        return {"batch_id": batch_id, "status": APPLIED, "moved": len(folders), "problems": []}


def _reverse_folders(path: str, outcome: str, records: list) -> dict:
    """Remove the folders this batch made, deepest first, only while empty. One with something in it is
    kept and listed; that is an outcome, not a failure that would block later batches."""
    header = records[0]
    made = {r["i"]: r for r in records if r["type"] == "made"}
    meant = {r["i"] for r in records if r["type"] == "intent"} - {r["i"] for r in records if r["type"] == "not_made"}
    removed, kept = 0, []
    for i in sorted(meant, reverse=True):
        folder = header["ops"][i]["dst"]
        try:
            st = os.lstat(folder)
        except FileNotFoundError:
            continue
        own = made.get(i)
        if not stat.S_ISDIR(st.st_mode) or (own and (st.st_dev, st.st_ino) != (own["dev"], own["ino"])):
            kept.append(folder)
            continue
        try:
            os.rmdir(folder)                 # refuses a folder that holds anything
            removed += 1
        except OSError:
            kept.append(folder)
    _best_effort(path, {"type": "end", "status": outcome, "at": _now(), "problems": []})
    return {"batch_id": header["batch_id"], "status": outcome, "restored": removed, "problems": [],
            "changed_since": [], "kept": kept}


def apply(journal_dir: str, batch_id: str, moves: Iterable[tuple[str, str]], *, plan_hash: str = "",
          kind: str = "move", at: str = "", check: Optional[Callable[[int, str, str], None]] = None,
          fault: Optional[Callable[[str, int], None]] = None) -> dict:
    """Move every file or none. `check(i, src, dst)` runs immediately before each move and stops the
    batch by raising. `fault(point, i)` exists so tests can fail or kill the process at exact points."""
    fault = fault or (lambda point, i: None)
    with locked(journal_dir) as jdir:
        path = journal_path(jdir, batch_id)
        if os.path.lexists(path):
            raise Refused(f"batch {batch_id} was already used")
        ops = _plan(moves)
        header = {"type": "header", "batch_id": batch_id, "plan_hash": plan_hash, "kind": kind,
                  "at": at or _now(), "ops": ops}
        _create(path, header)
        try:
            for i, op in enumerate(ops):
                if check:
                    check(i, op["src"], op["dst"])
                if not _same_content(snapshot(op["src"]), op["before"]):
                    raise Refused(f"file changed since the plan was recorded: {op['src']}")
                for d in _missing_dirs(os.path.dirname(op["dst"])):
                    _append(path, {"type": "mkdir", "path": d})
                    os.mkdir(d, 0o700)
                fault("before_move", i)
                _append(path, {"type": "intent", "i": i})
                rename_exclusive(op["src"], op["dst"])
                fault("after_move", i)
                if not _same_content(snapshot(op["dst"]), op["before"]):
                    raise Refused(f"destination does not match what was moved: {op['dst']}")
                _append(path, {"type": "done", "i": i})
                fault("after_done", i)
            fault("before_end", len(ops))
            _append(path, {"type": "end", "status": APPLIED, "at": _now()})
        except BaseException as exc:
            try:
                memory = [header] + [{"type": "intent", "i": i} for i in range(len(ops))]
                result = _reverse(path, ROLLED_BACK, fallback=memory)
            except Exception as again:  # noqa: BLE001 - report it; do not hide why the batch failed
                result = {"batch_id": batch_id, "status": STUCK, "restored": 0, "changed_since": [],
                          "problems": [f"rollback failed: {type(again).__name__}: {again}"]}
            reason = f"{type(exc).__name__}: {exc}"
            if not isinstance(exc, Exception):
                raise
            raise BatchFailed(reason, {**result, "reason": reason}) from exc
        return {"batch_id": batch_id, "status": APPLIED, "moved": len(ops), "problems": []}


def _best_effort(path: str, record: dict) -> None:
    """While reversing, a full disk must not stop files going home. The filesystem is the truth."""
    with contextlib.suppress(OSError):
        _append(path, record)


def _reverse(path: str, outcome: str, fallback: Optional[list] = None) -> dict:
    try:
        records = read(path)
    except (OSError, JournalCorrupt):
        if fallback is None:
            raise
        records = fallback       # still in memory during apply: send the files home anyway
    header = records[0]
    if header.get("kind") == "make_folder":
        return _reverse_folders(path, outcome, records)
    problems, restored, changed = [], 0, []
    for i in range(len(header["ops"]) - 1, -1, -1):
        op = header["ops"][i]
        at = where(op)
        if at == "source":
            continue
        if at == "unknown":
            # A batch that failed before reaching this op never touched it.
            if not any(r["type"] in ("intent", "done") and r.get("i") == i for r in records):
                continue
            problems.append(f"cannot find the file for {op['src']}; left as it is")
            continue
        try:
            rename_exclusive(op["dst"], op["src"])
        except (OSError, Refused) as e:
            why = "something else is at the original path" if getattr(e, "errno", None) == errno.EEXIST else str(e)
            problems.append(f"could not restore {op['src']}: {why}")
            continue
        restored += 1
        with contextlib.suppress(Refused, OSError):
            if snapshot(op["src"])["sha256"] != op["before"]["sha256"]:
                changed.append(op["src"])
        _best_effort(path, {"type": "rolled_back", "i": i})
    for r in reversed(records):
        if r["type"] == "mkdir":
            with contextlib.suppress(OSError):   # only if still empty
                os.rmdir(r["path"])
    final = STUCK if problems else outcome
    _best_effort(path, {"type": "end", "status": final, "at": _now(), "problems": problems})
    return {"batch_id": header["batch_id"], "status": final, "restored": restored, "problems": problems,
            "changed_since": changed}


def undo(journal_dir: str, batch_id: str) -> dict:
    """Put an applied batch back where it came from."""
    with locked(journal_dir) as jdir:
        path = journal_path(jdir, batch_id)
        if not os.path.isfile(path):
            raise Refused(f"no such batch: {batch_id}")
        records = read(path)
        if status(records) != APPLIED:
            raise Refused(f"batch {batch_id} is not in the applied state")
        _append(path, {"type": "reopen", "at": _now()})
        return _reverse(path, UNDONE)


def recover(journal_dir: str) -> list[dict]:
    """Reverse every batch that never finished, and retry the stuck ones. Safe to run again and again."""
    results = []
    with locked(journal_dir) as jdir:
        for name in sorted(os.listdir(jdir)):
            if not name.endswith(".journal"):
                continue
            path = os.path.join(jdir, name)
            try:
                records = read(path)
                if status(records) in (None, STUCK):
                    results.append(_reverse(path, ROLLED_BACK))
            except Exception as e:  # noqa: BLE001 - one bad journal must not block the others
                results.append({"batch_id": name[:-len(".journal")], "status": STUCK, "restored": 0,
                                "problems": [str(e)], "changed_since": []})
    return results
