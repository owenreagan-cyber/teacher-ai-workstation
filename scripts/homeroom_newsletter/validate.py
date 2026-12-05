"""Certification checks for a Homeroom newsletter candidate.

Every check is deterministic and local. A candidate cannot be marked PASS if a
required section is missing, subject instruction leaks in, a link is invalid,
or the document is not Canvas-safe.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .content import load_canonical
from .theme_engine import required_contrast_pairs

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
ALLOWED_LINK_SCHEMES = {"http", "https", "mailto", "tel"}
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bSaxon\b", "Saxon Math lesson reference"),
    (r"\bReading Mastery\b", "Reading Mastery lesson reference"),
    (r"\bRM4\b", "Reading Mastery course code"),
    (r"\bMastery Test\b", "Reading Mastery assessment"),
    (r"\bFluency Checkout\b", "Reading Mastery assessment"),
    (r"\bWritten Assessment\b", "Math written assessment"),
    (r"\bFact Assessment\b", "Math fact assessment"),
    (r"\bSpelling\s+(Test|Lesson|List|Lists|Review)\b", "Spelling schedule or assessment"),
    (r"\bCumulative Spelling\b", "Spelling assessment"),
    (r"\bInstructional Writing\b", "Language Arts assignment schedule"),
    (r"\bLanguage Arts\b", "Language Arts course heading"),
    (r"\bPower Up\b", "Math Power Up reference"),
    (r"\bLesson[s]?\s+\d+", "numbered lesson schedule"),
    (r"\bChapter\s+\d+", "Science or History chapter schedule"),
    (r"\b(?:Math|Reading|Spelling|Science|History)\s+"
     r"(?:Lesson|Test|Assessment|Chapter|Unit|Assignment)\s+\d+", "subject-specific instruction"),
)

FORBIDDEN_TAGS = ("script", "style", "link", "iframe", "form", "input", "object", "embed")

ALLOWED_LINK_LABELS = {
    "Academic Calendar",
    "Canvas",
    "My Hot Lunchbox",
    "School Spirit Store",
    "Lands' End Uniform Store",
    "After-School Care",
    "After-School Clubs",
    "Carpool Map",
    "4th Grade Supply List",
    "Student Handbook",
    "Attendance Policy",
}

# Copy that is explicitly allowed even though it mentions a subject.
ALLOWED_SUBJECT_PHRASES = (
    "Science & History Notes",
    "Science and History Notes",
    "Reading at Home",
    "Canvas subject courses",
    "subject pages",
    "subject assignments",
)


class _DocParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.headings: list[tuple[int, str, int]] = []
        self.links: list[dict[str, Any]] = []
        self.text_parts: list[str] = []
        self._anchor: dict[str, Any] | None = None
        self._heading: dict[str, Any] | None = None
        self.attrs_seen: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        for name, value in attrs:
            self.attrs_seen.append((tag, name.lower(), value or ""))
        if tag not in VOID_TAGS:
            self.stack.append(tag)
        if re.fullmatch(r"h[1-6]", tag):
            self._heading = {"level": int(tag[1]), "text": ""}
        if tag == "a":
            href = dict(attrs).get("href") or ""
            self._anchor = {"href": href, "text": "", "attrs": dict(attrs)}

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_TAGS and self.stack and self.stack[-1] == tag.lower():
            self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if re.fullmatch(r"h[1-6]", tag) and self._heading is not None:
            self.headings.append((self._heading["level"], self._heading["text"].strip(), 0))
            self._heading = None
        if tag in VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f"unexpected closing </{tag}>")
            return
        if self.stack[-1] != tag:
            self.errors.append(f"mismatched closing </{tag}> (open: {self.stack[-1]})")
            while self.stack and self.stack[-1] != tag:
                self.stack.pop()
            if self.stack:
                self.stack.pop()
            return
        self.stack.pop()
        if tag == "a" and self._anchor is not None:
            self._anchor["text"] = self._anchor["text"].strip()
            self.links.append(self._anchor)
            self._anchor = None

    def handle_data(self, data: str) -> None:
        self.text_parts.append(data)
        if self._heading is not None:
            self._heading["text"] += data
        if self._anchor is not None:
            self._anchor["text"] += data


_DIV_RE = re.compile(r"<(/?)div\b[^>]*>", re.IGNORECASE)
_SECTION_RE = re.compile(r'<div\b[^>]*data-hn-section="([^"]+)"[^>]*>', re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_DATE_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?")


def _visible_text(fragment: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", fragment)).strip()


def _strip_allowed_phrases(text: str) -> str:
    for phrase in ALLOWED_SUBJECT_PHRASES:
        text = text.replace(phrase, " ")
    return text


def extract_sections(fragment: str) -> dict[str, dict[str, Any]]:
    sections: dict[str, dict[str, Any]] = {}
    for match in _SECTION_RE.finditer(fragment):
        section_id = match.group(1)
        start = match.start()
        depth = 0
        end = start
        for div in _DIV_RE.finditer(fragment[start:]):
            depth += -1 if div.group(1) else 1
            if depth == 0:
                end = start + div.end()
                break
        chunk = fragment[start:end]
        sections[section_id] = {
            "html": chunk,
            "text": _visible_text(chunk),
            "length": len(chunk),
        }
    return sections


def _load_allowed_dates(model: dict[str, Any]) -> set[tuple[str, int]]:
    allowed: set[tuple[str, int]] = set()
    meta = model["meta"]
    start = meta["start"]
    end = meta["end"]
    for day in range(start.day, end.day + 1):
        allowed.add((MONTHS[start.month - 1], day))
    for item in model["importantDates"]:
        for m in _DATE_RE.finditer(str(item.get("dateLabel", ""))):
            month = m.group(1)
            allowed.add((month, int(m.group(2))))
            if m.group(3):
                allowed.add((month, int(m.group(3))))
    for item in model["holidayTrackOut"]["items"]:
        for m in _DATE_RE.finditer(str(item)):
            month = m.group(1)
            allowed.add((month, int(m.group(2))))
            if m.group(3):
                allowed.add((month, int(m.group(3))))
    for entry in model["birthdays"].get("entries") or []:
        allowed.add((entry["monthLabel"], int(entry["day"])))
    return allowed


def _issue(severity: str, code: str, message: str, detail: Any = None) -> dict[str, Any]:
    return {"severity": severity, "code": code, "message": message, "detail": detail}


def _has_inline_student_data(value: Any) -> bool:
    """Return True when a JSON record carries inline birthday/student entries."""
    if isinstance(value, dict):
        if "studentName" in value or "studentNames" in value:
            return True
        birthdays = value.get("birthdays")
        if isinstance(birthdays, dict) and ("entries" in birthdays or "names" in birthdays):
            return True
        return any(_has_inline_student_data(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_inline_student_data(item) for item in value)
    return False


def validate_candidate(
    fragment: str,
    model: dict[str, Any],
    *,
    candidate_path: Path | None = None,
    tracked_fixture_paths: list[Path] | None = None,
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    def record(code: str, passed: bool, message: str, detail: Any = None) -> None:
        checks.append({"code": code, "status": "PASS" if passed else "FAIL", "message": message})
        if not passed:
            issues.append(_issue("error", code, message, detail))

    def warn(code: str, passed: bool, message: str, detail: Any = None) -> None:
        checks.append({"code": code, "status": "PASS" if passed else "WARN", "message": message})
        if not passed:
            issues.append(_issue("warning", code, message, detail))

    # --- Basic document safety ---------------------------------------------
    lower = fragment.lower()
    record("no-placeholders", "{{" not in fragment and "}}" not in fragment, "no unresolved template placeholders")
    record("no-javascript", "javascript:" not in lower and not re.search(r"<\s*script", lower), "no JavaScript")
    record("no-style-blocks", "<style" not in lower and "<link" not in lower, "no <style> or <link> elements")
    record("no-iframe", "<iframe" not in lower, "no iframes")
    record("no-forms", not re.search(r"<\s*(form|input|button|select|textarea)\b", lower), "no form controls")
    record("no-external-resources", not re.search(r"(url\s*\(|background-image|@import|fonts\.googleapis|@font-face)", lower), "no external images or fonts")
    record("no-fixed-position", "position:fixed" not in lower.replace(" ", ""), "no fixed positioning")
    record("no-hidden-overflow", "overflow:hidden" not in lower.replace(" ", ""), "no hidden overflow")
    record("no-class-attributes", not re.search(r"\sclass=", fragment), "styling is inline only (no class attributes)")

    event_handlers = re.findall(r"\son[a-z]+\s*=", lower)
    record("no-event-handlers", not event_handlers, "no inline event handlers", event_handlers)

    # --- Parse ---------------------------------------------------------------
    parser = _DocParser()
    try:
        parser.feed(fragment)
        parser.close()
    except Exception as exc:  # pragma: no cover - defensive
        record("parseable-html", False, f"HTML parser failed: {exc}")
    record("well-formed-html", not parser.errors, "HTML tags are balanced", parser.errors)
    record("all-tags-closed", not parser.stack, "no unclosed non-void tags", parser.stack)

    # --- Section registry ----------------------------------------------------
    registry = model["sectionRegistry"]
    required = {s["id"] for s in registry["sections"] if s["requirement"] == "required"}
    all_ids = {s["id"] for s in registry["sections"]}
    sections = extract_sections(fragment)
    found = list(sections)
    duplicates = sorted({sid for sid in found if found.count(sid) > 1})
    record("no-duplicate-sections", not duplicates, "no duplicate newsletter sections", duplicates)
    missing = sorted(required - set(sections))
    record("required-sections-present", not missing, "all required sections are present", missing)
    unknown = sorted(set(sections) - all_ids)
    record("no-unknown-sections", not unknown, "no unregistered sections", unknown)

    taxonomy = set(registry.get("classificationTaxonomy") or {}) or {
        "PERMANENT", "RECURRING", "TIME_SENSITIVE", "OPTIONAL_SEASONAL",
    }
    unclassified = sorted(
        s["id"] for s in registry["sections"] if s.get("classification") not in taxonomy
    )
    record(
        "sections-classified", not unclassified,
        "every registered section carries a contract classification", unclassified,
    )
    classification_counts: dict[str, int] = {}
    for section in registry["sections"]:
        key = str(section.get("classification") or "UNCLASSIFIED")
        classification_counts[key] = classification_counts.get(key, 0) + 1

    empty = sorted(sid for sid, data in sections.items() if len(data["text"]) < 20)
    record("no-empty-sections", not empty, "no empty section cards", empty)

    if missing:
        issues.append(
            _issue(
                "error", "missing-section-detail",
                "A permanent section was dropped without an explicit decision.",
                [{"id": sid, "name": next((s["name"] for s in registry["sections"] if s["id"] == sid), sid)} for sid in missing],
            )
        )

    # --- Heading hierarchy ---------------------------------------------------
    headings = [(level, text.strip()) for level, text, _ in parser.headings]
    h1_count = sum(1 for level, _ in headings if level == 1)
    record("single-h1", h1_count == 1, "exactly one h1 heading", h1_count)
    skipped: list[dict[str, Any]] = []
    previous = 0
    for level, text in headings:
        if previous and level > previous + 1:
            skipped.append({"from": previous, "to": level, "text": text})
        previous = level
    record("no-skipped-heading-levels", not skipped, "heading levels do not skip", skipped)

    # --- Subject leakage -----------------------------------------------------
    visible = _visible_text(fragment)
    scrubbed = _strip_allowed_phrases(visible)
    leaks: list[dict[str, str]] = []
    for pattern, label in FORBIDDEN_PATTERNS:
        for match in re.finditer(pattern, scrubbed, flags=re.IGNORECASE):
            leaks.append({"label": label, "match": match.group(0)})
    record("no-subject-leakage", not leaks, "no subject lesson schedules or assessments in Homeroom", leaks)

    # --- Dates ---------------------------------------------------------------
    stale_months = [m for m in ("September", "October", "November") if re.search(rf"\b{m}\b", visible)]
    record("no-stale-months", not stale_months, "no stale prior-quarter months", stale_months)

    allowed_dates = _load_allowed_dates(model)
    unknown_dates: list[str] = []
    for match in _DATE_RE.finditer(visible):
        month = match.group(1)
        days = [int(match.group(2))]
        if match.group(3):
            days.append(int(match.group(3)))
        for day in days:
            if (month, day) not in allowed_dates:
                unknown_dates.append(f"{month} {day}")
    warn("dates-corroborated", not unknown_dates, "every date is in the approved plan", sorted(set(unknown_dates)))

    record("hero-week-metadata", model["meta"]["week"] in visible and model["meta"]["display"] in visible,
           "hero carries the correct week and date range")

    # --- Links ---------------------------------------------------------------
    links = parser.links
    canonical = load_canonical()["sections"]["familyQuickLinks"]["links"]
    expected_urls = {item["label"]: item["url"] for item in canonical}
    quick_html = sections.get("family-quick-links", {}).get("html", "")
    quick_parser = _DocParser()
    quick_parser.feed(quick_html)
    quick_parser.close()
    quick_link_records = [link for link in quick_parser.links if link["text"] in ALLOWED_LINK_LABELS]
    label_set = {link["text"] for link in quick_link_records}
    record("all-quick-links-present", label_set == ALLOWED_LINK_LABELS,
           "all 11 Family Quick Links are present",
           sorted(ALLOWED_LINK_LABELS - label_set))
    url_mismatch = [
        {"label": link["text"], "href": link["href"], "expected": expected_urls.get(link["text"])}
        for link in quick_link_records
        if expected_urls.get(link["text"]) != link["href"]
    ]
    record("quick-link-destinations", not url_mismatch,
           "quick links use their exact verified destinations", url_mismatch)
    record("quick-link-count", len(quick_link_records) == 11,
           "exactly 11 quick links render", len(quick_link_records))

    bad_links: list[dict[str, str]] = []
    for link in links:
        href = (link["href"] or "").strip()
        if not href:
            bad_links.append({"text": link["text"], "reason": "empty href"})
            continue
        parsed = urlparse(href)
        if parsed.scheme.lower() not in ALLOWED_LINK_SCHEMES:
            bad_links.append({"text": link["text"], "href": href, "reason": "unsupported scheme"})
        if href.startswith("#") or parsed.scheme in ("http", "https") and not parsed.netloc:
            bad_links.append({"text": link["text"], "href": href, "reason": "invalid destination"})
        if not link["text"]:
            bad_links.append({"href": href, "reason": "missing accessible link text"})
        if " " in href:
            bad_links.append({"text": link["text"], "href": href, "reason": "whitespace in URL"})
        attrs = link.get("attrs") or {}
        target = (attrs.get("target") or "").lower()
        rel = (attrs.get("rel") or "").lower()
        if target == "_blank" and "noopener" not in rel:
            bad_links.append({"text": link["text"], "href": href, "reason": "target=_blank without rel=noopener"})
    record("valid-links", not bad_links, "all links have valid syntax and accessible labels", bad_links)

    # --- Conflicting instructions -------------------------------------------
    has_festive = "Festive Friday" in visible
    has_spirit = "Spirit Shirt" in visible
    confirmation = re.search(r"confirm|will confirm|school will", visible, flags=re.IGNORECASE)
    record("no-conflicting-dress-instructions", not (has_festive and has_spirit) or bool(confirmation),
           "dress-up instructions do not contradict each other",
           {"festiveFriday": has_festive, "spiritShirt": has_spirit, "confirmation": bool(confirmation)})

    # --- Responsiveness / print ---------------------------------------------
    unwrapped_flex = re.findall(r'display:\s*flex;(?![^"]*flex-wrap)', fragment, flags=re.IGNORECASE)
    record("flex-wrap", not unwrapped_flex, "flex containers wrap on narrow screens", len(unwrapped_flex))
    record("print-friendly", "box-shadow" not in lower, "no shadow-only affordances that fail in print")

    # --- Theme + contrast ----------------------------------------------------
    pair_report = required_contrast_pairs(model["theme"].tokens)
    contrast_failures = [p for p in pair_report if not p["passes"]]
    record("contrast-aa", not contrast_failures, "theme colours meet WCAG AA contrast", contrast_failures)

    parity = re.search(r'data-hn-theme="([^"]+)"', fragment)
    record("theme-selection", bool(parity) and parity.group(1) == model["theme"].theme_id,
           "rendered theme matches the resolved theme",
           parity.group(1) if parity else None)

    # --- Privacy -------------------------------------------------------------
    if candidate_path is not None:
        resolved = Path(candidate_path).resolve()
        local_root = (Path(__file__).resolve().parents[2] / ".local").resolve()
        record("candidate-private", str(resolved).startswith(str(local_root)),
               "candidate HTML lives under the private .local/ tree", str(resolved))

    if tracked_fixture_paths:
        leaked: list[str] = []
        for path in tracked_fixture_paths:
            suffix = Path(path).suffix.lower()
            if suffix == ".json":
                try:
                    data = json.loads(Path(path).read_text(encoding="utf-8"))
                except Exception:
                    leaked.append(f"{Path(path).name}: unreadable JSON fixture")
                    continue
                if _has_inline_student_data(data):
                    leaked.append(f"{Path(path).name}: inline student/birthday data")
            else:
                text = Path(path).read_text(encoding="utf-8")
                if "studentName" in text or "studentNames" in text:
                    leaked.append(f"{Path(path).name}: student name field present")
        record("no-student-data-in-tracked-fixtures", not leaked,
               "tracked fixtures contain no student data", leaked)

    # --- Result --------------------------------------------------------------
    errors = [i for i in issues if i["severity"] == "error"]
    warnings = [i for i in issues if i["severity"] == "warning"]
    result = "FAIL" if errors else ("WARN" if warnings else "PASS")
    return {
        "result": result,
        "counts": {
            "checks": len(checks),
            "passed": sum(1 for c in checks if c["status"] == "PASS"),
            "errors": len(errors),
            "warnings": len(warnings),
        },
        "issues": issues,
        "checks": checks,
        "sections": {
            "found": found,
            "required": sorted(required),
            "missing": missing,
            "empty": empty,
            "duplicates": duplicates,
            "classificationCounts": classification_counts,
            "unclassified": unclassified,
        },
        "headings": [{"level": level, "text": text} for level, text in headings],
        "links": {
            "total": len(links),
            "quickLinks": len(quick_link_records),
            "labels": sorted(label_set),
        },
        "dates": {"allowed": sorted(f"{m} {d}" for m, d in allowed_dates), "unknown": sorted(set(unknown_dates))},
        "contrast": {"pairs": pair_report, "failures": contrast_failures},
    }


def validate_plan_file(path: Path, *, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate a committed example plan for schema and privacy (no rendering)."""
    from .content import load_plan, validate_plan
    from .theme_engine import load_registry

    registry = registry or load_registry()
    plan = load_plan(path)
    issues: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    try:
        validate_plan(plan, registry=registry, allow_example=True)
        checks.append({"code": "plan-schema", "status": "PASS", "message": "plan schema is valid"})
    except Exception as exc:
        checks.append({"code": "plan-schema", "status": "FAIL", "message": str(exc)})
        issues.append(_issue("error", "plan-schema", str(exc)))
        return {"result": "FAIL", "checks": checks, "issues": issues, "counts": {"checks": 1, "passed": 0, "errors": 1, "warnings": 0}}

    raw = path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = None
    inline_entries = _has_inline_student_data(parsed) if parsed is not None else False
    checks.append({"code": "no-inline-student-data", "status": "PASS" if not inline_entries else "FAIL",
                   "message": "no inline student or birthday entries"})
    if inline_entries:
        issues.append(_issue("error", "no-inline-student-data", "plan inlines student or birthday data"))

    result = "FAIL" if any(i["severity"] == "error" for i in issues) else "PASS"
    return {"result": result, "checks": checks, "issues": issues,
            "counts": {"checks": len(checks), "passed": sum(1 for c in checks if c["status"] == "PASS"),
                       "errors": sum(1 for i in issues if i["severity"] == "error"),
                       "warnings": sum(1 for i in issues if i["severity"] == "warning")}}


def command_self_test() -> int:
    from .content import build_model
    from .render import render_html
    from scripts.canvas_llm_rollover.birthdays import Birthday

    plan = {
        "week": "Q2W8",
        "quarter": "Q2",
        "weekNumber": 8,
        "title": "Q2W8 - December 7–11, 2026",
        "slug": "q2w8-december-7-11-2026",
        "dates": {"start": "2026-12-07", "end": "2026-12-11", "display": "December 7–11, 2026"},
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome."]},
        "importantDates": [{"dateLabel": "DECEMBER 10", "event": "Winter Performance", "time": "6:00–7:00 PM"}],
        "birthdays": {"source": "private-roster"},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
        "verification": [],
    }
    model = build_model(plan, roster=[Birthday("Synthetic Student", 12, 12)])
    out = render_html(model)
    report = validate_candidate(out, model)
    assert report["result"] in ("PASS", "WARN"), report["issues"]
    assert not report["sections"]["missing"], report["sections"]

    # Leakage must fail.
    leaked = out.replace("Water Bottles &amp; Drinks", "Saxon Math Lesson 56")
    report2 = validate_candidate(leaked, model)
    assert report2["result"] == "FAIL"
    assert any(i["code"] == "no-subject-leakage" for i in report2["issues"])

    # Missing required section must fail.
    truncated = re.sub(r'<div data-hn-section="carpool".*?</div>\s*', "", out, flags=re.S)
    report3 = validate_candidate(truncated, model)
    assert report3["result"] == "FAIL"
    assert "carpool" in report3["sections"]["missing"]

    print("PASS homeroom validator self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
