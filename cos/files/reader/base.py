# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/base.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Extractor contract.

Every extractor returns an ExtractionResult with an explicit status. Nothing fails silently:
an exception inside an extractor becomes status FAILED with the exception type recorded.
Output text is always bounded. Extractors never open dataless (cloud-only) files.
"""
from __future__ import annotations

import dataclasses
import os
import re
import shutil
from typing import Optional

from cos.files.reader.limits import Limits

# Status values
OK = "OK"                                   # content extracted
EMPTY = "EMPTY"                             # readable, no text content
NEEDS_OCR = "NEEDS_OCR"                     # PDF/image with no text layer; OCR not run automatically
METADATA_ONLY = "METADATA_ONLY"             # e.g. images: metadata extracted, no text by design
UNSUPPORTED = "UNSUPPORTED"                 # no extractor for this format
DEPENDENCY_MISSING = "DEPENDENCY_MISSING"   # supported format, required library/tool absent
SKIPPED_PLACEHOLDER = "SKIPPED_PLACEHOLDER" # cloud-only file: never hydrated
SKIPPED_NOT_FILE = "SKIPPED_NOT_FILE"       # symlink, package, special object
TOO_LARGE = "TOO_LARGE"
ENCRYPTED = "ENCRYPTED"
FAILED = "FAILED"
DISABLED_FOR_SAFETY = "DISABLED_FOR_SAFETY"   # a safe handoff to an external tool could not be established
SKIPPED_TIME_LIMIT = "SKIPPED_TIME_LIMIT"     # the scan's time budget ran out before this file
NOT_READ = "NOT_READ"                         # MFI 0.2: content not read by policy (source not approved)

# Inspection completeness (MFI 0.2): did privacy screening cover the WHOLE document?
INSPECTION_COMPLETE = "COMPLETE"        # every page/slide/sheet/row/paragraph was screened
INSPECTION_PARTIAL = "PARTIAL"          # only part was screened: safety of the rest is UNKNOWN
INSPECTION_NONE = "NONE"                # no content was read
INSPECTIONS = (INSPECTION_COMPLETE, INSPECTION_PARTIAL, INSPECTION_NONE)

STATUSES = (OK, EMPTY, NEEDS_OCR, METADATA_ONLY, UNSUPPORTED, DEPENDENCY_MISSING, SKIPPED_PLACEHOLDER,
            SKIPPED_NOT_FILE, TOO_LARGE, ENCRYPTED, FAILED, DISABLED_FOR_SAFETY, SKIPPED_TIME_LIMIT, NOT_READ)


@dataclasses.dataclass
class ExtractionResult:
    extractor: str
    extractor_version: str
    status: str
    title: Optional[str] = None
    text: Optional[str] = None
    truncated: bool = False
    unit_count: Optional[int] = None
    unit_kind: Optional[str] = None       # pages / slides / sheets / paragraphs / lines
    metadata: dict = dataclasses.field(default_factory=dict)
    error: Optional[str] = None
    sensitive: bool = False
    sensitive_reasons: list = dataclasses.field(default_factory=list)
    # MFI 0.2 — how much of the document privacy screening covered, in words ("pages 12/12").
    inspection: str = INSPECTION_NONE
    screened: Optional[str] = None
    # Transient: text read ONLY for privacy screening (later pages, spreadsheet rows). It is
    # checked by mfi.extractors.extract() and cleared there; it is never persisted or shown.
    privacy_text: Optional[str] = dataclasses.field(default=None, repr=False)
    # Leading rows of each sheet / CSV (MFI 0.2), screened as possible headers. Transient, never stored.
    privacy_rows: Optional[list] = dataclasses.field(default=None, repr=False)
    # Structural headings (DOCX headings, slide titles, HTML headings, PDF first line,
    # spreadsheet headers): classification evidence source "heading".
    headings: list = dataclasses.field(default_factory=list)

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown extraction status {self.status}")
        if self.inspection not in INSPECTIONS:
            raise ValueError(f"unknown inspection state {self.inspection}")


def bound_text(text: Optional[str], limits: Limits) -> tuple[Optional[str], bool]:
    if text is None:
        return None, False
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    if len(text) > limits.max_text_chars:
        return text[: limits.max_text_chars], True
    return text, False


# --------------------------------------------------------------------------- sensitivity
def detect_sensitive(*texts: Optional[str]) -> list[str]:
    """Content sensitivity indicators (the patterns live in mfi.privacy)."""
    from cos.files.classify.privacy import detect_sensitive_text
    return detect_sensitive_text(*texts)


# Trusted locations are searched before PATH so a stray PATH entry cannot shadow a tool.
TRUSTED_TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin")


def which(tool: str) -> Optional[str]:
    """Locate a CLI tool in trusted prefixes, then on PATH (no installs, ever)."""
    for prefix in TRUSTED_TOOL_DIRS:
        p = os.path.join(prefix, tool)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which(tool)


def module_available(name: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


class Extractor:
    name = "base"
    version = "0"
    extensions: tuple[str, ...] = ()

    def availability(self) -> tuple[bool, str]:
        """(usable, which backend or why not)."""
        return True, "stdlib"

    def extract(self, path: str, limits: Limits, expect=None) -> ExtractionResult:  # pragma: no cover
        raise NotImplementedError

    def result(self, status: str, **kw) -> ExtractionResult:
        return ExtractionResult(self.name, self.version, status, **kw)
