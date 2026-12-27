# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/analysis/families.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Conservative relationship analysis between instructional resources (MFI 0.2).

Deterministic evidence only — subject, course, unit/chapter, lesson, topic, resource type,
publisher, exact content hash, file type and file-name similarity. No AI, no file access:
it works on MFI's own index rows.

Pair relationships (first matching rule wins):
    EXACT_DUPLICATE              identical SHA-256 (byte-identical; see analysis.duplicates)
    ANSWER_KEY_PAIR              an answer key and a non-key resource with the same base name, or
                                 the same subject/course and unit/lesson (and, when the key's name
                                 says what it answers — "Worksheet KEY" — a resource of that type)
    POSSIBLE_REVISION            same base name once version words (final, v2, updated, copy, (1),
                                 school years) are removed, different bytes
    PRESENTATION_WORKSHEET_PAIR  a presentation and practice material (not a test or quiz) for the
                                 same subject/course and unit/lesson
    STUDY_GUIDE_ASSESSMENT_PAIR  (0.2.6) a study guide and a test, quiz or assessment for the same
                                 subject/course and the same unit/lesson (no conflicting numbers)
    STUDENT_TEACHER_PAIR         (0.2.6) the same name once teacher/student words are removed, exactly
                                 one of them marked as the teacher's version: kept as TWO resources
    SIMILAR_TITLE_UNRELATED      similar names but a conflicting unit/lesson/test number, subject
                                 or course: listed so they are NOT merged by mistake
    UNCERTAIN                    similar names, nothing confirming or contradicting a relation
Families (SAME_UNIT): two or more resources of the same subject/course and unit (or lesson).

Everything is a PROPOSAL for review. Nothing is merged, discarded or declared canonical.
Files whose content was withheld for privacy are left out.
"""
from __future__ import annotations

import difflib
import json
import re
import time
from functools import lru_cache
from itertools import combinations
from typing import Iterable, Optional

from cos.files.textnorm import normalise

EXACT_DUPLICATE = "EXACT_DUPLICATE"
ANSWER_KEY_PAIR = "ANSWER_KEY_PAIR"
POSSIBLE_REVISION = "POSSIBLE_REVISION"
PRESENTATION_WORKSHEET_PAIR = "PRESENTATION_WORKSHEET_PAIR"
STUDY_GUIDE_ASSESSMENT_PAIR = "STUDY_GUIDE_ASSESSMENT_PAIR"
STUDENT_TEACHER_PAIR = "STUDENT_TEACHER_PAIR"
SAME_UNIT = "SAME_UNIT"
SIMILAR_TITLE_UNRELATED = "SIMILAR_TITLE_UNRELATED"
UNCERTAIN = "UNCERTAIN"
# MFI 0.2.5 content comparison (CLEAR, content-authorized files only; candidates, never certified)
NEAR_DUPLICATE = "NEAR_DUPLICATE_CANDIDATE"     # almost the same text, different (or unverified) bytes
CONTENT_OVERLAP = "CONTENT_OVERLAP"             # much shared text: a revision, an edition or a student/teacher pair
TYPES = (EXACT_DUPLICATE, NEAR_DUPLICATE, POSSIBLE_REVISION, ANSWER_KEY_PAIR, STUDENT_TEACHER_PAIR, CONTENT_OVERLAP,
         PRESENTATION_WORKSHEET_PAIR, STUDY_GUIDE_ASSESSMENT_PAIR, SAME_UNIT,
         SIMILAR_TITLE_UNRELATED, UNCERTAIN)
# 0.2.6: relationships between DIFFERENT resources that belong together. A filing plan must not move
# one member without the other. None of them is a duplicate and none is ever merged.
LINK_TYPES = (ANSWER_KEY_PAIR, PRESENTATION_WORKSHEET_PAIR, STUDY_GUIDE_ASSESSMENT_PAIR, STUDENT_TEACHER_PAIR)
LINK_LABELS = {ANSWER_KEY_PAIR: "answer key and its worksheet or test",
               PRESENTATION_WORKSHEET_PAIR: "presentation and its printable practice",
               STUDY_GUIDE_ASSESSMENT_PAIR: "study guide and its assessment",
               STUDENT_TEACHER_PAIR: "student and teacher versions"}

MAX_PAIRWISE = 3000                  # files compared pairwise; beyond this, pairs are not computed
MAX_SECONDS = 20.0                   # wall-clock budget for the pairwise pass; then it stops, marked incomplete
MAX_RELATIONS = 5000                 # relationships kept per scan (bounds memory and the review packet)
MAX_PER_FILE = 25                    # relationships kept per file (a folder of near-identical names)
SIMILARITY = 0.80

VERSION_WORDS = frozenset({"final", "draft", "updated", "update", "revised", "revision", "rev", "copy", "of", "new",
                           "old", "edited", "edit", "latest", "v", "version", "fixed", "corrected", "redo",
                           "edition"})
# 0.2.6: "2nd edition", "3rd ed", "edition 2" are revisions of one resource, not different resources.
_EDITION = re.compile(r"\b(\d{1,2}(st|nd|rd|th)|first|second|third|fourth|fifth|sixth)\s+(edition|ed)\b|"
                      r"\bedition\s+\d{1,2}\b")
TEACHER_WORDS = frozenset({"teacher", "teachers", "instructor", "instructors"})
STUDENT_WORDS = frozenset({"student", "students", "learner", "learners", "pupil", "pupils"})
EDITION_FILLER = frozenset({"edition", "version", "ed", "copy", "pages", "page", "only", "for", "the"})
KEY_WORDS = frozenset({"answer", "answers", "key", "keys", "ans", "answerkey", "solution", "solutions", "teacher",
                       "ak"})
PRESENTATION_TYPES = frozenset({"Slides"})
PRESENTATION_EXTS = frozenset({".pptx", ".pptm", ".ppt", ".key", ".potx"})
STUDENT_TYPES = frozenset({"Worksheet", "Homework", "Notes", "Exit Ticket", "Task Cards", "Study Guide", "Quiz",
                           "Test", "Assessment", "Project", "Flashcards", "Map"})
# A presentation is paired with practice material it is taught alongside, not with assessments
# (those join the unit FAMILY instead).
ASSESSMENT_TYPES = frozenset({"Test", "Assessment", "Quiz"})
PRACTICE_TYPES = STUDENT_TYPES - ASSESSMENT_TYPES
# Type words an answer key's own name may carry ("Unit 3 Worksheet KEY"): the key then answers
# only a resource of that type.
_TYPE_WORDS = {"worksheet": "Worksheet", "homework": "Homework", "notes": "Notes", "exit ticket": "Exit Ticket",
               "task cards": "Task Cards", "study guide": "Study Guide", "quiz": "Quiz", "test": "Test",
               "assessment": "Assessment", "project": "Project", "practice test": "Worksheet"}
_COPY_SUFFIX = re.compile(r"\s*(\(\d+\)|copy\s*\d*)\s*$", re.I)
_YEAR = re.compile(r"\b(19|20)\d{2}( (19|20)?\d{2})?\b")
_IDENT = re.compile(r"\b(unit|chapter|ch|lesson|module|week|test|quiz)\s+(\d{1,3})\b")


def _stem(name: str) -> str:
    stem, dot, _ = (name or "").rpartition(".")
    return stem if dot and stem else (name or "")


@lru_cache(maxsize=8192)
def base_stem(name: str) -> str:
    """Name with version words (and a number right after one: "final 2"), copy suffixes and
    school years removed. Other identifiers are kept."""
    s = _COPY_SUFFIX.sub("", _stem(name))
    n = _YEAR.sub(" ", normalise(s))
    n = _EDITION.sub(" ", n)
    n = re.sub(r"\bv \d{1,2}\b", " ", n)
    out, after_version = [], False
    for t in n.split():
        if t in VERSION_WORDS:
            after_version = True
            continue
        if after_version and t.isdigit() and len(t) <= 2:
            after_version = False
            continue
        after_version = False
        out.append(t)
    return " ".join(out)


@lru_cache(maxsize=8192)
def key_stem(name: str) -> str:
    return " ".join(t for t in base_stem(name).split() if t not in KEY_WORDS)


@lru_cache(maxsize=8192)
def role_stem(name: str) -> tuple[str, str]:
    """(name without teacher/student words, role) where role is 'teacher', 'student' or ''. The role is
    'teacher' only when a teacher word is present and no student word is; 'student' the other way round;
    both or neither: ''. Used for student/teacher version pairs."""
    toks = base_stem(name).split()
    t = any(x in TEACHER_WORDS for x in toks)
    st = any(x in STUDENT_WORDS for x in toks)
    rest = " ".join(x for x in toks if x not in TEACHER_WORDS | STUDENT_WORDS | EDITION_FILLER)
    return rest, ("teacher" if t and not st else "student" if st and not t else "")


def _idents(r: dict) -> dict[str, str]:
    """Explicit numbered identifiers: {'unit': '3', 'lesson': '12', 'test': '2', ...}."""
    if "_ids" in r:
        return r["_ids"]
    out: dict[str, str] = {}
    for m in _IDENT.finditer(normalise(_stem(r.get("original_filename") or ""))):
        out.setdefault({"ch": "chapter"}.get(m.group(1), m.group(1)), str(int(m.group(2))))
    for field, word in (("unit_chapter", None), ("lesson", "lesson")):
        v = r.get(field)
        if v:
            w, _, num = v.partition(" ")
            out.setdefault(word or w.lower(), num)
    try:
        for ident in json.loads(r.get("identifiers_json") or "[]"):
            w, _, num = ident.partition(" ")
            out.setdefault(w.lower(), num)
    except (ValueError, TypeError):
        pass
    return out


def _conflict(a: dict, b: dict) -> Optional[str]:
    ia, ib = _idents(a), _idents(b)
    for k in ia.keys() & ib.keys():
        if ia[k] != ib[k]:
            return f"different {k} ({ia[k]} vs {ib[k]})"
    if a.get("subject") and b.get("subject") and a["subject"] != b["subject"]:
        return f"different subject ({a['subject']} vs {b['subject']})"
    if a.get("grade_course") and b.get("grade_course") and a["grade_course"] != b["grade_course"]:
        return f"different course ({a['grade_course']} vs {b['grade_course']})"
    return None


def _same_scope(a: dict, b: dict) -> bool:
    """Same subject (both known) and compatible course."""
    if not a.get("subject") or a.get("subject") != b.get("subject"):
        return False
    return not (a.get("grade_course") and b.get("grade_course") and a["grade_course"] != b["grade_course"])


def _shared_unit(a: dict, b: dict) -> list[str]:
    ia, ib = _idents(a), _idents(b)
    return [f"{k} {ia[k]}" for k in ("unit", "chapter", "module", "lesson") if k in ia and ia.get(k) == ib.get(k)]


def key_names_type(name: str) -> set[str]:
    """Resource types an answer key's own name says it answers ("Worksheet KEY" -> {Worksheet})."""
    stem = f" {key_stem(name)} "
    return {t for w, t in _TYPE_WORDS.items() if f" {w} " in stem}


def _is_key(r: dict) -> bool:
    return r.get("resource_type") == "Answer Key"


def _is_presentation(r: dict) -> bool:
    return r.get("resource_type") in PRESENTATION_TYPES or (r.get("extension") or "").lower() in PRESENTATION_EXTS


def _teacher_split(a: dict, b: dict) -> bool:
    """True when exactly one of two resources is the teacher's / answer-key version."""
    def teacher(r):
        return _is_key(r) or role_stem(r.get("original_filename") or "")[1] == "teacher"
    return teacher(a) != teacher(b)


def _eligible(r: dict) -> bool:
    return (r.get("kind", "file") == "file" and r.get("privacy_state") not in ("CONTENT_WITHHELD", "EXCLUDED")
            and r.get("content_mode") != "WITHHELD")


def _pair(a: dict, b: dict) -> Optional[dict]:
    ev: list[str] = []
    if (a.get("sha256") and a.get("sha256") == b.get("sha256") and a.get("hash_status") == "OK"
            and b.get("hash_status") == "OK" and not a.get("is_placeholder") and not b.get("is_placeholder")
            and (a.get("size_bytes") is None or b.get("size_bytes") is None
                 or a.get("size_bytes") == b.get("size_bytes"))):
        return {"type": EXACT_DUPLICATE, "strength": "verified", "evidence": ["identical SHA-256"]}
    conflict = _conflict(a, b)
    ba, bb = base_stem(a.get("original_filename") or ""), base_stem(b.get("original_filename") or "")

    if _is_key(a) != _is_key(b) and not conflict:
        ka, kb = key_stem(a.get("original_filename") or ""), key_stem(b.get("original_filename") or "")
        if ka and ka == kb:
            return {"type": ANSWER_KEY_PAIR, "strength": "strong",
                    "evidence": [f"same name apart from answer-key words ('{ka}')"]}
        shared = _shared_unit(a, b)
        key, other = (a, b) if _is_key(a) else (b, a)
        named = key_names_type(key.get("original_filename") or "")
        if (shared and _same_scope(a, b) and other.get("resource_type") in STUDENT_TYPES
                and (not named or other.get("resource_type") in named)
                and (not a.get("topic") or not b.get("topic") or a["topic"] == b["topic"])):
            return {"type": ANSWER_KEY_PAIR, "strength": "possible",
                    "evidence": [f"same {a['subject']}" + (f" / {a.get('grade_course') or b.get('grade_course')}"
                                                           if a.get("grade_course") or b.get("grade_course") else ""),
                                 "shared " + ", ".join(shared)]}

    if not conflict and not (_is_key(a) or _is_key(b)):
        ra, rb = role_stem(a.get("original_filename") or ""), role_stem(b.get("original_filename") or "")
        if ra[0] and ra[0] == rb[0] and "teacher" in (ra[1], rb[1]) and ra[1] != rb[1] and (
                not a.get("subject") or not b.get("subject") or a["subject"] == b["subject"]):
            who = "teacher" if ra[1] == "teacher" else "student"
            return {"type": STUDENT_TEACHER_PAIR, "strength": "strong" if "student" in (ra[1], rb[1]) else "possible",
                    "evidence": [f"same name apart from teacher/student words ('{ra[0]}')",
                                 f"one is marked as the teacher's version ({who} word in the name)",
                                 "kept as two resources: a teacher version is never merged with the student one"]}

    if ba and ba == bb and not conflict and len(ba.split()) >= 1:
        same_ext = (a.get("extension") or "").lower() == (b.get("extension") or "").lower()
        ev = ["same name once version words, copy numbers and school years are removed", "different bytes"
              if a.get("sha256") and b.get("sha256") else "content identity not verified (not hashed)"]
        if not same_ext:
            ev.append("different file format (possible export of the same document)")
        return {"type": POSSIBLE_REVISION, "strength": "possible", "evidence": ev}

    if _is_presentation(a) != _is_presentation(b) and not conflict and _same_scope(a, b):
        other = b if _is_presentation(a) else a
        shared = _shared_unit(a, b)
        if shared and other.get("resource_type") in PRACTICE_TYPES and (
                not a.get("topic") or not b.get("topic") or a["topic"] == b["topic"]):
            return {"type": PRESENTATION_WORKSHEET_PAIR, "strength": "possible",
                    "evidence": [f"presentation + {other['resource_type'].lower()}", "shared " + ", ".join(shared)]
                    + ([f"same topic ({a.get('topic') or b.get('topic')})"] if a.get("topic") or b.get("topic") else [])}

    types = {a.get("resource_type"), b.get("resource_type")}
    if (not conflict and "Study Guide" in types and types & ASSESSMENT_TYPES and len(types) == 2
            and _same_scope(a, b)):
        shared = _shared_unit(a, b)
        if shared and (not a.get("topic") or not b.get("topic") or a["topic"] == b["topic"]):
            return {"type": STUDY_GUIDE_ASSESSMENT_PAIR, "strength": "possible",
                    "evidence": ["study guide + " + sorted(types - {"Study Guide"})[0].lower(),
                                 "shared " + ", ".join(shared), f"same {a['subject']}"]}

    ratio = 0.0
    if ba and bb:
        sm = difflib.SequenceMatcher(None, ba, bb)
        if sm.real_quick_ratio() >= SIMILARITY and sm.quick_ratio() >= SIMILARITY:
            ratio = sm.ratio()
    if ratio >= SIMILARITY:
        if conflict:
            return {"type": SIMILAR_TITLE_UNRELATED, "strength": "do-not-merge",
                    "evidence": [f"similar names ({ratio:.2f})", conflict]}
        return {"type": UNCERTAIN, "strength": "unknown",
                "evidence": [f"similar names ({ratio:.2f})", "no classification evidence confirms a relation"]}
    return None


def relationships(rows: Iterable[dict]) -> tuple[list[dict], dict]:
    """(pair relationships, info). Bounded: at most MAX_PAIRWISE files are compared, within
    MAX_SECONDS; either limit marks the analysis incomplete (pairwise_complete False)."""
    files = [r for r in rows if _eligible(r)]
    info = {"files_considered": len(files), "pairwise_limit": MAX_PAIRWISE, "pairwise_complete": True,
            "time_budget_seconds": MAX_SECONDS, "relation_limit": MAX_RELATIONS, "per_file_limit": MAX_PER_FILE}
    if len(files) > MAX_PAIRWISE:
        info["pairwise_complete"] = False
        info["stopped"] = "file limit (only the first files were compared)"
        files = files[:MAX_PAIRWISE]
    files = [{**r, "_ids": _idents(r)} for r in files]       # computed once per file, not per pair
    out = []
    per_file: dict = {}
    deadline = time.monotonic() + MAX_SECONDS
    for n, (a, b) in enumerate(combinations(files, 2)):
        if n % 2000 == 0 and time.monotonic() > deadline:
            info["pairwise_complete"] = False
            info["stopped"] = "time budget"
            break
        if per_file.get(a["id"], 0) >= MAX_PER_FILE or per_file.get(b["id"], 0) >= MAX_PER_FILE:
            info["pairwise_complete"] = False
            info.setdefault("stopped", "per-file relationship limit (some pairs not listed)")
            continue
        rel = _pair(a, b)
        if rel:
            rel["file_ids"] = sorted((a["id"], b["id"]))
            out.append(rel)
            per_file[a["id"]] = per_file.get(a["id"], 0) + 1
            per_file[b["id"]] = per_file.get(b["id"], 0) + 1
            if len(out) >= MAX_RELATIONS:
                info["pairwise_complete"] = False
                info["stopped"] = "relationship limit"
                break
    order = {t: i for i, t in enumerate(TYPES)}
    out.sort(key=lambda r: (order[r["type"]], r["file_ids"]))
    for i, r in enumerate(out, 1):
        r["relation"] = f"R{i:03d}"
    return out, info


def families(rows: Iterable[dict]) -> list[dict]:
    """SAME_UNIT families: ≥2 resources sharing subject, course (when known) and unit — or lesson
    when no unit is known. Related resources, never duplicates."""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if not _eligible(r) or not r.get("subject"):
            continue
        ids = _idents(r)
        unit = next((f"{k.capitalize()} {ids[k]}" for k in ("unit", "chapter", "module") if k in ids), None)
        scope = unit or (f"Lesson {ids['lesson']}" if "lesson" in ids else None)
        if not scope:
            continue
        groups.setdefault((r["subject"], r.get("grade_course") or "", scope), []).append(r)
    out = []
    for (subject, course, scope), members in sorted(groups.items()):
        if len(members) < 2:
            continue
        out.append({"type": SAME_UNIT, "label": " / ".join(x for x in (subject, course, scope) if x),
                    "file_ids": sorted(m["id"] for m in members), "members": len(members),
                    "resource_types": sorted({m.get("resource_type") or "unknown type" for m in members}),
                    "note": "related resources, not duplicates; nothing is merged"})
    for i, f in enumerate(out, 1):
        f["family"] = f"F{i:03d}"
    return out


# --------------------------------------------------------------------------- 0.2.5 content comparison
SHINGLE = 5                  # words per shingle
NEAR_DUP_JACCARD = 0.85      # at or above: near-duplicate CANDIDATE (bytes differ or were not verified)
OVERLAP_JACCARD = 0.40       # at or above: substantial shared text
MIN_SHINGLES = 20            # shorter texts are not compared (too little to say anything)
MAX_TEXT_CHARS = 20_000


def shingles(text: str) -> frozenset:
    words = re.findall(r"[a-z0-9]+", (text or "")[:MAX_TEXT_CHARS].lower())
    return frozenset(hash(" ".join(words[i:i + SHINGLE])) for i in range(max(0, len(words) - SHINGLE + 1)))


def content_relationships(rows: Iterable[dict], existing: Optional[list] = None) -> tuple[list[dict], dict]:
    """Pairs of files whose TEXT overlaps (word 5-gram Jaccard). Uses only rows that carry '_text'
    (the caller attaches it for CLEAR, content-authorized files only). Bounded like relationships().
    A pair already related by name keeps its relation; the content overlap is ADDED to its evidence
    as corroboration. Records are never merged and no copy is ever made canonical."""
    files = [r for r in rows if _eligible(r) and r.get("_text")]
    info = {"files_compared": 0, "pairwise_complete": True}
    sets = {}
    for r in files[:MAX_PAIRWISE]:
        sh = shingles(r["_text"])
        if len(sh) >= MIN_SHINGLES:
            sets[r["id"]] = (r, sh)
    if len(files) > MAX_PAIRWISE:
        info["pairwise_complete"] = False
    info["files_compared"] = len(sets)
    by_pair = {tuple(x["file_ids"]): x for x in (existing or [])}
    out = []
    deadline = time.monotonic() + MAX_SECONDS
    ids = sorted(sets)
    for n, (i, j) in enumerate(combinations(ids, 2)):
        if n % 2000 == 0 and time.monotonic() > deadline:
            info["pairwise_complete"] = False
            break
        (a, sa), (b, sb) = sets[i], sets[j]
        lo, hi = sorted((len(sa), len(sb)))
        if lo / hi < OVERLAP_JACCARD:                # the Jaccard bound cannot be reached
            continue
        jac = len(sa & sb) / len(sa | sb)
        if jac < OVERLAP_JACCARD:
            continue
        pair = (i, j)
        note = f"shared text {jac:.2f} (word 5-gram overlap; a similarity, not proof)"
        if pair in by_pair:
            by_pair[pair]["evidence"] = list(by_pair[pair]["evidence"]) + [note]
            by_pair[pair]["content_overlap"] = round(jac, 3)
            continue
        if (a.get("sha256") and a.get("sha256") == b.get("sha256")):
            continue                                  # exact duplicates are reported by digest already
        conflict = _conflict(a, b)
        # 0.2.6: a student sheet and its teacher/key version share most of their text by design, and two
        # different resource types (a test and its study guide) overlap without being copies: both are
        # kept as an OVERLAP, never as a near-duplicate candidate.
        versions = _teacher_split(a, b)
        kinds = (a.get("resource_type") and b.get("resource_type") and a["resource_type"] != b["resource_type"])
        if jac >= NEAR_DUP_JACCARD and not conflict and not versions and not kinds:
            rel = {"type": NEAR_DUPLICATE, "strength": "candidate",
                   "evidence": [note, "different bytes" if a.get("sha256") and b.get("sha256")
                                else "byte identity not verified (not hashed)", "canonical: NOT ESTABLISHED"]}
        else:
            ev = [note]
            if versions:
                ev.append("one is an answer key or teacher version: possibly the student and teacher versions "
                          "(kept separate, never merged)")
            elif kinds:
                ev.append(f"different resource types ({a['resource_type']} / {b['resource_type']}): related "
                          "content, not copies")
            if conflict:
                ev.append(conflict)
            rel = {"type": CONTENT_OVERLAP, "strength": "possible" if not conflict else "do-not-merge", "evidence": ev}
        rel["file_ids"] = list(pair)
        rel["content_overlap"] = round(jac, 3)
        out.append(rel)
        if len(out) >= MAX_RELATIONS:
            info["pairwise_complete"] = False
            break
    return out, info


# --------------------------------------------------------------------------- 0.2.6 linked groups
def linked_groups(rels: Iterable[dict]) -> list[dict]:
    """Connected groups of resources that belong together through LINK_TYPES relationships
    (answer key <-> worksheet, presentation <-> printable, study guide <-> assessment, student <->
    teacher version). A worksheet with a key AND a presentation forms one group of three. Only the
    explicit link relationships are used: duplicates, revisions, overlaps and unrelated similar titles
    never join a group. Nothing is merged; a group says only 'keep these together'."""
    parent: dict[int, int] = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    kinds: dict[int, set] = {}
    for r in rels:
        if r.get("type") not in LINK_TYPES:
            continue
        a, b = r["file_ids"][:2]
        parent[find(a)] = find(b)
        kinds.setdefault(a, set()).add(r["type"])
        kinds.setdefault(b, set()).add(r["type"])
    comps: dict[int, list[int]] = {}
    for x in list(parent):
        comps.setdefault(find(x), []).append(x)
    out = []
    for members in sorted(comps.values(), key=lambda m: sorted(m)):
        if len(members) < 2:
            continue
        out.append({"file_ids": sorted(members), "members": len(members),
                    "link_types": sorted({t for m in members for t in kinds.get(m, ())}),
                    "note": "resources that belong together; kept as separate files, nothing is merged"})
    for i, g in enumerate(out, 1):
        g["group"] = f"L{i:03d}"
    return out
