"""Canonical JSON for the v3 storage layer.

Every ``*_json`` value is written in one form, bounded in size, and hashed from that form, so equal
content always has an equal hash whatever order the caller built it in.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

MAX_JSON_BYTES = 32_768
MAX_JSON_DEPTH = 64  # far below SQLite's json_valid limit (1000); real data is a few levels deep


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
    if _too_deep(value):
        raise JsonError("invalid_json", f"{name} is nested more than {MAX_JSON_DEPTH} levels deep")
    try:
        text = json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False, allow_nan=False)
        size = len(text.encode("utf-8"))
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise JsonError("invalid_json", f"{name} is not valid JSON data") from None
    if size > max_bytes:
        raise JsonError("json_too_large", f"{name} is larger than {max_bytes} bytes")
    return text


def _too_deep(value: Any) -> bool:
    """Whether containers nest deeper than MAX_JSON_DEPTH. Iterative, so hostile depth cannot recurse."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, (list, tuple)):
            children = item
        else:
            continue
        if depth > MAX_JSON_DEPTH:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


def json_hash(canonical_text: str) -> str:
    """sha256 (hex) of the canonical text."""
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def loads_or(text: str | None, default: Any) -> Any:
    """Decode a stored JSON column; a missing or empty column gives ``default``."""
    if not text:
        return default
    return json.loads(text)
