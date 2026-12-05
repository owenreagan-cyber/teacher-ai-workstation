#!/usr/bin/env python3
"""Approximate Canvas HTML normalization for local QA.

This is NOT a Canvas read-back. It applies only the behaviours recorded in
``config/curriculum/canvas/canvas-html-compatibility.json`` (strip prohibited
elements, drop UNSUPPORTED CSS properties, keep everything else) so a fragment
can be rendered in a local browser after normalization.

Usage:
    python3 -m scripts.homeroom_newsletter.canvas_normalize \
        --html .local/.../Homeroom.html --out .local/.../Homeroom.normalized.html \
        [--json .local/.../normalization.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

FORBIDDEN_TAGS = ("script", "style", "link", "iframe", "object", "embed", "form", "input", "button")
UNSUPPORTED_PROPERTIES = ("box-shadow", "animation", "transition", "position:fixed", "backdrop-filter")


def _strip_tags(html: str) -> tuple[str, list[str]]:
    removed: list[str] = []
    for tag in FORBIDDEN_TAGS:
        pattern = re.compile(rf"<\s*{tag}\b[^>]*>.*?<\s*/\s*{tag}\s*>", re.IGNORECASE | re.DOTALL)
        html, count = pattern.subn("", html)
        if count:
            removed.append(f"<{tag}> x{count}")
        self_closing = re.compile(rf"<\s*{tag}\b[^>]*/\s*>", re.IGNORECASE)
        html, count2 = self_closing.subn("", html)
        if count2:
            removed.append(f"<{tag}/> x{count2}")
    return html, removed


def _strip_properties(html: str) -> tuple[str, list[str]]:
    removed: list[str] = []
    for prop in UNSUPPORTED_PROPERTIES:
        pattern = re.compile(rf"(?i)\b{re.escape(prop)}\s*:[^;\"]*;?")
        html, count = pattern.subn("", html)
        if count:
            removed.append(f"{prop} x{count}")
    return html, removed


def normalize(html: str) -> dict[str, Any]:
    stripped, tags_removed = _strip_tags(html)
    cleaned, props_removed = _strip_properties(stripped)
    sections_before = len(re.findall(r'data-hn-section="', html))
    sections_after = len(re.findall(r'data-hn-section="', cleaned))
    return {
        "html": cleaned,
        "removedTags": tags_removed,
        "removedProperties": props_removed,
        "sectionsBefore": sections_before,
        "sectionsAfter": sections_after,
        "bytesBefore": len(html.encode("utf-8")),
        "bytesAfter": len(cleaned.encode("utf-8")),
    }


def command_self_test() -> int:
    sample = (
        '<div data-hn-section="x" style="box-shadow:0 1px 2px #000;color:#123;">'
        "<p>Keep me</p><script>alert(1)</script></div>"
    )
    result = normalize(sample)
    assert "Keep me" in result["html"]
    assert "<script" not in result["html"]
    assert "box-shadow" not in result["html"]
    assert "color:#123" in result["html"]
    assert result["sectionsAfter"] == 1
    print("PASS homeroom canvas-normalize self-test")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="homeroom-canvas-normalize", description=__doc__)
    parser.add_argument("--html")
    parser.add_argument("--out")
    parser.add_argument("--json")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return command_self_test()
    if not args.html or not args.out:
        parser.error("--html and --out are required")
    source = Path(args.html).read_text(encoding="utf-8")
    result = normalize(source)
    Path(args.out).write_text(result["html"], encoding="utf-8")
    summary = {
        "source": args.html,
        "output": args.out,
        "removedTags": result["removedTags"],
        "removedProperties": result["removedProperties"],
        "sectionsBefore": result["sectionsBefore"],
        "sectionsAfter": result["sectionsAfter"],
        "bytesBefore": result["bytesBefore"],
        "bytesAfter": result["bytesAfter"],
        "note": "Approximation only: applies recorded Canvas normalization rules. Not a Canvas read-back.",
    }
    if args.json:
        Path(args.json).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("PASS canvas-normalize")
    print(f"  tags removed: {result['removedTags'] or 'none'}")
    print(f"  properties removed: {result['removedProperties'] or 'none'}")
    print(f"  sections {result['sectionsBefore']} -> {result['sectionsAfter']}")
    if args.json:
        print(args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
