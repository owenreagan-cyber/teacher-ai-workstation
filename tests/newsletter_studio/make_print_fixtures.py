#!/usr/bin/env python3
"""Generate deterministic NS3-C print stress fixtures.

These are local QA fixtures, not published candidates. Birthday names are
synthetic. Output is written under the requested private directory.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.canvas_llm_rollover.birthdays import Birthday
from scripts.homeroom_newsletter.content import build_model
from scripts.homeroom_newsletter.render import render_html
from scripts.newsletter_studio.print_edition import render_print_document


def _base_plan() -> dict:
    return {
        "week": "Q2W9",
        "quarter": "Q2",
        "weekNumber": 9,
        "title": "Q2W9 - December 14–18, 2026",
        "slug": "q2w9-december-14-18-2026",
        "dates": {"start": "2026-12-14", "end": "2026-12-18", "display": "December 14–18, 2026"},
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {
            "salutation": "Hound Families,",
            "paragraphs": ["A warm welcome back to a full week of learning."],
        },
        "importantDates": [
            {"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny accessories."},
        ],
        "birthdays": {"source": "private-roster", "include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
        "holidayTrackOut": {"lead": "Winter track-out is near.", "items": ["Track Out runs December 21 through January 8."], "closing": ""},
    }


def _dense_plan() -> dict:
    plan = _base_plan()
    plan["teacherGreeting"]["paragraphs"] = [
        "We have one more full week together before winter track-out, and it is going to be a good one. " * 3,
        "Students have been working hard and making positive choices. " * 4,
        "Please review the dates and reminders below, and thank you for your continued support. " * 3,
    ]
    plan["importantDates"] = [
        {"dateLabel": "MONDAY, DECEMBER 14", "event": "Weekend Review", "note": "Bring completed reading log.", "highlight": True},
        {"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny or light-up accessories.", "time": "All day"},
        {"dateLabel": "WEDNESDAY, DECEMBER 16", "event": "Winter Wonderland Wednesday", "note": "Holiday hat or headband."},
        {"dateLabel": "THURSDAY, DECEMBER 17", "event": "Tinsel Toes Thursday", "note": "Holiday socks."},
        {"dateLabel": "FRIDAY, DECEMBER 18", "event": "Festive Friday", "note": "Holiday shirt with uniform bottoms.", "highlight": True},
        {"dateLabel": "DECEMBER 21 – JANUARY 8", "event": "Track Out", "note": "No school. Enjoy the break.", "wide": True},
        {"dateLabel": "DECEMBER 22", "event": "Report Cards", "note": "Watch for the report card message.", "time": "Afternoon"},
        {"dateLabel": "JANUARY 11", "event": "Track In", "note": "First day back."},
        {"dateLabel": "JANUARY 18", "event": "Martin Luther King Jr. Day", "note": "No school."},
        {"dateLabel": "FEBRUARY 2", "event": "Spring Club Registration", "note": "Details coming soon."},
        {"dateLabel": "FEBRUARY 12", "event": "Valentine Exchange", "note": "Cards only; no candy."},
        {"dateLabel": "MARCH 12", "event": "End of Quarter 3", "note": "Early dismissal."},
        {"dateLabel": "APRIL 5", "event": "Track In", "note": "First day of Quarter 4."},
        {"dateLabel": "MAY 31", "event": "Memorial Day", "note": "No school."},
    ]
    plan["holidayTrackOut"] = {
        "lead": "Winter track-out follows this week. Here is what families can plan for:",
        "items": [
            "Track Out runs December 21 through January 8.",
            "Report Cards go home on December 22.",
            "Watch Canvas and school messages for confirmed changes.",
            "Reading at home remains the most valuable habit during the break.",
            "School offices may have adjusted hours; confirm before visiting.",
        ],
        "closing": "I hope every family enjoys a restful and safe break together.",
    }
    return plan


def _model(plan: dict, roster: list[Birthday] | None = None):
    return build_model(plan, roster=roster or [])


def generate(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    fixtures = {}
    # Short weekly content; permanent content remains complete.
    short_plan = _base_plan()
    short_plan["teacherGreeting"]["paragraphs"] = ["Welcome back."]
    short_plan["teacherNote"]["paragraphs"] = ["Thank you."]
    short = render_html(_model(short_plan))
    (out / "short.html").write_text(render_print_document(short, title="Short stress fixture"), encoding="utf-8")
    fixtures["short"] = {"path": str(out / "short.html"), "description": "short weekly content"}

    typical_plan = _dense_plan()
    typical_plan["importantDates"] = _base_plan()["importantDates"]
    typical_plan["teacherGreeting"] = _base_plan()["teacherGreeting"]
    typical_plan["teacherNote"] = _base_plan()["teacherNote"]
    typical_plan["holidayTrackOut"] = _base_plan()["holidayTrackOut"]
    typical = render_html(_model(typical_plan))
    (out / "typical.html").write_text(render_print_document(typical, title="Typical stress fixture"), encoding="utf-8")
    fixtures["typical"] = {"path": str(out / "typical.html"), "description": "typical weekly content"}

    dense_plan = _dense_plan()
    dense = render_html(_model(dense_plan))
    (out / "dense.html").write_text(render_print_document(dense, title="Dense stress fixture"), encoding="utf-8")
    fixtures["dense"] = {"path": str(out / "dense.html"), "description": "dense dates and long teacher copy"}

    birthday_plan = _dense_plan()
    birthday_plan["birthdays"] = {"source": "private-roster", "include": True}
    roster = [Birthday(f"Synthetic Student {letter}", 12, day) for letter, day in zip("ABCDEFGH", range(14, 19))]
    birthdays = render_html(_model(birthday_plan, roster))
    (out / "birthdays.html").write_text(render_print_document(birthdays, title="Birthday stress fixture"), encoding="utf-8")
    fixtures["birthdays"] = {"path": str(out / "birthdays.html"), "description": "synthetic birthdays"}

    long_plan = _dense_plan()
    long_model = _model(long_plan)
    long_model["behaviorTracker"]["body"] = (
        "This synthetic stress fixture intentionally lengthens the behavior policy "
        "to prove the print edition keeps the complete policy without clipping. "
    ) * 4
    long_model["behaviorTracker"]["rules"] = [
        "Synthetic policy detail line that remains readable and complete in print. " * 3
        for _ in range(10)
    ]
    long_policy = render_html(long_model)
    (out / "long-policy.html").write_text(render_print_document(long_policy, title="Long policy stress fixture"), encoding="utf-8")
    fixtures["long-policy"] = {"path": str(out / "long-policy.html"), "description": "long policy-card stress"}

    many_plan = _dense_plan()
    many = render_html(_model(many_plan))
    (out / "many-dates.html").write_text(render_print_document(many, title="Many dates stress fixture"), encoding="utf-8")
    fixtures["many-dates"] = {"path": str(out / "many-dates.html"), "description": "fourteen important dates"}

    (out / "manifest.json").write_text(json.dumps(fixtures, indent=2) + "\n", encoding="utf-8")
    return fixtures


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else REPO_ROOT / ".local" / "tmp" / "ns3c-print-fixtures")
    result = generate(out)
    print(json.dumps(result, indent=2))
