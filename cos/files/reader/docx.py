# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/docx.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Word (.docx) extraction: python-docx when installed, else the bounded stdlib OOXML reader.

Extracts the title (core properties, else Title style, else first heading), headings and
paragraphs (0.2.4: up to MAX_PARAGRAPHS, bounded by Limits.max_text_chars), table header rows,
form-control counts, worksheet signals, and text OCR'd from embedded pictures (targeted: see
cos.files.reader.ooxml_pictures). Legacy binary .doc is reported UNSUPPORTED.

MFI 0.2: up to Limits.privacy_scan_paragraphs body paragraphs plus headers, footers,
footnotes, endnotes and comments are SCREENED for sensitive content (never stored); only the
first MAX_PARAGRAPHS paragraphs are kept. Anything beyond the screening limits makes the
inspection PARTIAL.
"""
from __future__ import annotations

from cos.files.reader.base import (EMPTY, FAILED, INSPECTION_COMPLETE, INSPECTION_PARTIAL, OK, Extractor, bound_text,
                                 module_available)
from cos.files.reader.ooxml import NS, OoxmlError, OoxmlPackage, paragraph_texts

W = "{%s}" % NS["w"]
MAX_PARAGRAPHS = 400            # 0.2.4: paragraphs kept (the text is also bounded by Limits.max_text_chars)
SPARSE_TEXT_CHARS = 2500        # a document with less text than this may carry its content in pictures


TITLE_FALLBACK_CHARS = 120     # a longer first paragraph is prose, not a title


class DocxExtractor(Extractor):
    name = "docx"
    version = "4"
    extensions = (".docx", ".docm", ".dotx")

    def availability(self):
        return True, "python-docx" if module_available("docx") else "stdlib-ooxml"

    def extract(self, path, limits, expect=None):
        backend = self.availability()[1]
        side, complete, extra = "", False, {}
        try:
            if backend == "python-docx":  # pragma: no cover - not installed in MFI 0.1
                title, headings, paras = self._python_docx(path)
            else:
                title, headings, paras, side, complete, extra = self._stdlib(path, limits, expect)
        except OoxmlError as e:
            return self.result(FAILED, error=str(e), metadata={"backend": backend})
        if not headings:
            # MFI 0.2.2: most real documents type their title as a plain first paragraph (no
            # Heading style); a short first line is used as heading evidence (as for PDFs)
            first = next((p.strip() for p in paras if p and p.strip()), "")
            if first and len(first) <= TITLE_FALLBACK_CHARS:
                headings = [first]
        text = "\n".join(paras[:MAX_PARAGRAPHS])
        pics = extra.get("pictures") or {}
        ocr_lines = (pics.get("by_unit") or {}).get("document", [])
        if ocr_lines:
            text = (text + "\n" + "\n".join(ocr_lines)).strip()
        side = side + "\n" + (pics.get("screen") or "") + "\n" + extra.get("form_screen", "")
        body, trunc = bound_text(text, limits)
        from cos.files.reader.pdf_layout import printable_signals
        hidx = extra.get("heading_index") or []
        total = max(1, len(paras))
        # a .docx has no fixed pages: 1 = the opening 40% of the paragraphs, 2 = a later part (0.2.6)
        pages = ([1 if i / total < 0.4 else 2 for i in hidx] if len(hidx) == len(headings) else
                 [1] * len(headings))
        meta = {"backend": backend, "headings": headings[: limits.max_units],
                "heading_pages": pages[: limits.max_units],
                "layout": printable_signals(text), "tables": extra.get("tables", 0),
                "table_headers": extra.get("table_headers", []), "form_controls": extra.get("form_controls", 0)}
        if pics:
            meta["ocr_counts"] = pics["counts"]
            meta["pictures"] = pics["results"]
        insp = INSPECTION_COMPLETE if complete else INSPECTION_PARTIAL
        screened = (f"paragraphs {len(paras)}" + ("" if complete else "+ (screening limit)")
                    + "; headers, footers, notes and comments")
        if not body and not title:
            return self.result(EMPTY, metadata=meta, inspection=insp, screened=screened, privacy_text=side)
        return self.result(OK, title=title, text=body, truncated=trunc or len(paras) > MAX_PARAGRAPHS,
                           unit_count=len(paras), unit_kind="paragraphs", metadata=meta, inspection=insp,
                           screened=screened, privacy_text="\n".join(paras) + "\n" + side,
                           headings=headings[: limits.max_units])

    def _stdlib(self, path, limits, expect=None):
        from cos.files.reader.ooxml_pictures import ocr_pictures
        with OoxmlPackage(path, limits, expect) as pkg:
            core = pkg.core_title()
            root = pkg.xml("word/document.xml")
            side, side_complete = pkg.screening_text(
                r"word/(header|footer)\d*\.xml|word/(footnotes|endnotes|comments)\.xml")
            own = " ".join(t for t in root.itertext() if t and t.strip())[:200_000]
            pictures = pkg.picture_parts("word/document.xml", root)
            # sparse text: every picture (bounded) may carry the content; otherwise the first two
            # (title graphics, banners) only
            chosen = pictures if len(own) < SPARSE_TEXT_CHARS else pictures[:2]
            pics = ocr_pictures(pkg, [("document", chosen, own)], limits) if pictures else None
            if pics is not None:
                pics["counts"]["images_seen"] = len(pictures)
                pics["counts"]["images_not_selected"] = len(pictures) - len(chosen)
        tables = list(root.iter(W + "tbl"))
        table_headers = []
        for tbl in tables[:5]:
            row = tbl.find(W + "tr")
            if row is not None:
                cells = [" ".join(x.text or "" for x in tc.iter(W + "t")).strip()[:60] for tc in row.findall(W + "tc")]
                table_headers.append([c for c in cells if c][:8])
        form_controls = sum(1 for _ in root.iter(W + "sdt")) + sum(
            1 for el in root.iter(W + "instrText") if (el.text or "").strip().upper().startswith(("FORMTEXT", "FORMCHECKBOX",
                                                                                                    "FORMDROPDOWN")))
        extra = {"pictures": pics, "tables": len(tables), "table_headers": table_headers,
                 "form_controls": form_controls}
        headings, paras, style_title = [], [], None
        complete = side_complete
        for p, t in paragraph_texts(root, W + "p", W + "t"):
            t = t.strip()
            if not t:
                continue
            style_el = p.find(f"{W}pPr/{W}pStyle")
            style = (style_el.get(W + "val") or "") if style_el is not None else ""
            if style.lower() == "title" and not style_title:
                style_title = t
                headings.append(t)
            elif style.lower().startswith("heading"):
                headings.append(t)
            if style.lower() == "title" or style.lower().startswith("heading"):
                extra["heading_index"] = extra.get("heading_index", []) + [len(paras)]
            paras.append(t)
            if len(paras) >= limits.privacy_scan_paragraphs:
                complete = False
                break
        if pics and (pics["counts"].get("images_not_run") or 0) and len(own) < SPARSE_TEXT_CHARS:
            complete = False      # 0.2.4 review H2: picture-carried content was selected but never read
        title = core or style_title or (headings[0] if headings else None)
        return title, headings, paras, side, complete, extra

    def _python_docx(self, path):  # pragma: no cover
        import docx
        from cos.files.reader.safety import open_user_file_readonly
        with open_user_file_readonly(path) as f:
            d = docx.Document(f)
        headings = [p.text for p in d.paragraphs if p.style.name.lower().startswith("heading") and p.text.strip()]
        paras = [p.text for p in d.paragraphs if p.text.strip()]
        title = d.core_properties.title or next((p.text for p in d.paragraphs if p.style.name == "Title"), None)
        return title or (headings[0] if headings else None), headings, paras
