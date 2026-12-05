#!/usr/bin/env python3
"""Deterministic tests for the premium Homeroom newsletter system.

No network, no Canvas writes, no real student data. Synthetic birthdays only.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.canvas_llm_rollover.birthdays import Birthday
from scripts.homeroom_newsletter import content, diffreport, render, theme_engine, validate
from scripts.homeroom_newsletter import cli as cli_module
from scripts.homeroom_newsletter.cli import main as cli_main

EXAMPLE_PLAN = REPO_ROOT / "config" / "curriculum" / "canvas" / "examples" / "homeroom-weekly-plan-q2w9-example.json"
BASELINE_Q2W8 = REPO_ROOT / ".local" / "canvas" / "outbox" / "q2w8" / "generated" / "Homeroom.html"
REFERENCE = REPO_ROOT / ".local" / "canvas-llm" / "q2w6-build-preview" / "source" / "homeroom-q2w5-source.html"
CANONICAL = REPO_ROOT / "config" / "curriculum" / "canvas" / "homeroom-newsletter-content-2026-2027.json"

PLAN = {
    "status": "TEST",
    "week": "Q2W8",
    "quarter": "Q2",
    "weekNumber": 8,
    "title": "Q2W8 - December 7–11, 2026",
    "slug": "q2w8-december-7-11-2026",
    "dates": {"start": "2026-12-07", "end": "2026-12-11", "display": "December 7–11, 2026"},
    "theme": {"id": "christmas-evergreen"},
    "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome to our classroom family."]},
    "importantDates": [
        {"dateLabel": "THURSDAY, DECEMBER 10", "event": "Winter Performance", "time": "6:00–7:00 PM"},
        {"dateLabel": "DECEMBER 21 – JANUARY 8", "event": "Track Out", "wide": True},
    ],
    "birthdays": {"source": "private-roster"},
    "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation for our families."]},
}

ROSTER = [Birthday("Synthetic Student", 12, 12)]

checks = 0


def ok(condition: bool, message: str) -> None:
    global checks
    checks += 1
    if not condition:
        raise AssertionError(message)


def test_self_tests() -> None:
    for module in (theme_engine, content, render, validate, diffreport):
        module.command_self_test()


def test_theme_registry() -> None:
    registry = theme_engine.load_registry()
    required = {
        "christmas-evergreen", "winter-wonderland", "autumn", "halloween",
        "thanksgiving", "valentines", "spring", "end-of-year", "classic-school", "custom",
    }
    ok(required <= set(theme_engine.theme_ids(registry)), "all required themes exist")
    for theme_id in required:
        theme = theme_engine.resolve_theme(registry, month=12, override_id=theme_id)
        failures = [p for p in theme_engine.required_contrast_pairs(theme.tokens) if not p["passes"]]
        ok(not failures, f"{theme_id} contrast failures: {failures}")
    december = theme_engine.resolve_theme(registry, month=12)
    ok(december.theme_id == "christmas-evergreen", "December defaults to Evergreen & Gold")
    override = theme_engine.resolve_theme(registry, month=12, override_id="winter-wonderland")
    ok(override.theme_id == "winter-wonderland" and override.mode == "weekly-override",
       "weekly theme override wins over monthly default")


def test_example_plan() -> None:
    report = validate.validate_plan_file(EXAMPLE_PLAN)
    ok(report["result"] == "PASS", f"example plan failed: {report}")
    raw = EXAMPLE_PLAN.read_text(encoding="utf-8")
    ok('"entries"' not in raw, "example plan has no inline birthday entries")
    ok("Synthetic Student" not in raw, "example plan has no synthetic test name")


def test_candidate_passes() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model)
    report = validate.validate_candidate(html, model)
    ok(report["result"] == "PASS", f"candidate should pass: {report['issues']}")
    ok(report["sections"]["missing"] == [], "no missing required sections")
    ok(report["sections"]["duplicates"] == [], "no duplicate sections")
    ok(report["links"]["quickLinks"] == 11, "eleven quick links render")
    ok(report["counts"]["errors"] == 0, "no errors")


def test_section_classification_contract() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    registry = model["sectionRegistry"]
    taxonomy = set(registry.get("classificationTaxonomy") or {})
    ok(taxonomy == {"PERMANENT", "RECURRING", "TIME_SENSITIVE", "OPTIONAL_SEASONAL"},
       "the contract defines all four classifications")
    ok(all(s.get("classification") in taxonomy for s in registry["sections"]),
       "every registered section is classified")
    html = render.render_html(model)
    report = validate.validate_candidate(html, model)
    ok(report["sections"]["unclassified"] == [], "validator reports no unclassified sections")
    ok(report["sections"]["classificationCounts"]["PERMANENT"] >= 10,
       "the permanent contract is carried by at least ten sections")
    stripped = content.build_model(PLAN, roster=ROSTER)
    stripped["sectionRegistry"]["sections"][0].pop("classification", None)
    broken = validate.validate_candidate(render.render_html(stripped), stripped)
    failed = {c["code"] for c in broken["checks"] if c["status"] != "PASS"}
    ok("sections-classified" in failed, "an unclassified section fails validation")


def test_theme_independence() -> None:
    evergreen = content.build_model(PLAN, roster=ROSTER)
    frost_plan = json.loads(json.dumps(PLAN))
    frost_plan["theme"] = {"id": "winter-wonderland"}
    frost = content.build_model(frost_plan, roster=ROSTER)
    left = validate.extract_sections(render.render_html(evergreen))
    right = validate.extract_sections(render.render_html(frost))
    ok(set(left) == set(right), "same sections under both themes")
    for section_id in left:
        if section_id == "hero-banner":
            continue  # theme-specific decoration glyphs live here
        ok(left[section_id]["text"] == right[section_id]["text"],
           f"content changed with theme in {section_id}")
    ok(evergreen["theme"].theme_id != frost["theme"].theme_id, "themes differ")
    ok(validate.validate_candidate(render.render_html(frost), frost)["result"] == "PASS",
       "winter-wonderland candidate passes")


def test_plan_metadata_consistency() -> None:
    """Week, date display, title and slug must agree or the plan is refused."""
    model_plan = json.loads(json.dumps(PLAN))
    model_plan["dates"] = {"start": "2026-12-14", "end": "2026-12-18", "display": "December 14–18, 2026"}
    for field, value in (
        ("title", "Q2W8 - December 14–18, 2026"),
        ("slug", "q2w8-december-14-18-2026"),
    ):
        broken = json.loads(json.dumps(model_plan))
        broken["dates"] = json.loads(json.dumps(PLAN["dates"]))
        broken[field] = value
        try:
            content.build_model(broken, roster=ROSTER)
            ok(False, f"mismatched {field} must be refused")
        except content.ContentError:
            pass


def test_content_integrity_follows_plan_dates() -> None:
    """Date expectations come from the weekly plan, so any week can be checked."""
    from scripts.homeroom_newsletter import content_integrity
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model)
    report = content_integrity.check(html, PLAN)
    ok(report["result"] == "PASS", f"Q2W8 plan dates present: {report['missing']}")
    missing_date = html.replace("Track Out", "Dismissal")
    broken = content_integrity.check(missing_date, PLAN)
    ok(broken["result"] == "FAIL", "a dropped plan event fails integrity")
    ok(any(item["section"] == "important-dates" for item in broken["missing"]),
       "important-dates reported missing")
    example = json.loads(EXAMPLE_PLAN.read_text(encoding="utf-8"))
    example.pop("exampleOnly", None)
    example["status"] = "DRAFT"
    q2w9 = content.build_model(example, roster=ROSTER)
    q2w9_report = content_integrity.check(render.render_html(q2w9), example)
    ok(q2w9_report["result"] == "PASS", f"Q2W9 plan dates present: {q2w9_report['missing']}")


def test_policy_dilution_fails() -> None:
    """A required policy detail replaced by generic advice must fail integrity."""
    from scripts.homeroom_newsletter import content_integrity
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model)
    diluted = html.replace(
        "Tallies reset every week, giving students a fresh start each Monday.",
        "Tallies reset.",
    )
    ok(diluted != html, "dilution fixture changed the HTML")
    report = content_integrity.check(diluted)
    ok(report["result"] == "FAIL", "diluted policy detail must fail content integrity")
    ok(any(item["section"] == "behavior-tracker" for item in report["missing"]),
       "behavior tracker reported as incomplete")


def test_announcement_duplicate_guard() -> None:
    from scripts.homeroom_newsletter import release
    title = "Updated 4th Grade Happenings — December 7–11"
    ok(release.classify_announcement([], title) == release.CREATE, "no existing correction creates")
    ok(release.classify_announcement([title], title) == release.SKIP_EXISTING,
       "an existing correction is not reposted")
    ok(release.classify_announcement(
        [title, "Updated 4th Grade Happenings — Dec 7-11"], title) == release.BLOCK_DUPLICATES,
       "two equivalent corrections block a third")
    ok(release.classify_announcement(
        ["Class 4-A — Week of December 7–11"], title) == release.CREATE,
       "the weekly announcement is not a correction")


def test_print_cards_keep_together() -> None:
    html = render.render_html(content.build_model(PLAN, roster=ROSTER))
    sections = re.findall(r'<div data-hn-section="[^"]+"[^>]*>', html)
    ok(len(sections) == 18, "18 section wrappers render")
    missing = [item for item in sections if "break-inside:avoid" not in item]
    ok(not missing, f"every card keeps together when printed: {len(missing)} missing")


def test_hero_decoration_is_decorative() -> None:
    html = render.render_html(content.build_model(PLAN, roster=ROSTER))
    hero = html.split('data-hn-section="hero-banner"', 1)[1].split("</div>", 1)[0]
    ok('aria-hidden="true"' in hero, "hero motif glyphs are hidden from assistive tech")
    ok("4th Grade Happenings" in html, "hero title remains in the accessibility tree")


def test_determinism() -> None:
    first = render.render_html(content.build_model(PLAN, roster=ROSTER))
    second = render.render_html(content.build_model(PLAN, roster=ROSTER))
    ok(first == second, "rendering is byte-for-byte deterministic")


def test_quick_links_exact() -> None:
    canonical = json.loads(CANONICAL.read_text(encoding="utf-8"))
    expected = [(item["label"], item["url"]) for item in canonical["sections"]["familyQuickLinks"]["links"]]
    html = render.render_html(content.build_model(PLAN, roster=ROSTER))
    sections = validate.extract_sections(html)
    parser = validate._DocParser()
    parser.feed(sections["family-quick-links"]["html"])
    parser.close()
    actual = [(link["text"], link["href"]) for link in parser.links]
    ok(actual == expected, f"quick links changed: {actual}")


def test_leakage_fails() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model).replace("Water Bottles &amp; Drinks", "Saxon Math Lesson 56")
    report = validate.validate_candidate(html, model)
    ok(report["result"] == "FAIL", "subject leakage must fail")
    ok(any(issue["code"] == "no-subject-leakage" for issue in report["issues"]),
       "leakage issue is reported")


def test_adversarial_subject_exclusion() -> None:
    """Realistic subject content must fail; general Canvas guidance must not."""
    model = content.build_model(PLAN, roster=ROSTER)
    base = render.render_html(model)
    contaminated = [
        "Saxon Math Lesson 56 and Written Assessment 7 on Friday.",
        "Reading Mastery Lesson 62 plus Fluency Checkout 7.",
        "Spelling Test Friday: review this week's word list.",
        "Science Chapter 7 and Chapter 8 this week.",
        "Math homework: Lesson 54, problems 1-15, due Thursday.",
        "Language Arts: complete page 112 in the workbook.",
        "Fact Assessment 9 is scheduled for Wednesday.",
    ]
    for text in contaminated:
        html = base.replace("Attendance Matters", text)
        report = validate.validate_candidate(html, model)
        ok(report["result"] == "FAIL", f"leakage must fail: {text}")
        ok(any(issue["code"] == "no-subject-leakage" for issue in report["issues"]),
           f"leakage reported for: {text}")
    allowed = base.replace(
        "Canvas is the best place to keep up with what is happening in each class.",
        "Canvas subject pages contain weekly agendas, assignments, grades, test reminders, and resources.",
    )
    report = validate.validate_candidate(allowed, model)
    ok(report["result"] != "FAIL", f"general Canvas guidance must pass: {report['issues']}")


def test_missing_section_fails() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model)
    carpool = validate.extract_sections(html)["carpool"]["html"]
    report = validate.validate_candidate(html.replace(carpool, ""), model)
    ok(report["result"] == "FAIL", "missing permanent section must fail")
    ok("carpool" in report["sections"]["missing"], "carpool reported missing")


def test_html_safety_fails() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model) + "<script>alert(1)</script>"
    report = validate.validate_candidate(html, model)
    ok(report["result"] == "FAIL", "script tags must fail")
    ok(any(i["code"] == "no-javascript" for i in report["issues"]), "JavaScript issue reported")


def test_stale_month_fails() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model).replace("Attendance Matters", "Attendance Matters — November 3")
    report = validate.validate_candidate(html, model)
    ok(report["result"] == "FAIL", "stale month must fail")
    ok(any(i["code"] == "no-stale-months" for i in report["issues"]), "stale month reported")


def test_unknown_date_warns() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model).replace("Attendance Matters", "Attendance Matters — December 30")
    report = validate.validate_candidate(html, model)
    ok(report["result"] in ("FAIL", "WARN"), "unknown date is not silent")
    ok(any(i["code"] == "dates-corroborated" for i in report["issues"]), "unknown date reported")


def test_diff_report_removals() -> None:
    model = content.build_model(PLAN, roster=ROSTER)
    html = render.render_html(model)
    # CI has no private .local baseline. Fall back to a synthetic fixture that
    # carries the subject markers so the detector itself is always tested.
    synthetic_baseline = (
        "<div><h2>Saxon Math</h2><p>Reading Mastery Lesson 56</p>"
        "<p>Spelling Test on Friday</p><p>Science Chapter 7</p></div>"
    )
    baseline = BASELINE_Q2W8.read_text(encoding="utf-8") if BASELINE_Q2W8.exists() else synthetic_baseline
    reference = REFERENCE.read_text(encoding="utf-8") if REFERENCE.exists() else ""
    report = diffreport.build_diff_report(model, html, baseline_html=baseline, reference_html=reference)
    ok(report["MISSING_REQUIRED"] == [], "diff report has no missing required sections")
    ok(len(report["REMOVED_INTENTIONALLY"]) == 9, "nine subject blocks are removed")
    detected = " ".join(report["REMOVED_DETECTED_IN_BASELINE"])
    for needle in ("Saxon", "Reading Mastery", "Spelling", "Chapter"):
        ok(needle in detected, f"baseline subject leak detected: {needle}")
    if BASELINE_Q2W8.exists() and REFERENCE.exists():
        ok("RESTORED" in report and report["RESTORED"], "restored sections are listed")
    else:
        print("SKIP restored-sections assertion: private baseline/reference fixtures unavailable")
    ok(any(item["name"] == "Behavior Tracker policy" for item in report["PRESERVED"]),
       "behavior policy is listed as preserved")
    markdown = diffreport.render_markdown(report)
    for heading in ("PRESERVED", "RESTORED", "IMPROVED", "REMOVED_INTENTIONALLY",
                    "NEEDS_VERIFICATION", "BLOCKED"):
        ok(heading in markdown, f"diff markdown contains {heading}")


def test_cli_generate() -> None:
    work = REPO_ROOT / ".local" / "tmp" / "homeroom-premium-test"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        plan_path = work / "plan.json"
        plan_path.write_text(json.dumps(PLAN, indent=2), encoding="utf-8")
        out = work / "candidate"
        # The CLI joins birthdays from the private roster. Inject the synthetic
        # fixture so the test is portable (CI has no .local roster).
        original_build = cli_module.build_model
        cli_module.build_model = lambda plan: content.build_model(plan, roster=ROSTER)
        try:
            code = cli_main(["generate", "--plan", str(plan_path), "--out", str(out)])
        finally:
            cli_module.build_model = original_build
        ok(code == 0, "CLI generate returns 0")
        for name in ("Homeroom.html", "homeroom-manifest.json", "theme-manifest.json",
                     "difference-report.json", "difference-report.md", "content-checklist.md",
                     "publication-plan.md", "validation-report.json"):
            ok((out / name).exists(), f"CLI wrote {name}")
        manifest = json.loads((out / "homeroom-manifest.json").read_text(encoding="utf-8"))
        ok(manifest["status"] == "CANDIDATE_NOT_DEPLOYED", "candidate is not marked deployed")
        ok(manifest["authorization"]["deploymentExecuted"] is False, "no deployment executed")
        ok(manifest["authorization"]["historicalQ2W8AuthorizationReused"] is False,
           "historical authorization not reused")
        ok("admin" not in (out / "Homeroom.html").read_text(encoding="utf-8").lower(),
           "candidate HTML carries no admin URLs")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_record_qa_rejects_foreign_candidate() -> None:
    work = REPO_ROOT / ".local" / "tmp" / "homeroom-premium-qa-guard"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        plan_path = work / "plan.json"
        plan_path.write_text(json.dumps(PLAN, indent=2), encoding="utf-8")
        out = work / "candidate"
        original_build = cli_module.build_model
        cli_module.build_model = lambda plan: content.build_model(plan, roster=ROSTER)
        try:
            generated = cli_main(["generate", "--plan", str(plan_path), "--out", str(out)])
        finally:
            cli_module.build_model = original_build
        ok(generated == 0, "CLI generate for the QA guard")
        manifest = json.loads((out / "homeroom-manifest.json").read_text(encoding="utf-8"))
        ok(manifest.get("visualQa") is None, "generate alone records no visual QA")

        foreign = work / "foreign-visual-qa.json"
        foreign.write_text(json.dumps({
            "result": "PASS",
            "input": str(work / "some-other-build.html"),
            "viewports": {}, "print": {},
        }), encoding="utf-8")
        code = cli_main(["record-qa", "--out", str(out), "--qa", str(foreign)])
        ok(code == 2, "a QA report from another build is refused")
        manifest = json.loads((out / "homeroom-manifest.json").read_text(encoding="utf-8"))
        ok(manifest.get("visualQa") is None, "refused QA is not attached")

        matching = work / "matching-visual-qa.json"
        matching.write_text(json.dumps({
            "result": "PASS",
            "input": str((out / "Homeroom.preview.html").resolve()),
            "viewports": {"desktop": {"result": "PASS", "contrast": {"failures": []}}},
            "print": {"result": "PASS"},
        }), encoding="utf-8")
        ok(cli_main(["record-qa", "--out", str(out), "--qa", str(matching)]) == 0,
           "a QA report for this candidate is accepted")
        manifest = json.loads((out / "homeroom-manifest.json").read_text(encoding="utf-8"))
        ok(manifest["visualQa"]["result"] == "PASS", "matching QA is attached")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_future_week_reuse() -> None:
    example = json.loads(EXAMPLE_PLAN.read_text(encoding="utf-8"))
    example.pop("exampleOnly", None)
    example["status"] = "DRAFT"
    model = content.build_model(example, roster=ROSTER)
    html = render.render_html(model)
    report = validate.validate_candidate(html, model)
    ok(report["result"] == "PASS", f"Q2W9 reuse should render cleanly: {report['issues']}")
    ok("December 14–18, 2026" in html, "Q2W9 dates render")
    ok("christmas-evergreen" in html, "Q2W9 theme applies")
    ok("Saturday, December 12" in html, "adjacent-weekend birthday keeps the correct weekday")
    ok(len(report["sections"]["found"]) == 18, "Q2W9 has all 18 rendered sections")


def test_no_student_data_in_tracked_configs() -> None:
    tracked = [
        REPO_ROOT / "config" / "curriculum" / "canvas" / "homeroom-newsletter-content-2026-2027.json",
        REPO_ROOT / "config" / "curriculum" / "canvas" / "homeroom-permanent-content-2026-2027.json",
        REPO_ROOT / "config" / "curriculum" / "canvas" / "homeroom-section-registry-2026-2027.json",
        EXAMPLE_PLAN,
    ]
    for path in tracked:
        data = json.loads(path.read_text(encoding="utf-8"))
        ok(not validate._has_inline_student_data(data), f"inline student data in {path.name}")


def test_canvas_safe_fragment() -> None:
    html = render.render_html(content.build_model(PLAN, roster=ROSTER))
    ok(not html.lower().startswith("<!doctype"), "candidate is a fragment, not a full document")
    ok("<html" not in html.lower() and "<body" not in html.lower(), "no html/body wrappers")
    ok("<script" not in html.lower(), "no script tags")
    ok("<style" not in html.lower(), "no style blocks")
    ok("class=" not in html, "no class-dependent styling")
    ok("{{" not in html, "no unresolved placeholders")


def main() -> int:
    tests = [
        test_self_tests,
        test_theme_registry,
        test_example_plan,
        test_candidate_passes,
        test_section_classification_contract,
        test_theme_independence,
        test_print_cards_keep_together,
        test_hero_decoration_is_decorative,
        test_determinism,
        test_quick_links_exact,
        test_leakage_fails,
        test_adversarial_subject_exclusion,
        test_plan_metadata_consistency,
        test_content_integrity_follows_plan_dates,
        test_policy_dilution_fails,
        test_announcement_duplicate_guard,
        test_missing_section_fails,
        test_html_safety_fails,
        test_stale_month_fails,
        test_unknown_date_warns,
        test_diff_report_removals,
        test_cli_generate,
        test_record_qa_rejects_foreign_candidate,
        test_future_week_reuse,
        test_no_student_data_in_tracked_configs,
        test_canvas_safe_fragment,
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"PASS homeroom-newsletter-premium-test ({checks} assertions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
