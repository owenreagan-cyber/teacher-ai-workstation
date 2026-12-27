# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/textnorm.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Text normalisation and keyword matching shared by the privacy policy and the classifier."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache


def strip_invisible(text: str) -> str:
    """Remove format characters (zero-width space/joiner, BOM, bidi controls: category Cf) and
    combining marks after NFKD, so "Stu\u200bdent" and "Studént" match "student"."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Mn"))


def normalise(text: str) -> str:
    """Lower-case, NFKC, accents and invisible characters removed, camelCase, letter→digit and
    digit→word (3+ letters) splits, punctuation to spaces."""
    text = unicodedata.normalize("NFKC", strip_invisible(text))
    text = text.replace("’", "'").replace("‘", "'")
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)       # camelCase
    text = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", text)        # unit3 -> unit 3
    text = re.sub(r"(?<=\d)(?=[A-Za-z]{3,})", " ", text)     # 5final -> 5 final (ordinals "4th" kept)
    text = text.lower().replace("&", " and ").replace("'", "")
    text = re.sub(r"[_\-.+,;:!?/\\|\[\]{}\"()#@*=~`^<>$%]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=4096)
def keyword_regex(kw: str) -> re.Pattern:
    """Whole-word, whitespace-tolerant pattern for an already-normalised keyword phrase."""
    return re.compile(r"(?<![a-z0-9])" + r"\s+".join(map(re.escape, kw.split())) + r"(?![a-z0-9])")


def has_keyword(normalised_text: str, normalised_kw: str) -> bool:
    return bool(keyword_regex(normalised_kw).search(normalised_text))
