"""Shared plumbing for the v3 repositories: result shapes, the P1-S1 error split, ids, clocks, validation.

Every public repository method returns a dict and **never raises**:

* ``{"ok": True, ...}`` on success;
* ``{"ok": False, "status": "refused", "error": {"error": code, ...}}`` when the request is not allowed
  (an unknown id, an invalid move, a stale version). Nothing was written;
* ``{"ok": False, "status": "storage_unavailable", "reason": "storage_error", ...}`` for a transient
  storage error (``sqlite3.OperationalError``: busy, locked, I/O) that outlived the bounded retries.
  ``retriable`` is true. Nothing was written (the transaction rolled back);
* ``{"ok": False, "status": "failed", "error": {"error": <type name>, "retriable": False}}`` for any
  other ``sqlite3.Error`` or an unexpected exception. A retry cannot fix a code or schema problem, so
  it is not retried.

That is the split P1-S1 made in the worker (only OperationalError is a retriable outage), and the
same bounded retry (``_retry_storage``) is reused here, wrapped so it only ever retries OperationalError.
"""
from __future__ import annotations

import functools
import logging
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from cosd.execution.worker import _kind_of, _retry_storage

from .canonical_json import MAX_JSON_BYTES, JsonError, canonical_json, json_hash  # noqa: F401 - re-exported

LOG = logging.getLogger("cosd")

MAX_LIST_LIMIT = 100
MAX_ID_LEN = 128

__all__ = [
    "MAX_JSON_BYTES",
    "Refusal",
    "begin_write",
    "enum",
    "json_hash",
    "new_id",
    "norm_ts",
    "now_str",
    "opt_str",
    "page",
    "repository_method",
    "req_id",
    "req_int",
    "req_json",
    "req_str",
    "str_list",
    "utc_now",
]


class Refusal(Exception):
    """A request that must not go ahead. Carries a stable code; becomes a ``refused`` result."""

    def __init__(self, code: str, message: str = "", **extra: Any):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.extra = extra


class _Permanent(Exception):
    """A non-transient sqlite3 error, wrapped so the bounded retry does not retry it."""

    def __init__(self, original: BaseException):
        super().__init__(str(original))
        self.original = original


def refusal_result(exc: Refusal) -> dict[str, Any]:
    error = {"error": exc.code, "message": exc.message, "retriable": False}
    error.update(exc.extra)
    return {"ok": False, "status": "refused", "error": error}


def outage_result(stage: str) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "storage_unavailable",
        "reason": "storage_error",
        "stage": stage,
        "error": {"error": "task storage unavailable", "retriable": True},
    }


def failure_result(kind: str) -> dict[str, Any]:
    return {"ok": False, "status": "failed", "error": {"error": kind, "retriable": False}}


def repository_method(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Wrap a repository method: bounded retry of transient storage errors, and nothing raises."""
    stage = fn.__name__

    def attempt(self, args, kwargs):
        try:
            return fn(self, *args, **kwargs)
        except sqlite3.OperationalError:
            raise  # transient: _retry_storage retries it a bounded number of times
        except sqlite3.Error as exc:
            raise _Permanent(exc) from None  # not an sqlite3.Error any more, so it is not retried

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return _retry_storage(lambda: attempt(self, args, kwargs))
        except Refusal as exc:
            return refusal_result(exc)
        except _Permanent as exc:
            kind = _kind_of(exc.original)
            LOG.warning("permanent storage error in %s: %s", stage, kind)
            return failure_result(kind)
        except sqlite3.OperationalError as exc:
            LOG.warning("storage error in %s: %s", stage, _kind_of(exc))
            return outage_result(stage)
        except Exception as exc:  # noqa: BLE001 - nothing raises past a repository boundary
            kind = _kind_of(exc)
            LOG.warning("unexpected error in %s: %s", stage, kind)
            return failure_result(kind)

    return wrapper


# -- ids, time ---------------------------------------------------------------------------------
def new_id() -> str:
    return secrets.token_hex(16)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def now_str(clock: Callable[[], datetime] | None = None) -> str:
    return (clock or utc_now)().astimezone(timezone.utc).isoformat(timespec="milliseconds")


def norm_ts(value: Any, *, code: str = "invalid_field", name: str = "timestamp") -> str:
    """A timezone-aware ISO timestamp as UTC with milliseconds, so string order is time order."""
    try:
        if not isinstance(value, str):
            raise ValueError
        parsed = datetime.fromisoformat(value.strip())
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except (ValueError, OverflowError):
        raise Refusal(code, f"{name} must be an ISO timestamp with a timezone") from None


# -- validation ---------------------------------------------------------------------------------
def req_str(name: str, value: Any, *, max_len: int, min_len: int = 1, strip: bool = True) -> str:
    if not isinstance(value, str):
        raise Refusal("invalid_field", f"{name} must be text")
    text = value.strip() if strip else value
    if not min_len <= len(text) <= max_len:
        raise Refusal("invalid_field", f"{name} must be {min_len} to {max_len} characters")
    return text


def opt_str(name: str, value: Any, *, max_len: int) -> str | None:
    return None if value is None else req_str(name, value, max_len=max_len)


def req_id(name: str, value: Any) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= MAX_ID_LEN:
        raise Refusal("invalid_field", f"{name} must be an id of 1 to {MAX_ID_LEN} characters")
    return value


def req_int(name: str, value: Any, *, lo: int, hi: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise Refusal("invalid_field", f"{name} must be an integer from {lo} to {hi}")
    return value


def enum(name: str, value: Any, allowed: Iterable[str], *, code: str = "invalid_field") -> str:
    if not isinstance(value, str) or value not in allowed:
        raise Refusal(code, f"{name} must be one of {sorted(allowed)}")
    return value


def req_json(name: str, value: Any, *, kind: type = dict, default: Any = None) -> str:
    """Canonical JSON text for a ``*_json`` column. ``None`` means ``default`` (an empty object/array)."""
    if value is None:
        value = default if default is not None else kind()
    try:
        return canonical_json(value, name=name, kind=kind)
    except JsonError as exc:
        raise Refusal(exc.code, str(exc)) from None


def str_list(name: str, value: Any, *, default: list[str] | None = None, allowed: Iterable[str] | None = None) -> list[str]:
    """A bounded list of distinct, non-empty strings (capabilities, tool names, data classes...).

    The total size is bounded by the JSON limit when the list is stored, so one very long item is
    reported as ``json_too_large`` rather than as a malformed field.
    """
    if value is None:
        return list(default or [])
    if not isinstance(value, (list, tuple)) or len(value) > 256:
        raise Refusal("invalid_field", f"{name} must be a list of at most 256 strings")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise Refusal("invalid_field", f"{name} must contain non-empty strings")
        if allowed is not None and item not in allowed:
            raise Refusal("invalid_field", f"{name} contains an unknown value")
        if item not in out:
            out.append(item)
    return out


def page(limit: Any, offset: Any) -> tuple[int, int]:
    """Clamp a list window the way the task list does."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise Refusal("invalid_field", "limit must be an integer")
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise Refusal("invalid_field", "offset must be an integer")
    return max(1, min(limit, MAX_LIST_LIMIT)), max(0, offset)


def begin_write(conn: sqlite3.Connection) -> None:
    """Take SQLite's write lock before reading, so a read-then-write step cannot interleave with
    another connection's write. A no-op if a transaction is already open."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
