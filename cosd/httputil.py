"""Small, strict HTTP helpers shared by the cosd request handlers."""

from __future__ import annotations


class BadContentLength(ValueError):
    """The Content-Length header is not a plain non-negative integer."""


def content_length(headers, default: int = 0) -> int:
    """Parse Content-Length strictly. Missing or empty means `default`.

    A negative or non-numeric value is refused: reading a socket with a negative length reads until
    the peer closes, which would hang a handler thread and let a client force unbounded memory use.
    """
    get_all = getattr(headers, "get_all", None)
    if get_all is not None and len(get_all("Content-Length") or []) > 1:
        # Two Content-Length headers can disagree about where the body ends; refuse rather than pick one.
        raise BadContentLength("duplicate Content-Length")
    raw = headers.get("Content-Length")
    if raw is None:
        return default
    text = str(raw).strip()
    if text == "":
        raise BadContentLength("empty Content-Length")
    if not text.isascii() or not text.isdigit() or len(text) > 12:
        raise BadContentLength("invalid Content-Length")
    return int(text)
