#!/usr/bin/env python3
"""Print QA for a Homeroom newsletter PDF.

Checks page count, blank pages, orphaned headings, unexpected dark
backgrounds, clipped/missing section text, and link safety. Deterministic and
offline: it reads only the supplied PDF.

Usage:
    python3 -m scripts.homeroom_newsletter.print_qa \
        --pdf  .local/.../Homeroom-print.pdf \
        --html .local/.../Homeroom.html \
        --json .local/.../print-qa.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import pymupdf

from .validate import extract_sections

HEADING_SELECTOR = re.compile(r"<h([1-6])[^>]*>(.*?)</h\1>", re.IGNORECASE | re.DOTALL)
TAG = re.compile(r"<[^>]+>")


def _visible_text(fragment: str) -> str:
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", fragment)
    text = TAG.sub(" ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#39;", "'")
    return re.sub(r"\s+", " ", text).strip()


def _headings(html: str) -> list[str]:
    from scripts.newsletter_studio.integrity import visible_text

    out = []
    for _level, inner in HEADING_SELECTOR.findall(html):
        # Decorative glyphs are marked aria-hidden in the canonical renderer;
        # the print stylesheet removes them, so compare visible heading text.
        text = visible_text(inner)
        if text:
            out.append(text)
    return out


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).casefold()


def _split_sections(section_texts: dict[str, str], page_texts: list[str]) -> list[dict[str, Any]]:
    """A card is split when its text is distributed across more than one page.

    Sliding 20-character windows are matched per page; windows that match on
    several pages (repeated phrases) are ignored. A page counts when at least
    three windows are unique to it.
    """
    split: list[dict[str, Any]] = []
    for section_id, text in section_texts.items():
        if len(text) < 160:
            continue
        hits: dict[int, int] = {}
        for offset in range(0, max(1, len(text) - 20), 10):
            chunk = text[offset:offset + 20]
            pages = {index for index, page in enumerate(page_texts) if chunk in page}
            if len(pages) == 1:
                only = pages.pop()
                hits[only] = hits.get(only, 0) + 1
        occupied = sorted(index for index, count in hits.items() if count >= 3)
        if len(occupied) > 1:
            split.append({
                "section": section_id,
                "startPage": occupied[0] + 1,
                "endPage": occupied[-1] + 1,
            })
            continue
        # A short trailing fragment (for example one date tile) can be too small
        # to own three windows: detect it as the next page's opening text.
        if occupied:
            primary = max(hits, key=hits.get)
            if primary + 1 < len(page_texts):
                following = page_texts[primary + 1]
                words = text.split()
                for take in (2, 3, 4, 5, 6):
                    if len(words) < take:
                        break
                    suffix = " ".join(words[-take:])
                    if len(suffix) >= 8 and following.startswith(suffix):
                        split.append({
                            "section": section_id,
                            "startPage": primary + 1,
                            "endPage": primary + 2,
                            "fragment": suffix[:60],
                        })
                        break
    return split


def analyse(pdf_path: Path, html_path: Path | None = None) -> dict[str, Any]:
    document = pymupdf.open(pdf_path)
    pages: list[dict[str, Any]] = []
    all_text_parts: list[str] = []
    for index, page in enumerate(document):
        text = page.get_text("text")
        all_text_parts.append(text)
        blocks = [b for b in page.get_text("blocks") if b[4].strip()]
        height = page.rect.height
        bottom_band = height * 0.88
        last_block_bottom = max((b[3] for b in blocks), default=0)
        trailing = ""
        if blocks:
            last = max(blocks, key=lambda b: b[3])
            if last[3] >= bottom_band:
                trailing = last[4].strip()
        image = page.get_pixmap(dpi=72)
        samples = image.samples
        stride = image.n
        total = 0
        dark = 0
        for offset in range(0, len(samples), stride * 4):
            pixel = samples[offset:offset + 3]
            if len(pixel) < 3:
                continue
            value = 0.2126 * pixel[0] + 0.7152 * pixel[1] + 0.0722 * pixel[2]
            total += 1
            if value < 51:
                dark += 1
        links = page.get_links()
        unsafe = [item for item in links if item.get("uri") and not str(item["uri"]).startswith(("http://", "https://", "mailto:"))]
        pages.append({
            "page": index + 1,
            "textChars": len(text.strip()),
            "blocks": len(blocks),
            "blank": len(text.strip()) < 20 and len(blocks) == 0,
            "trailingBlockBottomRatio": round(last_block_bottom / height, 3),
            "trailingBlock": trailing[:80],
            "darkPixelRatio": round(dark / max(total, 1), 4),
            "links": len(links),
            "unsafeLinks": [item.get("uri") for item in unsafe],
        })
    document.close()

    pdf_text = re.sub(r"\s+", " ", " ".join(all_text_parts)).strip()
    from scripts.newsletter_studio.integrity import visible_text as _visible_content

    headings = _headings(html_path.read_text(encoding="utf-8")) if html_path else []
    pdf_compact = _compact(pdf_text)
    missing_headings = [h for h in headings if _compact(h) not in pdf_compact]
    html_source = html_path.read_text(encoding="utf-8") if html_path else ""
    html_visible_source = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html_source)
    html_text = _visible_content(html_visible_source) if html_source else ""
    coverage = round(len(pdf_text.replace(" ", "")) / len(html_text.replace(" ", "")), 4) if html_text else None
    section_texts = {
        section_id: re.sub(r"\s+", " ", _visible_content(data["html"])).strip()
        for section_id, data in extract_sections(html_source).items()
    } if html_source else {}
    page_texts = [re.sub(r"\s+", " ", t).strip() for t in all_text_parts]
    split_sections = _split_sections(section_texts, page_texts)

    findings: list[str] = []
    blank_pages = [p["page"] for p in pages if p["blank"]]
    if blank_pages:
        findings.append(f"blank pages: {blank_pages}")
    if missing_headings:
        findings.append(f"headings missing from PDF text: {missing_headings[:4]}")
    dark_pages = [p["page"] for p in pages if p["darkPixelRatio"] > 0.35]
    if dark_pages:
        findings.append(f"pages with >35% dark pixels: {dark_pages}")
    unsafe = [p["page"] for p in pages if p["unsafeLinks"]]
    if unsafe:
        findings.append(f"unsafe links on pages: {unsafe}")
    # Orphan heuristic: a page whose final block sits in the bottom band and is
    # a known section heading followed by no body text on that page.
    orphans = []
    page_texts = [re.sub(r"\s+", " ", p.get_text("text")).strip() for p in pymupdf.open(pdf_path)]
    for item in pages:
        trailing = item["trailingBlock"]
        if trailing and trailing in headings:
            body = page_texts[item["page"] - 1]
            remainder = body.split(trailing)[-1].strip() if trailing in body else ""
            if len(remainder) < 40:
                orphans.append({"page": item["page"], "heading": trailing})
    if orphans:
        findings.append(f"orphaned headings: {orphans}")
    if split_sections:
        findings.append(f"cards split across pages: {split_sections}")
    if coverage is not None and coverage < 0.9:
        findings.append(f"PDF text coverage below 90% of source ({coverage})")

    status = "PASS" if not findings else "WARN"
    return {
        "pdf": str(pdf_path),
        "pages": len(pages),
        "pageDetail": pages,
        "headingsChecked": len(headings),
        "missingHeadings": missing_headings,
        "textCoverage": coverage,
        "orphanedHeadings": orphans,
        "sectionsSplitAcrossPages": split_sections,
        "status": status,
        "findings": findings,
    }


def command_self_test() -> int:
    assert _visible_text("<p>a &amp; b</p>") == "a & b"
    assert _headings("<h1>X</h1><h2>Y <em>Z</em></h2>") == ["X", "Y Z"]
    print("PASS homeroom print-qa self-test")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="homeroom-print-qa", description=__doc__)
    parser.add_argument("--pdf")
    parser.add_argument("--html")
    parser.add_argument("--json")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return command_self_test()
    if not args.pdf:
        parser.error("--pdf is required")
    report = analyse(Path(args.pdf), Path(args.html) if args.html else None)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{report['status']} print-qa")
    for finding in report["findings"]:
        print(f"  ! {finding}")
    print(f"  pages={report['pages']} headings={report['headingsChecked']} coverage={report['textCoverage']}")
    if args.json:
        print(args.json)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
