# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/config.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Hard limits for reading and scanning."""
from __future__ import annotations

import dataclasses
import os
from pathlib import Path

TAXONOMY_FILENAME = "taxonomy.toml"   # owner override, in the state folder, never in Git
PRIVACY_FILENAME = "privacy.toml"     # owner additions, in the state folder, never in Git

# Hard ceilings: CLI values above these are refused, not silently clamped.
HARD_MAX_FILES = 10_000
HARD_MAX_DEPTH = 20
HARD_MAX_ENTRIES_VISITED = 200_000
HARD_MAX_DIRECTORIES_VISITED = 50_000
HARD_MAX_SKIPPED_RECORDS = 20_000
HARD_MAX_ENTRIES_PER_DIRECTORY = 50_000
HARD_MAX_SCAN_SECONDS = 3_600

# Bounds for each scan limit: (field, minimum, hard maximum).
_SCAN_BOUNDS = (
    ("max_files", 1, HARD_MAX_FILES),
    ("max_depth", 0, HARD_MAX_DEPTH),
    ("max_entries_visited", 1, HARD_MAX_ENTRIES_VISITED),
    ("max_directories_visited", 1, HARD_MAX_DIRECTORIES_VISITED),
    ("max_skipped_records", 0, HARD_MAX_SKIPPED_RECORDS),
    ("max_entries_per_directory", 1, HARD_MAX_ENTRIES_PER_DIRECTORY),
    ("max_scan_seconds", 1, HARD_MAX_SCAN_SECONDS),
)


@dataclasses.dataclass(frozen=True)
class Limits:
    # --- traversal (each enforced independently; see docs/SAFETY_MODEL.md)
    max_files: int = 1_000                  # items recorded in the inventory
    max_depth: int = 8                      # directory levels below a root
    max_entries_visited: int = 20_000       # every directory entry examined, excluded ones included
    max_directories_visited: int = 2_000    # directories listed
    max_skipped_records: int = 1_000        # individual skip records kept (aggregates always kept)
    max_entries_per_directory: int = 5_000  # entries read from any single directory listing
    max_scan_seconds: int = 300             # wall-clock budget for scan + hash + extraction
    # --- content
    max_text_chars: int = 20_000        # bounded text kept per file
    max_read_bytes: int = 2_000_000     # bytes read from a plain-text file
    hash_max_bytes: int = 100_000_000   # files larger than this are not hashed
    max_zip_member_bytes: int = 20_000_000  # OOXML part size ceiling (zip-bomb guard)
    max_zip_members: int = 5_000
    tool_timeout_s: int = 20            # pdftotext / pdfinfo / exiftool
    tool_max_output_bytes: int = 4_000_000  # stdout kept from an external tool before it is killed
    sample_rows: int = 5                # spreadsheet rows sampled per sheet (BOUNDED_TEXT only)
    max_units: int = 25                 # slides / sheets / headings listed
    # --- MFI 0.2 content policy
    headers_only: bool = False          # spreadsheets: persist sheet names + header row, never row values
    privacy_scan_pages: int = 100       # PDF pages screened for sensitive content (only page 1 is kept)
    privacy_scan_slides: int = 200      # slides screened (text of the first max_units is kept)
    privacy_scan_paragraphs: int = 5000 # DOCX paragraphs screened (the first 60 are kept)
    privacy_scan_rows: int = 2000       # spreadsheet rows screened per sheet (values never kept in headers_only)
    privacy_scan_sheets: int = 50       # spreadsheet sheets screened
    privacy_screen_bytes: int = 48 * 1024 * 1024   # decompressed bytes one OOXML file may cost; beyond -> PARTIAL
    # --- MFI 0.2.4 layout and targeted OCR (every bound applies per document)
    ocr: bool = False                   # targeted local OCR (Tesseract; Vision when built); never a cloud call
    layout_pages: int = 30              # PDF pages analysed for layout (word boxes, headings, structure)
    max_ocr_pages: int = 6              # PDF pages OCR'd at most (no-text pages first, then picture-heavy ones)
    max_ocr_images: int = 8             # embedded DOCX / PPTX pictures OCR'd at most
    max_image_bytes: int = 15_000_000   # an embedded picture larger than this is not OCR'd
    ocr_seconds_per_file: int = 90      # OCR stops for a document after this much time
    # --- MFI 0.2.5 scan-wide content budgets (the whole scan, not one document). When one is spent,
    # the files after it are processed with less (no OCR) or not read at all, and the scan is PARTIAL.
    scan_ocr_seconds: int = 600         # OCR + page-rendering time across the scan
    scan_ocr_pages: int = 400           # pages and pictures OCR'd or rendered across the scan
    scan_pages: int = 20_000            # pages / slides / paragraphs units read across the scan
    scan_memory_mb: int = 2_048         # peak resident memory of MFI; beyond it no further file is read
    cache: bool = True                  # reuse unchanged extractions (mfi.cache); never across revoked approval

    def validate(self) -> None:
        for name, lo, hi in _SCAN_BOUNDS:
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"{name} must be an integer between {lo} and {hi}")

    def scan_limits(self) -> dict:
        return {name: getattr(self, name) for name, _, _ in _SCAN_BOUNDS}


def scan_limit_bounds() -> tuple[tuple[str, int, int], ...]:
    return _SCAN_BOUNDS


def app_dir() -> Path:
    """The file engine's state folder, inside Master Chief's state directory."""
    from cos.config import state_dir
    return Path(state_dir()) / "files"
