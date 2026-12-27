# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/__init__.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Extractor registry and the single dispatch point used by the scanner pipeline."""
from __future__ import annotations

import subprocess

from cos.files.reader.limits import Limits
from cos.files.reader.base import (DISABLED_FOR_SAFETY, FAILED, SKIPPED_NOT_FILE, SKIPPED_PLACEHOLDER, TOO_LARGE,
                                 UNSUPPORTED, ExtractionResult, Extractor)
from cos.files.reader.docx import DocxExtractor
from cos.files.reader.image import ImageExtractor
from cos.files.reader.legacy import TextutilExtractor
from cos.files.reader.ooxml import OoxmlError
from cos.files.reader.pdf import PdfExtractor
from cos.files.reader.pptx import PptxExtractor
from cos.files.reader.text import CsvExtractor, HtmlExtractor, TextExtractor
from cos.files.reader.xlsx import XlsxExtractor
from cos.files.classify.privacy import PrivacyPolicy
from cos.files.reader.safety import PlaceholderRefused, ReadOnlyViolation, ToolOutputTooLarge, UnsafeHandoff

EXTRACTORS: list[Extractor] = [TextExtractor(), CsvExtractor(), HtmlExtractor(), PdfExtractor(), DocxExtractor(),
                               PptxExtractor(), XlsxExtractor(), ImageExtractor(), TextutilExtractor()]
BY_EXT = {ext: ex for ex in EXTRACTORS for ext in ex.extensions}

# Known formats with no extractor in 0.1 — reported explicitly, never guessed at.
KNOWN_UNSUPPORTED = {
    ".ppt": "legacy PowerPoint binary (macOS textutil cannot read it)",
    ".xls": "legacy Excel binary (macOS textutil cannot read it)", ".pages": "Apple Pages package", ".key": "Apple Keynote package",
    ".numbers": "Apple Numbers package", ".odt": "OpenDocument text", ".epub": "EPUB",
    ".zip": "archive (never expanded)", ".dmg": "disk image", ".mp4": "video", ".mov": "video",
    ".mp3": "audio", ".m4a": "audio", ".svg": "vector image (planned)", ".notebook": "SMART Notebook",
}

# Size ceiling before any extractor runs (bytes).
MAX_EXTRACT_BYTES = 200_000_000


def support_matrix() -> list[dict]:
    rows = []
    for ex in EXTRACTORS:
        ok, backend = ex.availability()
        rows.append({"extractor": ex.name, "extensions": list(ex.extensions), "available": ok, "backend": backend})
    return rows


# Exceptions whose messages are written by MFI itself and never contain paths or document text.
_OWN_MESSAGE_ERRORS = (OoxmlError,)


def _safe_error(e: BaseException) -> str:
    """An error string that never contains a path, filename or document content."""
    if isinstance(e, _OWN_MESSAGE_ERRORS):
        return str(e)[:200]
    if isinstance(e, OSError):
        return f"{type(e).__name__} (errno {e.errno})" if e.errno else type(e).__name__
    if isinstance(e, ReadOnlyViolation):
        return f"{type(e).__name__}: {e}"[:200]    # messages in mfi.safety never include paths
    return type(e).__name__


def extract(meta, limits: Limits) -> ExtractionResult:
    """Extract one inventoried item. Never raises; never opens placeholders.

    The file is pinned to the inode recorded at scan time: if the path now names a different
    file (replaced, swapped for a symlink, deleted), extraction fails closed.
    """
    if meta.is_placeholder:
        return ExtractionResult("none", "0", SKIPPED_PLACEHOLDER,
                                error="cloud-only placeholder: content not downloaded")
    if meta.kind != "file":
        return ExtractionResult("none", "0", SKIPPED_NOT_FILE, error=f"{meta.kind} is not extracted")
    if meta.is_alias:
        return ExtractionResult("none", "0", SKIPPED_NOT_FILE, error="Finder alias: target not resolved")
    ex = BY_EXT.get(meta.extension)
    if ex is None:
        why = KNOWN_UNSUPPORTED.get(meta.extension, "no extractor for this format")
        return ExtractionResult("none", "0", UNSUPPORTED, error=why)
    if meta.size > MAX_EXTRACT_BYTES:
        return ExtractionResult(ex.name, ex.version, TOO_LARGE, error=f"{meta.size} bytes exceeds extraction limit")
    try:
        r = ex.extract(meta.path, limits, expect=(meta.device, meta.inode))
    except PlaceholderRefused:
        return ExtractionResult(ex.name, ex.version, SKIPPED_PLACEHOLDER, error="became dataless during scan")
    except subprocess.TimeoutExpired:
        return ExtractionResult(ex.name, ex.version, FAILED, error="external tool timed out")
    except ToolOutputTooLarge:
        return ExtractionResult(ex.name, ex.version, FAILED, error="external tool output exceeded the limit")
    except UnsafeHandoff as e:
        return ExtractionResult(ex.name, ex.version, DISABLED_FOR_SAFETY, error=_safe_error(e))
    except (OSError, ReadOnlyViolation, ValueError, KeyError, IndexError, UnicodeError) as e:
        return ExtractionResult(ex.name, ex.version, FAILED, error=_safe_error(e))
    except Exception as e:  # noqa: BLE001 - recorded explicitly, never silent
        return ExtractionResult(ex.name, ex.version, FAILED, error=f"unexpected {type(e).__name__}")
    try:
        return screen(r)
    except Exception as e:  # noqa: BLE001 - a screening fault must not let the text through
        return ExtractionResult(ex.name, ex.version, FAILED, error=f"screening {type(e).__name__}")


def screen(r: ExtractionResult) -> ExtractionResult:
    """Privacy screening of everything an extractor read. The transient screening text (later
    pages, notes, comments, spreadsheet rows) is checked here and then discarded: it never
    leaves this function."""
    from cos.files.classify.privacy import detect_sensitive_text, header_shape_reasons, sensitive_header_reasons
    r.metadata = PrivacyPolicy.sanitise_metadata(r.metadata)
    reasons = PrivacyPolicy.content_reasons(r.title, r.text, r.metadata)
    reasons += [x for x in detect_sensitive_text(r.privacy_text, *r.headings) if x not in reasons]
    cells = list(r.metadata.get("header") or []) + list(r.metadata.get("sheet_names") or [])
    for hs in (r.metadata.get("headers") or {}).values():
        cells += list(hs or [])
    reasons += [x for x in sensitive_header_reasons(cells) if x not in reasons]
    # The kept "header" row must look like a header, not data (a first row of names) — and a
    # sensitive header behind a banner line counts too: the leading rows are screened as headers.
    reasons += [x for x in header_shape_reasons(cells) if x not in reasons]
    for row in r.privacy_rows or ():
        reasons += [x for x in sensitive_header_reasons(row) if x not in reasons]
    r.privacy_text = None
    r.privacy_rows = None
    if reasons:
        r.sensitive = True
        r.sensitive_reasons = reasons
    return r
