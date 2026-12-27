# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/pdf.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""PDF extraction: Poppler (pdfinfo, pdftotext, pdfimages, pdftoppm) with qpdf for form fields and
targeted local OCR (MFI 0.2.4). pypdf is used only if it is installed (it is not in MFI's
environment). PyMuPDF is deliberately not used (AGPL).

Privacy screening (unchanged rule, extended inputs): up to Limits.privacy_scan_pages pages of native
text, plus the text OCR read, plus form-field names and values, are SCREENED. A page with no text
layer counts as screened only when OCR read it with high confidence and its marks are explained by
recognised text (mfi.ocr.targeted.screened_ok); otherwise the inspection stays PARTIAL and nothing
content-derived is kept (privacy state UNKNOWN), exactly as before 0.2.4.

What is KEPT for a CLEAR document (0.2.4): reading-order text of the analysed pages (bounded by
Limits.max_text_chars), OCR text MFI recognised with confidence >= 60 that the text layer lacks,
page headings, and a structural outline (per page: characters, headings, columns, worksheet
signals, image coverage, OCR statistics). Form-field VALUES are screened, never kept. Before 0.2.4
only the first page with text was kept, read in physical-layout order (two columns interleaved).

Poppler and qpdf never receive the user's path: MFI opens the file itself (O_NOFOLLOW, dataless
refused, identity pinned to the inventoried inode) and passes the open descriptor as /dev/fd/N.
"""
from __future__ import annotations

import os
import time

from cos.files.reader.limits import Limits
from cos.files.reader import pdf_layout as pl
from cos.files.reader.base import (DEPENDENCY_MISSING, DISABLED_FOR_SAFETY, ENCRYPTED, FAILED, INSPECTION_COMPLETE,
                                 INSPECTION_NONE, INSPECTION_PARTIAL, NEEDS_OCR, OK, Extractor, bound_text,
                                 module_available, which)
from cos.files.reader.safety import ToolOutputTooLarge, UnsafeHandoff, open_user_fd, open_user_file_readonly, run_tool_on_fd

PDF_MAGIC = b"%PDF-"
INFO_KEYS = ("Title", "Author", "Subject", "Creator", "Producer", "Pages", "Encrypted", "Page size", "PDF version",
             "CreationDate", "ModDate", "Form", "Tagged")
LAYOUT_CHUNK = 10                  # pages per pdftotext -bbox-layout call (keeps each output bounded)
MIN_PAGE_CHARS = 1                 # a page with no native character has no text layer
IMAGE_TEXT_COVERAGE = 0.25         # a picture covering this share of a page may carry text ...
VISUAL_CHECK_PX = 700              # longest side of the small render used only to find unexplained ink
IMAGE_TEXT_MAX_CHARS = 800         # ... worth OCR when the page's native text is shorter than this
MAX_STRUCTURE_PAGES = 60
VISUAL_REGIONS_LISTED = 6          # visual regions listed per page in the public structure


class PdfExtractor(Extractor):
    name = "pdf"
    version = "6"   # 0.2.6: 1-4 column reading order, sidebars, footnotes, OCR line order, provenance, regions, heading_pages
    extensions = (".pdf",)

    def backend(self) -> str | None:
        if which("pdftotext") and which("pdfinfo"):
            return "poppler"
        if module_available("pypdf"):
            return "pypdf"
        return None

    def availability(self):
        b = self.backend()
        return (True, b) if b else (False, "neither Poppler pdftotext/pdfinfo nor pypdf is installed")

    def extract(self, path, limits, expect=None):
        b = self.backend()
        if not b:
            return self.result(DEPENDENCY_MISSING, error=self.availability()[1])
        if b == "pypdf":  # pragma: no cover - pypdf is not installed in MFI's environment
            r = self._pypdf(path, limits, expect)
        else:
            fd = open_user_fd(path, expect)
            try:
                if os.pread(fd, 1024, 0).find(PDF_MAGIC) == -1:
                    return self.result(FAILED, error="not a PDF (missing %PDF- header)")
                try:
                    r = self._poppler(fd, limits)
                except UnsafeHandoff as e:
                    return self.result(DISABLED_FOR_SAFETY, error=f"external PDF tools disabled: {e}")
            finally:
                os.close(fd)
        r.metadata["backend"] = b
        return r

    # ------------------------------------------------------------------ pypdf
    def _pypdf(self, path, limits, expect):  # pragma: no cover - pypdf is not installed in MFI's environment
        import pypdf
        with open_user_file_readonly(path, expect) as f:
            if f.read(1024).find(PDF_MAGIC) == -1:
                return self.result(FAILED, error="not a PDF (missing %PDF- header)")
            f.seek(0)
            reader = pypdf.PdfReader(f)
            if reader.is_encrypted:
                return self.result(ENCRYPTED, unit_count=None, unit_kind="pages")
            info = reader.metadata or {}
            title = (info.get("/Title") or "").strip() or None
            pages = len(reader.pages)
            first = reader.pages[0].extract_text() if pages else ""
        meta = {k.lstrip("/"): str(v)[:200] for k, v in dict(info).items() if k in ("/Title", "/Subject",
                                                                                   "/Creator", "/Producer")}
        body, trunc = bound_text(first, limits)
        return self.result(OK if body else NEEDS_OCR, title=title, text=body or None, truncated=trunc, unit_count=pages,
                           unit_kind="pages", metadata=meta, inspection=INSPECTION_PARTIAL,
                           screened=f"pages 1/{pages}", privacy_text=first)

    # ------------------------------------------------------------------ Poppler (descriptor handoff)
    def _run(self, tool: str, before: list[str], fd: int, after: list[str], limits: Limits):
        return run_tool_on_fd([which(tool), *before], fd, after, timeout=limits.tool_timeout_s,
                              max_output=limits.tool_max_output_bytes)

    def _poppler(self, fd: int, limits: Limits):
        info = self._run("pdfinfo", ["-enc", "UTF-8"], fd, [], limits)
        out = info.stdout.decode("utf-8", errors="replace")
        meta = {}
        for line in out.splitlines():
            k, sep, v = line.partition(":")
            if sep and k.strip() in INFO_KEYS:
                meta[k.strip()] = v.strip()[:200]
        if info.returncode != 0:
            err = info.stderr.decode("utf-8", errors="replace").strip().splitlines()
            if any("Incorrect password" in e or "encrypted" in e.lower() for e in err):
                return self.result(ENCRYPTED, unit_kind="pages")
            return self.result(FAILED, error=f"pdfinfo exit {info.returncode}", metadata=meta)
        try:
            pages = int(meta.get("Pages", "0"))
        except ValueError:
            pages = None
        last = min(pages, limits.privacy_scan_pages) if pages else limits.privacy_scan_pages
        whole = True
        try:
            txt = self._run("pdftotext", ["-f", "1", "-l", str(max(1, last)), "-enc", "UTF-8", "-layout"], fd,
                            ["-"], limits)
        except ToolOutputTooLarge:
            # Too much text to screen within the output cap: keep page 1 only, inspection PARTIAL.
            whole = False
            txt = self._run("pdftotext", ["-f", "1", "-l", "1", "-enc", "UTF-8", "-layout"], fd, ["-"], limits)
        if txt.returncode != 0:
            return self.result(FAILED, error=f"pdftotext exit {txt.returncode}", unit_count=pages,
                               unit_kind="pages", metadata=meta)
        title = meta.get("Title") or None
        screen_pages = txt.stdout.decode("utf-8", errors="replace").split("\f")
        # pdftotext ends with a form feed, so the last split element is empty: ignore it.
        if len(screen_pages) > 1 and not screen_pages[-1].strip():
            screen_pages = screen_pages[:-1]
        screened_n = (min(pages or 0, limits.privacy_scan_pages) if whole else 1)
        complete = bool(whole and pages and pages <= limits.privacy_scan_pages)
        return self._analyse(fd, limits, title, screen_pages, pages, meta, complete, screened_n)

    # ------------------------------------------------------------------ 0.2.4 layout + OCR
    def _layout(self, fd, limits, n_pages):
        """Reading-order pages with word boxes for the first layout_pages pages (chunked, bounded)."""
        pages, partial = {}, False
        upto = min(n_pages, limits.layout_pages)
        for first in range(1, upto + 1, LAYOUT_CHUNK):
            lastp = min(upto, first + LAYOUT_CHUNK - 1)
            try:
                r = self._run("pdftotext", ["-bbox-layout", "-enc", "UTF-8", "-f", str(first), "-l", str(lastp)], fd,
                              ["-"], limits)
            except (ToolOutputTooLarge, OSError):
                partial = True
                continue
            if r.returncode != 0:
                partial = True
                continue
            for p in pl.parse_bbox_layout(r.stdout.decode("utf-8", "replace"), first_page=first):
                pages[p.number] = p
        return pages, partial or n_pages > limits.layout_pages

    def _images(self, fd, limits, n_pages):
        if not which("pdfimages"):
            return {}
        try:
            r = self._run("pdfimages", ["-list", "-f", "1", "-l", str(min(n_pages, limits.privacy_scan_pages))], fd,
                          [], limits)
        except (ToolOutputTooLarge, OSError):
            return {}
        return pl.parse_pdfimages_list(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else {}

    def _form(self, fd, limits):
        if not which("qpdf"):
            return None
        try:
            r = self._run("qpdf", ["--json=2", "--json-key=acroform"], fd, [], limits)
        except (ToolOutputTooLarge, OSError):
            return {"fields": None, "error": "form inventory exceeded limits", "screen": ""}
        if r.returncode not in (0, 3):      # 3: qpdf succeeded with warnings
            return {"fields": None, "error": f"qpdf exit {r.returncode}", "screen": ""}
        return pl.parse_qpdf_acroform(r.stdout.decode("utf-8", "replace"))

    def _analyse(self, fd, limits, title, screen_pages, pages, meta, complete, screened_n):
        n = len(screen_pages)
        layout, layout_partial = self._layout(fd, limits, n) if n else ({}, False)
        images = self._images(fd, limits, n) if n else {}
        form = self._form(fd, limits) if meta.get("Form", "none").lower() not in ("none", "") else None
        # ---- which pages need OCR (targeted): no text layer first, then picture-heavy, text-thin pages
        need = []
        for i, t in enumerate(screen_pages, 1):
            if len(t.strip()) < MIN_PAGE_CHARS:
                need.append((0, i, "no_text_layer"))
            elif i <= limits.layout_pages:
                pg = layout.get(i)
                area = (pg.width * pg.height) if pg else 612.0 * 792.0
                cov = (images.get(i) or {}).get("area_pt2", 0.0) / area
                if cov >= IMAGE_TEXT_COVERAGE and len(t.strip()) < IMAGE_TEXT_MAX_CHARS:
                    need.append((1, i, "text_in_picture"))
        need.sort()
        ocr_results: dict[int, dict] = {}
        ocr_skipped = 0
        from cos.files.reader.noocr import engines
        from cos.files.reader.noocr import targeted
        can_ocr = bool(limits.ocr and engines.tesseract()[0] and which("pdftoppm"))
        started = time.monotonic()
        for _, i, reason in need:
            if (not can_ocr or len(ocr_results) >= limits.max_ocr_pages
                    or time.monotonic() - started > limits.ocr_seconds_per_file):
                ocr_skipped += 1
                continue
            pg = layout.get(i)
            boxes = tuple((ln.x0 / pg.width, ln.y0 / pg.height, ln.x1 / pg.width, ln.y1 / pg.height)
                          for ln in pg.lines) if pg else ()
            r = targeted.ocr_pdf_page(fd, i, native_text=screen_pages[i - 1], native_boxes=boxes,
                                      deadline=started + limits.ocr_seconds_per_file)
            r["reason"] = reason
            if reason == "no_text_layer":
                r["screened"] = targeted.screened_ok(r)
            ocr_results[i] = r
        # ---- visual check (0.2.4): text-thin pages that were not OCR'd may carry drawings, maps or
        # diagrams. A small gray render shows ink no text box explains; MFI reports such regions as
        # NOT INTERPRETED and never guesses their meaning. Bounded by page count and time; no OCR.
        visual: dict[int, float] = {}
        visual_regions: dict[int, dict] = {}
        t_visual = time.monotonic()
        if limits.ocr and which("pdftoppm"):
            from cos.files.reader.noocr import raster
            for i, t in enumerate(screen_pages, 1):
                if (len(visual) >= limits.max_ocr_pages or i in ocr_results or i > limits.layout_pages
                        or time.monotonic() - started > limits.ocr_seconds_per_file):
                    continue
                pg = layout.get(i)
                # text-thin pages, and (0.2.6) pages that carry an embedded picture: its box is both a
                # visual region to report and the place a caption belongs to
                if not pg or (len(t.strip()) >= IMAGE_TEXT_MAX_CHARS and not (images.get(i) or {}).get("images")):
                    continue
                try:
                    w, h, pix = raster.parse_pgm(raster.render_pdf_page(fd, i, fmt="pgm", max_px=VISUAL_CHECK_PX))
                except Exception:  # noqa: BLE001 - a render failure leaves the page unchecked, nothing more
                    continue
                boxes = [(ln.x0 / pg.width, ln.y0 / pg.height, ln.x1 / pg.width, ln.y1 / pg.height) for ln in pg.lines]
                cells = raster.ink_cells(w, h, pix)
                visual[i] = round(raster.unexplained_ink(cells, boxes), 3)
                visual_regions[i] = raster.ink_regions(cells, boxes)
                # region detection helps the reading-order analysis recognise captions; regions are
                # never described
                pg.figures = [(g["bbox"][0] * pg.width, g["bbox"][1] * pg.height, g["bbox"][2] * pg.width,
                               g["bbox"][3] * pg.height) for g in visual_regions[i]["regions"] if g["area"] >= 0.02]
        visual_seconds = time.monotonic() - t_visual
        # ---- per-page text in reading order, plus confident OCR text the text layer lacks
        kept_pages, structure, ocr_screen = [], [], []
        edges = pl.repeated_edge_lines([layout.get(i) for i in sorted(layout)])
        for i, raw in enumerate(screen_pages, 1):
            pg = layout.get(i)
            text = pg.text() if pg else raw.strip()
            o = ocr_results.get(i)
            if o:
                ocr_screen.append(o.get("screen_text", ""))
                extra = "\n".join(ln.text for ln in o.get("kept_lines", []))
                if extra:
                    text = (text + "\n" + extra).strip() if text else extra
            kept_pages.append(text)
            if i <= MAX_STRUCTURE_PAGES:
                area = (pg.width * pg.height) if pg else 612.0 * 792.0
                s = pl.page_summary(pg, text, number=i, images=images.get(i), page_area=area, first=i == 1)
                s["source"] = ("ocr" if o and len(raw.strip()) < MIN_PAGE_CHARS and o.get("lines_kept")
                               else "text+ocr" if o and o.get("lines_kept") else "text" if raw.strip() else "none")
                if o and o.get("kept_lines") and (s["source"] == "ocr" or not s["headings"]):
                    # headings read from the page image: confident lines set clearly larger than the rest
                    kl = o["kept_lines"]
                    med = _median([x.height for x in kl])
                    big = [ln.text for ln in kl if ln.conf >= 85 and len(ln.text) <= 90 and ln.height >= 1.25 * med]
                    if not big and i == 1 and kl[0].conf >= 85 and len(kl[0].text) <= 90:
                        big = [kl[0].text]
                    s["headings"] = big[:3] + [h for h in s["headings"] if h not in big][: (0 if s["source"] == "ocr" else 2)]
                if edges:          # 0.2.5: a running header or footer is not a heading
                    s["headings"] = [h for h in s["headings"] if not pl.is_edge_line(h, edges)]
                if o:
                    s["ocr"] = targeted.public(o)
                    lay = o.get("layout") or {}
                    if lay.get("columns", 1) > s.get("columns", 1) and s["source"] in ("ocr", "text+ocr"):
                        s["columns"] = lay["columns"]          # a scanned page read in columns
                    for k in ("sidebars", "footnotes", "captions", "rotated"):
                        if lay.get(k):
                            s[k] = max(s.get(k, 0), lay[k])
                if visual.get(i, 0) > targeted.VISUAL_FLAG_UNEXPLAINED:
                    s["visual_uninterpreted"] = visual[i]
                # REGION DETECTION (0.2.6): where unexplained ink is, never what it is
                regs = o.get("visual_regions") if o else (visual_regions.get(i) or {}).get("regions")
                if regs:
                    s["visual_regions"] = regs[:VISUAL_REGIONS_LISTED]
                    s["visual_regions_interpreted"] = 0
                structure.append(s)
        # ---- privacy completeness: a blank page is screened only by confident, explained OCR
        blank = [i for i, t in enumerate(screen_pages, 1) if len(t.strip()) < MIN_PAGE_CHARS]
        unscreened = [i for i in blank if not (ocr_results.get(i) or {}).get("screened")]
        # 0.2.4 review H2: a page MFI itself flagged as mostly picture with thin text was not
        # screened if its picture text was never read (OCR limit, time, --no-ocr, no Tesseract)
        unread_pictures = [i for _, i, reason in need if reason == "text_in_picture"
                           and (i not in ocr_results or (ocr_results[i] or {}).get("error"))]
        if unscreened or unread_pictures:
            complete = False
        screened = f"pages {screened_n}/{pages if pages is not None else '?'}"
        if unread_pictures:
            screened += f" ({len(unread_pictures)} picture page(s) not read by OCR)"
        if blank:
            screened += (f" ({len(blank) - len(unscreened)} of {len(blank)} without a text layer screened by OCR"
                         + (f"; {len(unscreened)} not screened" if unscreened else "") + ")")
        if form and form.get("fields") is None:
            complete = False
        ocr_counts = {"pages_with_text_layer": n - len(blank), "pages_needing_ocr": len(need),
                      "pages_ocr_completed": sum(1 for r in ocr_results.values() if not r.get("error")),
                      "pages_ocr_not_run": ocr_skipped,
                      "pages_screened_by_ocr": sum(1 for i in blank if (ocr_results.get(i) or {}).get("screened")),
                      "lines_kept": sum(r.get("lines_kept", 0) for r in ocr_results.values()),
                      "duplicates_suppressed": sum(r.get("duplicates_suppressed", 0) for r in ocr_results.values()),
                      "visual_regions_uninterpreted": sum(1 for r in ocr_results.values()
                                                          if (r.get("unexplained_ink") or 0) > targeted.VISUAL_FLAG_UNEXPLAINED)
                      + sum(1 for s in structure if s.get("image_coverage", 0) >= 0.15 and "ocr" not in s
                            and "visual_uninterpreted" not in s)
                      + sum(1 for s in structure if "visual_uninterpreted" in s),
                      "pages_visual_checked": len(visual),
                      "multi_column_pages": sum(1 for s in structure if s.get("columns", 1) > 1),
                      # 0.2.6 reading order: pages by number of side-by-side regions, and the structures found
                      "three_column_pages": sum(1 for s in structure if s.get("columns", 1) == 3 and not s.get("sidebars")),
                      "four_column_pages": sum(1 for s in structure if s.get("columns", 1) >= 4),
                      "sidebar_pages": sum(1 for s in structure if s.get("sidebars")),
                      "footnote_pages": sum(1 for s in structure if s.get("footnotes")),
                      "caption_blocks": sum(s.get("captions", 0) for s in structure),
                      "rotated_label_lines": sum(s.get("rotated", 0) for s in structure),
                      # 0.2.6 visual regions: detected (where), never interpreted (what)
                      "visual_regions_detected": sum(len(s.get("visual_regions", [])) for s in structure),
                      "visual_regions_interpreted": 0,
                      "layout_pages": len(layout), "layout_partial": bool(layout_partial),
                      # 0.2.5: work done, for the scan-wide OCR and rendering budgets
                      "ocr_seconds": round(sum(float(r.get("seconds") or 0) for r in ocr_results.values())
                                           + visual_seconds, 2),
                      "render_pages": sum(int(r.get("renders") or 1) for r in ocr_results.values()) + len(visual),
                      # 0.2.6 provenance and engine disagreement
                      "ocr_retry_passes": sum(int(r.get("retry_passes") or 0) for r in ocr_results.values()),
                      "low_conf_regions": sum(int(r.get("low_conf_regions") or 0) for r in ocr_results.values()),
                      "ocr_disagreement_pages": sum(1 for r in ocr_results.values() if r.get("disagreement")),
                      "disagreement_regions": sum(int((r.get("agreement_regions") or {}).get("disagree") or 0)
                                                  for r in ocr_results.values())}
        by_engine: dict = {}
        for r in ocr_results.values():
            for eng, k in (r.get("lines_by_engine") or {}).items():
                by_engine[eng] = by_engine.get(eng, 0) + k
        ocr_counts["lines_by_engine"] = by_engine
        for eng, k in by_engine.items():      # flat copies: a dict does not survive the content-free retention rules
            ocr_counts[f"lines_kept_{eng}"] = k
        confs = [r["primary"]["mean_conf"] for r in ocr_results.values() if r.get("primary", {}).get("mean_conf")]
        if confs:
            ocr_counts["mean_conf"] = round(sum(confs) / len(confs), 1)
        agree = [r["agreement"] for r in ocr_results.values() if r.get("agreement") is not None]
        if agree:
            ocr_counts["engine_agreement_min"] = min(agree)
        meta["ocr_counts"] = ocr_counts
        meta["layout"] = {"pages": n, "name_line": any(s.get("name_line") for s in structure),
                          "date_line": any(s.get("date_line") for s in structure),
                          "score_line": any(s.get("score_line") for s in structure),
                          "blanks": sum(s.get("blanks", 0) for s in structure),
                          "numbered": sum(s.get("numbered", 0) for s in structure),
                          "choices": sum(s.get("choices", 0) for s in structure),
                          "words": sum(s.get("words", 0) for s in structure),
                          "median_line_pt": _median([s.get("median_line_pt", 0) for s in structure
                                                     if s.get("median_line_pt")]) or 0.0,
                          "images": sum(s.get("images", 0) for s in structure),
                          # 0.2.5 structure clues (counts only)
                          "landscape_pages": sum(1 for s in structure if s.get("landscape")),
                          "structure_pages": len(structure),
                          "key_marker": sum(s.get("key_marker", 0) for s in structure),
                          "key_marker_pages": sum(1 for s in structure if s.get("key_marker")),
                          "teacher_notes": sum(s.get("teacher_notes", 0) for s in structure),
                          "copyright": any(s.get("copyright") for s in structure),
                          "running_header_lines": len(edges)}
        if form:
            meta["form"] = {"fields": form.get("fields"), "filled": form.get("filled"), "names": form.get("names", [])}
        privacy_text = "\n".join(screen_pages + ocr_screen + [(form or {}).get("screen", "")])
        first_idx = next((i for i, t in enumerate(kept_pages) if t.strip()), None)
        if first_idx is None:
            meta["text_scope"] = "no text layer" + ("; OCR found no confident text" if ocr_results else "")
            meta["structure"] = structure
            why = ("no text layer on the screened pages; OCR " +
                   ("found no confident text" if ocr_results else "is unavailable or disabled" if not can_ocr
                    else "was not run (limits)"))
            return self.result(NEEDS_OCR, title=title, unit_count=pages, unit_kind="pages", metadata=meta,
                               error=why, inspection=INSPECTION_COMPLETE if complete else INSPECTION_NONE,
                               screened=screened + " (no text found)", privacy_text=privacy_text)
        body, trunc = bound_text("\n\n".join(t for t in kept_pages if t.strip()), limits)
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        if lines:
            meta["first_line"] = lines[0][:200]
        heads: list[str] = []
        head_pages: list[int] = []
        for s_ in structure:
            for h in s_.get("headings", [])[: (5 if s_["n"] == 1 else 2)]:
                if h not in heads:
                    heads.append(h[:120])
                    head_pages.append(s_["n"])
        # the document's opening lines (its title block, often set small: "Math 4 - Lesson 12") are
        # heading evidence too, as in 0.2.3; name/date lines and answer blanks are not
        opening = [x for x in (pl.without_fields(ln)[:120] for ln in lines[:3] if len(ln) <= 160)
                   if len(x.split()) >= 2 and not pl.is_edge_line(x, edges)]
        first_page = first_idx + 1
        extra = [ln for ln in opening if ln not in heads]
        headings = (heads + extra)[: limits.max_units]
        # 0.2.6: the 1-based page of each heading, index for index, so a late "Answer Key" page is told
        # apart from the opening headings
        meta["heading_pages"] = (head_pages + [first_page] * len(extra))[: limits.max_units]
        meta["headings"] = headings
        if edges:   # 0.2.5: running header / footer lines, kept apart (identifier evidence, not headings)
            seen_keys, running = set(), []
            for i in sorted(layout):
                for ln in layout[i].lines:
                    k = pl._edge_key(ln.text)
                    if k in edges and k not in seen_keys and len(running) < 5:
                        seen_keys.add(k)
                        running.append(ln.text[:120])
            meta["running_headers"] = running
        meta["text_scope"] = (f"{sum(1 for t in kept_pages if t.strip())} page(s) in reading order"
                              + (", OCR text added" if ocr_counts["lines_kept"] else ""))
        meta["structure"] = structure
        return self.result(OK, title=title, text=body, truncated=trunc, unit_count=pages,
                           unit_kind="pages", metadata=meta,
                           inspection=INSPECTION_COMPLETE if complete else INSPECTION_PARTIAL,
                           screened=screened, privacy_text=privacy_text, headings=headings)


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0
