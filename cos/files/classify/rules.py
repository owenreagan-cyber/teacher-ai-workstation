# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/classification/rules.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Deterministic, evidence-producing classification rules (no AI, no network).

The vocabulary comes from the owner-editable taxonomy (mfi/classification/taxonomy.py).

Evidence sources and weights (per field, a keyword counts once per source):
    filename 0.60 · title 0.55 · folder 0.50 · heading 0.45 · extension 0.50 · content 0.30
(MFI 0.2.2, count once: for subject and resource category — generic words that decide the
destination — a title line repeated as a heading, or a title/heading line repeated in the body, is
ONE occurrence and counts once at its strongest source. Before 0.2.2 a single word in a PDF's
first line scored heading 0.45 + content 0.30 = 0.615 and assigned a subject on its own.
Specific identifiers — course ("Math 5"), grade, unit and lesson patterns — and the descriptive
topic and resource type keep heading + body corroboration.)
(MFI 0.2.2: content weighs 0.55 for a SUBJECT when the body contains CORROBORATION_MIN (3)
distinct keywords of that subject — enough to propose it, never enough to leave review, since a
proposal needs 0.70. One or two passing mentions stay at 0.30 and classify nothing.)
(MFI 0.2: folder raised from 0.45 to 0.50 so a file filed under "Math 4/Unit 3" or "Grammar/" is
classified — with a score that still sends it to review; content alone still never classifies.)
("heading" = structural headings: DOCX headings, slide titles, HTML headings, the first lines
of a PDF's first text page, spreadsheet sheet names and column headers — MFI 0.2.)
Scores combine across *distinct sources* with noisy-OR, capped at 0.95. They are heuristic
evidence weights, NOT calibrated probabilities. A field is assigned only when its score
reaches ASSIGN_THRESHOLD (0.5), so a passing mention in the body (0.30) never classifies a file.

Ambiguity is never resolved by guessing:
  * two subjects (or two resource categories) above threshold within AMBIGUITY_MARGIN;
  * more than one course above threshold (e.g. "Math 4 and Math 5 review");
each leaves the field unassigned, records it in Classification.ambiguities, and forces the
proposal into NEEDS_REVIEW.

MFI 0.2 rules (each backed by a synthetic regression test):
  * a course marked generic_name (the generic "Course 1") is ignored when another subject has
    evidence outside the body text and its own subject has none ("History Course 1" is not Math);
  * a subsuming subject or category (Grammar ⊃ Writing; Holidays & Seasonal ⊃ Decor,
    Printables, Bulletin Boards) absorbs the subsumed one when it has any non-content evidence,
    even below the threshold (a "Writing" file inside a Grammar folder is Grammar);
  * resource type: among the types that reach the threshold, the one named by the strongest
    source wins (file name > title > folder > heading); within that source the most specific
    keyword wins ("practice test" over "test", "answer key" over "worksheet"); others are noted;
  * a filename ending in "Key" ("Lesson 12 Key") is answer-key evidence;
  * the lesson number is its own field; unit_chapter holds unit / chapter / module only.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

from cos.files.classify import taxonomy as tx
from cos.files.classify.models import Classification, Evidence, FieldProposal
from cos.files.textnorm import has_keyword, normalise  # noqa: F401  (normalise re-exported)

SOURCE_WEIGHTS = {"filename": 0.60, "title": 0.55, "folder": 0.50, "source": 0.50, "heading": 0.45, "extension": 0.50,
                  "structure": 0.50, "layout": 0.35, "related": 0.40, "content": 0.30, "section": 0.30}
# MFI 0.2.5:
#   structure  page GEOMETRY that identifies a format, like an extension does: a long PDF of landscape
#              pages set in presentation-sized type is an exported slide deck. Resource type only.
# Resource-type evidence TIERS (0.2.5 tie-break): the type named by the most direct source wins;
# evidence from a weaker tier never creates a "conflict" with a stronger one, it is recorded as
# secondary evidence. Only types tied at the strongest tier are a genuine conflict.
TYPE_TIERS = {"filename": 0, "title": 0, "heading": 1, "folder": 1, "source": 1, "extension": 2, "structure": 2,
              "layout": 3, "content": 3, "section": 3}
# MFI 0.2.6 - "section": a heading that opens a LATER part of the document (a closing "Answer Key" page, a
# late slide title). It names a section, not what the document IS, so for the RESOURCE TYPE it counts at body-text
# strength (tier 3). Only the document's opening headings keep heading strength.
# Evidence that the document's own format or printed layout confirms a type (used to break a tie between two
# types named equally directly):
STRUCTURAL_SOURCES = frozenset({"extension", "structure", "layout"})
# Two type words in one file name or title that sit side by side ("Test Rubric", "Unit Quiz Answer Key") form a
# compound; in English the LAST word is the head noun ("a rubric FOR a test"). Only a number may sit between them
# ("Test 2 Rubric"); any other word ("Test vs Rubric", "Test Review Rubric") makes them separate statements that
# stay a genuine conflict.
TIER_NAMES = ("file name or title", "headings or folder", "file format or page geometry", "layout or body text")
# "Math 5/4", "Math 6/5", "Intermediate 5/4": a combined level, not the course "Math 5" (0.2.5)
LEVEL_RE = re.compile(r"\b(math|intermediate)\s+(\d{1,2})\s+(\d{1,2})\b")
# MFI 0.2.4 sources:
#   source   trusted source-category metadata the owner's own staging manifest recorded for this exact
#            file (matched by SHA-256): the name of the folder the copy came from. Weighted as a folder.
#   layout   printable-document structure (name/date line, answer blanks, numbered items, answer
#            choices, score line, poster-sized type): RESOURCE TYPE evidence only, never subject.
#            0.35 alone never assigns a value; it corroborates a keyword.
#   related  the subject that related documents (same name family, e.g. a worksheet and its key)
#            are NAMED with: 0.40 alone never assigns; it corroborates other evidence.
NAME_SOURCES = ("filename", "title", "heading", "folder", "source")       # everything except body text
DOC_SOURCES = ("filename", "title", "heading")       # the document's own name and visible headings (0.2.5)
ASSIGN_THRESHOLD = 0.5
AMBIGUITY_MARGIN = 0.15
# MFI 0.2.2: a body that names one subject with CORROBORATION_MIN or more DISTINCT keywords (plural
# forms and phrases containing one another count once) is stronger than one passing mention.
CORROBORATION_MIN = 3
CONTENT_CORROBORATED = 0.55
MAX_CONFIDENCE = 0.95
CONTENT_CHARS = 8000          # 0.2.4: multi-page text is kept, so more of it is read

GRADE_PATTERN = re.compile(r"\b(?:grade|gr)\s*(\d{1,2})\b|\b(\d{1,2})(?:st|nd|rd|th)\s+grade\b")
# Matched against the RAW (un-normalised) text: an explicit "-", "/" or en dash is required,
# so "Quiz 2019 20 questions" is not a school year.
YEAR_PATTERN = re.compile(r"(?<![0-9])((?:19|20|21)\d{2}) ?[-/_\u2013] ?((?:19|20|21)\d{2}|\d{2})(?![0-9])"
                          r"(?! ?[-/_\u2013] ?\d)")   # not an ISO date (2010-11-05)
SY_PATTERN = re.compile(r"(?<![A-Za-z0-9])SY ?(\d{2}) ?[-/\u2013]? ?(\d{2})(?![0-9])", re.I)
UNIT_PATTERN = re.compile(r"\b(unit|chapter|ch|module)\s*(\d{1,3})\b")
LESSON_PATTERN = re.compile(r"\b(lesson|lsn)\s*(\d{1,3})\b")
# "... Key" at the end of a file name ("Lesson 12 Key", "Test 3 KEY"), unless it names a legend.
KEY_SUFFIX = re.compile(r"(?<![a-z0-9])(?<!map )(?<!color )(?<!colour )(?<!music )(?<!piano )key$")
IDENTIFIER_PATTERN = re.compile(r"\b(unit|chapter|ch|lesson|module|week|test|quiz)\s*(\d{1,3})\b")
_ID_WORD = {"ch": "Chapter"}

STATUS_PATTERNS = [
    ("DRAFT", re.compile(r"\bdraft\b")),
    # 0.2.4: "final" is a lifecycle label only as a version marker ("Worksheet FINAL", "final v2",
    # "final copy", "final version"), never inside a name such as "Final Exam Review" or "Final Project"
    ("LABELED_FINAL", re.compile(r"\bfinal\b(?=\s*(?:$|v ?\d|version\b|ver\b|copy\b|final\b|\d+\s*$|\(\d+\)))")),
    ("LABELED_REVISION", re.compile(r"\b(updated|revised|revision|v \d{1,2})\b")),
    ("ARCHIVED", re.compile(r"\b(old|archive|archived|outdated|obsolete)\b")),
    ("POSSIBLE_COPY", re.compile(r"\bcopy\b|\bcopy of\b")),
]
_TRAILING_COPY_NUMBER = re.compile(r"\(\d+\)\s*$")


def combine(weights: list[float]) -> float:
    p = 1.0
    for w in weights:
        p *= 1.0 - w
    return min(MAX_CONFIDENCE, 1.0 - p)


def _stem(filename: str) -> str:
    return filename.rsplit(".", 1)[0] if "." in filename.lstrip(".") else filename


class _Sources:
    def __init__(self, filename: str, folder: str, title: Optional[str], content: Optional[str],
                 headings: Optional[list] = None, source: str = "", related: str = "",
                 running: Optional[list] = None, heading_pages: Optional[list] = None):
        self.raw_stem = _stem(filename)
        # 0.2.5: running header / footer lines ("Grade 4 Writing - Page 3") name the document's course,
        # grade, unit or publisher on every page: IDENTIFIER evidence at heading weight. They are not
        # headings for the generic subject / type words (those stay body text).
        self.running = " | ".join(normalise(x) for x in (running or []) if isinstance(x, str))[:2000]
        heading = "\n".join(h for h in (headings or []) if isinstance(h, str))[:CONTENT_CHARS]
        self.raw = [("filename", unicodedata.normalize("NFKC", self.raw_stem)),
                    ("title", unicodedata.normalize("NFKC", title or "")),
                    ("heading", unicodedata.normalize("NFKC", heading)),
                    ("folder", unicodedata.normalize("NFKC", folder or ""))]
        # MFI 0.2.2: for the generic-word fields that decide WHERE a file goes (subject, resource
        # category), every occurrence of text counts ONCE, at its strongest source. A heading line
        # equal to the title is not heading evidence again, and the title and heading lines are
        # removed from the body before body evidence is sought (a PDF's first line, a slide title
        # or an unstyled DOCX first paragraph is ALSO in the body text).
        n_title = normalise(title or "")
        n_heads = [normalise(h) for h in heading.split("\n")]
        n_heads = [h for h in n_heads if h and h != n_title]
        body = " " + normalise((content or "")[:CONTENT_CHARS]) + " "
        for line in ([n_title] if n_title else []) + n_heads:
            body = body.replace(f" {line} ", " | ", 1)
        # headings are matched line by line (joined with " | " so a phrase cannot span two headings)
        self.items = [("filename", normalise(self.raw_stem)), ("title", n_title),
                      ("heading", " | ".join(n_heads)),
                      ("folder", normalise(folder or "")), ("source", normalise(source or "")),
                      ("related", normalise(related or "")), ("content", body.strip())]
        # 0.2 semantics, kept for the DESCRIPTIVE fields (topic, resource type): a visible heading
        # that names the resource is corroborated by the same words in the body.
        self.items_full = [("filename", normalise(self.raw_stem)), ("title", n_title),
                           ("heading", " | ".join(normalise(h) for h in heading.split("\n"))),
                           ("folder", normalise(folder or "")), ("source", normalise(source or "")),
                           ("content", normalise((content or "")[:CONTENT_CHARS]))]
        # 0.2.6: for the RESOURCE TYPE, the document's opening headings and its later section headings
        # are different evidence (see TYPE_TIERS). Without page information every heading is an opening one.
        hl = [h for h in heading.split("\n")]
        pages = list(heading_pages or [])
        if pages and len(pages) == len(hl):
            first = [h for h, pg in zip(hl, pages) if not isinstance(pg, int) or pg <= 1]
            later = [h for h, pg in zip(hl, pages) if isinstance(pg, int) and pg > 1]
        else:
            first, later = hl, []
        self.items_type = [(sn, (" | ".join(normalise(h) for h in first) if sn == "heading" else txt))
                           for sn, txt in self.items_full]
        self.items_type.insert(3, ("section", " | ".join(normalise(h) for h in later)))

    def text(self, source: str) -> str:
        return dict(self.items)[source]

    @property
    def ident_items(self) -> list:
        """items_full with running header/footer lines added to the heading text (0.2.5)."""
        if not self.running:
            return self.items_full
        return [(sn, (f"{txt} | {self.running}" if txt else self.running) if sn == "heading" else txt)
                for sn, txt in self.items_full]

    def search_keywords(self, keywords, *, longest: bool = False, descriptive: bool = False,
                        exclude: tuple = (), items: Optional[list] = None) -> list[Evidence]:
        """One hit per source: the first listed keyword found (or, with longest, the most specific).
        descriptive=True: topic / resource type (see items_full). exclude (0.2.5): phrases removed
        from every text before matching (they are no evidence)."""
        ev = []
        for source, text in (items if items is not None else self.items_full if descriptive else self.items):
            if exclude and text:
                text = strip_phrases(text, exclude)
            if not text or not text.strip(" |"):
                continue
            hits = (kw for kw in keywords if has_keyword(text, kw))
            if longest:
                best = max(hits, key=len, default=None)
            else:
                best = next(hits, None)
            if best is not None:
                ev.append(Evidence(source, best, SOURCE_WEIGHTS[source]))
        return ev

    def search_raw(self, pat: re.Pattern):
        for source, text in self.raw:
            if text:
                m = pat.search(text)
                if m:
                    yield source, m

    def search_pattern(self, pat: re.Pattern, sources=("filename", "title", "heading", "folder", "content")):
        # identifiers found by pattern (grade, unit, lesson, ...) are specific: 0.2 semantics (items_full),
        # 0.2.5: plus running header/footer lines as heading evidence
        for source, text in self.ident_items:
            if source in sources and text:
                m = pat.search(text)
                if m:
                    yield source, m


def _mask_levels(text: str) -> str:
    """Hide textbook-style combined levels ("math 5 4" from "Math 5/4": the second number is one less)
    from course matching."""
    return LEVEL_RE.sub(lambda m: f"{m.group(1)} level{m.group(2)}x{m.group(3)}"
                        if int(m.group(3)) == int(m.group(2)) - 1 else m.group(0), text)


def strip_phrases(text: str, phrases) -> str:
    """Remove whole-word phrases from normalised text (each occurrence becomes a separator)."""
    out = f" {text} "
    for ph in phrases:
        if ph and f" {ph} " in out:
            out = out.replace(f" {ph} ", " | ")
    return out.strip()


def distinct_keywords(text: str, keywords) -> list[str]:
    """Keywords found in text, counting a plural and its singular, or a phrase and a keyword
    inside it, once."""
    hits = sorted({k for k in keywords if has_keyword(text, k)}, key=len, reverse=True)
    out: list[str] = []
    for k in hits:
        stem = k[:-1] if k.endswith("s") else k
        if any(f" {stem}" in f" {o} " or o.rstrip("s") == stem for o in out):
            continue
        out.append(k)
    return out


def _score_entries(src: _Sources, entries, *, corroborate: bool = False,
                   descriptive: bool = False, notes: Optional[list] = None) -> dict[str, tuple[float, list[Evidence]]]:
    out = {}
    for e in entries:
        excl = getattr(e, "exclude", ())
        gen = set(getattr(e, "generic_keywords", ()) or ())
        kws = [k for k in e.keywords if k not in gen] if gen else e.keywords
        ev = src.search_keywords(kws, descriptive=descriptive, exclude=excl)
        if gen:
            # 0.2.6: general vocabulary (a grammar worksheet's "sentence patterns") supports the subject only
            # NEXT TO subject-specific evidence; on its own it is reported and assigns nothing.
            g_ev = src.search_keywords([k for k in e.keywords if k in gen], descriptive=descriptive, exclude=excl)
            if ev:
                have = {x.source for x in ev}
                ev = ev + [x for x in g_ev if x.source not in have]
            elif g_ev and notes is not None:
                notes.append(f"only general vocabulary found for {e.name} ({', '.join(sorted({x.matched for x in g_ev})[:3])}):"
                             f" not subject-specific evidence, nothing assigned")
        if corroborate and any(x.source == "content" for x in ev):
            found = distinct_keywords(strip_phrases(src.text("content"), excl), e.keywords)
            if len(found) >= CORROBORATION_MIN and (not gen or any(k not in gen for k in found)):
                ev = [x for x in ev if x.source != "content"] + [Evidence(
                    "content", f"{len(found)} distinct keywords: " + ", ".join(sorted(found)[:5]),
                    CONTENT_CORROBORATED)]
        if ev:
            out[e.name] = (combine([x.weight for x in ev]), ev)
    return out


def _absorb(scored: dict, entries, notes: list) -> None:
    """A subsuming entry with any non-content evidence absorbs the evidence of the entries it
    subsumes (MFI 0.2). Without non-content evidence of its own, nothing changes."""
    for big in entries:
        if big.name not in scored:
            continue
        for small in big.subsumes:
            if small not in scored:
                continue
            own = [e for e in scored[big.name][1] if e.source != "content"]
            if not own:
                continue
            ev = _dedupe_sources(scored[big.name][1] + [Evidence(e.source, f"{small}:{e.matched}", e.weight)
                                                       for e in scored[small][1]])
            scored[big.name] = (combine([e.weight for e in ev]), ev)
            del scored[small]
            notes.append(f"'{small}' evidence treated as part of '{big.name}'")


def _field(ev: list[Evidence], value: str) -> FieldProposal:
    return FieldProposal(value, round(combine([e.weight for e in ev]), 3), ev)


def _pick(scored: dict, label: str, notes: list, ambiguities: list) -> Optional[FieldProposal]:
    ranked = sorted(((s, k, ev) for k, (s, ev) in scored.items()), key=lambda t: (-t[0], t[1]))
    if not ranked:
        return None
    if ranked[0][0] < ASSIGN_THRESHOLD:
        notes.append(f"weak {label} evidence only: {ranked[0][1]} ({ranked[0][0]:.2f}) below threshold")
        return None
    best, rival = ranked[0], (ranked[1] if len(ranked) > 1 else None)
    if rival and rival[0] >= ASSIGN_THRESHOLD and best[0] - rival[0] < AMBIGUITY_MARGIN:
        notes.append(f"ambiguous {label}: {best[1]} ({best[0]:.2f}) vs {rival[1]} ({rival[0]:.2f}); left unassigned")
        ambiguities.append(label)
        return None
    return FieldProposal(best[1], round(best[0], 3), best[2])


def explicit_identifiers(filename: str) -> list[str]:
    """Unit / chapter / lesson / module / week / test / quiz numbers written in the filename, in order."""
    out = []
    for m in IDENTIFIER_PATTERN.finditer(normalise(_stem(filename))):
        word = _ID_WORD.get(m.group(1), m.group(1).capitalize())
        ident = f"{word} {int(m.group(2))}"
        if ident not in out:
            out.append(ident)
    return out


def classify(filename: str, folder: str = "", title: Optional[str] = None, content: Optional[str] = None,
             extension: str = "", *, taxonomy: Optional[tx.Taxonomy] = None,
             headings: Optional[list] = None, layout: Optional[dict] = None, source: str = "",
             related: str = "", document_only: bool = True, running: Optional[list] = None,
             heading_pages: Optional[list] = None) -> Classification:
    """Classify one file from its name, its folder path relative to the scan root, its title,
    structural headings and bounded text; 0.2.4 also from its printable layout (resource type only),
    trusted source-category metadata and the subjects related documents are named with."""
    t = taxonomy or tx.builtin()
    src = _Sources(filename, folder, title, content, headings, source, related, running, heading_pages)
    fields: dict[str, Optional[FieldProposal]] = {}
    notes: list[str] = []
    ambiguities: list[str] = []

    # ---- course first: it implies its subject. More than one course is ambiguous.
    # course names are specific identifiers ("Math 5"), not generic words: heading + body corroborate.
    # 0.2.5: a combined level ("Math 5/4") is not the single course "Math 5".
    review: list[str] = []
    course_items = [(sn, _mask_levels(txt) if txt else txt) for sn, txt in src.ident_items]
    if any(txt and _mask_levels(txt) != txt for _, txt in src.ident_items):
        notes.append("a combined level such as '5/4' is named: not read as a single course")
    courses = {}
    for entry in t.courses:
        ev = src.search_keywords(entry.keywords, items=course_items)
        if entry.combined_levels:
            # 0.2.6: a combined level the OWNER mapped to this course ("math 5 4" -> Math 4)
            ev += [Evidence(x.source, f"combined level (owner mapping): {x.matched}", x.weight)
                   for x in src.search_keywords(entry.combined_levels, items=src.ident_items)]
        if ev and combine([x.weight for x in ev]) >= ASSIGN_THRESHOLD:
            courses[entry.name] = (combine([x.weight for x in ev]), ev)
    combined_level = _combined_level(src)
    if combined_level and not any(any(x.matched.startswith("combined level") for x in ev)
                                  for _, ev in courses.values()):
        review.append(f"combined level {combined_level} is named: it is not one course; map it to one in "
                      f"taxonomy.toml (combined_levels) if you want it filed under a course")
    subject_scores = _score_entries(src, t.subjects, corroborate=True, notes=notes)
    for name in list(courses):
        entry = t.entry("courses", name)
        if entry.generic_name:
            def named(subj):
                return [e for e in subject_scores.get(subj, (0, []))[1] if e.source in NAME_SOURCES]
            rivals = [s for s in subject_scores if s != entry.subject and named(s)]
            if rivals and not named(entry.subject):
                notes.append(f"generic course name '{name}' ignored: the file names {', '.join(sorted(rivals))}, "
                             f"not {entry.subject}")
                del courses[name]
    course = None
    if len(courses) > 1:
        # 0.2.5: the document's OWN name, title or heading naming one course outranks a course that only
        # its folder or source category names; the disagreement is kept visible and sent to review.
        doc = [k for k, (_, ev) in courses.items() if any(e.source in DOC_SOURCES for e in ev)]
        folder_only = [k for k, (_, ev) in courses.items() if all(e.source in ("folder", "source") for e in ev)]
        if len(doc) == 1 and len(folder_only) == len(courses) - 1:
            keep, others = doc[0], ", ".join(sorted(folder_only))
            notes.append(f"course: the document itself names {keep}; its folder or source category names {others}; "
                         f"the document's own evidence is used")
            review.append(f"course disagreement: document names {keep}, folder or source names {others}")
            courses = {keep: courses[keep]}
        else:
            notes.append("multiple courses mentioned: " + ", ".join(sorted(courses)) + "; course left unassigned")
            ambiguities.append("grade_course")
    if len(courses) == 1:
        name, (score, ev) = next(iter(courses.items()))
        # 0.2.5: a course only the folder or source names, while the document itself names a DIFFERENT
        # course (even too weakly to assign it), is a disagreement: left unassigned and sent to review,
        # never silently decided by the folder.
        if all(e.source in ("folder", "source") for e in ev):
            rivals = sorted(e.name for e in t.courses if e.name != name and any(
                x.source in DOC_SOURCES for x in src.search_keywords(e.keywords, items=course_items)))
            if rivals:
                notes.append(f"course: the folder or source names {name}, the document itself names "
                             f"{', '.join(rivals)}; course left unassigned")
                review.append(f"course disagreement: document names {', '.join(rivals)}, folder or source names {name}")
                ambiguities.append("grade_course")
                courses = {}
    if len(courses) == 1:
        name, (score, ev) = next(iter(courses.items()))
        course = (t.entry("courses", name), FieldProposal(name, round(score, 3), ev))

    # ---- subject
    scored = subject_scores
    if course:
        subj = course[0].subject
        ev = scored.get(subj, (0, []))[1] + [Evidence(e.source, f"course:{e.matched}", e.weight)
                                             for e in course[1].evidence]
        ev = _dedupe_sources(ev)
        scored[subj] = (combine([e.weight for e in ev]), ev)
    _absorb(scored, t.subjects, notes)
    subject = _pick(scored, "subject", notes, ambiguities)
    if subject:
        fields["subject"] = subject

    # ---- grade / course
    if course and subject and subject.value == course[0].subject:
        fields["grade_course"] = course[1]
    elif not course and "grade_course" not in ambiguities:
        g = _first_per_source(src.search_pattern(GRADE_PATTERN))
        if g:
            num = next(x for x in g[0][1].groups() if x)
            ev = [Evidence(s, m.group(0), SOURCE_WEIGHTS[s]) for s, m in g if next(x for x in m.groups() if x) == num]
            if combine([e.weight for e in ev]) >= ASSIGN_THRESHOLD:
                fields["grade_course"] = _field(ev, f"Grade {int(num)}")

    # ---- the document's own academic year (explicit text only; never inferred from dates)
    for source, m in src.search_raw(YEAR_PATTERN):
        y1, y2s = int(m.group(1)), m.group(2)
        if len(y2s) == 2 and not t.accept_short_form:
            continue
        # "1999-00": a two-digit second year is the year after y1 (century rollover included)
        y2 = int(y2s) if len(y2s) == 4 else (y1 + 1 if (y1 + 1) % 100 == int(y2s) else -1)
        if t.year_ok(y1, y2):
            fields["academic_year"] = _field([Evidence(source, m.group(0), SOURCE_WEIGHTS[source])], f"{y1}-{y2}")
            break
    if "academic_year" not in fields and t.accept_short_form:
        for source, m in src.search_raw(SY_PATTERN):
            a, b = 2000 + int(m.group(1)), 2000 + int(m.group(2))
            if t.year_ok(a, b):
                fields["academic_year"] = _field([Evidence(source, m.group(0), SOURCE_WEIGHTS[source])], f"{a}-{b}")
                break

    # ---- unit / chapter, lesson (filename, title, heading, folder; never body text)
    for source, m in src.search_pattern(UNIT_PATTERN, ("filename", "title", "heading", "folder")):
        word = _ID_WORD.get(m.group(1), m.group(1).capitalize())
        fields["unit_chapter"] = _field([Evidence(source, m.group(0), SOURCE_WEIGHTS[source])],
                                        f"{word} {int(m.group(2))}")
        break
    for source, m in src.search_pattern(LESSON_PATTERN, ("filename", "title", "heading", "folder")):
        fields["lesson"] = _field([Evidence(source, m.group(0), SOURCE_WEIGHTS[source])], f"Lesson {int(m.group(2))}")
        break

    # ---- topic
    topics = _score_entries(src, t.topics, descriptive=True)
    if topics:
        name, (score, ev) = max(topics.items(), key=lambda kv: (kv[1][0], kv[0]))
        if score >= ASSIGN_THRESHOLD:
            fields["topic"] = FieldProposal(name, round(score, 3), ev)

    # ---- resource type (0.2.5 tie-break, extended in 0.2.6). Among the types that reach the threshold, the
    #      type named by the most DIRECT tier of evidence wins (TYPE_TIERS: file name/title > opening headings/
    #      folder > format/page geometry > layout/body/later sections). Within that tier the strongest source,
    #      then the most specific keyword, then taxonomy order. A type that only weaker tiers support is
    #      SECONDARY evidence, not a conflict; a type subsumed by the winner (Notes in Guided Notes) is part of
    #      it. Only types tied at the winning tier are a genuine conflict (noted, and the name is flagged),
    #      unless one of these independent facts separates them (each is recorded in the notes):
    #        1. the file name marks an answer key ("... Key");
    #        2. the file's own format or page geometry confirms exactly one of them;
    #        3. both words sit side by side in the file name or title: the last one is the head noun
    #           ("Test Rubric" is a rubric, "Quiz Answer Key" an answer key);
    #        4. the printed layout corroborates exactly one of them.
    eligible = []
    key_suffix = KEY_SUFFIX.search(src.text("filename"))
    for order, rt in enumerate(t.resource_types):
        ev = src.search_keywords(rt.keywords, longest=True, items=src.items_type)
        if rt.name == "Answer Key" and key_suffix and not any(e.source == "filename" for e in ev):
            ev.append(Evidence("filename", "key (end of name)", SOURCE_WEIGHTS["filename"]))
        if extension and extension.lower() in rt.extensions:
            ev.append(Evidence("extension", extension.lower(), SOURCE_WEIGHTS["extension"]))
        if rt.name == "Slides" and ev and _portrait_text_document(layout) and not any(
                e.source in ("filename", "title", "extension") for e in ev):
            # the word "presentation" in a heading of a portrait, text-dense document is an assignment
            # ("oral presentation"), not a slide deck: the page geometry contradicts it
            notes.append("'presentation' or 'slides' appears in the text, but the pages are portrait and "
                         "text-dense: not read as a slide deck")
            ev = []
        cue = layout_cue(rt.name, layout, src)
        if cue:
            ev.append(Evidence("layout", cue, SOURCE_WEIGHTS["layout"]))
        fmt = format_cue(rt.name, layout)
        if fmt:
            ev.append(Evidence("structure", fmt, SOURCE_WEIGHTS["structure"]))
        if ev and combine([e.weight for e in ev]) >= ASSIGN_THRESHOLD:
            tier = min(TYPE_TIERS.get(e.source, 3) for e in ev)
            at = [e for e in ev if TYPE_TIERS.get(e.source, 3) == tier]
            top = max(e.weight for e in at)
            spec = max(len(e.matched) for e in at if e.weight == top)
            eligible.append((tier, -top, -spec, order, rt.name, ev))
    if eligible:
        eligible.sort(key=lambda x: x[:4])
        best = eligible[0][0]
        contenders = [x for x in eligible if x[0] == best]
        resolved = None
        if len(contenders) > 1:
            key = next((x for x in contenders if x[4] == "Answer Key"
                        and any(e.source == "filename" for e in x[5])), None)
            fmt = [x for x in contenders if any(e.source in ("extension", "structure") for e in x[5])]
            head = _head_noun(src, contenders)
            lay = [x for x in contenders if any(e.source in STRUCTURAL_SOURCES for e in x[5])]
            if key is not None:
                # "Unit 3 Worksheet Key": the answer key OF a worksheet, not a worksheet
                others = [x[4] for x in contenders if x is not key]
                resolved = (key, f"the file name marks an answer key for a {' / '.join(others)}; "
                                 f"answer key chosen (not a conflict)")
            elif len(fmt) == 1:
                # two types named equally directly: the one the file's own format or page geometry confirms
                others = [x[4] for x in contenders if x is not fmt[0]]
                resolved = (fmt[0], f"{fmt[0][4]} is confirmed by the file format or page geometry; "
                                    f"{' / '.join(others)} also named (secondary)")
            elif head is not None:
                names = " / ".join(x[4] for x in sorted(contenders, key=lambda c: c[3]))
                resolved = (head, f"the name reads as a compound ({names}): its last word names what the document "
                                  f"is, {head[4]} (the other is secondary)")
            elif len(lay) == 1:
                others = [x[4] for x in contenders if x is not lay[0]]
                resolved = (lay[0], f"{lay[0][4]} is corroborated by the printed layout; "
                                    f"{' / '.join(others)} also named equally directly (secondary)")
            else:
                # 5. an answer key that exists ONLY as a later section or in the body is an appendix of the
                #    document, not what the document is (the same reading as the answer-key-section note below)
                appendix = next((x for x in contenders if x[4] == "Answer Key"
                                 and all(e.source in ("section", "content") for e in x[5])), None)
                subsumed = {sub for x in contenders for sub in (t.entry("resource_types", x[4]).subsumes or ())}
                rest = [x for x in contenders if x is not appendix and x[4] not in subsumed]
                if appendix is not None and len(rest) == 1:
                    resolved = (rest[0], f"'Answer Key' appears only as a later section or in the body, so it is "
                                         f"treated as an appendix of this {rest[0][4]} (secondary)")
        if resolved is not None:
            contenders = [resolved[0]] + [x for x in contenders if x is not resolved[0]]
            notes.append("resource type: " + resolved[1])
        absorbed = {sub for x in contenders for sub in (t.entry("resource_types", x[4]).subsumes or ())}
        absorbed -= {contenders[0][4]}
        win = contenders[0]
        fields["resource_type"] = _field(win[5], win[4])
        for x in eligible:
            if x[4] in absorbed:
                notes.append(f"'{x[4]}' evidence treated as part of '{win[4]}'")
        rivals = [x for x in contenders[1:] if x[4] not in absorbed] if resolved is None else []
        if rivals:
            notes.append("multiple resource types matched: " + ", ".join([win[4]] + [x[4] for x in rivals])
                         + f"; most specific chosen ({win[4]})")
        secondary = [x for x in eligible if x[0] > best and x[4] not in absorbed]
        if secondary:
            notes.append(f"resource type from {TIER_NAMES[best]}: {win[4]}; weaker evidence also mentions "
                         + ", ".join(f"{x[4]} ({TIER_NAMES[x[0]]})" for x in secondary) + " (secondary, not a conflict)")
        if win[4] != "Answer Key" and any(x[4] == "Answer Key" and any(
                e.source in ("heading", "section", "layout") for e in x[5]) for x in eligible[1:]):
            notes.append("contains an answer-key section (a heading or line labels answers); "
                         "kept as one document, not split into student and teacher versions")

    # ---- classroom resource category
    cats = _score_entries(src, t.resource_categories)
    _absorb(cats, t.resource_categories, notes)
    cat = _pick(cats, "resource_category", notes, ambiguities)
    if cat:
        fields["resource_category"] = cat

    # ---- lifecycle label (name and title only); APPROVED is never produced
    for label, pat in STATUS_PATTERNS:
        hit = _first_per_source(src.search_pattern(pat, ("filename", "title")))
        if hit:
            s, m = hit[0]
            fields["status"] = _field([Evidence(s, m.group(0), SOURCE_WEIGHTS[s])], label)
            break
    if "status" not in fields and _TRAILING_COPY_NUMBER.search(src.raw_stem):
        fields["status"] = _field([Evidence("filename", _TRAILING_COPY_NUMBER.search(src.raw_stem).group(0).strip(),
                                            SOURCE_WEIGHTS["filename"])], "POSSIBLE_COPY")

    publisher = next((p.name for p in t.publishers for source in ("filename", "title", "heading", "folder")
                      if any(has_keyword(src.text(source), k) for k in p.keywords)), None)
    if publisher is None and src.running:          # 0.2.5: a publisher line on every page
        publisher = next((p.name for p in t.publishers if any(has_keyword(src.running, k) for k in p.keywords)), None)

    if not fields.get("subject") and not fields.get("resource_category"):
        notes.append("unclassified: insufficient evidence for a subject or resource category")
    c = Classification(fields=fields, notes=notes, ambiguities=ambiguities, review=review,
                       identifiers=explicit_identifiers(filename), publisher=publisher,
                       combined_level=combined_level, title_hint=document_title_phrase(title, headings, t))
    if document_only:
        # 0.2.5: what the document ALONE supports: its file name, title, headings, text and layout,
        # with no folder path, no staging source category and no family hint.
        if folder or source or related:
            d = classify(filename, "", title, content, extension, taxonomy=t, headings=headings, layout=layout,
                         document_only=False, running=running, heading_pages=heading_pages)
        else:
            d = c
        c.document_only = {k: d.get(k) for k in ("subject", "grade_course", "resource_type", "resource_category")}
    return c


_FAMILY_DROP = frozenset({"key", "answer", "answers", "final", "draft", "copy", "version", "v", "new", "old",
                          "updated", "revised", "student", "teacher", "edition", "blank", "filled", "completed",
                          "pdf", "docx", "pptx"})


def family_key(filename: str, taxonomy: Optional[tx.Taxonomy] = None) -> Optional[str]:
    """Name-family key (MFI 0.2.4): the file name without resource-type and version words, so that
    "Ch 3 Lesson 2 Worksheet" and "Ch 3 Lesson 2 Key" share a key. None when too little is left."""
    t = taxonomy or tx.builtin()
    words = normalise(_stem(filename)).split()
    drop = set(_FAMILY_DROP)
    for rt in t.resource_types:
        for kw in rt.keywords:
            if " " not in kw:
                drop.add(kw)
    rest = [w for w in words if w not in drop]
    if not rest or (len(rest) < 2 and not any(w.isdigit() for w in rest)) or not any(not w.isdigit() for w in rest):
        return None
    return " ".join(rest)


def layout_cue(rt_name: str, layout: Optional[dict], src: "_Sources") -> Optional[str]:
    """Printable-structure evidence for a resource type (MFI 0.2.4), or None. Descriptive only:
    weight 0.35 never assigns a type alone."""
    if not layout:
        return None
    g = lambda k: layout.get(k) or 0                                     # noqa: E731
    named = " ".join(src.text(s) for s in ("filename", "title", "heading"))
    pages = max(1, g("pages") or 1)
    if rt_name == "Guided Notes" and g("blanks") >= 6 and has_keyword(named + " " + src.text("content")[:400], "notes"):
        return f"note-taking page with {g('blanks')} fill-in blanks"
    if rt_name == "Assessment" and g("name_line") and (g("score_line") or (g("numbered") >= 8 and g("choices") >= 6)):
        return "name line with a score line or a numbered multiple-choice layout"
    if rt_name == "Worksheet" and g("name_line") and (g("numbered") >= 3 or g("blanks") >= 4):
        return f"student name line with {g('numbered')} numbered items and {g('blanks')} answer blanks"
    if rt_name == "Answer Key" and g("key_marker_pages"):
        return f"{g('key_marker_pages')} page(s) carry a line labelled as answers or an answer key"
    if (rt_name == "Classroom Display" and pages <= 4 and not g("name_line") and g("words") / pages <= 40
            and (g("median_line_pt") or 0) >= 24):
        return "few words per page set in poster-sized type"
    if rt_name == "Rubric":
        body = " " + src.text("content") + " "
        levels = [w for w in RUBRIC_LEVEL_WORDS if f" {w} " in body]
        if len(levels) >= 3 and (" criteria " in body or " criterion " in body or " points " in body):
            return "scoring grid vocabulary: criteria with " + ", ".join(levels[:4])
    return None


RUBRIC_LEVEL_WORDS = ("exemplary", "proficient", "developing", "beginning", "advanced", "satisfactory", "excellent",
                      "emerging", "approaching", "meets", "exceeds", "distinguished", "novice", "accomplished")

PRESENTATION_MIN_PAGES = 6
PRESENTATION_MIN_PT = 20.0


def format_cue(rt_name: str, layout: Optional[dict]) -> Optional[str]:
    """Format evidence from page geometry (MFI 0.2.5), weighted like a file extension: a PDF of at
    least PRESENTATION_MIN_PAGES pages, at least 80% of them landscape, with presentation-sized
    median type and few words per page, is an exported slide deck. Never subject evidence."""
    if not layout or rt_name != "Slides":
        return None
    g = lambda k: layout.get(k) or 0                                     # noqa: E731
    n = g("structure_pages") or g("pages")
    if (n >= PRESENTATION_MIN_PAGES and g("landscape_pages") >= 0.8 * n
            and (g("median_line_pt") or 0) >= PRESENTATION_MIN_PT and g("words") / max(1, n) <= 150):
        return f"{g('landscape_pages')} of {n} pages landscape with presentation-sized type (exported slides)"
    return None


def _portrait_text_document(layout: Optional[dict]) -> bool:
    """True when page geometry shows a portrait, text-dense document (a PDF whose pages are not landscape and
    carry running prose): the opposite of a slide deck. Only PDFs report page geometry."""
    if not layout or "landscape_pages" not in layout:
        return False
    g = lambda k: layout.get(k) or 0                                     # noqa: E731
    n = g("structure_pages") or g("pages")
    return bool(n and g("landscape_pages") == 0 and g("words") / n >= PORTRAIT_DENSE_WORDS)


PORTRAIT_DENSE_WORDS = 120


def _head_noun(src: "_Sources", contenders: list):
    """The contender that is the head noun of a compound file name or title ("Test Rubric" -> Rubric), or None.

    Every contender must be named, by a filename- or title-tier keyword, in the SAME text, and the keyword
    spans must sit side by side (only numbers may stand between them). Anything looser is two separate
    statements, not one compound."""
    for source in ("filename", "title"):
        tokens = src.text(source).split()
        spans = []
        for x in contenders:
            ev = [e for e in x[5] if e.source == source]
            hit = None
            for e in ev:
                kw = e.matched.split()
                for i in range(len(tokens) - len(kw), -1, -1):
                    if tokens[i:i + len(kw)] == kw:
                        hit = (i, i + len(kw))
                        break
                if hit:
                    break
            if hit is None:
                spans = []
                break
            spans.append((hit, x))
        if len(spans) != len(contenders) or len(spans) < 2:
            continue
        spans.sort(key=lambda t: t[0])
        if all(spans[i + 1][0][0] >= spans[i][0][1]
               and all(w.isdigit() for w in tokens[spans[i][0][1]:spans[i + 1][0][0]])
               for i in range(len(spans) - 1)):
            return spans[-1][1]
    return None


def _combined_level(src: "_Sources") -> Optional[str]:
    """A combined textbook-style level named by the document ("Math 5/4" -> "Math 5/4"), or None."""
    for _, text in src.ident_items:
        for m in LEVEL_RE.finditer(text or ""):
            a, b = int(m.group(2)), int(m.group(3))
            if b == a - 1:
                word = "Math" if m.group(1) == "math" else m.group(1).capitalize()
                return f"{word} {a}/{b}"
    return None


_TITLE_FIELD = re.compile(r"\b(?:name|date|class|period|teacher|score|grade|no)\b\s*[:#]?\s*_*", re.I)
_TITLE_REJECT = re.compile(r"\u00a9|\(c\)\s*\d{4}|copyright|all rights reserved|https?://|www\.|@|\bpage\s+\d+|"
                           r"\bisbn\b|\d{4}\s*[-\u2010-\u2015\u2212/]\s*\d{2,4}|"
                           r"\b(approved|official|signed|confidential)\b", re.I)
_TITLE_NOISE = frozenset({"name", "date", "class", "period", "teacher", "score", "untitled", "document", "page",
                          "worksheet", "copy", "directions", "instructions"})
MAX_TITLE_WORDS = 7


# identifier LABEL words: with their number removed they say nothing ("Week 6 words" must not become "Week")
_TITLE_LABELS = frozenset({"week", "weeks", "unit", "units", "lesson", "lessons", "chapter", "chapters", "ch", "page",
                           "pages", "part", "day", "days", "module", "section", "level", "grade", "number", "no",
                           "set", "quarter", "term", "semester", "volume", "vol", "edited", "edit", "revised", "copy",
                           "final", "draft", "latest"})
_TITLE_VERSION_WORDS = frozenset({"edited", "edit", "revised", "copy", "final", "draft", "latest"})


def document_title_phrase(title: Optional[str], headings: Optional[list],
                          taxonomy: Optional[tx.Taxonomy] = None) -> Optional[dict]:
    """A short, descriptive phrase from the document's OWN title or opening heading, for a file name whose
    original name says too little (MFI 0.2.6). Only what the document literally says is used, minus fill-in
    fields, copyright lines, resource-type words and anything that is not mostly words. None when there is
    nothing trustworthy. It is a name hint, never a classification."""
    t = taxonomy or tx.builtin()
    type_words = {w for rt in t.resource_types for kw in rt.keywords for w in kw.split()}
    candidates = [("title", title)] + [("heading", h) for h in (headings or [])[:2]]
    for source, raw in candidates:
        if not isinstance(raw, str):
            continue
        text = unicodedata.normalize("NFKC", raw).strip()
        if not text or _TITLE_REJECT.search(text) or len(text) > 90:
            continue
        text = _TITLE_FIELD.sub(" ", text)
        text = re.sub(r"_{2,}", " ", text)
        words = [w.strip(".,:;!?\"'()[]") for w in text.split()]
        words = [w for w in words if w]
        letters = sum(ch.isalpha() for ch in text)
        if not words or letters < 0.6 * max(1, len("".join(words))):
            continue
        def _numbered(i: int) -> bool:        # a label word next to a number ("Week 6", "Unit 3") is an identifier
            return any(0 <= j < len(words) and re.fullmatch(r"[a-z]?\d+[a-z]?", words[j].lower())
                       for j in (i - 1, i + 1))
        kept = [w for i, w in enumerate(words)
                if normalise(w) not in type_words and normalise(w) not in _TITLE_NOISE and not w.isdigit()
                and not (normalise(w) in _TITLE_LABELS and (_numbered(i) or normalise(w) in _TITLE_VERSION_WORDS))]
        if not kept or len(kept) > MAX_TITLE_WORDS or not any(len(w) >= 3 and w.isalpha() for w in kept):
            continue
        phrase = " ".join(kept)
        if phrase.isupper():
            phrase = phrase.title()
        return {"value": phrase[:60].strip(), "source": source}
    return None


def _first_per_source(hits) -> list:
    seen, out = set(), []
    for s, m in hits:
        if s not in seen:
            seen.add(s)
            out.append((s, m))
    return out


def _dedupe_sources(ev: list[Evidence]) -> list[Evidence]:
    best: dict[str, Evidence] = {}
    for e in ev:
        if e.source not in best or e.weight > best[e.source].weight:
            best[e.source] = e
    return list(best.values())
