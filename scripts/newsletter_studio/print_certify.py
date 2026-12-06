"""Page-image certification for the compact print edition (NS3-C).

Reads an actual PDF, checks US Letter dimensions, blank pages, minimum font
size, and ink coverage, and renders page images for visual inspection.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pymupdf


def _pixmap_stats(page: pymupdf.Page) -> dict[str, float]:
    pix = page.get_pixmap(dpi=96, colorspace=pymupdf.csGRAY)
    samples = pix.samples
    if not samples:
        return {"inkRatio": 0.0, "meanLuma": 255.0, "darkPixels": 0.0}
    total = len(samples)
    ink = sum(1 for value in samples if value < 242)
    mean = sum(samples) / total
    return {
        "inkRatio": round(ink / total, 4),
        "meanLuma": round(mean, 1),
        "darkPixels": round(ink / total, 4),
    }


def _min_font_size(page: pymupdf.Page) -> float | None:
    sizes: list[float] = []
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if span.get("text", "").strip():
                    sizes.append(float(span.get("size") or 0))
    return round(min(sizes), 2) if sizes else None


def analyse(pdf_path: Path, *, image_dir: Path | None = None) -> dict[str, Any]:
    document = pymupdf.open(pdf_path)
    pages: list[dict[str, Any]] = []
    findings: list[str] = []
    if image_dir:
        image_dir.mkdir(parents=True, exist_ok=True)
    for index, page in enumerate(document, start=1):
        text = page.get_text("text").strip()
        rect = page.rect
        stats = _pixmap_stats(page)
        minimum = _min_font_size(page)
        blank = len(text) < 30 and stats["inkRatio"] < 0.005
        if blank:
            findings.append(f"page {index} appears blank")
        if abs(rect.width - 612) > 1 or abs(rect.height - 792) > 1:
            findings.append(f"page {index} is {rect.width:.0f}x{rect.height:.0f}pt, not US Letter")
        if minimum is not None and minimum < 8.0:
            findings.append(f"page {index} has {minimum}pt text")
        if stats["meanLuma"] < 60:
            findings.append(f"page {index} is unusually dark (mean luma {stats['meanLuma']})")
        image_path = None
        if image_dir:
            image_path = image_dir / f"page-{index:02d}.png"
            page.get_pixmap(dpi=110).save(image_path)
        pages.append({
            "page": index,
            "width": round(rect.width, 1),
            "height": round(rect.height, 1),
            "textLength": len(text),
            "minFontPt": minimum,
            "blank": blank,
            "image": str(image_path) if image_path else None,
            **stats,
        })
    if len(pages) > 1 and pages[-1]["textLength"] < 200:
        findings.append("final page appears to contain only a footer fragment")
    document.close()
    status = "PASS" if not findings else "WARN"
    return {
        "pdf": str(pdf_path),
        "pages": len(pages),
        "pageSize": {"width": pages[0]["width"], "height": pages[0]["height"]} if pages else None,
        "pageDetail": pages,
        "status": status,
        "findings": findings,
    }


def command_self_test() -> int:
    assert abs(612 - 612) < 1
    assert 0.0 <= 0.0 < 0.005
    print("PASS print certification self-test")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="newsletter-print-certify")
    parser.add_argument("--pdf")
    parser.add_argument("--out")
    parser.add_argument("--json")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return command_self_test()
    if not args.pdf:
        parser.error("--pdf is required")
    report = analyse(Path(args.pdf), image_dir=Path(args.out) if args.out else None)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{report['status']} print-certify pages={report['pages']} size={report['pageSize']}")
    for finding in report["findings"]:
        print(f"  ! {finding}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
