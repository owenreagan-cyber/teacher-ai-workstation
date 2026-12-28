# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/privacy.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""The single privacy policy used by every stage of MFI.

Three layers, in order of strength:

1. **Exclusion paths** (owner-configured, plus generic credential locations): never scanned.
2. **Pre-scan name rules**: a directory or file whose *name* matches a restricted rule is
   excluded before its name or path is recorded anywhere. Restricted directories are never
   listed. Only an aggregate count per category is kept (no name, no hash, no identifier).
3. **Post-extraction content detection**: when extracted text, a title or metadata looks
   sensitive, nothing content-derived is persisted (no title, body, metadata, evidence,
   search entry or content-based proposal) — only the fact that content was withheld.

The policy is loaded from the committed default (mfi/data/privacy_default.toml) plus an
optional owner file (<app dir>/privacy.toml) whose rules and paths are *added*; defaults
cannot be removed by configuration. The detectors are heuristics: they cannot recognise
every sensitive document, which is why owner-configured exclusion paths matter most.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import hashlib
import json
import os
import re
import tomllib
import unicodedata
from pathlib import Path
from typing import Iterable, Optional

from cos.files.textnorm import has_keyword, normalise, strip_invisible

DEFAULT_POLICY_FILE = Path(__file__).parent / "data" / "privacy_default.toml"

STAGE_PRESCAN_DIRECTORY = "pre-scan-directory"
STAGE_PRESCAN_FILE = "pre-scan-file"
STAGE_POST_EXTRACTION = "post-extraction"
STAGE_PERSIST_FAILED = "persist-failed-closed"

APPLIES = ("directory", "file")
_TOP_KEYS = {"schema_version", "exclusions", "rules", "content"}
_EXCL_KEYS = {"paths"}
_CONTENT_KEYS = {"approved_roots"}
_RULE_KEYS = {"category", "applies_to", "keywords", "globs", "extensions"}
_CATEGORY_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

# Metadata keys that name a person; never persisted (presence is recorded instead).
PERSON_METADATA_KEYS = frozenset({"Author", "author", "LastModifiedBy", "lastModifiedBy", "Artist", "OwnerName",
                                  "Copyright", "creator", "dc:creator", "cp:lastModifiedBy"})
# Structural metadata that never contains document content; kept even when content is withheld.
STRUCTURAL_METADATA_KEYS = frozenset({"backend", "encoding", "text_scope"})
# MFI 0.2.2: the ONLY metadata keys kept for a file whose content may not be stored (not CLEAR,
# or approval revoked). An allowlist: any key an extractor adds later (PDF Title/Subject/Keywords,
# slide titles, headings, headers, ...) is removed unless it is listed here.
SCRUBBED_METADATA_KEEP = STRUCTURAL_METADATA_KEYS | {"storage", "content_withheld", "person_field_present"}


# MFI 0.2.4: content-free counters (OCR statistics, worksheet-layout counts) may be kept for a file
# whose content may not be stored, but ONLY their numeric and boolean values: any string inside
# them is dropped, whatever an extractor put there.
NUMERIC_METADATA_KEYS = frozenset({"ocr_counts", "layout", "tables", "form_controls"})


def _numbers_only(v):
    if isinstance(v, bool) or isinstance(v, (int, float)):
        return v
    return None          # a dictionary's keys can be sheet names or form labels, so none are kept


def scrub_metadata(metadata: Optional[dict]) -> dict:
    out = {k: v for k, v in (metadata or {}).items() if k in SCRUBBED_METADATA_KEEP}
    for k in NUMERIC_METADATA_KEYS:
        v = _numbers_only((metadata or {}).get(k))
        if k == "layout":                      # worksheet-structure counts describe content: pages only
            raw = (metadata or {}).get(k)
            pages = raw.get("pages") if isinstance(raw, dict) else None
            v = {"pages": pages} if isinstance(pages, int) else None
        if v is not None:
            out[k] = v
    return out


class PrivacyConfigError(ValueError):
    """The privacy configuration is invalid; MFI refuses to scan with it."""


# --------------------------------------------------------------------------- content detectors
# Indicators of personal, student or credential data in extracted text, titles or metadata.
CONTENT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("us_ssn_pattern", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("student_id_label", re.compile(r"\bstudent\s*(id|number|no\.?|#)", re.I)),
    ("date_of_birth_label", re.compile(r"\b(date of birth|DOB|birth\s*date)\b", re.I)),
    ("iep_504_label", re.compile(r"\b(IEP|504 plan|section 504|individuali[sz]ed education)\b", re.I)),
    ("gradebook_label", re.compile(r"\b(gradebook|report card|progress report)\b", re.I)),
    ("credential_label", re.compile(r"\b(password|passcode|api[_ -]?key|secret[_ -]?key|access[_ -]?token|"
                                    r"auth[_ -]?token|client[_ -]?secret)\s*[:=]", re.I)),
    ("api_key_like", re.compile(r"\b(sk|pk|rk)_(live|test)_[A-Za-z0-9]{8,}|\bAKIA[0-9A-Z]{16}\b|"
                                r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bxox[abprs]-[A-Za-z0-9-]{10,}|"
                                r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("parent_contact_label", re.compile(r"\b(parent|guardian|emergency)\s+(phone|email|contact|cell)", re.I)),
    ("medical_label", re.compile(r"\b(allerg(y|ies)|medications?|diagnosis|medical condition)\s*:", re.I)),
]


# Spreadsheet/CSV column headers (and sheet names) that suggest row-level personal records
# (MFI 0.2). Conservative by design: a plain "Name" or "Grade" column withholds the content.
SENSITIVE_HEADER_EXACT = frozenset({
    "name", "names", "first", "last", "first name", "last name", "full name", "surname", "given name",
    "student", "students", "student name", "student names", "pupil", "child", "child name", "kid",
    "dob", "birthday", "birth date", "date of birth", "age", "email", "e mail", "email address", "phone",
    "phone number", "cell", "mobile", "address", "home address", "street", "zip", "parent", "guardian",
    "grade", "grades", "final grade", "score", "scores", "percent", "percentage", "mark", "marks", "points",
    "points earned", "gpa", "id", "id number", "student id", "lunch number", "lunch id", "gender", "sex",
    "ethnicity", "race", "allergies", "allergy", "iep", "504", "accommodations", "attendance", "absences",
    "absent", "tardy", "tardies", "username", "user name", "login", "password", "ssn", "confidential",
    "teacher", "homeroom", "behavior", "behaviour", "notes on student",
})
SENSITIVE_HEADER_WORDS = ("student", "students", "pupil", "pupils", "parent", "parents", "guardian", "guardians",
                          "email", "phone", "address", "birthday", "birthdate", "dob", "ssn", "password",
                          "attendance", "confidential", "gradebook", "allergy", "allergies", "medical", "iep",
                          "504", "accommodations", "roster", "rosters", "contacts", "grades", "scores",
                          "surname", "behavior", "behaviour", "discipline")


def sensitive_header_reasons(cells) -> list[str]:
    """['sensitive_spreadsheet_header'] if any header cell or sheet name suggests personal records."""
    for c in cells or ():
        if not isinstance(c, str) or not c.strip():
            continue
        n = normalise(c)
        if n in SENSITIVE_HEADER_EXACT or any(has_keyword(n, w) for w in SENSITIVE_HEADER_WORDS):
            return ["sensitive_spreadsheet_header"]
    return []


# A cell shaped like a personal name ("Alice Johnson", "Mary K. Lee") is data, not a header,
# unless one of its words is ordinary header vocabulary ("Morning Work", "Spelling List").
_NAME_SHAPE = re.compile(r"^[A-Z][a-z'\u2019\-]+(?: [A-Z]\.?)?(?: [A-Z][a-z'\u2019\-]+){1,2}$")
HEADER_VOCABULARY = frozenset("""
word words day days date week weeks pattern task tasks title page pages unit units lesson lessons topic topics
number question questions answer answers notes description type level levels group groups item items total
totals category subject subjects time activity activities standard standards objective objectives materials
list lists work review practice spelling vocabulary reading writing math science history english grammar
morning center centers station stations game games book books chapter chapters story stories skill skills
month months term quarter semester year summary overview schedule plan plans goal goals resource resources
link links source sources sheet data main extra bonus challenge homework test quiz key value values
""".split())


def header_shape_reasons(cells) -> list[str]:
    """['spreadsheet_header_looks_like_personal_data'] if a header cell or sheet name is shaped
    like a person's name rather than a column label (MFI 0.2, heuristic)."""
    for c in cells or ():
        if not isinstance(c, str):
            continue
        c = c.strip()
        if _NAME_SHAPE.match(c) and not set(normalise(c).split()) & HEADER_VOCABULARY:
            return ["spreadsheet_header_looks_like_personal_data"]
    return []


def detect_sensitive_text(*texts: Optional[str]) -> list[str]:
    blob = "\n".join(t for t in texts if t)
    return [name for name, pat in CONTENT_PATTERNS if pat.search(blob)]


def _flatten(value, out: list[str]) -> None:
    """Every string that could be persisted is inspected: no budget (metadata is already bounded
    by the extractors, and anything not inspected must not be stored)."""
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            out.append(str(k))
            _flatten(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _flatten(v, out)
    elif value is not None and not isinstance(value, (int, float, bool)):
        out.append(str(value))


def match_key(name: str) -> str:
    """A name as rules compare it: one Unicode form, no case, no trailing dots or white space of any kind."""
    return re.sub(r"[\s.]+$", "", unicodedata.normalize("NFC", name).casefold())


def path_key(path: str) -> str:
    """Comparison key for paths: Unicode NFC + case-folded (APFS is normalisation- and
    case-insensitive by default, so both forms name the same entry)."""
    return unicodedata.normalize("NFC", path).casefold()


# --------------------------------------------------------------------------- policy
@dataclasses.dataclass(frozen=True)
class Rule:
    category: str
    applies_to: tuple[str, ...]
    keywords: tuple[str, ...]          # normalised
    globs: tuple[str, ...]             # case-folded
    extensions: tuple[str, ...]        # lower-case, with dot


@dataclasses.dataclass
class PrivacyPolicy:
    rules: list[Rule]
    exclude_paths: list[str]           # real absolute paths (compared via path_key)
    sources: list[str]
    fingerprint: str
    # MFI 0.2: folders the owner approved for CONTENT extraction. Anywhere else, a scan is
    # metadata-only (file names, sizes, dates, types): no document body is read.
    content_roots: list[str] = dataclasses.field(default_factory=list)
    # 0.2.3: memo of name verdicts. _match is a pure function of (name, kind, rules); the memo is
    # dropped whenever the rules object is replaced, and bounded so it cannot grow without limit.
    _memo: dict = dataclasses.field(default_factory=dict, init=False, repr=False, compare=False)
    _MEMO_MAX = 50_000

    def content_approved(self, path: str) -> bool:
        """True if path (a scan root or file path) lies at or under an owner-approved content root."""
        k = path_key(os.path.realpath(path)).rstrip("/")
        for root in self.content_roots:
            r = path_key(root).rstrip("/")
            if k == r or k.startswith(r + "/"):
                return True
        return False

    # ---- names
    def _match(self, name: str, kind: str) -> Optional[str]:
        memo = self._memo
        if memo.get("rules") is not self.rules:
            memo.clear()
            memo["rules"] = self.rules
        key = (name, kind)
        if key in memo:
            return memo[key]
        verdict = self._match_uncached(name, kind)
        if len(memo) < self._MEMO_MAX:
            memo[key] = verdict
        return verdict

    def _match_uncached(self, name: str, kind: str) -> Optional[str]:
        norm = normalise(name)
        tokens = norm.split()
        folded = match_key(strip_invisible(name))
        # a dotfile such as ".xlsx" is all extension
        ext = os.path.splitext(folded)[1] or (folded if folded.startswith(".") else "")
        for r in self.rules:
            if kind not in r.applies_to:
                continue
            if any(has_keyword(norm, k) for k in r.keywords):
                return r.category
            # space-less pass for run-together multi-word phrases ("studentrecords2024"): only
            # phrases of 8+ letters once joined, and only inside ONE word of the name, so short
            # phrases such as "w 2" cannot match across words ("review 2...").
            if any(" " in k and len(k.replace(" ", "")) >= 8 and any(k.replace(" ", "") in t for t in tokens)
                   for k in r.keywords):
                return r.category
            if any(fnmatch.fnmatchcase(folded, g) for g in r.globs):
                return r.category
            if kind == "file" and ext and ext in r.extensions:
                return r.category
        # identifier-shaped names (e.g. an SSN-like number), for files AND directories
        if detect_sensitive_text(strip_invisible(name)):
            return "identifier_in_name"
        return None

    def check_directory_name(self, name: str) -> Optional[str]:
        return self._match(name, "directory")

    def check_file_name(self, name: str) -> Optional[str]:
        return self._match(name, "file")

    def _excluded_key(self, cand_key: str) -> bool:
        for p in self.exclude_paths:
            k = path_key(p).rstrip("/")
            if cand_key == k or cand_key.startswith(k + "/"):
                return True
        return False

    def is_excluded_path(self, path: str) -> bool:
        """Path (final component not resolved) lies at or under an exclusion path."""
        parent, name = os.path.split(os.path.abspath(path))
        return self._excluded_key(path_key(os.path.join(os.path.realpath(parent), name)))

    def contains_excluded_path(self, root: str) -> bool:
        r = path_key(os.path.realpath(root)).rstrip("/") + "/"
        return any(path_key(p).startswith(r) for p in self.exclude_paths)

    def excluded_identities(self) -> set[tuple[int, int]]:
        """(st_dev, st_ino) of every existing exclusion path: the scanner compares directory and
        file identities with these, so no spelling of a name (Unicode form, case, hard link to a
        directory's path via another mount) can bypass an exclusion."""
        ids = set()
        for p in self.exclude_paths:
            try:
                st = os.stat(p)
            except OSError:
                continue
            ids.add((st.st_dev, st.st_ino))
        return ids

    def check_stored_path(self, path: str, *, is_dir: bool = False) -> Optional[str]:
        """Category if a path string already held in the index is restricted under this policy:
        an exclusion path, or any component (root components included) restricted by name.
        Pure string check apart from resolving the parent for exclusion paths."""
        if not path:
            return None
        if os.path.isabs(path) and self.is_excluded_path(path):
            return "excluded_path"
        return self.check_relative_path(path.lstrip("/"), is_dir=is_dir)

    def check_root(self, root: str) -> Optional[str]:
        """Category if a scan root is restricted: inside an exclusion path, or any path
        component is a restricted directory name."""
        real = os.path.realpath(root)
        if self.is_excluded_path(real):
            return "excluded_path"
        for comp in Path(real).parts[1:]:
            cat = self.check_directory_name(comp)
            if cat:
                return cat
        return None

    def check_relative_path(self, rel_path: str, *, is_dir: bool = False) -> Optional[str]:
        """Category if any component of a root-relative path is restricted (defence in depth)."""
        parts = [p for p in rel_path.split("/") if p]
        for i, comp in enumerate(parts):
            last = i == len(parts) - 1
            cat = self.check_file_name(comp) if last and not is_dir else self.check_directory_name(comp)
            if cat:
                return cat
        return None

    # ---- content
    @staticmethod
    def content_reasons(title: Optional[str], text: Optional[str], metadata: Optional[dict]) -> list[str]:
        parts: list[str] = []
        _flatten(metadata or {}, parts)
        return detect_sensitive_text(title, text, *parts)

    @staticmethod
    def sanitise_metadata(metadata: dict) -> dict:
        """Drop person-naming keys from metadata that is otherwise safe to keep."""
        out = {}
        for k, v in (metadata or {}).items():
            if k in PERSON_METADATA_KEYS:
                if v:
                    out["person_field_present"] = True
                continue
            out[k] = v
        return out

    @staticmethod
    def withheld_metadata(metadata: dict) -> dict:
        out = {k: v for k, v in (metadata or {}).items() if k in STRUCTURAL_METADATA_KEYS}
        out["content_withheld"] = True
        return out


# --------------------------------------------------------------------------- loading
def _strings(v, where: str, *, lower=False) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise PrivacyConfigError(f"{where} must be a list of strings")
    out = []
    for x in v:
        x = x.strip()
        if not x or len(x) > 200:
            raise PrivacyConfigError(f"{where}: empty or over-long entry")
        if lower:
            x = match_key(x)                              # rules are compared the way names are
            if not x:                                     # an empty keyword would match every name
                raise PrivacyConfigError(f"{where}: an entry has nothing left to match")
        out.append(x)
    return out


def _parse_content(doc: dict, source: str) -> list[str]:
    content = doc.get("content", {})
    if not isinstance(content, dict) or set(content) - _CONTENT_KEYS:
        raise PrivacyConfigError(f"{source}: [content] accepts only 'approved_roots'")
    roots = []
    for p in _strings(content.get("approved_roots", []), f"{source}: content.approved_roots"):
        ep = os.path.expanduser(p)
        if not os.path.isabs(ep):
            raise PrivacyConfigError(f"{source}: content root must be absolute: {p}")
        real = os.path.realpath(ep)
        if real in ("/", os.path.realpath(os.path.expanduser("~"))):
            raise PrivacyConfigError(f"{source}: a content root cannot be / or the home folder")
        roots.append(real)
    return roots


def _parse(doc: dict, source: str) -> tuple[list[Rule], list[str]]:
    unknown = set(doc) - _TOP_KEYS
    if unknown:
        raise PrivacyConfigError(f"{source}: unknown top-level key(s): {sorted(unknown)}")
    if doc.get("schema_version", 1) != 1:
        raise PrivacyConfigError(f"{source}: unsupported schema_version")
    excl = doc.get("exclusions", {})
    if not isinstance(excl, dict) or set(excl) - _EXCL_KEYS:
        raise PrivacyConfigError(f"{source}: [exclusions] accepts only 'paths'")
    paths = []
    for p in _strings(excl.get("paths", []), f"{source}: exclusions.paths"):
        ep = os.path.expanduser(p)
        if not os.path.isabs(ep):
            raise PrivacyConfigError(f"{source}: exclusion path must be absolute: {p}")
        paths.append(os.path.realpath(ep))
    rules = []
    raw_rules = doc.get("rules", [])
    if not isinstance(raw_rules, list):
        raise PrivacyConfigError(f"{source}: [[rules]] must be an array of tables")
    for i, r in enumerate(raw_rules):
        where = f"{source}: rules[{i}]"
        if not isinstance(r, dict):
            raise PrivacyConfigError(f"{where} must be a table")
        unknown = set(r) - _RULE_KEYS
        if unknown:
            raise PrivacyConfigError(f"{where}: unknown key(s): {sorted(unknown)}")
        cat = r.get("category")
        if not isinstance(cat, str) or not _CATEGORY_RE.match(cat):
            raise PrivacyConfigError(f"{where}: category must match {_CATEGORY_RE.pattern}")
        applies = tuple(_strings(r.get("applies_to", list(APPLIES)), f"{where}.applies_to", lower=True))
        if not applies or set(applies) - set(APPLIES):
            raise PrivacyConfigError(f"{where}: applies_to must be drawn from {APPLIES}")
        kws = tuple(normalise(k) for k in _strings(r.get("keywords", []), f"{where}.keywords"))
        if any(not k for k in kws):
            raise PrivacyConfigError(f"{where}: a keyword normalises to nothing")
        globs = tuple(_strings(r.get("globs", []), f"{where}.globs", lower=True))
        exts = tuple(_strings(r.get("extensions", []), f"{where}.extensions", lower=True))
        if any(not e.startswith(".") or "/" in e for e in exts):
            raise PrivacyConfigError(f"{where}: extensions must look like '.ext'")
        if not (kws or globs or exts):
            raise PrivacyConfigError(f"{where}: a rule needs keywords, globs or extensions")
        rules.append(Rule(cat, applies, kws, globs, exts))
    return rules, paths


def _read_toml(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise PrivacyConfigError(f"{path.name}: invalid TOML ({e})") from None


def check_owner_config_file(path: Path) -> None:
    """Owner configuration must be a regular file owned by the user and not writable by others."""
    st = os.lstat(path)
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode):
        raise PrivacyConfigError(f"{path.name} must be a regular file (not a symlink)")
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise PrivacyConfigError(f"{path.name} must be owned by you and not writable by group/others")


def load_policy(owner_file: Optional[Path] = None, *, extra_docs: Iterable[tuple[dict, str]] = ()) -> PrivacyPolicy:
    docs = [(_read_toml(DEFAULT_POLICY_FILE), "privacy_default.toml")]
    if owner_file is not None and os.path.lexists(owner_file):
        check_owner_config_file(owner_file)
        docs.append((_read_toml(owner_file), owner_file.name))
    docs += list(extra_docs)
    rules: list[Rule] = []
    paths: list[str] = []
    content: list[str] = []
    for i, (doc, src) in enumerate(docs):
        r, p = _parse(doc, src)
        rules += r
        paths += p
        c = _parse_content(doc, src)
        if c and i == 0:
            raise PrivacyConfigError("the committed default policy may not approve content roots")
        content += c
    fp_src = json.dumps([[dataclasses.asdict(r) for r in rules], sorted({path_key(p) for p in paths}),
                         sorted({path_key(p) for p in content})], sort_keys=True)
    paths = sorted({path_key(p): p for p in paths}.values())
    content = sorted({path_key(p): p for p in content}.values())
    return PrivacyPolicy(rules, paths, [s for _, s in docs],
                         hashlib.sha256(fp_src.encode()).hexdigest()[:16], content)


def default_policy() -> PrivacyPolicy:
    """The effective policy: committed defaults plus the owner's additions in app state."""
    from cos.files.reader.limits import PRIVACY_FILENAME, app_dir
    return load_policy(app_dir() / PRIVACY_FILENAME)
