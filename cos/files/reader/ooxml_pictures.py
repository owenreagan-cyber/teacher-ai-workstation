# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/ooxml_pictures.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Targeted OCR of pictures embedded in DOCX / PPTX packages (MFI 0.2.4).

Only pictures that may carry text the document's own text lacks are read: on a slide or page with
little text, or in a document whose text is sparse; at most Limits.max_ocr_images per document,
each bounded by bytes, pixels and time. Vector pictures (EMF, WMF, SVG) and photographs without
text are counted as visual content MFI did not interpret. Everything OCR reads is SCREENED for
privacy; only confident lines that the document's text lacks are kept.
"""
from __future__ import annotations

import posixpath
import time

from cos.files.reader.limits import Limits

VECTOR = (".emf", ".wmf", ".svg", ".emz", ".wmz")


def ocr_pictures(pkg, units: list[tuple[str, list[str], str]], limits: Limits) -> dict:
    """units: [(label, picture part names, the unit's own text)] in document order, each unit a
    slide or the whole document. Returns {"by_unit": {label: [kept lines]}, "counts": {...},
    "screen": all OCR text, "results": [public summaries]}."""
    from cos.files.reader.noocr import engines
    from cos.files.reader.noocr import targeted
    counts = {"ocr_seconds": 0.0, "images_seen": 0, "images_ocr_completed": 0, "images_not_run": 0, "vector_images": 0,
              "images_skipped": 0, "lines_kept": 0, "duplicates_suppressed": 0, "visual_regions_uninterpreted": 0,
              # 0.2.6: a picture is REGION-detected (it is there) and never interpreted (what it shows)
              "visual_regions_interpreted": 0, "ocr_retry_passes": 0, "ocr_disagreement_pages": 0,
              "columns_pictures": 0}
    by_engine: dict = {}
    by_unit, screen, results, seen = {}, [], [], set()
    can = bool(limits.ocr and engines.tesseract()[0])
    started = time.monotonic()
    for label, parts, own_text in units:
        for part in parts:
            if part in seen:
                continue
            seen.add(part)
            counts["images_seen"] += 1
            ext = posixpath.splitext(part)[1].lower()
            if ext in VECTOR:
                counts["vector_images"] += 1
                counts["visual_regions_uninterpreted"] += 1
                continue
            if (not can or counts["images_ocr_completed"] >= limits.max_ocr_images
                    or time.monotonic() - started > limits.ocr_seconds_per_file):
                counts["images_not_run"] += 1
                continue
            data = pkg.read_binary(part, limits.max_image_bytes)
            if data is None:
                counts["images_skipped"] += 1
                continue
            r = targeted.ocr_image(data)
            if r.get("skipped"):
                counts["images_skipped"] += 1
                results.append({"unit": label, **targeted.public(r)})
                continue
            counts["images_ocr_completed"] += 1
            counts["ocr_seconds"] = round(counts["ocr_seconds"] + float(r.get("seconds") or 0), 2)
            kept, dup = targeted._dedupe(r.get("kept_lines", []), own_text)
            counts["lines_kept"] += len(kept)
            counts["ocr_retry_passes"] += int(r.get("retry_passes") or 0)
            counts["ocr_disagreement_pages"] += int(bool(r.get("disagreement")))
            counts["columns_pictures"] += int((r.get("layout") or {}).get("columns", 1) > 1)
            for ln in kept:
                by_engine[ln.engine or "tesseract"] = by_engine.get(ln.engine or "tesseract", 0) + 1
            counts["duplicates_suppressed"] += r.get("duplicates_suppressed", 0) + (len(r.get("kept_lines", [])) - len(kept))
            if not kept:
                counts["visual_regions_uninterpreted"] += 1    # a picture without readable text
            by_unit.setdefault(label, []).extend(ln.text for ln in kept)
            screen.append(r.get("screen_text", ""))
            results.append({"unit": label, **targeted.public(r)})
    counts["lines_by_engine"] = by_engine
    for eng, k in by_engine.items():
        counts[f"lines_kept_{eng}"] = k
    return {"by_unit": by_unit, "counts": counts, "screen": "\n".join(screen), "results": results[:60]}
