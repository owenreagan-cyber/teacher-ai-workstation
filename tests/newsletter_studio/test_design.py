#!/usr/bin/env python3
"""Newsletter Studio 3.0 NS3-B backend tests.

Covers layout presets, the custom theme store, design persistence, preview
isolation, contrast protection, content fingerprints, and Q2W8 immutability.
Offline and deterministic; no Canvas transport.
"""
from __future__ import annotations

import hashlib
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
WORK = Path(tempfile.mkdtemp(prefix="ns3b-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
WORK.mkdir(parents=True, exist_ok=True)

from scripts.newsletter_studio import service  # noqa: E402

FAILURES: list[str] = []
LAYOUTS = ("classic-editorial", "festive-magazine", "modern-classroom", "elegant-minimal")
SEASONAL = (
    "christmas-evergreen", "winter-wonderland", "valentines", "spring",
    "autumn", "thanksgiving", "end-of-year",
)


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def draft(*, theme: str = "christmas-evergreen", layout: str = "classic-editorial", design: dict | None = None) -> dict:
    return {
        "theme": {"id": theme},
        "layout": layout,
        "design": design or {},
        "teacherGreeting": {
            "salutation": "Hound Families,",
            "paragraphs": ["A warm welcome back to a full week of learning."],
        },
        "importantDates": [
            {"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "Shiny accessories."},
            {"dateLabel": "FRIDAY, DECEMBER 18", "event": "Festive Friday", "note": "Holiday shirt.", "highlight": True},
        ],
        "birthdays": {"include": False},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
        "holidayTrackOut": {
            "lead": "Winter track-out is near.",
            "items": ["Track Out runs December 21 through January 8."],
            "closing": "",
        },
    }


def test_layout_registry() -> None:
    state = service.state("Q2W9")
    ids = [item["id"] for item in state["layouts"]]
    ok(ids == list(LAYOUTS), f"four layout presets exposed: {ids}")
    ok(len(state["themes"]) >= 10, "built-in seasonal library remains available")
    ok(state["designOptions"]["defaultLayoutId"] == "classic-editorial", "default layout is classic editorial")
    for option in ("typography", "density", "background", "sectionAccent", "border", "divider", "ornament"):
        ok(option in state["designOptions"]["enums"], f"design option present: {option}")


def test_layouts_preserve_content() -> None:
    baseline_hash = None
    baseline_sections = None
    baseline_links = None
    for layout in LAYOUTS:
        service.save_draft("Q2W9", draft(layout=layout))
        result = service.preview("Q2W9")
        fingerprint = result["fingerprint"]
        ok(f'data-hn-layout="{layout}"' in result["html"], f"{layout} marker rendered")
        if baseline_hash is None:
            baseline_hash = fingerprint["contentHash"]
            baseline_sections = fingerprint["sections"]
            baseline_links = fingerprint["linkCount"]
        else:
            ok(fingerprint["contentHash"] == baseline_hash, f"{layout} preserves content hash")
            ok(fingerprint["sections"] == baseline_sections, f"{layout} preserves section identity and order")
            ok(fingerprint["linkCount"] == baseline_links, f"{layout} preserves family link count")
        ok("Think sharp" in result["html"], f"{layout} keeps the class motto")
        ok("Behavior Tracker" in result["html"], f"{layout} keeps the Behavior Tracker")
        ok("Water Bottles" in result["html"], f"{layout} keeps family policy sections")
        ok('data-hn-section="family-quick-links"' in result["html"], f"{layout} keeps quick links")


def test_seasonal_library_preserves_content() -> None:
    service.save_draft("Q2W9", draft())
    baseline = service.preview("Q2W9")["fingerprint"]["contentHash"]
    for theme in SEASONAL:
        service.save_draft("Q2W9", draft(theme=theme))
        result = service.preview("Q2W9")
        ok(f'data-hn-theme="{theme}"' in result["html"], f"{theme} renders")
        ok(result["fingerprint"]["contentHash"] == baseline, f"{theme} preserves content hash")
        ok(result["summary"]["validationResult"] in ("PASS", "WARN"), f"{theme} validates")


def test_design_persistence_and_preview_isolation() -> None:
    design = {
        "typography": "modern-sans",
        "density": "spacious",
        "sectionAccent": "top-rule",
        "divider": "double",
        "ornament": "minimal",
    }
    saved = service.save_draft("Q2W9", draft(layout="modern-classroom", design=design))
    ok(saved["revision"] >= 1, "design save increments revision")
    crisp = service.preview("Q2W9", draft(layout="modern-classroom", design={"background": "crisp"}))
    ok("background:#FFFFFF;background-color:#FFFFFF" in crisp["html"], "crisp background treatment reaches the page")
    state = service.state("Q2W9")
    ok(state["draft"]["layout"] == "modern-classroom", "layout persists")
    for key, value in design.items():
        ok(state["draft"]["design"].get(key) == value, f"design field persists: {key}")
    path = Path(os.environ["NEWSLETTER_STUDIO_HOME"]) / "drafts" / "q2w9.json"
    before = path.read_text(encoding="utf-8")
    temporary = draft(layout="festive-magazine")
    temporary["teacherGreeting"]["paragraphs"] = ["Temporary preview only."]
    preview = service.preview("Q2W9", temporary)
    ok('data-hn-layout="festive-magazine"' in preview["html"], "temporary layout previews")
    ok(path.read_text(encoding="utf-8") == before, "temporary preview never writes the draft")
    state = service.state("Q2W9")
    ok(state["draft"]["layout"] == "modern-classroom", "preview does not mutate the saved layout")


def test_palette_override_persists() -> None:
    override = {"theme": {"id": "classic-school", "overrides": {"background": "#FFF4E0"}}, "layout": "classic-editorial"}
    service.save_draft("Q2W9", {**draft(), **override})
    result = service.preview("Q2W9")
    ok("background:#FFF4E0" in result["html"], "semantic palette override reaches the renderer")
    ok(service.state("Q2W9")["draft"]["theme"]["overrides"]["background"] == "#FFF4E0", "palette override persists")
    # The custom base theme is the only theme id that may carry arbitrary tokens.
    bad = {**draft(), "theme": {"id": "classic-school", "overrides": {"primaryText": "<script>"}}}
    try:
        service.save_draft("Q2W9", bad)
        ok(False, "unsafe token value rejected")
    except service.StudioError as exc:
        ok(exc.code in ("BAD_COLOUR", "HTML_REJECTED", "BAD_THEME"), f"unsafe token refusal: {exc.code}")


def _custom_tokens(theme_id: str = "christmas-evergreen") -> dict:
    state = service.state("Q2W9")
    return next(item["tokens"] for item in state["themes"] if item["id"] == theme_id)


def test_every_design_control_affects_render() -> None:
    service.save_draft("Q2W9", draft(theme="classic-school", layout="classic-editorial", design={}))
    baseline = service.preview("Q2W9")["html"]
    controls = {
        "typography": "modern-sans",
        "headingScale": 1.2,
        "density": "spacious",
        "background": "crisp",
        "sectionAccent": "top-rule",
        "border": "defined",
        "divider": "double",
        "ornament": "festive",
        "dateLayout": "list",
        "quickLinks": "outline",
        "motto": "card",
        "footer": "split",
        "heroAlign": "left",
        "radius": "square",
        "headingTracking": "airy",
    }
    for key, value in controls.items():
        service.save_draft("Q2W9", draft(theme="classic-school", layout="classic-editorial", design={key: value}))
        result = service.preview("Q2W9")
        ok(result["html"] != baseline, f"design control changes the rendered newsletter: {key}")
        ok(service.state("Q2W9")["draft"]["design"].get(key) == value, f"design control persists: {key}")


def test_export_records_layout_and_design() -> None:
    service.save_draft("Q2W9", draft(layout="modern-classroom", design={"density": "compact", "sectionAccent": "top-rule"}))
    result = service.export_candidate("Q2W9")
    ok(result["manifest"]["layout"] == "modern-classroom", "export manifest records the layout preset")
    out = Path(result["output"])
    manifest = json.loads((out / "homeroom-manifest.json").read_text(encoding="utf-8"))
    ok(manifest["layout"]["id"] == "modern-classroom", "candidate manifest embeds the layout")
    ok(manifest["layout"]["design"]["density"] == "compact", "candidate manifest embeds the design overrides")
    theme_manifest = json.loads((out / "theme-manifest.json").read_text(encoding="utf-8"))
    ok(theme_manifest["layoutId"] == "modern-classroom", "theme manifest records the layout")
    ok(theme_manifest["design"]["sectionAccent"] == "top-rule", "theme manifest records design tokens")
    html = (out / "Homeroom.html").read_text(encoding="utf-8")
    ok('data-hn-layout="modern-classroom"' in html, "exported HTML carries the layout marker")
    ok(manifest["authorization"]["deploymentExecuted"] is False, "layout export is never a deployment")


def test_custom_theme_lifecycle() -> None:
    registry_file = REPO_ROOT / "config" / "curriculum" / "canvas" / "themes" / "homeroom-theme-registry-2026-2027.json"
    registry_before = hashlib.sha256(registry_file.read_bytes()).hexdigest()
    tokens = _custom_tokens()
    created = service.save_custom_theme({
        "action": "create",
        "label": "Room 4A Winter",
        "baseThemeId": "winter-wonderland",
        "tokens": tokens,
        "design": {"ornament": "minimal"},
    })
    record = created["theme"]
    ok(record["id"].startswith("custom-"), "custom theme gets a stable custom id")
    ok(created["customThemes"] and created["customThemes"][0]["id"] == record["id"], "custom theme is catalogued")
    ok(service.state("Q2W9")["customThemes"][0]["label"] == "Room 4A Winter", "custom theme persists")

    # Save a week with the custom theme; it becomes the approved custom base + overrides.
    service.save_draft("Q2W9", draft(theme=record["id"]))
    state = service.state("Q2W9")
    ok(state["draft"]["theme"]["id"] == "custom", "custom theme maps to the approved custom base")
    ok(state["draft"]["theme"]["customId"] == record["id"], "custom theme id is preserved in the plan")
    preview = service.preview("Q2W9")
    ok(preview["summary"]["validationResult"] in ("PASS", "WARN"), "custom theme renders a valid candidate")
    ok("Room 4A Winter" in json.dumps(state["customThemes"]), "custom theme label is queryable")

    # A weekly palette edit on a saved custom theme merges on top and never
    # mutates the stored custom palette.
    weekly = draft(theme=record["id"])
    weekly["theme"]["overrides"] = {"background": "#F0F4FA"}
    service.save_draft("Q2W9", weekly)
    weekly_preview = service.preview("Q2W9")
    ok("background:#F0F4FA" in weekly_preview["html"], "weekly custom-theme palette edit renders")
    ok(service.state("Q2W9")["draft"]["theme"]["overrides"]["background"] == "#F0F4FA",
       "weekly custom-theme palette edit persists in the plan")
    stored = next(item for item in service.list_themes()["customThemes"] if item["id"] == record["id"])
    ok(stored["tokens"]["background"] != "#F0F4FA", "saved custom theme palette is not mutated by a weekly edit")

    renamed = service.save_custom_theme({"action": "rename", "id": record["id"], "label": "Room 4A Frost"})
    ok(renamed["theme"]["label"] == "Room 4A Frost", "custom theme rename persists")
    duplicated = service.save_custom_theme({"action": "duplicate", "id": record["id"], "label": "Room 4A Frost Copy"})
    copy_id = duplicated["theme"]["id"]
    ok(copy_id != record["id"], "duplicate gets a new stable id")
    ok(len(duplicated["customThemes"]) == 2, "duplicate is catalogued")

    # Built-ins are protected.
    for action in ("update", "rename", "delete", "restore"):
        try:
            service.save_custom_theme({"action": action, "id": "christmas-evergreen", "label": "Hijack", "tokens": tokens})
            ok(False, f"built-in protected from {action}")
        except service.StudioError as exc:
            ok(exc.code == "BUILTIN_THEME", f"built-in refusal code for {action}: {exc.code}")

    reset = service.save_custom_theme({"action": "restore", "id": record["id"]})
    ok(reset["theme"]["revision"] >= 2, "restore defaults writes a new revision")
    service.save_custom_theme({"action": "delete", "id": copy_id})
    ok(len(service.list_themes()["customThemes"]) == 1, "custom theme delete persists")
    service.save_custom_theme({"action": "delete", "id": record["id"]})
    ok(service.list_themes()["customThemes"] == [], "custom theme store can return to defaults")
    store = Path(os.environ["NEWSLETTER_STUDIO_HOME"]) / "themes" / "custom-themes.json"
    ok(store.exists(), "theme store is written")
    ok(not list(store.parent.glob(".tmp-*")), "theme store leaves no temp files")
    registry_after = hashlib.sha256(registry_file.read_bytes()).hexdigest()
    ok(registry_after == registry_before, "custom theme operations never mutate the built-in registry")


def test_custom_theme_rejects_unsafe_or_inaccessible_values() -> None:
    tokens = _custom_tokens()
    try:
        service.save_custom_theme({
            "action": "create", "label": "Unsafe", "baseThemeId": "classic-school",
            "tokens": {**tokens, "background": "url(https://evil.example/x.png)"},
        })
        ok(False, "CSS URL token rejected")
    except service.StudioError as exc:
        ok(exc.code in ("BAD_COLOUR", "BAD_GRADIENT", "BAD_TOKENS"), f"CSS URL refusal: {exc.code}")
    try:
        service.save_custom_theme({
            "action": "create", "label": "<script>alert(1)</script>", "baseThemeId": "classic-school",
            "tokens": tokens,
        })
        ok(False, "HTML theme label rejected")
    except service.StudioError as exc:
        ok(exc.code == "HTML_REJECTED", f"theme label refusal: {exc.code}")
    bad = {**tokens, "primaryText": "#FFFFFF", "cardSurface": "#FFFFFF"}
    try:
        service.save_custom_theme({
            "action": "create", "label": "Low Contrast", "baseThemeId": "classic-school", "tokens": bad,
        })
        ok(False, "inaccessible custom palette rejected")
    except service.StudioError as exc:
        ok(exc.code == "CONTRAST_FAILED", f"contrast refusal: {exc.code}")
    try:
        service.save_draft("Q2W9", draft(design={"density": "enormous"}))
        ok(False, "invalid design enum rejected")
    except service.StudioError as exc:
        ok(exc.code == "BAD_DESIGN", f"design refusal: {exc.code}")
    try:
        service.save_draft("Q2W9", draft(layout="invented-layout"))
        ok(False, "invalid layout rejected")
    except service.StudioError as exc:
        ok(exc.code == "UNKNOWN_LAYOUT", f"layout refusal: {exc.code}")


def test_week_drafts_are_isolated() -> None:
    first = draft()
    first["teacherGreeting"]["paragraphs"] = ["Q2W9 isolated draft."]
    second = draft()
    second["teacherGreeting"]["paragraphs"] = ["Q3W1 isolated draft."]
    service.save_draft("Q2W9", first)
    service.save_draft("Q3W1", second)
    q2 = service.state("Q2W9")
    q3 = service.state("Q3W1")
    ok(q2["week"]["code"] == "Q2W9" and q3["week"]["code"] == "Q3W1", "week selection remains canonical")
    ok(q2["draft"]["teacherGreeting"]["paragraphs"][0] == "Q2W9 isolated draft.", "Q2W9 draft isolated")
    ok(q3["draft"]["teacherGreeting"]["paragraphs"][0] == "Q3W1 isolated draft.", "Q3W1 draft isolated")
    ok(q2["draft"]["revision"] >= 1 and q3["draft"]["revision"] >= 1, "each week keeps its own revision")
    q3_path = Path(os.environ["NEWSLETTER_STUDIO_HOME"]) / "drafts" / "q3w1.json"
    ok(q3_path.exists() and q3_path.name == "q3w1.json", "week drafts use stable filenames")


def test_baseline_and_candidate_immutability() -> None:
    baseline = Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]) / "q2w8" / "premium-candidate-gold" / "Homeroom.html"
    before = hashlib.sha256(baseline.read_bytes()).hexdigest() if baseline.exists() else None
    state = service.state("Q2W8")
    ok(state["readOnly"] is True, "Q2W8 remains read-only")
    for call in (
        lambda: service.save_draft("Q2W8", draft()),
        lambda: service.export_candidate("Q2W8"),
    ):
        try:
            call()
        except service.StudioError:
            pass
    service.preview("Q2W8")
    if before is not None:
        after = hashlib.sha256(baseline.read_bytes()).hexdigest()
        ok(after == before, "accepted Q2W8 GOLD candidate bytes are unchanged")


def test_no_canvas_or_network_in_design_modules() -> None:
    for name in ("service.py", "themes.py", "integrity.py"):
        source = (REPO_ROOT / "scripts" / "newsletter_studio" / name).read_text(encoding="utf-8")
        for token in ("urllib", "requests", "http.client", "canvas_connection", "Phase22Live", "create_announcement", "update_page"):
            ok(token not in source, f"{name} must not reference {token}")


def main() -> int:
    tests = [
        test_layout_registry,
        test_layouts_preserve_content,
        test_seasonal_library_preserves_content,
        test_design_persistence_and_preview_isolation,
        test_palette_override_persists,
        test_every_design_control_affects_render,
        test_export_records_layout_and_design,
        test_custom_theme_lifecycle,
        test_custom_theme_rejects_unsafe_or_inaccessible_values,
        test_week_drafts_are_isolated,
        test_baseline_and_candidate_immutability,
        test_no_canvas_or_network_in_design_modules,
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
