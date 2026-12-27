# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/classification/taxonomy.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Owner-editable teaching-resource taxonomy (TOML, read with the standard-library tomllib).

The committed default lives in mfi/data/taxonomy_default.toml. An owner override in
<app dir>/taxonomy.toml (never in Git) is merged over it; see the header of the default
file for the merge rules. Invalid configuration raises TaxonomyError: unknown keys,
wrong types, duplicate names and keywords claimed by two entries of the same kind are
all refused rather than guessed at.
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import os
import re
import stat
import tomllib
from pathlib import Path
from typing import Optional

from cos.files.textnorm import normalise

DEFAULT_TAXONOMY_FILE = Path(__file__).resolve().parent / "data" / "taxonomy_default.toml"
FORBIDDEN_NAMES = {"approved"}
SECTIONS = ("subjects", "courses", "resource_categories", "resource_types", "topics", "publishers")
_ENTRY_KEYS = {
    "subjects": {"name", "keywords", "subsumes", "folder", "remove", "exclude", "generic_keywords"},
    "courses": {"name", "subject", "keywords", "folder", "remove", "generic_name", "combined_levels"},
    "resource_categories": {"name", "keywords", "folder", "remove", "subsumes"},
    "resource_types": {"name", "keywords", "extensions", "remove", "subsumes"},
    "topics": {"name", "keywords", "remove", "exclude"},
    "publishers": {"name", "keywords", "remove"},
}
_LIBRARY_KEYS = {"classroom_resources_folder", "previous_years_folder", "deletion_review_folder",
                 "max_filename_chars"}
_YEAR_KEYS = {"library_year", "accept_short_form", "earliest_year", "latest_year"}
_TOP_KEYS = {"schema_version", "library", "academic_year", *SECTIONS}
_YEAR_RE = re.compile(r"^(\d{4})-(\d{4})$")
_UNSAFE_FOLDER = re.compile(r"[\x00-\x1f\x7f:\\]")


class TaxonomyError(ValueError):
    """Invalid taxonomy configuration."""


@dataclasses.dataclass(frozen=True)
class Entry:
    name: str
    keywords: tuple[str, ...]          # normalised phrases
    folder: Optional[str] = None       # relative folder override
    subject: Optional[str] = None      # courses only
    subsumes: tuple[str, ...] = ()     # subjects and resource categories
    extensions: tuple[str, ...] = ()   # resource types only
    generic_name: bool = False         # courses only: a generic phrase such as "Course 1"
    exclude: tuple[str, ...] = ()      # subjects (0.2.5): phrases that are NOT evidence ("jingle bells")
    # subjects (0.2.6): vocabulary a general grammar worksheet shares with this subject. It is evidence
    # only TOGETHER with at least one subject-specific keyword; on its own it assigns nothing.
    generic_keywords: tuple[str, ...] = ()
    # courses (0.2.6): combined-level names ("Math 5/4") the OWNER maps to this course. Empty by
    # default: a combined level is never read as a single course unless the owner chose that mapping.
    combined_levels: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class Taxonomy:
    subjects: tuple[Entry, ...]
    courses: tuple[Entry, ...]
    resource_categories: tuple[Entry, ...]
    resource_types: tuple[Entry, ...]
    topics: tuple[Entry, ...]
    publishers: tuple[Entry, ...]
    classroom_resources_folder: str
    previous_years_folder: str
    deletion_review_folder: str
    max_filename_chars: int
    library_year: Optional[str]
    accept_short_form: bool
    earliest_year: int
    latest_year: int
    sources: tuple[str, ...]
    fingerprint: str

    def subject_names(self) -> list[str]:
        return [e.name for e in self.subjects]

    def entry(self, section: str, name: str) -> Optional[Entry]:
        return next((e for e in getattr(self, section) if e.name == name), None)

    def course_names(self) -> list[str]:
        return [e.name for e in self.courses]

    def year_ok(self, y1: int, y2: int) -> bool:
        return y2 == y1 + 1 and self.earliest_year <= y1 <= self.latest_year


# --------------------------------------------------------------------------- validation helpers
def _str(v, where, *, allow_empty=False, maxlen=120) -> str:
    if not isinstance(v, str):
        raise TaxonomyError(f"{where} must be a string")
    v = v.strip()
    if (not v and not allow_empty) or len(v) > maxlen:
        raise TaxonomyError(f"{where} is empty or longer than {maxlen} characters")
    return v


def _str_list(v, where) -> list[str]:
    if not isinstance(v, list):
        raise TaxonomyError(f"{where} must be a list of strings")
    return [_str(x, f"{where}[{i}]", maxlen=80) for i, x in enumerate(v)]


def _folder(v, where) -> str:
    v = _str(v, where, maxlen=200)
    parts = v.split("/")
    if v.startswith("/") or any(p.strip() in ("", ".", "..") for p in parts) or _UNSAFE_FOLDER.search(v):
        raise TaxonomyError(f"{where} must be a relative folder path without '..', ':' or control characters")
    return "/".join(p.strip() for p in parts)


def _name(v, where) -> str:
    n = _str(v, where, maxlen=60)
    if n.casefold() in FORBIDDEN_NAMES or "/" in n or _UNSAFE_FOLDER.search(n):
        raise TaxonomyError(f"{where}: '{n}' is not allowed as a name")
    return n


def _merge_section(base: list[dict], override: list, section: str, source: str) -> list[dict]:
    if not isinstance(override, list):
        raise TaxonomyError(f"{source}: [[{section}]] must be an array of tables")
    out = [dict(e) for e in base]
    seen = set()
    for i, e in enumerate(override):
        where = f"{source}: {section}[{i}]"
        if not isinstance(e, dict):
            raise TaxonomyError(f"{where} must be a table")
        unknown = set(e) - _ENTRY_KEYS[section]
        if unknown:
            raise TaxonomyError(f"{where}: unknown key(s) {sorted(unknown)}")
        name = _name(e.get("name"), f"{where}.name")
        if name.casefold() in seen:
            raise TaxonomyError(f"{where}: duplicate name '{name}' in the same file")
        seen.add(name.casefold())
        idx = next((j for j, b in enumerate(out) if b["name"].casefold() == name.casefold()), None)
        if e.get("remove") is True:
            if idx is None:
                raise TaxonomyError(f"{where}: cannot remove unknown {section} entry '{name}'")
            del out[idx]
            for other in out:          # a removed entry can no longer be subsumed by another
                if "subsumes" in other:
                    other["subsumes"] = [x for x in other["subsumes"] if str(x).casefold() != name.casefold()]
            continue
        if "remove" in e and e["remove"] is not False:
            raise TaxonomyError(f"{where}.remove must be true or false")
        entry = {k: v for k, v in e.items() if k != "remove"}
        if idx is None:
            out.append(entry)
        else:
            out[idx] = entry
    return out


def _build_entries(raw: list[dict], section: str) -> tuple[Entry, ...]:
    entries = []
    for i, e in enumerate(raw):
        where = f"{section}[{i}] '{e.get('name')}'"
        name = _name(e.get("name"), f"{where}.name")
        kws = tuple(dict.fromkeys(normalise(k) for k in _str_list(e.get("keywords", []), f"{where}.keywords")))
        if any(not k for k in kws):
            raise TaxonomyError(f"{where}: a keyword normalises to nothing")
        exts = tuple(x.lower() for x in _str_list(e.get("extensions", []), f"{where}.extensions"))
        if any(not x.startswith(".") for x in exts):
            raise TaxonomyError(f"{where}: extensions must look like '.ext'")
        if not kws and not exts:
            raise TaxonomyError(f"{where}: needs at least one keyword")
        rse = e.get("generic_name", False)
        if not isinstance(rse, bool):
            raise TaxonomyError(f"{where}.generic_name must be true or false")
        entries.append(Entry(
            name=name, keywords=kws,
            folder=_folder(e["folder"], f"{where}.folder") if "folder" in e else None,
            subject=_str(e["subject"], f"{where}.subject") if "subject" in e else None,
            subsumes=tuple(_str_list(e.get("subsumes", []), f"{where}.subsumes")),
            extensions=exts, generic_name=rse,
            exclude=tuple(dict.fromkeys(normalise(k) for k in _str_list(e.get("exclude", []), f"{where}.exclude"))),
            generic_keywords=tuple(dict.fromkeys(normalise(k) for k in _str_list(
                e.get("generic_keywords", []), f"{where}.generic_keywords"))),
            combined_levels=tuple(dict.fromkeys(normalise(k) for k in _str_list(
                e.get("combined_levels", []), f"{where}.combined_levels")))))
        gk = entries[-1].generic_keywords
        if gk and not set(gk) <= set(entries[-1].keywords):
            raise TaxonomyError(f"{where}: generic_keywords must also be listed in keywords")
        if entries[-1].combined_levels and entries[-1].subject is None:
            raise TaxonomyError(f"{where}: combined_levels are for courses only")
    names = [x.name.casefold() for x in entries]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise TaxonomyError(f"duplicate {section} name(s): {sorted(dup)}")
    owner: dict[str, str] = {}
    for x in entries:
        for k in x.keywords:
            if k in owner and owner[k] != x.name:
                raise TaxonomyError(f"keyword conflict in {section}: '{k}' is claimed by both "
                                    f"'{owner[k]}' and '{x.name}'")
            owner[k] = x.name
    return tuple(entries)


def _read_toml(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise TaxonomyError(f"{path.name}: invalid TOML ({e})") from None


def merge(base: dict, override: dict, source: str) -> dict:
    unknown = set(override) - _TOP_KEYS
    if unknown:
        raise TaxonomyError(f"{source}: unknown top-level key(s) {sorted(unknown)}")
    if override.get("schema_version", 1) != 1:
        raise TaxonomyError(f"{source}: unsupported schema_version")
    out = copy.deepcopy(base)
    for table, keys in (("library", _LIBRARY_KEYS), ("academic_year", _YEAR_KEYS)):
        if table in override:
            if not isinstance(override[table], dict):
                raise TaxonomyError(f"{source}: [{table}] must be a table")
            unknown = set(override[table]) - keys
            if unknown:
                raise TaxonomyError(f"{source}: [{table}] unknown key(s) {sorted(unknown)}")
            out.setdefault(table, {}).update(override[table])
    for s in SECTIONS:
        if s in override:
            out[s] = _merge_section(out.get(s, []), override[s], s, source)
    return out


def build(doc: dict, sources: tuple[str, ...]) -> Taxonomy:
    lib = doc.get("library", {})
    yr = doc.get("academic_year", {})
    secs = {s: _build_entries(doc.get(s, []), s) for s in SECTIONS}
    subject_names = {e.name for e in secs["subjects"]}
    if not subject_names:
        raise TaxonomyError("at least one subject is required")
    for c in secs["courses"]:
        if c.subject not in subject_names:
            raise TaxonomyError(f"course '{c.name}' refers to unknown subject '{c.subject}'")
    for s in secs["subjects"]:
        for x in s.subsumes:
            if x not in subject_names or x == s.name:
                raise TaxonomyError(f"subject '{s.name}' subsumes unknown subject '{x}'")
    rt_names = {e.name for e in secs["resource_types"]}
    for r in secs["resource_types"]:
        for x in r.subsumes:
            if x not in rt_names or x == r.name:
                raise TaxonomyError(f"resource type '{r.name}' subsumes unknown resource type '{x}'")
    cat_names = {e.name for e in secs["resource_categories"]}
    for c in secs["resource_categories"]:
        for x in c.subsumes:
            if x not in cat_names or x == c.name:
                raise TaxonomyError(f"resource category '{c.name}' subsumes unknown category '{x}'")
    clash = subject_names & cat_names
    if clash:
        raise TaxonomyError(f"name used as both subject and resource category: {sorted(clash)}")

    library_year = _str(yr.get("library_year", ""), "academic_year.library_year", allow_empty=True) or None
    earliest, latest = yr.get("earliest_year", 1990), yr.get("latest_year", 2100)
    for k, v in (("earliest_year", earliest), ("latest_year", latest)):
        if isinstance(v, bool) or not isinstance(v, int) or not 1900 <= v <= 2200:
            raise TaxonomyError(f"academic_year.{k} must be a year between 1900 and 2200")
    if earliest > latest:
        raise TaxonomyError("academic_year.earliest_year is after latest_year")
    if library_year:
        m = _YEAR_RE.match(library_year)
        if not m or int(m.group(2)) != int(m.group(1)) + 1 or not earliest <= int(m.group(1)) <= latest:
            raise TaxonomyError("academic_year.library_year must look like 2026-2027 (consecutive years)")
    short = yr.get("accept_short_form", True)
    if not isinstance(short, bool):
        raise TaxonomyError("academic_year.accept_short_form must be true or false")
    max_chars = lib.get("max_filename_chars", 120)
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 40 <= max_chars <= 200:
        raise TaxonomyError("library.max_filename_chars must be an integer between 40 and 200")

    fp = hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return Taxonomy(
        **secs,
        classroom_resources_folder=_folder(lib.get("classroom_resources_folder", "Classroom Resources"),
                                           "library.classroom_resources_folder"),
        previous_years_folder=_folder(lib.get("previous_years_folder", "Previous School Years"),
                                      "library.previous_years_folder"),
        deletion_review_folder=_folder(lib.get("deletion_review_folder", "Potential Deletion Review"),
                                       "library.deletion_review_folder"),
        max_filename_chars=max_chars, library_year=library_year, accept_short_form=short,
        earliest_year=earliest, latest_year=latest, sources=sources, fingerprint=fp)


def check_owner_file(path: Path) -> None:
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise TaxonomyError(f"{path.name} must be a regular file (not a symlink)")
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise TaxonomyError(f"{path.name} must be owned by you and not writable by group/others")


def load(owner_file: Optional[Path] = None, *, override_doc: Optional[dict] = None,
         library_year: Optional[str] = None) -> Taxonomy:
    base = _read_toml(DEFAULT_TAXONOMY_FILE)
    merge(base, {}, "taxonomy_default.toml")   # validates default top-level keys
    unknown = set(base) - _TOP_KEYS
    if unknown:
        raise TaxonomyError(f"taxonomy_default.toml: unknown keys {sorted(unknown)}")
    doc, sources = base, ["taxonomy_default.toml"]
    if owner_file is not None and os.path.lexists(owner_file):
        check_owner_file(owner_file)
        doc = merge(doc, _read_toml(owner_file), owner_file.name)
        sources.append(owner_file.name)
    if override_doc is not None:
        doc = merge(doc, override_doc, "override")
        sources.append("override")
    if library_year is not None:
        doc = merge(doc, {"academic_year": {"library_year": library_year}}, "--library-year")
        sources.append("--library-year")
    return build(doc, tuple(sources))


_DEFAULT: Optional[Taxonomy] = None


def builtin() -> Taxonomy:
    """The committed default taxonomy (no owner override), cached."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = load()
    return _DEFAULT


def effective(library_year: Optional[str] = None) -> Taxonomy:
    """Default merged with the owner's override in app state."""
    from cos.files.reader.limits import TAXONOMY_FILENAME, app_dir
    return load(app_dir() / TAXONOMY_FILENAME, library_year=library_year)
