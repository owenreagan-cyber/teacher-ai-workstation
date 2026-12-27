# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/pptx.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""PowerPoint (.pptx) extraction: python-pptx when installed, else the stdlib OOXML reader.

Extracts the presentation title and slide titles in presentation order, plus bounded slide text
(0.2.4: up to KEPT_SLIDES slides), a per-slide outline (title, characters, pictures, OCR lines),
worksheet signals, and text OCR'd from pictures on text-thin slides (targeted; see
cos.files.reader.ooxml_pictures). A slide whose title exists only inside a picture gets the first
confident OCR line as its title.

MFI 0.2: up to Limits.privacy_scan_slides slides plus speaker notes and comments are SCREENED
for sensitive content (never stored); text of the first max_units slides is kept. More slides
than the screening limit makes the inspection PARTIAL.
"""
from __future__ import annotations

from cos.files.reader.base import (EMPTY, FAILED, INSPECTION_COMPLETE, INSPECTION_PARTIAL, OK, Extractor, bound_text,
                                 module_available)
from cos.files.reader.ooxml import NS, OoxmlError, OoxmlPackage, text_of

P = "{%s}" % NS["p"]
TITLE_FALLBACK_CHARS = 100     # a first text-box line longer than this is prose, not a title
KEPT_SLIDES = 60               # 0.2.4: slides whose text is kept (also bounded by Limits.max_text_chars)
THIN_SLIDE_CHARS = 150         # a slide with less own text than this may carry its content in pictures
A = "{%s}" % NS["a"]
R = "{%s}" % NS["r"]


class PptxExtractor(Extractor):
    name = "pptx"
    version = "4"
    extensions = (".pptx", ".pptm", ".potx")

    def availability(self):
        return True, "python-pptx" if module_available("pptx") else "stdlib-ooxml"

    def extract(self, path, limits, expect=None):
        backend = self.availability()[1]
        side, complete, pics, pic_counts = "", False, None, []
        try:
            if backend == "stdlib-ooxml":
                core, slides, side, complete, pics, pic_counts = self._stdlib(path, limits, expect)
            else:  # pragma: no cover
                core, slides = self._lib(path)
        except OoxmlError as e:
            return self.result(FAILED, error=str(e), metadata={"backend": backend})
        by_slide = (pics or {}).get("by_unit", {})
        titles = [t for t, _ in slides]
        # a slide whose title is only in a picture: the first confident OCR line stands in for it
        from_pic = {i for i, t in enumerate(titles, 1) if not t and by_slide.get(str(i))}
        titles = [t or (by_slide.get(str(i)) or [None])[0] for i, t in enumerate(titles, 1)]
        slides = [(titles[i - 1], (b + "\n" + "\n".join(by_slide.get(str(i), [])[(1 if i in from_pic else 0):])).strip())
                  for i, (_, b) in enumerate(slides, 1)]
        first_title = next((t for t in titles if t), None)
        text = "\n".join(f"{t or ''}\n{b}" for t, b in slides[:KEPT_SLIDES])
        body, trunc = bound_text(text, limits)
        from cos.files.reader.pdf_layout import printable_signals
        head_titles = [t for t in titles[: limits.max_units] if t]
        meta = {"backend": backend, "slide_titles": titles[: limits.max_units], "layout": printable_signals(text),
                "heading_pages": [i for i, t in enumerate(titles[: limits.max_units], 1) if t],
                "structure": [{"n": i, "title": (t or "")[:120], "chars": len(b), "pictures": pic_counts[i - 1]
                               if i - 1 < len(pic_counts) else 0, "ocr_lines": len(by_slide.get(str(i), []))}
                              for i, (t, b) in enumerate(slides[:KEPT_SLIDES], 1)]}
        if pics:
            meta["ocr_counts"] = pics["counts"]
            meta["pictures"] = pics["results"]
            side = side + "\n" + pics["screen"]
        insp = INSPECTION_COMPLETE if complete else INSPECTION_PARTIAL
        screened = f"slides {min(len(slides), limits.privacy_scan_slides)}/{len(slides)}; speaker notes and comments"
        screen = side      # every text node of every screened slide, notes and comments
        if not body and not core:
            return self.result(EMPTY, unit_count=len(slides), unit_kind="slides", metadata=meta, inspection=insp,
                               screened=screened, privacy_text=screen)
        return self.result(OK, title=core or first_title, text=body, truncated=trunc or len(slides) > KEPT_SLIDES,
                           unit_count=len(slides), unit_kind="slides", metadata=meta, inspection=insp,
                           screened=screened, privacy_text=screen,
                           headings=[t for t in titles[: limits.max_units] if t])

    def _stdlib(self, path, limits, expect=None):
        from cos.files.reader.ooxml_pictures import ocr_pictures
        with OoxmlPackage(path, limits, expect) as pkg:
            core = pkg.core_title()
            units, pic_counts = [], []
            pres = pkg.xml("ppt/presentation.xml")
            rels = pkg.rels("ppt/presentation.xml")
            order = [rels.get(s.get(R + "id")) for s in pres.iter(P + "sldId")]
            side, complete = pkg.screening_text(r"ppt/notesSlides/notesSlide\d+\.xml|ppt/comments/comment\d+\.xml"
                                                r"|ppt/comments/modernComment[^/]*\.xml",
                                                limit=limits.privacy_scan_slides * 2)
            slides = []
            for part in order:
                if not part or not pkg.has(part):
                    continue
                if len(slides) >= limits.privacy_scan_slides or not pkg.affordable(part):
                    slides.append((None, ""))  # counted, not read: inspection PARTIAL
                    pic_counts.append(0)
                    complete = False
                    continue
                root = pkg.xml(part)
                own = " ".join(x.strip() for x in root.itertext() if x and x.strip())
                side += "\n" + own
                parts = pkg.picture_parts(part, root)
                pic_counts.append(len(parts))
                # pictures are read on text-thin slides, and on the first slide (title graphics)
                if parts and (len(own) < THIN_SLIDE_CHARS or not slides):
                    units.append((str(len(slides) + 1), parts, own))
                title, texts, first_line = None, [], None
                for sp in root.iter(P + "sp"):
                    ph = sp.find(f"{P}nvSpPr/{P}nvPr/{P}ph")
                    # only this shape's OWN text body, each paragraph once: iterating every <a:p>
                    # below every (maliciously nested) <p:sp> is O(depth x elements) (0.2.2 review M4)
                    body_el = sp.find(P + "txBody")
                    paras = ([text_of(para, A + "t").strip() for para in body_el.findall(A + "p")]
                             if body_el is not None else [])
                    t = " ".join(paras).strip()
                    if ph is not None and ph.get("type") in ("title", "ctrTitle") and t and not title:
                        title = t
                    elif t:
                        texts.append(t)
                        if first_line is None:
                            first_line = next((x for x in paras if x), None)
                if title is None and first_line and len(first_line) <= TITLE_FALLBACK_CHARS:
                    # MFI 0.2.2: many decks type the slide title into an ordinary text box; its
                    # short first line is used as the slide title (heading evidence only)
                    title = first_line
                slides.append((title, "\n".join(texts)))
            pics = ocr_pictures(pkg, units, limits) if units else None
            if pics is not None:
                pics["counts"]["images_seen"] = sum(pic_counts)
                pics["counts"]["images_not_selected"] = sum(pic_counts) - sum(len(u[1]) for u in units)
        if pics and (pics["counts"].get("images_not_run") or 0):
            complete = False      # 0.2.4 review H2: pictures on text-thin slides were selected but never read
        return core, slides, side, complete, pics, pic_counts

    def _lib(self, path):  # pragma: no cover - python-pptx is not installed in MFI 0.1
        import pptx
        from cos.files.reader.safety import open_user_file_readonly
        with open_user_file_readonly(path) as f:
            prs = pptx.Presentation(f)
        slides = []
        for s in prs.slides:
            title = s.shapes.title.text if s.shapes.title is not None else None
            texts = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh != s.shapes.title]
            slides.append((title, "\n".join(texts)))
        return prs.core_properties.title or None, slides
