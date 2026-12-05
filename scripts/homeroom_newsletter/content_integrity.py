#!/usr/bin/env python3
"""Content-integrity checker for a rendered Homeroom newsletter.

Verifies that each required policy keeps its *details*, not just its heading,
and that no subject-specific weekly instruction leaks into Homeroom. Reads only
a local candidate fragment.

Usage:
    python3 -m scripts.homeroom_newsletter.content_integrity \
        --html .local/.../Homeroom.html --json .local/.../content-integrity.json
"""
from __future__ import annotations

import argparse
import html as html_module
import json
import re
import sys
from pathlib import Path
from typing import Any

from .validate import extract_sections

# Section id -> phrases that must all appear in that section's visible text.
POLICY_CHECKS: dict[str, list[str]] = {
    "class-motto": [
        "Class 4A: Level Up Together", "Think sharp", "Choose well",
        "Work hard", "Have each other's back",
    ],
    "building-strong-habits": [
        "Responsibility", "Transitions", "Respectful", "Sportsmanship",
        "Positive teamwork", "follow directions",
    ],
    "behavior-tracker": [
        "verbal reminder", "warning tally", "reset every week",
        "5 tallies in one week", "Grow Note", "5-minute recess",
        "parent meeting", "immediately",
    ],
    "water-bottles-drinks": [
        "water bottles only", "straw cups", "Silicone sleeves", "Juice boxes",
    ],
    "classroom-routines": [
        "Label Everything", "Weather & Recess", "Come Prepared",
        "Snacks & Lunch", "after-school", "My Hot Lunchbox", "888-894-8295",
    ],
    "carpool": [
        "7:05", "7:40", "2:40", "3:05", "passenger side",
        "carpool tag", "Do not change lanes",
    ],
    "attendance": [
        "attendance summary", "absences", "tardies", "early dismissals",
    ],
    "canvas-communication": [
        "Weekly agendas", "Assignments", "Grades", "Test reminders",
        "Course announcements",
    ],
    "contact-guidance": ["reach out to Mr. Reagan", "school-wide"],
    "emergency-alerts": ["automatically enrolled", "emergency notifications"],
    "important-dates": [
        "DECEMBER 10", "Fifth Grade Winter Performance", "DECEMBER 15",
        "Twinkle Tuesday", "DECEMBER 16", "Winter Wonderland Wednesday",
        "DECEMBER 17", "Tinsel Toes Thursday", "DECEMBER 18", "Festive Friday",
        "DECEMBER 21", "JANUARY 8", "Track Out", "DECEMBER 22", "Report Cards",
    ],
    "teacher-greeting": ["Hound Families", "winter track-out"],
    "teacher-note": ["Mr. Reagan", "winter break"],
    "family-quick-links": [
        "Academic Calendar", "Canvas", "My Hot Lunchbox", "School Spirit Store",
        "Lands' End Uniform Store", "After-School Care", "After-School Clubs",
        "Carpool Map", "4th Grade Supply List", "Student Handbook",
        "Attendance Policy",
    ],
}

# Sections allowed to name academic activity because they explain Canvas, not a
# weekly assignment list.
LEAK_EXEMPT = {"canvas-communication", "science-history-notes"}
LEAK_PATTERNS = [
    r"\bSaxon\b",
    r"Reading Mastery",
    r"\bLesson \d",
    r"\bChapter \d",
    r"Fact Assessment",
    r"Written Assessment",
    r"Spelling list",
    r"Spelling test",
    r"study guide",
    r"\bdue (?:on|by)\b",
    r"\bhomework is due\b",
]


def check(html: str) -> dict[str, Any]:
    sections = extract_sections(html)
    normalized = {
        section_id: re.sub(r"\s+", " ", html_module.unescape(data["text"])).strip()
        for section_id, data in sections.items()
    }
    findings: list[dict[str, Any]] = []
    checked = 0
    for section_id, phrases in POLICY_CHECKS.items():
        text = normalized.get(section_id, "")
        if not text:
            findings.append({"section": section_id, "missing": ["<section absent>"]})
            continue
        missing = [phrase for phrase in phrases if phrase.lower() not in text.lower()]
        checked += len(phrases)
        if missing:
            findings.append({"section": section_id, "missing": missing})

    leaks: list[dict[str, Any]] = []
    for section_id, text in normalized.items():
        if section_id in LEAK_EXEMPT:
            continue
        for pattern in LEAK_PATTERNS:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                leaks.append({"section": section_id, "pattern": pattern, "match": match.group(0)})

    return {
        "result": "FAIL" if findings or leaks else "PASS",
        "phrasesChecked": checked,
        "sectionsChecked": len(POLICY_CHECKS),
        "missing": findings,
        "subjectLeaks": leaks,
        "sectionsRendered": len(sections),
    }


def command_self_test() -> int:
    sample = (
        '<div data-hn-section="class-motto"><p>Class 4A: Level Up Together. '
        "Think sharp. Choose well. Work hard. Have each other's back.</p></div>"
    )
    report = check(sample)
    assert not any(item["section"] == "class-motto" for item in report["missing"]), report
    leak = check('<div data-hn-section="important-dates"><p>Lesson 42 and Saxon Math</p></div>')
    assert leak["result"] == "FAIL", leak
    print("PASS homeroom content-integrity self-test")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="homeroom-content-integrity", description=__doc__)
    parser.add_argument("--html")
    parser.add_argument("--json")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return command_self_test()
    if not args.html:
        parser.error("--html is required")
    report = check(Path(args.html).read_text(encoding="utf-8"))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{report['result']} content-integrity")
    print(f"  phrases={report['phrasesChecked']} sections={report['sectionsChecked']} leaks={len(report['subjectLeaks'])}")
    for item in report["missing"]:
        print(f"  ! missing in {item['section']}: {item['missing']}")
    for item in report["subjectLeaks"]:
        print(f"  ! leak in {item['section']}: {item['match']}")
    if args.json:
        print(args.json)
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
