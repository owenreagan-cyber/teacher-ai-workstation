"""Canonical JSON for the v3 storage layer.

Every ``*_json`` value is written in one form, bounded in size, and hashed from that form, so equal
content always has an equal hash whatever order the caller built it in.

* Every object key must already be a string. ``json.dumps`` would turn ``1``, ``True`` and ``None``
  into ``"1"``, ``"true"`` and ``"null"``, so different inputs would share one hash.
* The input is walked iteratively before it is serialized, with a depth bound, a budget on visited
  values (a shared reference counts every time it is visited) and cycle detection.
* Every string, keys and values, is normalized to Unicode NFC before sorting and serializing, so
  canonically equivalent text has one form and one hash. Two keys of one object that normalize to the
  same key are refused. This form feeds sealed approval hashes (D-018): changing it later would
  invalidate them.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any

MAX_JSON_BYTES = 32_768
MAX_JSON_DEPTH = 64  # far below SQLite's json_valid limit (1000); real data is a few levels deep
MAX_JSON_NODES = 100_000  # a document of MAX_JSON_BYTES holds under 20,000 values


class JsonError(ValueError):
    """The value cannot be stored: ``code`` is ``invalid_json`` or ``json_too_large``."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def canonical_json(value: Any, *, name: str, kind: type = dict, max_bytes: int = MAX_JSON_BYTES) -> str:
    """The canonical text of ``value`` (a dict, or a list when ``kind`` is list).

    Keys are sorted, separators are compact and non-ASCII text is kept as is. NaN and the
    infinities are refused. Size is measured in UTF-8 bytes of the canonical text.
    """
    if not isinstance(value, kind) or isinstance(value, bool):
        label = "object" if kind is dict else "array"
        raise JsonError("invalid_json", f"{name} must be a JSON {label}")
    try:
        value = _checked_copy(value, name, max_bytes)
        text = json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False, allow_nan=False)
        size = len(text.encode("utf-8"))
    except JsonError:
        raise
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise JsonError("invalid_json", f"{name} is not valid JSON data") from None
    if size > max_bytes:
        raise JsonError("json_too_large", f"{name} is larger than {max_bytes} bytes")
    return text


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _string_key(key: Any, name: str) -> str:
    if not isinstance(key, str):
        raise JsonError("invalid_json", f"{name} has an object key that is not a string")
    return str.__str__(key)


def _checked_copy(value: Any, name: str, max_bytes: int) -> Any:
    """A plain dict/list copy of ``value``, refusing anything the module docstring rules out.

    Iterative, so hostile depth cannot recurse. ``chars`` stops a long string that is referenced many
    times before ``json.dumps`` expands it; the factor of 4 leaves the exact byte check to the caller.
    """
    result: list[Any] = [None]
    active: set[int] = set()  # ids of the containers on the path to the current value
    nodes = chars = 0
    stack: list[tuple[Any, Any, Any, int]] = [(value, result, 0, 1)]  # target None: leaving item
    while stack:
        item, target, slot, depth = stack.pop()
        if target is None:
            active.discard(id(item))
            continue
        nodes += 1
        if nodes > MAX_JSON_NODES:
            raise JsonError("json_too_large", f"{name} holds more than {MAX_JSON_NODES} values")
        if isinstance(item, str):
            chars += len(item)
            if chars <= 4 * max_bytes:  # NFC shrinks text at most 4 to 1; refused below otherwise
                target[slot] = _nfc(item)
        elif isinstance(item, (dict, list, tuple)):
            if id(item) in active:
                raise JsonError("invalid_json", f"{name} contains itself")
            if depth > MAX_JSON_DEPTH:
                raise JsonError("invalid_json", f"{name} is nested more than {MAX_JSON_DEPTH} levels deep")
            if len(item) > MAX_JSON_NODES - nodes:  # before the children are queued
                raise JsonError("json_too_large", f"{name} holds more than {MAX_JSON_NODES} values")
            active.add(id(item))
            stack.append((item, None, None, depth))
            if isinstance(item, dict):
                copy: Any = {}
                for key, child in item.items():
                    key = _string_key(key, name)
                    chars += len(key)
                    if chars > 4 * max_bytes:
                        raise JsonError("json_too_large", f"{name} is larger than {max_bytes} bytes")
                    key = _nfc(key)
                    if key in copy:
                        raise JsonError("invalid_json", f"{name} has two keys that are the same after NFC")
                    copy[key] = None
                    stack.append((child, copy, key, depth + 1))
            else:
                copy = [None] * len(item)
                stack.extend((child, copy, i, depth + 1) for i, child in enumerate(item))
            target[slot] = copy
        else:
            target[slot] = item
        if chars > 4 * max_bytes:
            raise JsonError("json_too_large", f"{name} is larger than {max_bytes} bytes")
    return result[0]


def json_hash(canonical_text: str) -> str:
    """sha256 (hex) of the canonical text."""
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def loads_or(text: str | None, default: Any) -> Any:
    """Decode a stored JSON column; a missing or empty column gives ``default``."""
    if not text:
        return default
    return json.loads(text)
