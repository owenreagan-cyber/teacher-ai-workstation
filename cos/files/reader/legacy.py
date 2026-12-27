# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/legacy.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""RTF and legacy Word (.doc) through macOS's built-in `textutil` (MFI 0.2.5).

textutil ships with macOS (/usr/bin/textutil); nothing is installed. The file is read once through
a descriptor pinned to the inventoried inode, bounded by MAX_BYTES, and handed to textutil on
STANDARD INPUT (`-stdin ... -stdout`): no path, no temporary file, the usual isolated tool
environment (no shell, root-owned non-writable working directory, timeout, output ceiling).

Privacy screening covers MORE than the text kept. textutil returns the document body; headers,
footers, comments and document properties may not be in its output. So, in addition to that text,
every printable run of characters in the raw file (single-byte and UTF-16, like `strings`) is
screened. That is a superset of all text the file holds, so the inspection is COMPLETE when the
whole file was read; it can only make a file more likely to be withheld, never less. Embedded
pictures are not OCR'd (counted as not inspected, as for DOCX pictures that are not selected).

Not supported here, documented instead: legacy PowerPoint (.ppt) and Excel (.xls) - textutil
does not read them; Pages / Keynote / Numbers packages (see reports/MFI_025_OCR_AND_LAYOUT.md).
"""
from __future__ import annotations

import re

from cos.files.reader.limits import Limits
from cos.files.reader.base import (EMPTY, FAILED, INSPECTION_COMPLETE, INSPECTION_PARTIAL, OK, TOO_LARGE, Extractor,
                                 bound_text, which)
from cos.files.reader.safety import open_user_file_readonly, run_tool_with_input

MAX_BYTES = 30_000_000            # a larger RTF / DOC is not read (TOO_LARGE)
MAX_SCREEN_CHARS = 12_000_000     # raw printable runs screened at most; beyond -> PARTIAL
_ASCII_RUN = re.compile(rb"[\x20-\x7e\t]{4,}")
_UTF16_RUN = re.compile(rb"(?:[\x20-\x7e]\x00){4,}")
_PICT = re.compile(rb"\\pict\b|\\shppict\b|\\objdata\b")
_FORMAT = {".rtf": "rtf", ".doc": "doc"}


def raw_strings(data: bytes) -> str:
    """Every printable run of 4+ characters, single-byte and UTF-16LE (Word's two text encodings)."""
    a = b"\n".join(_ASCII_RUN.findall(data)).decode("ascii", "replace")
    u = "\n".join(m.decode("utf-16-le", "replace") for m in _UTF16_RUN.findall(data))
    return a + "\n" + u


class TextutilExtractor(Extractor):
    name = "textutil"
    version = "1"
    extensions = (".rtf", ".doc")

    def availability(self):
        t = which("textutil")
        return (True, f"textutil ({t})") if t else (False, "textutil not found (macOS only)")

    def extract(self, path, limits: Limits, expect=None):
        tool = which("textutil")
        if not tool:
            return self.result(FAILED, error="textutil is not available")
        ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
        fmt = _FORMAT.get(ext)
        if fmt is None:
            return self.result(FAILED, error="not an RTF or DOC file")
        with open_user_file_readonly(path, expect) as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return self.result(TOO_LARGE, error=f"larger than {MAX_BYTES} bytes: not read")
        if not data:
            return self.result(EMPTY, inspection=INSPECTION_COMPLETE, screened="whole file (empty)")
        r = run_tool_with_input([tool, "-stdin", "-format", fmt, "-convert", "txt", "-stdout"], data,
                                timeout=limits.tool_timeout_s, max_output=limits.tool_max_output_bytes)
        text = r.stdout.decode("utf-8", "replace")
        if r.returncode != 0 or (not text.strip() and b"rror" in r.stderr):
            return self.result(FAILED, error="textutil could not read the document")
        screen = raw_strings(data)
        complete = len(screen) <= MAX_SCREEN_CHARS
        screen = screen[:MAX_SCREEN_CHARS]
        pictures = len(_PICT.findall(data)) if fmt == "rtf" else None
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        from cos.files.reader.pdf_layout import printable_signals, without_fields
        heads = [x for x in (without_fields(ln)[:120] for ln in lines[:3] if len(ln) <= 120) if len(x.split()) >= 2]
        meta = {"backend": "textutil", "format": fmt, "layout": printable_signals(text), "headings": heads[:3],
                "pictures_not_inspected": pictures, "text_scope": "document body (textutil)"}
        insp = INSPECTION_COMPLETE if complete else INSPECTION_PARTIAL
        screened = ("whole file: document text plus every printable run in the raw file (headers, footers, "
                    "comments and properties included)" + ("" if complete else " - screening limit reached"))
        body, trunc = bound_text(text, limits)
        if not body:
            return self.result(EMPTY, metadata=meta, inspection=insp, screened=screened, privacy_text=screen)
        return self.result(OK, title=None, text=body, truncated=trunc, unit_count=len(lines), unit_kind="paragraphs",
                           metadata=meta, inspection=insp, screened=screened, privacy_text=text + "\n" + screen,
                           headings=heads[:3])
