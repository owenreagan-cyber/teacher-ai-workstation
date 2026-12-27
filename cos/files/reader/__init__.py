"""Bounded, read-only document reader ported from Mac File Intelligence 0.2.6 (commit 2cf51e6).

Differences from the source: imports are rewritten, curriculum names are generic, overrides are
read from Master Chief's state folder, the optional python-docx, python-pptx and openpyxl paths
are removed (they skipped privacy screening), and OCR is not ported (see noocr.py), so pictures and
scanned pages are reported as not read.
"""
__version__ = "0.2.6+cos"
