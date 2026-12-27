# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/pdf_layout.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""PDF layout analysis from Poppler output (MFI 0.2.4). Pure parsing: no file access here.

Inputs are the bounded outputs of already-installed tools run on a verified descriptor:
  * pdftotext -bbox-layout  -> pages / flows / blocks / lines / words with coordinates, in
    Poppler's READING order (columns are read one after another, unlike `-layout`, which
    reproduces the physical page and interleaves the lines of side-by-side columns);
  * pdfimages -list         -> embedded raster images per page (size and resolution);
  * qpdf --json acroform    -> form fields (names, and values that are screened, never kept).

From these MFI derives, per page: reading-order text, headings (lines set clearly larger than
the page's body text), column count, printable-worksheet structure (name/date line, answer
blanks, numbered items, answer choices), image coverage, and whether OCR is worth trying.
Nothing here interprets pictures: image coverage only says that a picture is present.
"""
from __future__ import annotations

import dataclasses
import json
import re
import xml.etree.ElementTree as ET
from typing import Optional

from cos.files.reader.ooxml import OoxmlError, parse_bounded
from cos.files.reader import ordering as od

XHTML = "{http://www.w3.org/1999/xhtml}"
MIN_COLUMN_LINES = od.MIN_COLUMN_LINES   # lines needed in EACH column before a band is read as columns
ROW_ALIGNED = od.ROW_ALIGNED              # share of cells level with a neighbour: a table, not columns
HEADING_RATIO = 1.25          # a line this much taller than the page's median line is a heading
MAX_HEADING_WORDS = 14
MAX_HEADINGS_PER_PAGE = 5
BLANK_RE = re.compile(r"_{3,}")
NUMBERED_RE = re.compile(r"^\s*(?:\d{1,2}|[ivx]{1,4})[.)]\s+\S", re.I)
CHOICE_RE = re.compile(r"^\s*(?:\(?[a-dA-D][.)])\s+\S")
NAME_RE = re.compile(r"\bname\s*[:_]|\bname\s*_{2,}", re.I)
DATE_RE = re.compile(r"\bdate\s*[:_]|\bdate\s*_{2,}", re.I)
SCORE_RE = re.compile(r"\b(score|points?|pts)\b\s*[:_/]", re.I)
# MFI 0.2.5 structure markers. Each is a CLUE about the kind of document, never proof.
# A line that IS an answer-key label ("Answer Key", "Teacher Key", "KEY", "Answers") - not a line
# that merely mentions answers ("Write your answers below").
KEY_MARKER_RE = re.compile(r"^\W*(?:answer\s*key|teacher(?:'?s)?\s*key|answers|solutions)"
                           r"(?:\s*[-:\u2013]\s*.{0,40})?\W*$", re.I)
TEACHER_NOTE_RE = re.compile(r"^\W*(?:teacher(?:'?s)?\s+(?:note|notes|directions|instructions|tip|guide)|"
                             r"note\s+to\s+(?:the\s+)?teacher)\b", re.I)
COPYRIGHT_RE = re.compile(r"\u00a9|\(c\)\s*\d{4}|\bcopyright\b|\ball rights reserved\b", re.I)
LANDSCAPE_RATIO = 1.15        # width / height above this: a landscape (slide-shaped) page
EDGE_BAND = 0.09              # top / bottom share of the page where running headers and footers sit


@dataclasses.dataclass
class Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclasses.dataclass
class Page:
    number: int
    width: float
    height: float
    blocks: list            # list[list[Line]] in Poppler's order
    figures: list = dataclasses.field(default_factory=list, repr=False, compare=False)
                            # (x0, y0, x1, y1) boxes in page units of pictures known to the caller; only
                            # used to recognise captions
    _ordering: Optional[od.Ordering] = dataclasses.field(default=None, repr=False, compare=False)

    @property
    def lines(self) -> list[Line]:
        return [ln for b in self.blocks for ln in b]

    def ordering(self) -> od.Ordering:
        """The reading-order analysis of this page (0.2.6; cached). Its payloads are the blocks."""
        if self._ordering is None:
            items = [od.Item(tuple(od.Seg(ln.x0, ln.y0, ln.x1, ln.y1, ln.text) for ln in b), payload=b)
                     for b in self.blocks if b]
            self._ordering = od.order_items(items, self.width, self.height, self.figures)
        return self._ordering

    def ordered_blocks(self) -> list:
        """Blocks in reading order. Poppler's order is kept for a page with no structure; with
        columns (1-4, 0.2.6), a sidebar, footnotes or sideways labels the order of mfi.ocr.ordering
        is used: each band between full-width blocks is read column by column, a sidebar after its
        body, footnotes last."""
        o = self.ordering()
        if not o.structured:
            return [b for b in self.blocks if b]
        return [it.payload for it in o.items]

    def text(self) -> str:
        return "\n\n".join("\n".join(ln.text for ln in b) for b in self.ordered_blocks()).strip()


def _f(el, k) -> float:
    try:
        return float(el.get(k, "0"))
    except ValueError:
        return 0.0


def parse_bbox_layout(xhtml: str, first_page: int = 1) -> list[Page]:
    """Pages from `pdftotext -bbox-layout` output. The DOCTYPE line Poppler writes is removed
    before the bounded, entity-free XML parser sees the document."""
    data = re.sub(r"<!DOCTYPE[^>]*>", "", xhtml, count=1).encode("utf-8")
    try:
        root = parse_bounded(data)
    except (OoxmlError, ET.ParseError):
        return []
    pages = []
    for n, pg in enumerate(root.iter(XHTML + "page"), first_page):
        blocks = []
        for blk in pg.iter(XHTML + "block"):
            lines = []
            for ln in blk.iter(XHTML + "line"):
                words = [w.text or "" for w in ln.iter(XHTML + "word")]
                text = " ".join(w for w in words if w).strip()
                if text:
                    lines.append(Line(text, _f(ln, "xMin"), _f(ln, "yMin"), _f(ln, "xMax"), _f(ln, "yMax")))
            if lines:
                blocks.append(lines)
        pages.append(Page(n, _f(pg, "width") or 612.0, _f(pg, "height") or 792.0, blocks))
    return pages


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0


def headings(page: Page, *, first_page: bool = False) -> list[str]:
    """Lines set clearly larger than the body text, top to bottom; on the first page the first
    short line counts too (most printables open with their title)."""
    lines = page.lines
    if not lines:
        return []
    med = _median([ln.height for ln in lines])
    out: list[str] = []
    for ln in sorted(lines, key=lambda x: (round(x.y0), x.x0)):
        words = ln.text.split()
        if not (2 <= len(ln.text) <= 120) or len(words) > MAX_HEADING_WORDS or BLANK_RE.fullmatch(ln.text.strip()):
            continue
        if med and ln.height >= HEADING_RATIO * med and ln.text not in out:
            out.append(ln.text)
    if first_page:
        top = min(lines, key=lambda x: (round(x.y0), x.x0))
        if (len(top.text) <= 90 and top.text not in out and not NAME_RE.search(top.text)
                and top.y0 <= 0.35 * page.height):          # a footer or page number is not a title
            out.insert(0, top.text)
    return out[:MAX_HEADINGS_PER_PAGE]


_FIELD_RE = re.compile(r"\b(?:name|date|class|period|score|teacher|no\.?|#)\s*[:#]?\s*_{2,}", re.I)


def without_fields(line: str) -> str:
    """A line with its fill-in fields ("Name ____", "Date: ___") and answer blanks removed, so a
    title printed on the same row as the name line is still a title."""
    out = _FIELD_RE.sub(" ", line)
    out = BLANK_RE.sub(" ", out)
    return " ".join(out.split()).strip(" :-")


def _num(text: str):
    m = re.match(r"\s*(\d{1,3})[.)]\s", text)
    return int(m.group(1)) if m else None


def columns(page: Page) -> int:
    """Side-by-side text regions the page is read as, 1 to 4 (0.2.4 had 1 or 2). A region is a
    column only when no text crosses the gutter within its band, each region holds at least
    MIN_COLUMN_LINES lines, and the page is not a table: row-aligned cells (a term next to its
    definition, side-by-side name/date fields) keep ROW order unless item numbering continues from
    one column into the next (1-4 then 5-8) or both sides are flowing, wrapped prose. A sidebar
    beside a much wider column counts as a region and is read after the body."""
    return page.ordering().columns


def interleaved(page: Page) -> bool:
    """True when a physical-layout rendering would put lines of two columns on one text line,
    i.e. when the reading order MFI used before 0.2.4 (`pdftotext -layout`) was wrong."""
    return columns(page) >= 2


def printable_signals(text: str) -> dict:
    lines = text.splitlines()
    return {"name_line": bool(NAME_RE.search(text)), "date_line": bool(DATE_RE.search(text)),
            "blanks": len(BLANK_RE.findall(text)), "numbered": sum(1 for ln in lines if NUMBERED_RE.match(ln)),
            "choices": sum(1 for ln in lines if CHOICE_RE.match(ln)), "score_line": bool(SCORE_RE.search(text)),
            "words": len(text.split()),
            # 0.2.5
            "key_marker": sum(1 for ln in lines if len(ln) <= 60 and KEY_MARKER_RE.match(ln)),
            "teacher_notes": sum(1 for ln in lines if TEACHER_NOTE_RE.match(ln)),
            "copyright": bool(COPYRIGHT_RE.search(text))}


def parse_pdfimages_list(out: str) -> dict[int, dict]:
    """{page: {"images": n, "area_pt2": sum of drawn areas in points^2}} from `pdfimages -list`."""
    pages: dict[int, dict] = {}
    for row in out.splitlines()[2:]:
        f = row.split()
        if len(f) < 14 or not f[0].isdigit():
            continue
        try:
            page, w, h, xppi, yppi = int(f[0]), int(f[3]), int(f[4]), float(f[12]), float(f[13])
        except ValueError:
            continue
        if f[2] not in ("image", "stencil"):
            continue                     # masks and soft masks are not separate pictures
        area = (w / xppi * 72.0) * (h / yppi * 72.0) if xppi > 0 and yppi > 0 else 0.0
        p = pages.setdefault(page, {"images": 0, "area_pt2": 0.0})
        p["images"] += 1
        p["area_pt2"] += area
    return pages


def parse_qpdf_acroform(out: str) -> dict:
    """{"fields": n, "filled": n, "names": [...], "screen": "names and values"} from qpdf JSON v2."""
    try:
        data = json.loads(out)
        fields = data.get("acroform", {}).get("fields", []) or []
    except (ValueError, AttributeError):
        return {"fields": 0, "filled": 0, "names": [], "screen": ""}
    names, values = [], []
    for f in fields[:2000]:
        if not isinstance(f, dict):
            continue
        name = str(f.get("alternativename") or f.get("fullname") or "")[:120]
        val = f.get("value")
        val = val[2:] if isinstance(val, str) and val[:2] in ("u:", "b:") else val
        names.append(name)
        if isinstance(val, str) and val.strip() and val not in ("/Off",):
            values.append(val[:500])
    return {"fields": len(names), "filled": len(values), "names": names[:40],
            "screen": "\n".join(names + values)}


def page_summary(page: Optional[Page], text: str, *, number: int, images: Optional[dict], page_area: float,
                 first: bool) -> dict:
    sig = printable_signals(text)
    cov = round(min(1.0, (images or {}).get("area_pt2", 0.0) / page_area), 3) if page_area else 0.0
    out = {"n": number, "chars": len(text.strip()), "images": (images or {}).get("images", 0), "image_coverage": cov,
           "headings": headings(page, first_page=first) if page else [],
           "columns": columns(page) if page else 1, **sig}      # columns: 1-4 side-by-side text regions (0.2.6)
    if page:
        o = page.ordering()
        for k, v in (("sidebars", o.sidebars), ("footnotes", o.footnotes), ("captions", o.captions),
                     ("rotated", o.rotated), ("tables", o.tables)):
            if v:
                out[k] = v
        hs = [ln.height for ln in page.lines]
        out["median_line_pt"] = round(_median(hs), 1) if hs else 0.0
        out["landscape"] = bool(page.height and page.width / page.height > LANDSCAPE_RATIO)
    return out


_DIGITS = re.compile(r"\d+")


def _edge_key(text: str) -> str:
    return _DIGITS.sub("#", " ".join(text.lower().split()))[:80]


def repeated_edge_lines(pages: list) -> set:
    """Running headers and footers (MFI 0.2.5): normalised lines (digits folded, so "Page 3 of 9"
    repeats) that sit in the top or bottom band of at least half of the pages, on 3 or more pages.
    They say nothing about one page's content: they are not headings or a title."""
    if len(pages) < 3:
        return set()
    seen: dict[str, int] = {}
    for pg in pages:
        if not pg or not pg.height:
            continue
        keys = set()
        for ln in pg.lines:
            if ln.y1 <= EDGE_BAND * pg.height or ln.y0 >= (1 - EDGE_BAND) * pg.height:
                k = _edge_key(ln.text)
                if len(k) >= 3:
                    keys.add(k)
        for k in keys:
            seen[k] = seen.get(k, 0) + 1
    need = max(3, (len(pages) + 1) // 2)
    return {k for k, n in seen.items() if n >= need}


def is_edge_line(text: str, edges: set) -> bool:
    return bool(edges) and _edge_key(text) in edges
