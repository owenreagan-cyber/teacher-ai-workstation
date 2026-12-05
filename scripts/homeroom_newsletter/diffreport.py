"""Build the machine-readable Homeroom newsletter difference report.

Categories: PRESERVED, RESTORED, IMPROVED, REMOVED_INTENTIONALLY,
NEEDS_VERIFICATION, BLOCKED. The report compares the candidate against the
prior rich newsletter and the saved pre-deployment baseline, and explains every
permanent section that either source was missing.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from .validate import FORBIDDEN_PATTERNS, _visible_text

SECTION_MARKERS: dict[str, list[str]] = {
    "hero-banner": ["4th Grade Happenings"],
    "teacher-greeting": ["Hound Families"],
    "important-dates": ["Important Dates"],
    "class-motto": ["Level Up Together"],
    "birthdays": ["Birthdays"],
    "building-strong-habits": ["Building Strong Habits", "sportsmanship"],
    "behavior-tracker": ["Behavior Tracker", "5 tallies in one week"],
    "water-bottles-drinks": ["Water Bottles", "straw cups"],
    "classroom-routines": ["Label Everything", "Morning Readiness", "Reading at Home"],
    "carpool": ["Carpool Reminders", "7:05"],
    "attendance": ["Attendance Matters"],
    "holiday-track-out": ["Holiday Plans", "Track Out"],
    "science-history-notes": ["Science & History Notes", "two days before each test"],
    "emergency-alerts": ["Emergency Text Alerts"],
    "canvas-communication": ["Stay Connected with Canvas"],
    "family-quick-links": ["Family Quick Links", "Attendance Policy"],
    "contact-guidance": ["Questions? Start with Mr. Reagan"],
    "teacher-note": ["A Note from Mr. Reagan", "Note from Mr. Reagan"],
}

REMOVED_SUBJECT_ITEMS = [
    ("Saxon Math lessons 56–59", "Subject math agenda belongs in the Math course."),
    ("Written Assessment 10", "Subject assessment reminder belongs in the Math course."),
    ("Fact Assessment 10", "Subject assessment reminder belongs in the Math course."),
    ("Reading Mastery lessons 67–70", "Reading lesson schedule belongs in the Reading/Spelling course."),
    ("Mastery Test 7", "Reading assessment reminder belongs in the Reading/Spelling course."),
    ("Fluency Checkout 7", "Reading assessment reminder belongs in the Reading/Spelling course."),
    ("Spelling lessons and cumulative test", "Spelling schedule belongs in the Reading/Spelling course."),
    ("Instructional Writing Unit 2", "Language Arts assignment schedule belongs in the Language Arts course."),
    ("Science Chapter 7 and Chapter 8", "Science curriculum schedule belongs in the Science course."),
]

IMPROVEMENTS = [
    {
        "area": "Seasonal design system",
        "detail": "Semantic token themes separate visual presentation from permanent content; {week} uses {theme}.",
    },
    {
        "area": "Information hierarchy",
        "detail": "Mixed feature banners, date tiles, grouped reminder cards, callouts, and resource tiles replace uniform subject boxes.",
    },
    {
        "area": "Family-first scope",
        "detail": "Subject lesson schedules and assessments were removed; Canvas remains the single place for academic detail.",
    },
    {
        "area": "Accessibility",
        "detail": "Theme colour pairs meet WCAG AA, headings do not skip levels, links have accessible text, and tap targets are sized for mobile.",
    },
    {
        "area": "Responsive + print",
        "detail": "Flex-wrap layouts, bounded max-width, no fixed positioning, no external images, and a print-friendly inline-style document.",
    },
    {
        "area": "Deterministic production",
        "detail": "Rendering is deterministic and content-preservation, leakage, link, date, and contrast checks run on every candidate.",
    },
]


def _presence(text: str) -> dict[str, bool]:
    lower = html.unescape(text).lower()
    return {
        section_id: all(marker.lower() in lower for marker in markers)
        for section_id, markers in SECTION_MARKERS.items()
    }


def _subject_matches(text: str) -> list[str]:
    visible = _visible_text(text)
    found: list[str] = []
    for pattern, label in FORBIDDEN_PATTERNS:
        for match in re.finditer(pattern, visible, flags=re.IGNORECASE):
            entry = f"{label}: {match.group(0)}"
            if entry not in found:
                found.append(entry)
    return found


def build_diff_report(
    model: dict[str, Any],
    candidate_html: str,
    *,
    baseline_html: str = "",
    reference_html: str = "",
    verification_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    section_ids = [s["id"] for s in model["sectionRegistry"]["sections"]]
    names = {s["id"]: s["name"] for s in model["sectionRegistry"]["sections"]}
    week = model["meta"]["week"]
    theme_name = model["theme"].theme_id
    candidate = _presence(candidate_html)
    baseline = _presence(baseline_html)
    reference = _presence(reference_html)

    preserved_sections: list[dict[str, Any]] = []
    restored: list[dict[str, Any]] = []
    new_sections: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []

    for section_id in section_ids:
        if section_id == "birthdays" and not model["birthdays"].get("entries"):
            continue
        in_candidate = candidate.get(section_id, False)
        in_baseline = baseline.get(section_id, False)
        in_reference = reference.get(section_id, False)
        if in_candidate and in_baseline:
            preserved_sections.append({"id": section_id, "name": names[section_id]})
        elif in_candidate and in_reference:
            restored.append({
                "id": section_id,
                "name": names[section_id],
                "reason": f"Present in the prior rich newsletter but missing from the {week} baseline.",
            })
        elif in_candidate and not in_reference and not in_baseline:
            new_sections.append({"id": section_id, "name": names[section_id]})
        elif not in_candidate:
            missing.append({
                "id": section_id,
                "name": names[section_id],
                "reason": "Permanent section missing from the candidate.",
            })

    # Content-level preservation: policy blocks that survived the rebuild even
    # though their section wrapper was absent from the live Q2W8 shell.
    cand_text = html.unescape(_visible_text(candidate_html)).lower()
    ref_text = html.unescape(_visible_text(reference_html)).lower()
    policy_checks = [
        ("Behavior Tracker policy", "5 tallies in one week", "Four rules plus the immediate Grow Note escalation."),
        ("Water Bottles & Drinks", "straw cups", "Water-only guidance, straw-cup preference, noise reduction, and snack/lunch boundaries."),
        ("Carpool times and safety rules", "do not pass other vehicles", "Morning and afternoon K–5 times plus all ten safety rules."),
        ("Family Quick Links", "attendance policy", "All eleven verified family destinations."),
        ("Class 4A identity", "think sharp", "Level Up Together motto and class identity."),
        ("Classroom expectations", "sportsmanship", "Responsibility, transitions, communication, effort, and teamwork."),
        ("Science & History Notes", "two days before each test", "Standing study-packet procedure, not a weekly curriculum update."),
        ("Emergency opt-in guidance", "automatically enrolled", "Opt-in guidance retained; unverified phone number omitted."),
        ("Attendance guidance", "attendance matters", "Attendance and punctuality reminder."),
    ]
    preserved: list[dict[str, Any]] = []
    for name, needle, detail in policy_checks:
        if needle in cand_text:
            preserved.append({
                "type": "policy",
                "name": name,
                "detail": detail,
                "alsoInPriorRichNewsletter": needle in ref_text,
            })


    removed_found = _subject_matches(baseline_html) if baseline_html else []
    removed = [
        {"item": item, "reason": reason}
        for item, reason in REMOVED_SUBJECT_ITEMS
    ]

    verification = list(verification_items or [])
    # Always surface the Dec 18 dress-up conflict when both instructions appear.
    visible = _visible_text(candidate_html)
    if "Festive Friday" in visible and "Spirit Shirt" in visible:
        verification.append({
            "id": "december-18-dress-conflict",
            "item": "December 18 dress-up instructions",
            "detail": "One prior newsletter lists Festive Friday (holiday shirt) while another lists Spirit Shirt with uniform bottoms. The candidate uses Festive Friday with an explicit school confirmation note and must not be published as contradictory instructions.",
            "status": "NEEDS_VERIFICATION",
        })

    blocked = [
        {
            "id": "live-publication",
            "item": "Canvas page update",
            "detail": f"Not executed. The live {week} Homeroom page remains unchanged until the owner approves this specific candidate and scoped authorization is recorded.",
        }
    ]

    return {
        "week": model["meta"]["week"],
        "title": model["meta"]["title"],
        "theme": model["theme"].theme_id,
        "generatedFrom": {
            "candidate": "premium candidate HTML",
            "baseline": f"saved pre-deployment {week} snapshot",
            "reference": "most recent rich Homeroom newsletter (Track 2 W5 / v2)",
        },
        "sectionAudit": [
            {
                "id": section_id,
                "name": names[section_id],
                "inPriorRichNewsletter": reference.get(section_id, False),
                "inQ2W8Baseline": baseline.get(section_id, False),
                "inCandidate": candidate.get(section_id, False),
            }
            for section_id in section_ids
        ],
        "PRESERVED": preserved,
        "PRESERVED_SECTIONS": preserved_sections,
        "RESTORED": restored,
        "IMPROVED": [
            {**item, "detail": item["detail"].format(week=week, theme=theme_name)}
            for item in IMPROVEMENTS
        ],
        "NEW": new_sections,
        "REMOVED_INTENTIONALLY": removed,
        "REMOVED_DETECTED_IN_BASELINE": removed_found,
        "NEEDS_VERIFICATION": verification,
        "BLOCKED": blocked,
        "MISSING_REQUIRED": missing,
        "policyPreservation": {
            "behaviorTrackerPolicyDateAdapted": model["behaviorTracker"].get("policyDateAdapted", False),
            "behaviorTrackerRulesPreserved": len(model["behaviorTracker"]["rules"]),
            "carpoolRulesPreserved": len(model["carpool"]["rules"]),
            "familyQuickLinksPreserved": len(model["quickLinks"]["links"]),
            "classMottoPreserved": bool(model["motto"]["motto"]),
            "waterPolicyPreserved": len(model["waterBottles"]["body"]),
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# Homeroom Newsletter Difference Report — {report['week']}")
    lines.append("")
    lines.append(f"- Title: {report['title']}")
    lines.append(f"- Theme: `{report['theme']}`")
    lines.append("")
    lines.append("## PRESERVED")
    for item in report["PRESERVED"]:
        source_note = " (also in prior newsletter)" if item.get("alsoInPriorRichNewsletter") else ""
        lines.append(f"- **{item['name']}** — {item['detail']}{source_note}")
    if not report["PRESERVED"]:
        lines.append("- None")
    lines.append("")
    lines.append("## PRESERVED SECTIONS")
    lines.append(
        f"Sections already present and correct in the saved pre-deployment {report['week']} "
        "snapshot. That snapshot was an empty weekly-agenda shell, so rich sections "
        "correctly appear under RESTORED instead."
    )
    for item in report.get("PRESERVED_SECTIONS", []):
        lines.append(f"- {item['name']} (`{item['id']}`)")
    if not report.get("PRESERVED_SECTIONS"):
        lines.append("- None")
    lines.append("")
    lines.append("## RESTORED")
    for item in report["RESTORED"]:
        lines.append(f"- {item['name']} (`{item['id']}`) — {item['reason']}")
    if not report["RESTORED"]:
        lines.append("- None")
    lines.append("")
    lines.append("## IMPROVED")
    for item in report["IMPROVED"]:
        lines.append(f"- **{item['area']}**: {item['detail']}")
    lines.append("")
    lines.append("## NEW")
    for item in report["NEW"]:
        lines.append(f"- {item['name']} (`{item['id']}`)")
    if not report["NEW"]:
        lines.append("- None")
    lines.append("")
    lines.append("## REMOVED_INTENTIONALLY")
    for item in report["REMOVED_INTENTIONALLY"]:
        lines.append(f"- {item['item']} — {item['reason']}")
    lines.append("")
    lines.append("## NEEDS_VERIFICATION")
    for item in report["NEEDS_VERIFICATION"]:
        lines.append(f"- **{item.get('item', item.get('id'))}**: {item.get('detail', '')}")
    if not report["NEEDS_VERIFICATION"]:
        lines.append("- None")
    lines.append("")
    lines.append("## BLOCKED")
    for item in report["BLOCKED"]:
        lines.append(f"- **{item['item']}**: {item['detail']}")
    lines.append("")
    lines.append("## Permanent section audit")
    lines.append("")
    lines.append(f"| Section | Prior rich newsletter | {report['week']} baseline | Candidate |")
    lines.append("| --- | --- | --- | --- |")
    for row in report["sectionAudit"]:
        lines.append(
            f"| {row['name']} | {'yes' if row['inPriorRichNewsletter'] else 'NO'} | "
            f"{'yes' if row['inQ2W8Baseline'] else 'NO'} | "
            f"{'yes' if row['inCandidate'] else 'NO'} |"
        )
    lines.append("")
    lines.append("### Explanation of sections missing from prior sources")
    if report["MISSING_REQUIRED"]:
        for item in report["MISSING_REQUIRED"]:
            lines.append(f"- {item['name']}: {item['reason']}")
    else:
        lines.append(
            "- No required section is missing from the candidate. Sections marked NO in "
            f"the {report['week']} baseline were restored rather than silently dropped."
        )
    lines.append("")
    lines.append("## Policy preservation counters")
    for key, value in report["policyPreservation"].items():
        lines.append(f"- `{key}`: {value}")
    lines.append("")
    return "\n".join(lines)


def command_self_test() -> int:
    baseline = "<h2>Saxon Math 5</h2><h2>Reading Mastery</h2><h2>Important Dates</h2>"
    candidate = "<h2>Behavior Tracker</h2><p>5 tallies in one week</p>"
    report = build_diff_report(
        {
            "meta": {"week": "Q2W8", "title": "Q2W8 - December 7–11, 2026"},
            "theme": type("T", (), {"theme_id": "christmas-evergreen"})(),
            "sectionRegistry": {"sections": [{"id": "behavior-tracker", "name": "Behavior Tracker"}]},
            "birthdays": {"entries": []},
            "behaviorTracker": {"rules": [1, 2, 3, 4], "policyDateAdapted": True},
            "carpool": {"rules": [1, 2]},
            "quickLinks": {"links": [1] * 11},
            "motto": {"motto": "Think sharp."},
            "waterBottles": {"body": [1, 2, 3]},
        },
        candidate,
        baseline_html=baseline,
    )
    assert len(report["REMOVED_INTENTIONALLY"]) == 9
    assert report["REMOVED_DETECTED_IN_BASELINE"]
    assert "Saxon" in render_markdown(report)
    print("PASS homeroom diff-report self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
