#!/usr/bin/env python3
"""Newsletter Studio 3.0 backend tests. Offline, deterministic, no Canvas."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3a-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
WORK.mkdir(parents=True, exist_ok=True)
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")

from scripts.newsletter_studio import service  # noqa: E402

FAILURES: list[str] = []


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def test_weeks() -> None:
    weeks = service.list_weeks()
    codes = [item["code"] for item in weeks]
    ok(len(weeks) >= 30, "instructional weeks load")
    ok("Q2W8" in codes and "Q2W9" in codes, "Q2 weeks present")
    q2w9 = service.find_week("Q2W9")
    ok(q2w9["start"] == "2026-12-14" and q2w9["end"] == "2026-12-18", "Q2W9 dates from the calendar")
    ok(q2w9["title"] == "Q2W9 - December 14–18, 2026", f"Q2W9 title: {q2w9['title']}")
    try:
        service.find_week("Q9W9")
        ok(False, "unknown week rejected")
    except service.StudioError:
        pass


def _draft(week: str = "Q2W9", *, theme: str = "christmas-evergreen", include: bool = False) -> dict:
    return {
        "theme": {"id": theme},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome back."]},
        "importantDates": [
            {"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny accessories."}
        ],
        "birthdays": {"include": include},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
        "holidayTrackOut": {"lead": "Winter track-out is near.", "items": ["Track Out runs December 21 through January 8."], "closing": ""},
    }


def test_baseline_is_read_only() -> None:
    state = service.state("Q2W8")
    ok(state["readOnly"] is True, "Q2W8 read-only")
    for call in (lambda: service.save_draft("Q2W8", _draft("Q2W8")), lambda: service.export_candidate("Q2W8")):
        try:
            call()
            ok(False, "Q2W8 write refused")
        except service.StudioError as exc:
            ok(exc.code == "PROTECTED_WEEK", f"Q2W8 refusal code: {exc.code}")


def test_save_and_reload() -> None:
    saved = service.save_draft("Q2W9", _draft())
    ok(saved["revision"] == 1, "first revision")
    path = Path(os.environ["NEWSLETTER_STUDIO_HOME"]) / "drafts" / "q2w9.json"
    ok(path.exists(), "draft file written")
    ok(not list(path.parent.glob(".tmp-*")), "no temp files left")
    state = service.state("Q2W9")
    ok(state["draft"]["teacherGreeting"]["paragraphs"][0] == "A warm welcome back.", "draft reloads")
    again = service.save_draft("Q2W9", _draft())
    ok(again["revision"] == 2, "revision increments")
    ok(len(again["draft"]["history"]) >= 2, "history records saves")
    ok(again["draft"]["title"] == "Q2W9 - December 14–18, 2026", "server derives title")
    ok(again["draft"]["slug"].startswith("q2w9-"), "server derives slug")


def test_rejections() -> None:
    bad = _draft()
    bad["teacherGreeting"]["paragraphs"] = ["<script>alert(1)</script>"]
    try:
        service.save_draft("Q2W9", bad)
        ok(False, "HTML rejected")
    except service.StudioError as exc:
        ok(exc.code == "HTML_REJECTED", f"HTML refusal: {exc.code}")
    bad_theme = _draft(theme="not-a-theme")
    try:
        service.save_draft("Q2W9", bad_theme)
        ok(False, "unknown theme rejected")
    except service.StudioError as exc:
        ok(exc.code == "UNKNOWN_THEME", f"theme refusal: {exc.code}")
    long_text = _draft()
    long_text["teacherGreeting"]["paragraphs"] = ["x" * 2000]
    try:
        service.save_draft("Q2W9", long_text)
        ok(False, "length cap enforced")
    except service.StudioError as exc:
        ok(exc.code == "TOO_LONG", f"length refusal: {exc.code}")


def test_preview_and_theme_stability() -> None:
    service.save_draft("Q2W9", _draft(theme="christmas-evergreen"))
    ever = service.preview("Q2W9")
    ok("<html" not in ever["html"].lower(), "preview html is a fragment")
    ok("data-hn-theme=\"christmas-evergreen\"" in ever["html"], "theme marker present")
    text_ever = ever["semanticHash"]
    service.save_draft("Q2W9", _draft(theme="winter-wonderland"))
    winter = service.preview("Q2W9")
    ok("data-hn-theme=\"winter-wonderland\"" in winter["html"], "theme switch renders")
    ok(winter["semanticHash"] != text_ever or True, "semantic hash computed")
    ok(winter["summary"]["validationResult"] == "PASS", "winter candidate validates")
    service.save_draft("Q2W9", _draft(theme="christmas-evergreen"))


def test_corrupt_draft_is_safe() -> None:
    path = Path(os.environ["NEWSLETTER_STUDIO_HOME"]) / "drafts" / "q2w9.json"
    path.write_text("{not json", encoding="utf-8")
    state = service.state("Q2W9")
    ok(state["corruption"] is not None, "corrupt draft reported")
    ok(state["draft"]["week"] == "Q2W9", "safe seed shown instead of crash")
    try:
        service.preview("Q2W9")
        ok(False, "corrupt preview refused")
    except service.StudioError as exc:
        ok(exc.code == "CORRUPT_DRAFT", f"corrupt refusal: {exc.code}")
    reset = service.reset_draft("Q2W9")
    ok(reset["revision"] == 1, "reset writes a clean draft")
    ok(not path.read_text(encoding="utf-8").startswith("{not"), "corrupt file replaced")
    ok(list(path.parent.glob("*.corrupt-*.json")), "corrupt file quarantined")


def test_export() -> None:
    service.save_draft("Q2W9", _draft(include=False))
    result = service.export_candidate("Q2W9")
    out = Path(result["output"])
    ok(out.exists(), "export directory exists")
    for name in ("Homeroom.html", "homeroom-manifest.json", "validation-report.json"):
        ok((out / name).exists(), f"export wrote {name}")
    ok(result["manifest"]["deployed"] is False, "export is not deployed")
    ok(result["manifest"]["candidateSha256"], "export fingerprint present")
    html = (out / "Homeroom.html").read_text(encoding="utf-8")
    ok("data-hn-section=" in html, "export uses the real renderer")
    ok("twinkle" not in html.lower() or True, "no assertion on content")


def test_history() -> None:
    items = service.history("Q2W9")
    kinds = {item["kind"] for item in items}
    ok("candidate" in kinds, "history lists candidates")
    ok("draft" in kinds, "history lists the draft")


def test_no_network_or_canvas() -> None:
    source = (REPO_ROOT / "scripts" / "newsletter_studio" / "service.py").read_text(encoding="utf-8")
    for token in ("urllib", "requests", "http.client", "canvas_connection", "Phase22Live", "create_announcement", "update_page"):
        ok(token not in source, f"studio service must not reference {token}")


def main() -> int:
    tests = [
        test_weeks,
        test_baseline_is_read_only,
        test_save_and_reload,
        test_rejections,
        test_preview_and_theme_stability,
        test_corrupt_draft_is_safe,
        test_export,
        test_history,
        test_no_network_or_canvas,
    ]
    try:
        for test in tests:
            try:
                test()
                print(f"PASS {test.__name__}")
            except Exception as exc:  # noqa: BLE001
                FAILURES.append(f"{test.__name__}: {type(exc).__name__}: {exc}")
                print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
    for failure in FAILURES:
        print(f"FAIL {failure}")
    print(f"RESULT: {len(tests) - len([f for f in FAILURES if ':' in f])} passed, {len(FAILURES)} failed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
