"""Normalised content fingerprints for the Newsletter Studio.

A layout or theme may change type, spacing, borders, and decoration. It must not
change section identity, wording, links, or order. These fingerprints are
computed from the rendered fragment while ignoring decoration elements marked
``aria-hidden="true"``, so they are stable across every layout and theme.
"""
from __future__ import annotations

import hashlib
import html as _html
import json
import re
from html.parser import HTMLParser
from typing import Any

from scripts.homeroom_newsletter.validate import extract_sections

_VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}


class _VisibleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self._skip = 0
        self._parts: list[str] = []
        self.links: list[dict[str, str]] = []
        self._anchor: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {name.lower(): (value or "") for name, value in attrs}
        hidden = values.get("aria-hidden", "").lower() == "true"
        if tag not in _VOID:
            self._stack.append((tag, hidden))
        if hidden:
            self._skip += 1
        if tag == "a" and not self._skip:
            self._anchor = {"href": values.get("href", ""), "text": ""}

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {name.lower(): (value or "") for name, value in attrs}
        hidden = values.get("aria-hidden", "").lower() == "true"
        if hidden:
            return
        if tag == "a" and not self._skip:
            self._anchor = {"href": values.get("href", ""), "text": ""}
            self._close_anchor()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "a" and self._anchor is not None:
            self._close_anchor()
        for index in range(len(self._stack) - 1, -1, -1):
            open_tag, hidden = self._stack[index]
            if open_tag != tag:
                continue
            del self._stack[index:]
            if hidden:
                self._skip = max(0, self._skip - 1)
            return

    def _close_anchor(self) -> None:
        if self._anchor is None:
            return
        self._anchor["text"] = re.sub(r"\s+", " ", self._anchor["text"]).strip()
        self.links.append(self._anchor)
        self._anchor = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._parts.append(data)
        if self._anchor is not None:
            self._anchor["text"] += data

    def text(self) -> str:
        return re.sub(r"\s+", " ", "".join(self._parts)).strip()


def visible_text(fragment: str) -> str:
    """Visible text with decoration subtrees removed."""
    parser = _VisibleParser()
    parser.feed(fragment)
    parser.close()
    return _html.unescape(parser.text())


def _links(fragment: str) -> list[dict[str, str]]:
    parser = _VisibleParser()
    parser.feed(fragment)
    parser.close()
    return sorted(
        ({"label": link["text"], "href": link["href"]} for link in parser.links),
        key=lambda item: (item["label"], item["href"]),
    )


def _sha(payload: Any) -> str:
    serialised = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialised.encode("utf-8")).hexdigest()


def fingerprint(fragment: str) -> dict[str, Any]:
    """Return a stable content fingerprint plus a structural fingerprint."""
    sections = extract_sections(fragment)
    ordered = list(sections)
    normalised = {
        section_id: {
            "text": visible_text(sections[section_id]["html"]),
            "links": _links(sections[section_id]["html"]),
        }
        for section_id in ordered
    }
    all_links = _links(fragment)
    payload = {
        "sections": normalised,
        "sectionOrder": ordered,
        "links": all_links,
    }
    return {
        "contentHash": _sha(payload),
        "structureHash": _sha(ordered),
        "sectionCount": len(ordered),
        "sections": ordered,
        "linkCount": len(all_links),
        "textLength": sum(len(item["text"]) for item in normalised.values()),
    }
