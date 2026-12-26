"""Small, strict HTTP helpers shared by the cosd request handlers."""

from __future__ import annotations


class BadContentLength(ValueError):
    """The Content-Length header is not a plain non-negative integer."""


def content_length(headers, default: int = 0) -> int:
    """Parse Content-Length strictly. Missing or empty means `default`.

    A negative or non-numeric value is refused: reading a socket with a negative length reads until
    the peer closes, which would hang a handler thread and let a client force unbounded memory use.
    """
    raw = headers.get("Content-Length")
    if raw is None or raw == "":
        return default
    text = str(raw).strip()
    if not text.isascii() or not text.isdigit() or len(text) > 12:
        raise BadContentLength("invalid Content-Length")
    return int(text)
