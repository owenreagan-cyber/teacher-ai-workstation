# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/classification/naming.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Proposed filenames and folders (proposals only — nothing is renamed, moved or created).

Folder (relative to the owner's school library; see docs/NAMING_AND_TAXONOMY.md):
    <library year>/<Subject>[/<Course>]                       subject files
    <library year>/Classroom Resources/<Category>             classroom resources
    <library year>/<category folder override>                 e.g. Planning & Reference
    Previous School Years/<document year>/...                 explicitly older documents
The library year is the year being ORGANISED (owner-configured). A document's own year is
used only when written explicitly in its name, title or folder, and is never inferred from
file dates, so an old resource is never presented as new.

Filename:
    <Course or Subject> - [Publisher] - [identifiers] - [Topic] - [Resource type] [(Draft)] [(YYYY-YYYY)].<ext>
When no topic is known, the descriptive words of the original name take the topic slot
(MFI 0.2: "US Regions Map.pdf" -> "History - US Regions - Map.pdf"); generic stems such as
"scan_0084" or "IMG_2041" are never carried over.
The original extension is preserved exactly. Explicit unit/chapter/lesson/week/test numbers
in the original name are preserved. Words already present are not repeated.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

from cos.files.classify import taxonomy as tx
from cos.files.classify.models import Classification, Proposal
from cos.files.textnorm import normalise

PROPOSE_THRESHOLD = 0.70   # below this heuristic score a proposal is NEEDS_REVIEW

# MFI 0.2.5: how a resource type reads in a teacher-facing file name (the taxonomy name is kept
# everywhere else). Only renames that make a name clearer are listed.
TYPE_DISPLAY = {"Slides": "Presentation"}
# An explicit, numbered version in the ORIGINAL name ("v2", "version 3", "rev 2") is meaningful
# and kept as " (v2)"; vague words ("final", "new", "updated") are not versions and are dropped.
VERSION_RE = re.compile(r"(?<![A-Za-z0-9])(?:v|ver|version|rev|revision)[ ._-]?(\d{1,3})(?![0-9])", re.I)


def explicit_version(original_stem: str) -> Optional[str]:
    m = VERSION_RE.search(unicodedata.normalize("NFKC", original_stem))
    return f"v{int(m.group(1))}" if m else None

# Files whose names software may depend on: never proposed for renaming.
APP_MANAGED_NAMES = frozenset({
    "index.html", "index.htm", "package.json", "package-lock.json", "yarn.lock", "makefile", "readme",
    "readme.md", "readme.txt", "license", "license.txt", "info.plist", "desktop.ini", "thumbs.db",
    "pyproject.toml", "requirements.txt", "dockerfile", "gemfile", "cargo.toml", "go.mod", "manifest.json",
})
APP_MANAGED_EXTENSIONS = frozenset({
    ".plist", ".sqlite", ".sqlite3", ".db", ".lock", ".ini", ".cfg", ".conf", ".yaml", ".yml", ".toml",
    ".json", ".py", ".js", ".mjs", ".ts", ".css", ".sh", ".zsh", ".rb", ".go", ".rs", ".swift", ".java",
    ".c", ".h", ".cpp", ".dylib", ".so", ".exe", ".ipynb", ".xml", ".log",
    # 0.2: model files (renaming breaks the applications that load them by name)
    ".gguf", ".ggml", ".safetensors", ".onnx", ".mlmodel", ".mlpackage", ".pt", ".pth", ".ckpt", ".tflite", ".h5",
})


def is_application_managed(name: str) -> bool:
    low = name.casefold()
    if low in APP_MANAGED_NAMES:
        return True
    ext = low.rsplit(".", 1)[1] if "." in low.lstrip(".") else ""
    return bool(ext) and "." + ext in APP_MANAGED_EXTENSIONS


def sanitise_component(s: str) -> str:
    s = unicodedata.normalize("NFC", s)
    # bidi overrides, zero-width, surrogates, private-use and unassigned code points are dropped; every control
    # character (C0, DEL and C1, which includes the CSI introducer) and line/paragraph separator becomes a space
    s = "".join(" " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch for ch in s
                if unicodedata.category(ch) not in ("Cf", "Cs", "Co", "Cn"))
    s = re.sub(r"[/:\\]", " ", s)                       # path separators
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s


def clean_original_stem(stem: str, drop: tuple[str, ...] = ()) -> str:
    """Tidy an original stem and remove words already carried by other name components."""
    stem = re.sub(r"[_]+", " ", stem)
    stem = re.sub(r"\s*\(\d+\)\s*$", "", stem)                       # trailing " (1)"
    stem = re.sub(r"\s*\((draft|final|copy)\)", "", stem, flags=re.I)  # carried by status
    stem = re.sub(r"^(copy of\s+)+|\s+copy$", "", stem, flags=re.I)
    for d in drop:
        if d:
            stem = re.sub(re.escape(d), " ", stem, flags=re.I)
    stem = re.sub(r"^[\s\-–]+|[\s\-–]+$", "", stem)
    stem = re.sub(r"\s*-\s*(-\s*)+", " - ", stem)
    return sanitise_component(stem)


# Original stems that say nothing about the document ("scan_0084", "IMG_1234", "Document1",
# "untitled 3"): never carried into a proposed name (MFI 0.2).
_GENERIC_STEM_WORDS = frozenset({"scan", "scanned", "img", "image", "document", "doc", "untitled", "file", "new",
                                 "copy", "final", "download", "dsc", "pxl", "photo", "screenshot", "screen", "shot",
                                 "misc", "temp", "tmp", "page", "pages", "of", "v", "version"})


def is_generic_stem(stem: str) -> bool:
    words = normalise(stem).split()
    return all(w.isdigit() or w in _GENERIC_STEM_WORDS or re.fullmatch(r"[a-z]?\d+[a-z]?", w) for w in words)


def grounded_parts(c: Classification) -> int:
    """Number of evidence-backed name components (lead, publisher, identifiers, topic, type). A phrase taken
    from the document's own title counts (0.2.6): it is the document's wording, not a leftover of the old name."""
    lead = c.get("grade_course") or c.get("subject") or c.get("resource_category")
    return (int(bool(lead)) + int(bool(c.publisher)) + len(c.identifiers or ([c.get("unit_chapter")]
                                                                           if c.get("unit_chapter") else []))
            + int(bool(c.get("topic") or c.name_basis == "title")) + int(bool(c.get("resource_type"))))


_VERSION_WORDS = frozenset({"final", "draft", "updated", "revised", "revision", "rev", "copy", "of", "new", "old",
                            "edited", "v", "version", "latest", "answer", "answers", "ans", "key", "answerkey",
                            "ver"})
_ID_WORDS = frozenset({"unit", "chapter", "ch", "lesson", "lsn", "module", "week", "test", "quiz"})
MAX_REMAINDER_WORDS = 6


def _display_tokens(stem: str) -> list[str]:
    """Tokens of an original stem with their original casing (same splits as textnorm.normalise)."""
    t = unicodedata.normalize("NFKC", stem)
    t = re.sub(r"\s*\(\d+\)\s*$", "", t)
    t = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t)
    t = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", t)
    t = re.sub(r"(?<=\d)(?=[A-Za-z]{3,})", " ", t)
    t = re.sub(r"[_\-.+,;:!?/\\|\[\]{}\"()#@*=~`^<>$%&\u2013\u2014]+", " ", t)
    return t.split()


def _stem_of(word: str) -> str:
    """A crude singular form, only to avoid repeating "Fraction" next to "Fractions"."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def descriptive_remainder(c: Classification, original_stem: str, parts: list[str]) -> Optional[str]:
    """Words of the original name that say something the proposed components do not (MFI 0.2):
    "US Regions Map" -> "US Regions". Words already carried by the name, by the evidence for the
    course / type / unit / lesson / status, version and answer-key words, identifiers and
    generic words ("scan", "img", "document") are dropped. Grounded in the original name only."""
    used = set(normalise(" ".join(parts)).split())
    stems = {_stem_of(w) for w in used}
    for k in ("grade_course", "resource_type", "unit_chapter", "lesson", "status"):
        f = c.fields.get(k)
        for e in (f.evidence if f else []):
            if e.source == "filename":
                used |= set(normalise(re.sub(r"\(.*?\)", " ", e.matched.split(":")[-1])).split())
    keep = []
    toks = _display_tokens(original_stem)
    for i, tok in enumerate(toks):
        n = normalise(tok)
        nxt = normalise(toks[i + 1]) if i + 1 < len(toks) else ""
        if (not n or n in used or _stem_of(n) in stems or n in _VERSION_WORDS or n in _GENERIC_STEM_WORDS
                or re.fullmatch(r"v\d{1,3}", n)
                or (n in _ID_WORDS and (nxt.isdigit() or n in ("test", "quiz")))
                or n.isdigit() or re.fullmatch(r"[a-z]?\d+[a-z]?", n)):
            continue
        keep.append(sanitise_component(tok))
    keep = [k for k in keep if k]
    if not keep or len(keep) > MAX_REMAINDER_WORDS:
        return None
    return " ".join(keep)


def _join_without_repeats(parts: list[str]) -> list[str]:
    """Drop a component whose words all already appear in earlier components."""
    seen: set[str] = set()
    out = []
    for p in parts:
        words = set(normalise(p).split())
        if not words or words <= seen:
            continue
        out.append(p)
        seen |= words
    return out


def _fit(parts: list[str], suffix: str, limit: int) -> str:
    name = ""
    for p in parts:
        cand = p if not name else f"{name} - {p}"
        if len(cand) + len(suffix) > limit and name:
            break
        name = cand
    name = (name + suffix)[:limit].rstrip(" -.")
    return name


def proposed_filename(c: Classification, original_name: str, taxonomy: Optional[tx.Taxonomy] = None) -> Optional[str]:
    if not c.is_classified:
        return None
    t = taxonomy or tx.builtin()
    stem, dot, ext = original_name.rpartition(".")
    if not dot or not stem:
        stem, ext = original_name, ""
    course = c.get("grade_course") if c.get("grade_course") in t.course_names() else None
    level = c.combined_level.replace("/", "-") if c.combined_level and not course else None   # "Math 5-4"
    lead = course or level or c.get("subject") or c.get("resource_category")
    parts = [lead]
    if c.get("subject") and c.get("grade_course") and not course:
        parts.append(c.get("grade_course"))           # e.g. "Grade 4"
    if c.publisher:
        parts.append(c.publisher)
    ids = c.identifiers or [x for x in (c.get("unit_chapter"), c.get("lesson")) if x]
    parts += ids
    topic = c.get("topic")
    c.name_basis = None if c.name_basis == "title" else c.name_basis
    extra = None
    if topic:
        # 0.2.6: the classified topic does not replace the other descriptive words of the original name
        # ("Energy Transformation Cards" is not just "Energy"): what the components do not already say is kept
        head = [sanitise_component(p) for p in parts + [topic, c.get("resource_type")] if p]
        extra = descriptive_remainder(c, stem, head)
    else:
        head = [sanitise_component(p) for p in parts + [c.get("resource_type")] if p]
        remainder = descriptive_remainder(c, stem, head)
        hint = (c.title_hint or {}).get("value")
        # the document's own title or opening heading replaces the old name's leftovers only when those are
        # missing, or when the classified fields alone could not ground the name (0.2.6)
        grounded_without_topic = len([p for p in head if p])
        if hint and (remainder is None or grounded_without_topic < 2):
            topic, c.name_basis = hint, "title"
        else:
            topic = remainder
    rt = c.get("resource_type")
    parts += [topic, extra, TYPE_DISPLAY.get(rt, rt) if rt else None]
    parts = _join_without_repeats([sanitise_component(p) for p in parts if p])
    suffix = ""
    ver = explicit_version(stem)
    if ver:
        suffix += f" ({ver})"
    if c.get("status") == "DRAFT":
        suffix += " (Draft)"
    if c.get("academic_year"):
        suffix += f" ({c.get('academic_year')})"
    name = _fit(parts, suffix, t.max_filename_chars)
    ext = "".join(ch for ch in unicodedata.normalize("NFC", ext) if ch.isalnum())[:12]      # letters and digits only
    tail = f".{ext}" if ext else ""
    while name and len((name + tail).encode("utf-8")) > MAX_NAME_BYTES:
        name = name[:-1].rstrip(" -.")
    return (name + tail) if name else None


def year_root(c: Classification, t: tx.Taxonomy) -> tuple[list[str], list[str]]:
    """(folder components for the year level, review reasons)."""
    doc_year = c.get("academic_year")
    lib = t.library_year
    if not lib:
        return [], ["library academic year not configured (set academic_year.library_year)"]
    if doc_year and doc_year < lib:
        return [t.previous_years_folder, doc_year], []
    if doc_year and doc_year > lib:
        return [lib], [f"document year {doc_year} is after the library year {lib}"]
    return [lib], []


def proposed_folder(c: Classification, taxonomy: Optional[tx.Taxonomy] = None) -> tuple[Optional[str], list[str]]:
    t = taxonomy or tx.builtin()
    root, reasons = year_root(c, t)
    if c.get("subject"):
        subj = t.entry("subjects", c.get("subject"))
        parts = root + (subj.folder.split("/") if subj and subj.folder else [c.get("subject")])
        course = t.entry("courses", c.get("grade_course") or "")
        if course:
            parts += course.folder.split("/") if course.folder else [course.name]
    elif c.get("resource_category"):
        cat = t.entry("resource_categories", c.get("resource_category"))
        if cat and cat.folder:
            parts = root + cat.folder.split("/")
        else:
            parts = root + t.classroom_resources_folder.split("/") + [c.get("resource_category")]
    else:
        return None, reasons
    return "/".join(sanitise_component(p) for p in parts), reasons


IN_PROGRESS_SUFFIXES = (".icloud", ".download", ".crdownload", ".part", ".partial", ".opdownload", ".tmp")
COMPOUND_INNER = frozenset({"tar", "pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "txt", "csv", "jpg", "jpeg",
                            "png", "pages", "key", "numbers", "html", "zip"})
MAX_NAME_BYTES = 255        # APFS limit, in UTF-8 bytes


def not_renamable_reason(name: str) -> Optional[str]:
    """Why a file name must not receive a proposal: cloud stubs, unfinished downloads and compound
    extensions ("x.tar.gz", "report.docx.pdf") whose inner suffix a rename would destroy (0.2)."""
    low = name.casefold()
    if low.endswith(IN_PROGRESS_SUFFIXES):
        return "cloud placeholder or unfinished download: never renamed"
    parts = name.split(".")
    if len(parts) >= 3 and parts[-2].casefold() in COMPOUND_INNER and parts[0]:
        return "compound extension: renaming could break it; left for human review"
    return None


def make_proposal(c: Classification, source_path: str, original_name: str,
                  taxonomy: Optional[tx.Taxonomy] = None) -> Proposal:
    t = taxonomy or tx.builtin()
    why_not = not_renamable_reason(original_name)
    if why_not:
        return Proposal(source_path, None, None, "NONE", why_not, 0.0, "NEEDS_REVIEW")
    if is_application_managed(original_name):
        return Proposal(source_path, None, None, "NONE",
                        "application-managed file: its name may be referenced by software; never renamed",
                        0.0, "NEEDS_REVIEW")
    if not c.is_classified:
        why = "ambiguous: " + ", ".join(c.ambiguities) if c.ambiguities else "insufficient evidence"
        return Proposal(source_path, None, None, "REVIEW", f"unclassified ({why}); left for human review",
                        0.0, "NEEDS_REVIEW")
    folder, review = proposed_folder(c, t)
    conf = c.confidence
    if c.ambiguities:
        # Ambiguity is review-only: the folder of the unambiguous fields is shown as a hint,
        # but no new name is proposed (it would rest on a guess).
        review.append("ambiguous " + ", ".join(c.ambiguities))
        fname, action = None, "REVIEW"
    else:
        fname = proposed_filename(c, original_name, t)
        if fname and fname != original_name and grounded_parts(c) < 2:
            # 0.2.6: only one component of the name is grounded in evidence (usually just the subject): a new
            # name would add little more than a prefix, so the original name is KEPT and only the folder is proposed.
            fname = original_name
            c.name_basis = "kept_original"
            kept = ("name kept: only one part of a descriptive name is grounded in evidence, so the "
                    "original name is not replaced")
            if kept not in c.notes:               # idempotent: a cached classification is proposed again every scan
                c.notes.append(kept)
        action = "MOVE" if fname == original_name else "RENAME_AND_MOVE"
    if conf < PROPOSE_THRESHOLD:
        review.append(f"heuristic score {conf:.2f} below {PROPOSE_THRESHOLD:.2f}")
    review += [r for r in (c.review or []) if r not in review]          # 0.2.5
    state = "NEEDS_REVIEW" if review else "PROPOSED"
    basis = ", ".join(f"{k}={c.get(k)}" for k in ("subject", "grade_course", "unit_chapter", "topic",
                                                  "resource_type", "resource_category", "academic_year") if c.get(k))
    reason = f"rules: {basis}" + (f"; review: {'; '.join(review)}" if review else "")
    return Proposal(source_path, fname, folder, action, reason, conf, state)


def withheld_proposal(source_path: str, why: str) -> Proposal:
    """Proposal for an item whose content was withheld for privacy: review only, no content-based name."""
    return Proposal(source_path, None, None, "REVIEW", why, 0.0, "NEEDS_REVIEW")


# --------------------------------------------------------------------------- 0.2.5 explanations
_EXPLAIN_FIELDS = (("grade_course", "course"), ("subject", "subject"), ("unit_chapter", "unit / chapter"),
                   ("lesson", "lesson"), ("topic", "topic"), ("resource_type", "resource type"),
                   ("resource_category", "category"))


def explain(evidence: dict, original_name: str, proposed_name: Optional[str]) -> dict:
    """Why each part of a proposed name is there, from the stored evidence (no file access), and
    how the proposal compares with the existing name. Descriptive only: nothing is approved."""
    parts = []
    for key, label in _EXPLAIN_FIELDS:
        f = evidence.get(key) if isinstance(evidence, dict) else None
        if not isinstance(f, dict) or not f.get("value"):
            continue
        srcs = sorted({str(e.get("source")) for e in f.get("evidence", []) if isinstance(e, dict)})
        parts.append({"field": label, "value": f["value"], "sources": srcs,
                      "strength": "strong" if (f.get("confidence") or 0) >= PROPOSE_THRESHOLD else "weak"})
    hint = evidence.get("_title_hint") if isinstance(evidence, dict) else None
    if isinstance(hint, dict) and evidence.get("_name_basis") == "title":
        parts.append({"field": "title phrase", "value": hint.get("value"), "sources": [str(hint.get("source"))],
                      "strength": "document wording"})
    out = {"components": parts, "change": "none"}
    if isinstance(evidence, dict) and evidence.get("_name_basis") == "kept_original":
        out["name_basis"] = "original name kept: too little evidence for a descriptive name"
    if not proposed_name:
        out["change"] = "no name proposed"
        return out
    if proposed_name == original_name:
        out["change"] = "unchanged"
        return out
    o = set(normalise(original_name.rsplit(".", 1)[0]).split())
    p = set(normalise(proposed_name.rsplit(".", 1)[0]).split())
    out["change"] = "renamed"
    out["kept_words"] = len(o & p)
    out["added_words"] = sorted(p - o)[:12]
    out["dropped_words"] = len(o - p)
    o_ext = original_name.rsplit(".", 1)[1].lower() if "." in original_name.lstrip(".") else ""
    p_ext = proposed_name.rsplit(".", 1)[1].lower() if "." in proposed_name.lstrip(".") else ""
    out["extension_kept"] = o_ext == p_ext
    return out
