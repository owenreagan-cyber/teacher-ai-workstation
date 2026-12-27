# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/text.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Plain text, Markdown, CSV and HTML extraction (standard library only).

MFI 0.2: every read text is screened for sensitive content in full (the transient
``privacy_text``), while only bounded text is kept. A file read only up to max_read_bytes is
an INCOMPLETE inspection. CSV/TSV in headers-only mode keeps the header row and never a row
value; rows are read only for privacy screening.
"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser

from cos.files.reader.limits import Limits
from cos.files.reader.base import (EMPTY, INSPECTION_COMPLETE, INSPECTION_PARTIAL, OK, Extractor, bound_text)
from cos.files.reader.safety import open_user_file_readonly


def read_bounded_text(path: str, limits: Limits, expect=None) -> tuple[str, bool, str]:
    """Return (text, bytes_truncated, encoding_used)."""
    with open_user_file_readonly(path, expect) as f:
        raw = f.read(limits.max_read_bytes + 1)
    cut = len(raw) > limits.max_read_bytes
    raw = raw[: limits.max_read_bytes]
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        return raw.decode(enc), cut, enc
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), cut, "utf-8 (lossy)"


def _inspection(cut: bool) -> tuple[str, str]:
    return (INSPECTION_PARTIAL, "first part of the file only (read limit)") if cut else \
        (INSPECTION_COMPLETE, "whole file")


class TextExtractor(Extractor):
    name = "text"
    version = "2"
    extensions = (".txt", ".text", ".md", ".markdown", ".log")

    def extract(self, path, limits, expect=None):
        text, cut, enc = read_bounded_text(path, limits, expect)
        insp, screened = _inspection(cut)
        # Only a Markdown heading counts as a title; a plain first line is body text.
        title = None
        m = re.search(r"^\s{0,3}#{1,2}\s+(.+?)\s*#*\s*$", text[:5000], re.M)
        if m:
            title = m.group(1)[:200]
        headings = [h.strip()[:200] for h in re.findall(r"^\s{0,3}#{1,3}\s+(.+?)\s*#*\s*$", text[:20000], re.M)]
        body, trunc = bound_text(text, limits)
        if not body:
            return self.result(EMPTY, metadata={"encoding": enc}, inspection=insp, screened=screened)
        return self.result(OK, title=title, text=body, truncated=trunc or cut,
                           unit_count=text.count("\n") + 1, unit_kind="lines", metadata={"encoding": enc},
                           inspection=insp, screened=screened, privacy_text=text,
                           headings=headings[: limits.max_units])


LEADING_ROWS = 5   # rows screened as possible headers (a banner line may precede the real header)


class CsvExtractor(Extractor):
    name = "csv"
    version = "2"
    extensions = (".csv", ".tsv")

    def extract(self, path, limits, expect=None):
        text, cut, enc = read_bounded_text(path, limits, expect)
        delim = "\t" if path.lower().endswith(".tsv") else ","
        keep = 1 if limits.headers_only else limits.sample_rows + 1
        rows, screen, leading = [], [], []
        n = 0
        for row in csv.reader(io.StringIO(text), delimiter=delim):
            n += 1
            if len(rows) < keep:
                rows.append([c[:100] for c in row[:30]])
            if n <= limits.privacy_scan_rows + 1:
                screen.append(" | ".join(c[:200] for c in row[:200]))
            if len(leading) < LEADING_ROWS and any(c.strip() for c in row):
                leading.append([c[:200] for c in row[:200]])
        if not rows:
            return self.result(EMPTY, metadata={"encoding": enc}, inspection=_inspection(cut)[0],
                               screened=_inspection(cut)[1])
        header = rows[0]
        partial = cut or n > limits.privacy_scan_rows + 1
        insp = INSPECTION_PARTIAL if partial else INSPECTION_COMPLETE
        screened = f"rows {min(n, limits.privacy_scan_rows + 1)}/{n}" + (" (read limit)" if cut else "")
        body, trunc = bound_text("\n".join(" | ".join(r) for r in rows), limits)
        meta = {"encoding": enc, "header": header, "sampled_rows": len(rows) - 1,
                "storage": "headers only" if limits.headers_only else "header + sample rows"}
        return self.result(OK, title=None, text=body, truncated=trunc or cut, unit_count=n, unit_kind="rows",
                           metadata=meta, inspection=insp, screened=screened, privacy_text="\n".join(screen),
                           privacy_rows=leading, headings=[h for h in header if h.strip()][: limits.max_units])


class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = None
        self._in_title = False
        self._skip = 0
        self.parts: list[str] = []
        self.headings: list[str] = []
        self._in_h = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif re.fullmatch(r"h[1-3]", tag):
            self._in_h = True
        elif tag in ("p", "br", "div", "li", "tr", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif re.fullmatch(r"h[1-3]", tag):
            self._in_h = False

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title = ((self.title or "") + data).strip()
            return
        if self._in_h and data.strip():
            self.headings.append(data.strip())
        self.parts.append(data)


class HtmlExtractor(Extractor):
    name = "html"
    version = "2"
    extensions = (".html", ".htm", ".xhtml")

    def extract(self, path, limits, expect=None):
        text, cut, enc = read_bounded_text(path, limits, expect)
        insp, screened = _inspection(cut)
        p = _HTMLText()
        p.feed(text)
        p.close()
        full = "".join(p.parts)
        body, trunc = bound_text(full, limits)
        title = p.title or (p.headings[0] if p.headings else None)
        if not body and not title:
            return self.result(EMPTY, metadata={"encoding": enc}, inspection=insp, screened=screened)
        return self.result(OK, title=title, text=body, truncated=trunc or cut,
                           metadata={"encoding": enc, "headings": p.headings[: limits.max_units]},
                           inspection=insp, screened=screened, privacy_text=full,
                           headings=p.headings[: limits.max_units])
