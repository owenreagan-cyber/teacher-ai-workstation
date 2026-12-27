# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/ocr/ordering.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Reading order of text regions on a page (MFI 0.2.6). Pure geometry: no file, no tool, no content use.

One algorithm serves two inputs: Poppler text BLOCKS (pdf_layout) and OCR LINES (engines). Both are
turned into `Item`s (a box plus the text lines inside it) and ordered the same way, so a printable
reads the same whether its text came from a text layer or from a scan.

What it recognises (1 to 4 side-by-side regions, never more):
  * COLUMNS: vertical gutters that no text crosses inside a band, read left to right, each column top
    to bottom, with the numbering-continues-across-columns rule and flowing-prose evidence;
  * FULL-WIDTH BANDS: a heading, a banner or an intro paragraph that crosses the gutters closes the
    band above it and opens a new one, so a page can switch between 1, 2 and 3 columns;
  * SIDEBARS / CALLOUTS: a narrow edge column beside a much wider one is read AFTER the main body of
    its band, never interleaved with it;
  * TABLES and side-by-side fields: row-aligned cells stay in ROW order (the 0.2.4 guard, generalised
    to any number of columns);
  * NESTED structure: every column is ordered again (a heading inside a column, columns inside a
    column) to a bounded depth;
  * FOOTNOTES (small type in the bottom of the page, below all body text) are read last;
  * CAPTIONS (small, short, labelled or touching a known figure) are TAGGED and stay at their place
    in the flow, next to the picture they describe, rather than being merged into a sidebar or
    footnote;
  * ROTATED labels (tall, narrow lines) are never guessed into the flow: they are set aside, counted
    and appended after the footnotes.

It never decides what any text MEANS and never reads a picture. A page it cannot structure keeps the
order its source gave it (Poppler's flow, or Tesseract's), so this module only changes a reading when
it found evidence for the change.
"""
from __future__ import annotations

import dataclasses
import re
from collections import namedtuple
from typing import Any, Optional, Sequence

MIN_COLUMN_LINES = 3          # lines needed in EACH column before a band is read as columns
SIDEBAR_MIN_LINES = 2         # a callout may be shorter
MAX_REGIONS = 4               # side-by-side regions in one band; more is a table or a form
ROW_ALIGNED = 0.6             # share of cells level with a neighbouring cell: a table, not columns
ALIGN_TOL = 0.25              # "level" = line centres within twice this share of the median line height
SPAN_TOLERANCE = 0.35         # a gutter may be crossed by up to this share of the lines (headings, banners)
SIDEBAR_RATIO = 0.45          # an edge column this much narrower than the others is a sidebar
SMALL_TYPE = 0.85             # footnote type: at most this share of the body line height
CAPTION_TYPE = 0.92
FOOTNOTE_TOP = 0.60           # footnotes start in the bottom 40% of the page
MAX_DEPTH = 3
H_CUT = 1.2                   # a clear gap this many line heights tall (and 2x the usual row gap) separates sections
HEADING_TYPE = 1.15           # a heading is set at least this much larger than the body
ROW_CLUSTER = 0.6             # tops within this share of a line height share one visual row
MIN_GUTTER_SHARE = 0.015      # a gutter is at least this share of the page width ...
MIN_GUTTER_LINES = 0.7        # ... and this many median line heights
ROTATED_RATIO = 3.0           # height / width of a line that is set sideways

Seg = namedtuple("Seg", "x0 y0 x1 y1 text")
_NUM = re.compile(r"\s*(\d{1,3})[.)]\s")
_CAPTION = re.compile(r"^\s*(?:fig(?:ure)?|map|image|photo(?:graph)?|chart|diagram|illustration|plate|source|"
                      r"credit)\b\.?\s*[\w.:-]{0,6}", re.I)
_TERMINAL = re.compile(r"[.!?:]\s*$")


@dataclasses.dataclass
class Item:
    """A region of text: its lines (Seg boxes in one coordinate system) and whatever the caller wants
    back (payload). Geometry is derived from the lines."""
    segs: tuple
    payload: Any = None
    role: str = "body"          # body | footnote | caption | rotated
    x0: float = dataclasses.field(init=False, default=0.0)
    y0: float = dataclasses.field(init=False, default=0.0)
    x1: float = dataclasses.field(init=False, default=0.0)
    y1: float = dataclasses.field(init=False, default=0.0)

    def __post_init__(self):
        self.segs = tuple(self.segs)
        self.x0 = min(s.x0 for s in self.segs)
        self.y0 = min(s.y0 for s in self.segs)
        self.x1 = max(s.x1 for s in self.segs)
        self.y1 = max(s.y1 for s in self.segs)

    @property
    def weight(self) -> int:
        return len(self.segs)

    @property
    def height(self) -> float:
        return _median([s.y1 - s.y0 for s in self.segs])


@dataclasses.dataclass
class Ordering:
    items: list                 # Items in reading order
    columns: int = 1            # most side-by-side regions in any band (1 to 4; a sidebar counts as one)
    sidebars: int = 0
    footnotes: int = 0
    captions: int = 0
    rotated: int = 0
    tables: int = 0             # row-aligned multi-column bands read row by row
    structured: bool = False    # True when the order was changed on evidence (columns, sidebar, footnotes)

    @property
    def main_columns(self) -> int:
        return max(1, self.columns - (1 if self.sidebars else 0))


def _median(xs) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0


def _num(text: str) -> Optional[int]:
    m = _NUM.match(text)
    return int(m.group(1)) if m else None


def _is_blank(text: str) -> bool:
    """A printed answer rule or leader: no letter or digit at all."""
    return not any(ch.isalnum() for ch in text)


class _Ctx:
    def __init__(self, width: float, height: float, hmed: float):
        self.width, self.height, self.hmed = width, height, max(hmed, 1e-6)
        self.min_gap = max(MIN_GUTTER_SHARE * width, MIN_GUTTER_LINES * self.hmed)
        self.eps = 0.002 * width
        self.columns = 1
        self.sidebars = 0
        self.tables: set = set()


# --------------------------------------------------------------------------- public entry point
def order_items(items: Sequence[Item], width: float, height: float, figures: Sequence[tuple] = ()) -> Ordering:
    """Order `items` for reading. `figures` are boxes (x0, y0, x1, y1, same units) of pictures the
    caller knows about; they only help to recognise captions."""
    items = [it for it in items if it.segs]
    if not items:
        return Ordering([])
    heights = [s.y1 - s.y0 for it in items for s in it.segs if s.y1 > s.y0]
    hmed = _median(heights) or 1.0
    ctx = _Ctx(width, height, hmed)
    rotated = [it for it in items if _is_rotated(it)]
    for it in rotated:
        it.role = "rotated"
    rest = [it for it in items if it.role != "rotated"]
    foot = _footnotes(rest, hmed, height)
    for it in foot:
        it.role = "footnote"
    foot_ids = {id(it) for it in foot}
    body = [it for it in rest if id(it) not in foot_ids]
    captions = _captions(body, hmed, figures)
    ordered = _region(body, ctx, 0)
    structured = ctx.columns >= 2 or bool(foot) or bool(rotated) or bool(ctx.tables)
    if ctx.columns < 2 and not ctx.tables:   # nothing structural found in the body: the source's own order stands
        ordered = body
    tail = _rows(foot, ctx) + _rows(rotated, ctx)
    return Ordering(ordered + tail, columns=ctx.columns, sidebars=ctx.sidebars, footnotes=len(foot),
                    captions=captions, rotated=len(rotated), tables=len(ctx.tables), structured=structured)


# --------------------------------------------------------------------------- roles
def _is_rotated(it: Item) -> bool:
    sideways = 0
    for s in it.segs:
        w, h = s.x1 - s.x0, s.y1 - s.y0
        if w > 0 and h >= ROTATED_RATIO * w and len(s.text.replace(" ", "")) >= 4:
            sideways += 1
    return sideways * 2 > len(it.segs)


def _footnotes(items: list, hmed: float, height: float) -> list:
    """Small type below every line of normal-size body text, in the bottom of the page."""
    normal = [it for it in items if it.height > SMALL_TYPE * hmed]
    if not normal:
        return []
    last_body = max(it.y0 for it in normal)
    out = []
    for it in items:
        if (it.height <= SMALL_TYPE * hmed and it.y0 >= FOOTNOTE_TOP * height and it.y0 > last_body
                and it.weight <= 8):
            out.append(it)
    return out


def _captions(items: list, hmed: float, figures: Sequence[tuple]) -> int:
    n = 0
    for it in items:
        if it.weight > 3 or it.height > CAPTION_TYPE * hmed * 1.15:
            continue
        label = bool(_CAPTION.match(it.segs[0].text))
        near = any(_touches(it, f, hmed) for f in figures)
        if (label and it.height <= CAPTION_TYPE * hmed * 1.15) or (near and it.height <= CAPTION_TYPE * hmed):
            it.role = "caption"
            n += 1
    return n


def _touches(it: Item, fig: tuple, hmed: float) -> bool:
    fx0, fy0, fx1, fy1 = fig
    overlap = min(it.x1, fx1) - max(it.x0, fx0)
    if overlap < 0.5 * (it.x1 - it.x0):
        return False
    return 0 <= it.y0 - fy1 <= 2.5 * hmed or 0 <= fy0 - it.y1 <= 2.5 * hmed


# --------------------------------------------------------------------------- structure
def _rows(items: list, ctx: _Ctx) -> list:
    """Visual rows: tops within ROW_CLUSTER line heights share a row; a row reads left to right."""
    out, row, top = [], [], None
    for it in sorted(items, key=lambda i: (i.y0, i.x0)):
        if top is not None and it.y0 - top > ROW_CLUSTER * ctx.hmed:
            out.extend(sorted(row, key=lambda i: i.x0))
            row, top = [], None
        if top is None:
            top = it.y0
        row.append(it)
    out.extend(sorted(row, key=lambda i: i.x0))
    return out


def _gaps(items: list, lo: float, hi: float, ctx: _Ctx, tolerance: float) -> list:
    """Vertical gutters: x-intervals at least ctx.min_gap wide that at most `tolerance` of the lines
    cross, with lines on both sides. Tolerance 0 is a strict gutter inside one band. With a tolerance,
    a stretch that only a single column fills would also pass, so each tolerant stretch is narrowed to
    its emptiest part (the plateau of least coverage): that is where the gutter really is."""
    total = sum(it.weight for it in items)
    if total < 2 * SIDEBAR_MIN_LINES:
        return []
    edges = sorted({lo, hi, *(it.x0 for it in items), *(it.x1 for it in items)})
    limit = tolerance * total
    elems = []
    for a, b in zip(edges, edges[1:]):
        if b - a > 0:
            mid = (a + b) / 2
            elems.append((a, b, sum(it.weight for it in items if it.x0 < mid < it.x1)))
    runs, cur = [], []
    for e in elems:
        if (e[2] <= limit) if tolerance else (e[2] == 0):
            cur.append(e)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    out = []
    for run in runs:
        low = min(e[2] for e in run)
        start = end = None
        plateaus = []
        for a, b, c in run:
            if c == low:
                start = a if start is None else start
                end = b
            elif start is not None:
                plateaus.append((start, end))
                start = None
        if start is not None:
            plateaus.append((start, end))
        for g0, g1 in plateaus:
            if g1 - g0 < ctx.min_gap or g0 <= lo + ctx.eps or g1 >= hi - ctx.eps:
                continue
            left = sum(it.weight for it in items if it.x1 <= g0 + ctx.eps)
            right = sum(it.weight for it in items if it.x0 >= g1 - ctx.eps)
            if left >= SIDEBAR_MIN_LINES and right >= SIDEBAR_MIN_LINES:
                out.append((g0, g1))
    return out


def _region(items: list, ctx: _Ctx, depth: int) -> list:
    """Order one region. First as ONE column band (nothing crosses a gutter: a plain two- or
    three-column page, a worksheet set in columns). Failing that, cut it into sections at clear
    horizontal gaps (a heading's spacing, a section break) so sections with different column
    counts are judged apart, and order each section around its full-width items."""
    if len(items) < 2 or depth >= MAX_DEPTH:
        return _rows(items, ctx) if depth else list(items)
    cols = _columns(items, ctx, depth, whole=True)
    if cols is not None:
        return cols
    out = []
    for part in _hcuts(items, ctx):
        out.extend(_section(part, ctx, depth))
    return out


def _hcuts(items: list, ctx: _Ctx) -> list:
    """Sections: cut at clear horizontal gaps that are both tall (H_CUT line heights) and clearly
    taller than the region's usual gap between rows (twice the median), so evenly spaced rows of a
    worksheet are never cut apart, while a heading's spacing or a section break is."""
    ordered = sorted(items, key=lambda i: (i.y0, i.x0))
    gaps, reach = [], None
    for sg in sorted((sg for it in ordered for sg in it.segs), key=lambda g: (g.y0, g.x0)):   # row gaps between LINES
        if reach is not None and sg.y0 > reach:
            gaps.append(sg.y0 - reach)
        reach = sg.y1 if reach is None else max(reach, sg.y1)
    limit = max(H_CUT * ctx.hmed, 2.0 * _median(gaps)) if gaps else H_CUT * ctx.hmed
    parts, cur, reach = [], [], None
    for it in ordered:
        if reach is not None and it.y0 - reach >= limit:
            parts.append(cur)
            cur, reach = [], None
        cur.append(it)
        reach = it.y1 if reach is None else max(reach, it.y1)
    parts.append(cur)
    return parts


def _section(items: list, ctx: _Ctx, depth: int) -> list:
    """Full-width items (crossing a gutter that most of the section respects) close the band above
    and open the next; each band is ordered by its columns."""
    if len(items) < 2:
        return list(items)
    lo, hi = min(it.x0 for it in items), max(it.x1 for it in items)
    gaps = _gaps(items, lo, hi, ctx, SPAN_TOLERANCE)
    if not gaps:
        return _rows(items, ctx)
    span = {id(it) for it in items if any(it.x0 < g1 - ctx.eps and it.x1 > g0 + ctx.eps for g0, g1 in gaps)}
    out, band = [], []
    for it in sorted(items, key=lambda i: (i.y0, i.x0)):
        if id(it) in span:
            out.extend(_band(band, ctx, depth))
            band = []
            out.append(it)
        else:
            band.append(it)
    out.extend(_band(band, ctx, depth))
    return out


def _heading_sep(it: Item, items: list, ctx: _Ctx) -> bool:
    """A short heading on a row of its own, set larger than the body, with text above and below it:
    it ends the band above (a left-aligned section heading between two column groups)."""
    if it.weight > 2 or it.height < HEADING_TYPE * ctx.hmed:
        return False
    above = below = False
    for o in items:
        if o is it:
            continue
        if o.y0 < it.y1 and o.y1 > it.y0:
            return False
        above = above or o.y1 <= it.y0
        below = below or o.y0 >= it.y1
    return above and below


def _split(items: list, gaps: list) -> list:
    cuts = [(g0 + g1) / 2 for g0, g1 in gaps]
    cols = [[] for _ in range(len(cuts) + 1)]
    for it in items:
        c = (it.x0 + it.x1) / 2
        cols[sum(1 for x in cuts if c > x)].append(it)
    return cols


def _band(items: list, ctx: _Ctx, depth: int) -> list:
    if not items:
        return []
    if len(items) < 2:
        return list(items)
    seps = [it for it in items if _heading_sep(it, items, ctx)]
    if seps:
        out, band = [], []
        sep_ids = {id(x) for x in seps}
        for it in sorted(items, key=lambda i: (i.y0, i.x0)):
            if id(it) in sep_ids:
                out.extend(_columns(band, ctx, depth) or _rows(band, ctx) if len(band) > 1 else band)
                band = []
                out.append(it)
            else:
                band.append(it)
        out.extend(_columns(band, ctx, depth) or _rows(band, ctx) if len(band) > 1 else band)
        return out
    return _columns(items, ctx, depth) or _rows(items, ctx)


def _columns(items: list, ctx: _Ctx, depth: int, whole: bool = False) -> Optional[list]:
    """The items read as side-by-side columns, or None when they are not columns. `whole` marks an
    attempt on a region that may still hold full-width items: it is refused when some item crosses a
    gutter that most of the region respects (that case belongs to _section, which sets the full-width
    item apart instead of letting it bend the columns)."""
    lo, hi = min(it.x0 for it in items), max(it.x1 for it in items)
    gaps = _gaps(items, lo, hi, ctx, 0.0)
    if not gaps or len(gaps) >= MAX_REGIONS:
        return None
    if whole:
        for t0, t1 in _gaps(items, lo, hi, ctx, SPAN_TOLERANCE):
            if not any(min(t1, g1) - max(t0, g0) >= 0.5 * (t1 - t0) for g0, g1 in gaps):
                return None
    regions, gaps = _validated(items, gaps)
    if len(regions) < 2:
        return None
    sidebar = _sidebars(regions)
    mains = [r for i, r in enumerate(regions) if i not in sidebar]
    if not _columns_ok(regions, sidebar, ctx):
        return None
    ctx.columns = max(ctx.columns, len(regions))
    ctx.sidebars += len(sidebar)
    out = []
    for r in mains + [regions[i] for i in sorted(sidebar)]:
        out.extend(_region(r, ctx, depth + 1))
    return out


def _lines(region: list) -> list:
    return [s for it in region for s in it.segs]


def _width(region: list) -> float:
    return max(it.x1 for it in region) - min(it.x0 for it in region)


def _sidebars(regions: list) -> set:
    """Indices of edge regions much narrower than the others (callouts, word banks)."""
    out: set = set()
    n = len(regions)
    for i in (0, n - 1):
        others = [_width(r) for j, r in enumerate(regions) if j != i and j not in out]
        if others and sum(it.weight for it in regions[i]) >= SIDEBAR_MIN_LINES \
                and _width(regions[i]) <= SIDEBAR_RATIO * _median(others):
            out.add(i)
    return out if len(out) < n else set()


def _validated(items: list, gaps: list):
    """Split at the gutters, then merge any region too thin to be a column into its neighbour
    across the narrower gutter, until every region is a column (or a sidebar) or one remains."""
    while True:
        regions = _split(items, gaps)
        side = _sidebars(regions)
        thin = [i for i, r in enumerate(regions)
                if sum(it.weight for it in r) < (SIDEBAR_MIN_LINES if i in side else MIN_COLUMN_LINES)]
        if not thin or not gaps:
            return regions, gaps
        i = thin[0]
        if i == 0:
            k = 0
        elif i == len(regions) - 1:
            k = len(gaps) - 1
        else:
            k = i - 1 if (gaps[i - 1][1] - gaps[i - 1][0]) <= (gaps[i][1] - gaps[i][0]) else i
        gaps = gaps[:k] + gaps[k + 1:]


def _columns_ok(regions: list, sidebar: set, ctx: _Ctx) -> bool:
    """Vertical overlap and the table guard: are these side-by-side regions columns, not a table?"""
    mains = [r for i, r in enumerate(regions) if i not in sidebar] or regions
    top = max(min(it.y0 for it in r) for r in mains)
    bottom = min(max(it.y1 for it in r) for r in mains)
    if bottom <= top:
        return False
    for i in sidebar:
        r = regions[i]
        t, b = min(it.y0 for it in r), max(it.y1 for it in r)
        m_top, m_bot = min(it.y0 for m in mains for it in m), max(it.y1 for m in mains for it in m)
        if min(b, m_bot) - max(t, m_top) < 0.5 * (b - t):
            return False
    zone = []
    for r in regions:
        segs = [s for s in _lines(r) if top - ctx.hmed * ALIGN_TOL <= s.y0 <= bottom]
        zone.append(segs)
    for i, segs in enumerate(zone):
        # side by side means the regions share rows; each region must also be a column on its own
        # (a long column next to a short one still counts: only the shared rows are compared below)
        if len(segs) < SIDEBAR_MIN_LINES or sum(it.weight for it in regions[i]) < (
                SIDEBAR_MIN_LINES if i in sidebar else MIN_COLUMN_LINES):
            return False
    pairs = []
    for a, b in zip(zone, zone[1:]):
        text_b = [s for s in b if not _is_blank(s.text)]
        text_a = [s for s in a if not _is_blank(s.text)]
        if not text_b or not text_a:
            continue
        # rows are compared by the middle of the line: an OCR box grows with ascenders and descenders
        hit = sum(1 for s in text_b if any(abs((s.y0 + s.y1) - (t.y0 + t.y1)) <= 2 * ALIGN_TOL * ctx.hmed for t in text_a))
        pairs.append(hit / len(text_b))
    if not pairs or sum(pairs) / len(pairs) < ROW_ALIGNED:
        return True
    # (a narrow edge column of short cells beside prose, row for row, is a term/definition table, so every
    # region must be flowing text here, sidebars included)
    if _numbering_continues(regions, sidebar) or all(_prose(_lines(r)) for r in regions):
        return True
    if min(len(z) for z in zone) >= 2:
        ctx.tables.add((round(top), round(bottom)))      # row-aligned cells: a table, read row by row
    return False


def _numbering_continues(regions: list, sidebar: set) -> bool:
    nums = []
    for i, r in enumerate(regions):
        if i in sidebar:
            continue
        ns = [n for n in (_num(s.text) for s in sorted(_lines(r), key=lambda s: s.y0)) if n is not None]
        nums.append(ns)
    checked = 0
    for a, b in zip(nums, nums[1:]):
        if len(a) >= 2 and len(b) >= 2:
            if not (a == sorted(a) and b == sorted(b) and b[0] == a[-1] + 1):
                return False
            checked += 1
    return checked >= 1


def _prose(segs: list) -> bool:
    """Flowing text rather than table cells. Either wrapped sentences (a line that carries on in
    lower case after a line that did not end a sentence) or long lines that fill their column.
    A term/definition table has one- or two-word cells and fails both."""
    text = [s for s in segs if not _is_blank(s.text)]
    if not text:
        return False
    hs = _median([s.y1 - s.y0 for s in text])
    # headings are left out: lines of one word, or set much larger (an OCR box grows with ascenders and
    # descenders, so the size test is loose)
    body = sorted((s for s in text if (s.y1 - s.y0) <= 1.35 * hs and len(s.text.split()) >= 2), key=lambda s: s.y0)
    if len(body) < 3:
        return False
    words = _median([len(s.text.split()) for s in body])
    if words < 3:
        return False
    cont = sum(1 for p, s in zip(body, body[1:]) if s.text[:1].islower() and not _TERMINAL.search(p.text))
    if cont / (len(body) - 1) >= 0.34:
        return True
    width = max(s.x1 for s in body) - min(s.x0 for s in body)
    fill = _median([(s.x1 - s.x0) / width for s in body]) if width > 0 else 0.0
    ends = sum(1 for s in body if _TERMINAL.search(s.text)) / len(body)
    return words >= 5 and fill >= 0.7 and ends <= 0.4
