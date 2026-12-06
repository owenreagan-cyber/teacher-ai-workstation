"""Compact US Letter print presentation for the Homeroom newsletter (NS3-C).

The print edition embeds the exact canonical fragment. It does not re-render or
summarize content. A print stylesheet compacts spacing, removes decoration,
forces grayscale-friendly colours, and keeps section cards together. The
content-integrity fingerprint is therefore identical to the digital edition.
"""
from __future__ import annotations

import html as _html
from typing import Any

PRINT_CSS = """
@page { size: Letter; margin: 0.40in 0.42in 0.42in; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; color: #111; }
body { font-family: Arial, Helvetica, sans-serif; font-size: 9.5pt; line-height: 1.26; }
[data-hn-theme] {
  background: #fff !important;
  padding: 0 !important;
  max-width: none !important;
  color: #111 !important;
}
[data-hn-section] {
  break-inside: avoid;
  page-break-inside: avoid;
  background: #fff !important;
  color: #111 !important;
  border: 1px solid #b8b8b8 !important;
  border-left: 3px solid #555 !important;
  border-radius: 3px !important;
  padding: 6px 9px !important;
  margin: 0 0 6px !important;
}
[data-hn-section="hero-banner"] {
  background: #fff !important;
  border: 2px solid #333 !important;
  padding: 10px 12px !important;
}
[data-hn-section="teacher-greeting"] { border-left: 4px solid #333 !important; }
[data-hn-section="important-dates"] { background: #fafafa !important; }
[data-hn-section="building-strong-habits"],
[data-hn-section="behavior-tracker"],
[data-hn-section="water-bottles-drinks"],
[data-hn-section="carpool"],
[data-hn-section="attendance"],
[data-hn-section="holiday-track-out"],
[data-hn-section="canvas-communication"],
[data-hn-section="contact-guidance"],
[data-hn-section="teacher-note"] { background: #f7f7f7 !important; }
[data-hn-section="class-motto"],
[data-hn-section="family-quick-links"] {
  background: #fff !important;
  border: 2px solid #555 !important;
}
[data-hn-section="contact-guidance"] {
  break-after: avoid;
  page-break-after: avoid;
}
[data-hn-section="teacher-note"] {
  break-after: avoid;
  page-break-after: avoid;
}
[data-hn-print-footer] {
  break-inside: avoid !important;
  page-break-inside: avoid !important;
  padding: 6px 0 0 !important;
}
[data-hn-print-footer] p {
  margin: 2px 0 !important;
  font-size: 9pt !important;
}
[data-hn-section] h1 {
  font-size: 19pt !important;
  line-height: 1.08 !important;
  margin: 0 !important;
  color: #000 !important;
}
[data-hn-section] h2 {
  font-size: 11.8pt !important;
  line-height: 1.18 !important;
  margin: 0 0 4px !important;
  color: #000 !important;
}
[data-hn-section] h1 *, [data-hn-section] h2 * { font-size: inherit !important; }
[data-hn-section] p,
[data-hn-section] li,
[data-hn-section] span,
[data-hn-section] strong,
[data-hn-section] em,
[data-hn-section] a,
[data-hn-section] div {
  font-size: 9.2pt !important;
  line-height: 1.24 !important;
  color: #111 !important;
}
[data-hn-section] ul { margin: 1px 0 2px 15px !important; padding: 0 !important; }
[data-hn-section] li { margin: 0 0 1.5px !important; }
[data-hn-section] a {
  color: #111 !important;
  background: #fff !important;
  border: 1px solid #999 !important;
  text-decoration: underline !important;
}
[data-hn-section] div[style*="display:flex"],
[data-hn-section] div[style*="display: flex"] { gap: 5px !important; }
[data-hn-decoration] { display: none !important; }
[data-hn-section] > div[style*="font-size:26px"] { display: none !important; }
[data-hn-theme] > div:last-child,
[data-hn-theme] > div:last-child p,
[data-hn-theme] > div:last-child strong {
  color: #111 !important;
}
"""


def _esc(value: Any) -> str:
    return _html.escape(str(value), quote=True)


def render_print_document(fragment: str, *, title: str) -> str:
    """Local print wrapper around the canonical Canvas fragment."""
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{_esc(title)} — Print Edition</title>"
        f"<style>{PRINT_CSS}</style></head>"
        "<body><main aria-label=\"Compact family print edition\">"
        f"{fragment}</main></body></html>"
    )


def command_self_test() -> int:
    from scripts.homeroom_newsletter.content import build_model
    from scripts.homeroom_newsletter.render import render_html
    from scripts.canvas_llm_rollover.birthdays import Birthday

    plan = {
        "week": "Q2W9",
        "quarter": "Q2",
        "weekNumber": 9,
        "title": "Q2W9 - December 14–18, 2026",
        "slug": "q2w9-december-14-18-2026",
        "dates": {"start": "2026-12-14", "end": "2026-12-18", "display": "December 14–18, 2026"},
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome."]},
        "importantDates": [{"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "time": "6:00–7:00 PM"}],
        "birthdays": {"source": "private-roster", "include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
    }
    model = build_model(plan, roster=[])
    fragment = render_html(model)
    document = render_print_document(fragment, title="Q2W9")
    assert fragment in document
    assert "<style>" in document
    assert "data-hn-section" in document
    print("PASS newsletter studio print edition self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
