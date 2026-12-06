"""CLI for the premium Homeroom newsletter production system.

Commands:
    themes       list available themes
    generate     render + validate + emit a private candidate package
    validate     validate an existing candidate fragment against a plan
    selftest     run every module self-test
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .content import (
    ContentError,
    build_model,
    describe_gaps,
    load_canonical,
    load_permanent,
    load_plan,
    load_section_registry,
)
from .diffreport import build_diff_report, render_markdown
from .render import render_html, render_preview_document
from .theme_engine import ThemeError, load_registry, resolve_theme, theme_ids, theme_manifest
from .validate import validate_candidate, validate_plan_file

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = REPO_ROOT / ".local" / "canvas" / "deployments" / "q2w8" / "before" / "Homeroom.json"
DEFAULT_REFERENCE = (
    REPO_ROOT / ".local" / "canvas-llm" / "q2w6-build-preview" / "source"
    / "homeroom-q2w5-source.html"
)
COURSE_ID = 26429
COURSE_NAME = "Class 4A Homeroom"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _package_hash(directory: Path, filenames: list[str]) -> str:
    digest = hashlib.sha256()
    for name in filenames:
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update((directory / name).read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def load_baseline(path: Path) -> tuple[str, dict[str, Any]]:
    if not path.exists():
        return "", {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("body", ""), data


def load_reference(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def resolve_output_dir(base: Path, *, force: bool = False) -> Path:
    """Never overwrite a prior candidate; pick the next versioned directory."""
    if force:
        base.mkdir(parents=True, exist_ok=True)
        return base
    if not base.exists() or not any(base.iterdir()):
        base.mkdir(parents=True, exist_ok=True)
        return base
    version = 2
    while True:
        candidate = base.parent / f"{base.name}-v{version}"
        if not candidate.exists():
            candidate.mkdir(parents=True)
            return candidate
        version += 1


def assert_private(path: Path) -> None:
    local = (REPO_ROOT / ".local").resolve()
    resolved = path.resolve()
    if not str(resolved).startswith(str(local)):
        raise SystemExit(
            f"REFUSING: candidate output must live under {local} (got {resolved})"
        )


def _checklist_markdown(model: dict[str, Any], validation: dict[str, Any], diff: dict[str, Any]) -> str:
    week = model["meta"]["week"]
    lines = [f"# {week} Homeroom Content Checklist — {model['meta']['display']}", ""]
    lines.append(f"Theme: `{model['theme'].theme_id}` ({model['theme'].label})")
    lines.append(f"Layout: `{model.get('layout', 'classic-editorial')}`")
    lines.append("")
    lines.append("## Required sections")
    present = set(validation["sections"]["found"])
    for section in model["sectionRegistry"]["sections"]:
        if section["requirement"] == "required":
            mark = "x" if section["id"] in present else " "
            lines.append(f"- [{mark}] {section['name']} (`{section['id']}`)")
    lines.append("")
    lines.append("## Policy preservation")
    lines.append(f"- [{'x' if model['behaviorTracker']['rules'] else ' '}] Behavior Tracker rules ({len(model['behaviorTracker']['rules'])})")
    lines.append(f"- [{'x' if model['carpool']['rules'] else ' '}] Carpool safety rules ({len(model['carpool']['rules'])})")
    lines.append(f"- [{'x' if len(model['quickLinks']['links']) == 11 else ' '}] Family Quick Links ({len(model['quickLinks']['links'])} of 11)")
    lines.append(f"- [{'x' if model['waterBottles']['body'] else ' '}] Water Bottles & Drinks policy")
    lines.append(f"- [{'x' if model['motto']['motto'] else ' '}] Level Up Together motto")
    lines.append(f"- [{'x' if model['expectations']['expectations'] else ' '}] Classroom expectations ({len(model['expectations']['expectations'])})")
    lines.append("")
    lines.append("## Scope checks")
    lines.append(f"- [{'x' if validation['result'] != 'FAIL' else ' '}] No subject lesson schedules or assessments")
    lines.append(f"- [{'x' if not validation['sections']['missing'] else ' '}] No missing permanent sections")
    lines.append(f"- [{'x' if not validation['contrast']['failures'] else ' '}] WCAG AA contrast")
    lines.append(f"- [{'x' if validation['links']['quickLinks'] == 11 else ' '}] Exact quick-link destinations")
    lines.append(f"- [{'x' if not validation['sections']['empty'] else ' '}] No empty section cards")
    lines.append("")
    lines.append("## Verification items carried forward")
    for item in diff["NEEDS_VERIFICATION"]:
        lines.append(f"- [ ] {item.get('item', item.get('id'))}: {item.get('detail', '')}")
    if not diff["NEEDS_VERIFICATION"]:
        lines.append("- None")
    lines.append("")
    return "\n".join(lines)


def _publication_plan(model: dict[str, Any], manifest: dict[str, Any]) -> str:
    identity = manifest["canvasIdentity"]
    week = manifest["week"]
    return f"""# {week} Homeroom Publication Plan (NOT EXECUTED)

This plan is a checklist for the owner-approved promotion step. Nothing here has
been sent to Canvas.

## Target object

- Course: {COURSE_NAME} (`{COURSE_ID}`)
- Title: `{identity['title']}`
- Slug: `{identity['slug']}`
- Known page id from the private baseline snapshot: `{identity.get('pageId', 'unknown')}`
- Operation: UPDATE_EXISTING_ONLY (never create a duplicate weekly page)

## Candidate

- Candidate file: `{manifest['files']['html']}`
- Candidate SHA-256: `{manifest['hashes']['candidateSha256']}`
- Theme: `{model['theme'].theme_id}`
- Validation: {manifest['validation']['result']}

## Preconditions

1. The owner has reviewed the rendered desktop, tablet, mobile, and print previews.
2. The owner has approved this exact candidate SHA-256. An earlier week's authorization
   does not authorize revised content.
3. Any `NEEDS_VERIFICATION` item that affects published wording is resolved.
4. This week's existing announcements, subject pages, and assignments are out of scope.

## Promotion steps (run only after approval)

1. Fresh authenticated GET of `{identity['slug']}` in course `{COURSE_ID}`.
2. Save the current live body to `.local/canvas/outbox/{manifest['week'].lower()}/premium-candidate/after-approval-before-<timestamp>.json`.
3. Confirm exactly one target page exists for this slug and that its title matches.
4. PUT only the intended page body, using the existing restricted-release tooling.
5. Preserve `published`; change `front_page` only if the owner approves that separate
   decision (the saved snapshot shows `front_page: {identity.get('frontPage')}`).
6. GET read-back and verify: page id, slug, title, published, front_page, body SHA-256,
   and the `data-hn-theme` marker.
7. Write a new release audit. Do not rewrite earlier weeks' evidence.
8. Do not create, edit, or reschedule any announcement or assignment.

## Rollback

The pre-promotion body saved in step 2 is the rollback source. Re-PUT that body and
re-run the read-back verification if anything fails.

## Explicitly out of scope

- Creating a duplicate {week} page
- Modifying subject course pages
- Re-creating assignments or announcements
- Overwriting earlier weeks' historical newsletters
- Reusing an earlier content fingerprint as authorization
"""


def command_themes(args: argparse.Namespace) -> int:
    registry = load_registry()
    if args.json:
        print(json.dumps(registry, indent=2))
        return 0
    print("HOMEROOM THEME REGISTRY")
    for theme_id in theme_ids(registry):
        record = registry["themes"][theme_id]
        months = ", ".join(str(m) for m in record.get("months") or []) or "any"
        print(f"- {theme_id:22s} {record.get('label', ''):26s} {record.get('status', ''):12s} months: {months}")
    print("\nMonthly defaults:")
    for month in range(1, 13):
        print(f"- {month:02d}: {registry['monthlyDefault'].get(str(month))}")
    return 0


def command_generate(args: argparse.Namespace) -> int:
    out = Path(args.out).expanduser()
    assert_private(out)
    out = resolve_output_dir(out, force=args.force)

    plan_path = Path(args.plan).expanduser()
    plan = load_plan(plan_path)
    if args.theme:
        overrides = plan.get("theme", {}).get("overrides") if args.theme == "custom" else None
        plan["theme"] = {"id": args.theme, "mode": "preview-override", "overrides": overrides}
    try:
        model = build_model(plan)
    except (ContentError, ThemeError) as exc:
        print(f"FAIL generate: {exc}", file=sys.stderr)
        return 2

    gaps = describe_gaps(model)
    if gaps:
        print(f"FAIL generate: required sections have no content: {gaps}", file=sys.stderr)
        return 2

    fragment = render_html(model)
    validation = validate_candidate(fragment, model, candidate_path=out / "Homeroom.html")
    if validation["result"] == "FAIL":
        (out / "validation-report.json").write_text(json.dumps(validation, indent=2), encoding="utf-8")
        print(f"FAIL generate: candidate failed validation. See {out / 'validation-report.json'}", file=sys.stderr)
        return 2

    baseline_body, baseline_meta = load_baseline(Path(args.baseline).expanduser())
    reference_html = load_reference(Path(args.reference).expanduser())
    verification = list(model.get("verification") or [])
    diff = build_diff_report(
        model, fragment,
        baseline_html=baseline_body,
        reference_html=reference_html,
        verification_items=verification,
    )

    theme_man = theme_manifest(
        model["theme"], week=model["meta"]["week"], design=model.get("design"),
    )
    candidate_hash = sha256_text(fragment)
    baseline_hash = sha256_text(baseline_body) if baseline_body else None
    reference_hash = sha256_text(reference_html) if reference_html else None

    identity = {
        "title": model["meta"]["title"],
        "slug": model["meta"]["slug"],
        "pageId": baseline_meta.get("page_id"),
        "published": baseline_meta.get("published"),
        "frontPage": baseline_meta.get("front_page"),
        "htmlUrl": baseline_meta.get("html_url"),
    }
    manifest = {
        "week": model["meta"]["week"],
        "courseId": COURSE_ID,
        "courseName": COURSE_NAME,
        "title": model["meta"]["title"],
        "slug": model["meta"]["slug"],
        "operation": "UPDATE_EXISTING_ONLY",
        "status": "CANDIDATE_NOT_DEPLOYED",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "theme": {
            "id": model["theme"].theme_id,
            "label": model["theme"].label,
            "selectionMode": model["theme"].mode,
        },
        "layout": {
            "id": model.get("layout", "classic-editorial"),
            "design": model.get("design") or {},
        },
        "files": {
            "html": str(out / "Homeroom.html"),
            "preview": str(out / "Homeroom.preview.html"),
            "themeManifest": str(out / "theme-manifest.json"),
            "differenceReport": str(out / "difference-report.json"),
            "differenceReportMarkdown": str(out / "difference-report.md"),
            "contentChecklist": str(out / "content-checklist.md"),
            "publicationPlan": str(out / "publication-plan.md"),
            "validationReport": str(out / "validation-report.json"),
        },
        "hashes": {
            "candidateSha256": candidate_hash,
            "baselineSha256": baseline_hash,
            "referenceSha256": reference_hash,
            "planSha256": sha256_file(plan_path),
        },
        "canvasIdentity": identity,
        "validation": {
            "result": validation["result"],
            "counts": validation["counts"],
            "issues": validation["issues"],
        },
        "authorization": {
            "required": "OWNER_APPROVAL_OF_THIS_CANDIDATE",
            "historicalQ2W8AuthorizationReused": False,
            "approved": False,
            "deploymentExecuted": False,
        },
        "deploymentGuard": "Do not publish until the owner approves this exact candidate hash and a fresh scoped authorization is recorded.",
    }

    # Write package (manifest last, after the package hash is known).
    (out / "Homeroom.html").write_text(fragment, encoding="utf-8")
    (out / "Homeroom.preview.html").write_text(
        render_preview_document(fragment, title=model["meta"]["title"]), encoding="utf-8"
    )
    (out / "theme-manifest.json").write_text(json.dumps(theme_man, indent=2), encoding="utf-8")
    (out / "difference-report.json").write_text(json.dumps(diff, indent=2), encoding="utf-8")
    (out / "difference-report.md").write_text(render_markdown(diff), encoding="utf-8")
    (out / "content-checklist.md").write_text(_checklist_markdown(model, validation, diff), encoding="utf-8")
    (out / "validation-report.json").write_text(json.dumps(validation, indent=2), encoding="utf-8")
    # Private source copy for auditability (already under .local).
    shutil.copy2(plan_path, out / "weekly-plan.json")

    package_files = [
        "Homeroom.html",
        "Homeroom.preview.html",
        "theme-manifest.json",
        "difference-report.json",
        "difference-report.md",
        "content-checklist.md",
        "publication-plan.md",
        "validation-report.json",
        "weekly-plan.json",
    ]
    # Publication plan is written after the manifest in the old order; write a
    # first copy now so the package hash covers the exact shipped bytes.
    (out / "publication-plan.md").write_text(_publication_plan(model, manifest), encoding="utf-8")
    package_hash = _package_hash(out, package_files)
    manifest["hashes"]["packageSha256"] = package_hash
    manifest["hashes"]["packageFiles"] = package_files
    (out / "homeroom-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"{validation['result']} generate")
    print(f"candidate: {out / 'Homeroom.html'}")
    print(f"sha256: {candidate_hash}")
    print(f"packageSha256: {package_hash}")
    print(f"checks: {validation['counts']}")
    if validation["counts"]["warnings"]:
        print(f"warnings: {validation['counts']['warnings']} (see validation-report.json)")
    return 0


def command_validate(args: argparse.Namespace) -> int:
    plan = load_plan(Path(args.plan).expanduser())
    model = build_model(plan)
    fragment = Path(args.html).expanduser().read_text(encoding="utf-8")
    report = validate_candidate(fragment, model, candidate_path=Path(args.html).expanduser())
    print(json.dumps(report, indent=2))
    return 0 if report["result"] != "FAIL" else 2


def command_plan(args: argparse.Namespace) -> int:
    report = validate_plan_file(Path(args.plan).expanduser())
    print(json.dumps(report, indent=2))
    return 0 if report["result"] != "FAIL" else 2


def _manifest_path(manifest: dict[str, Any], key: str) -> Path:
    """Resolve a manifest file entry against the repo root when it is relative."""
    value = str((manifest.get("files") or {}).get(key) or "").strip()
    if not value:
        return Path()
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()


def command_record_qa(args: argparse.Namespace) -> int:
    out = Path(args.out).expanduser()
    assert_private(out)
    manifest_path = out / "homeroom-manifest.json"
    qa_path = Path(args.qa).expanduser()
    if not manifest_path.exists():
        print(f"FAIL record-qa: manifest not found: {manifest_path}", file=sys.stderr)
        return 2
    if not qa_path.exists():
        print(f"FAIL record-qa: visual QA report not found: {qa_path}", file=sys.stderr)
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    qa = json.loads(qa_path.read_text(encoding="utf-8"))
    # Certification integrity: a QA report from a different build must never be
    # attached to this candidate's manifest.
    expected_preview = _manifest_path(manifest, "preview")
    reported_input = str(qa.get("input") or "").strip()
    if not reported_input or Path(reported_input).expanduser().resolve() != expected_preview:
        print(
            "FAIL record-qa: the QA report was produced from "
            f"{reported_input or '<unknown>'!r}, not this candidate's preview "
            f"({expected_preview})",
            file=sys.stderr,
        )
        return 2
    manifest["visualQa"] = {
        "result": qa.get("result"),
        "report": str(qa_path),
        "reportSha256": sha256_file(qa_path),
        "viewports": {
            name: {
                "result": data.get("result"),
                "screenshot": data.get("screenshot"),
                "contrastFailures": len((data.get("contrast") or {}).get("failures") or []),
                "wideSections": len(data.get("wideSections") or []),
                "smallTargets": len(data.get("smallTargets") or []),
            }
            for name, data in (qa.get("viewports") or {}).items()
        },
        "print": qa.get("print"),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"{qa.get('result', 'UNKNOWN')} record-qa")
    print(manifest_path)
    return 0 if qa.get("result") != "FAIL" else 2


def command_selftest(_: argparse.Namespace) -> int:
    from . import content, diffreport, render, theme_engine, validate
    for module in (theme_engine, content, render, validate, diffreport):
        module.command_self_test()
    print("PASS homeroom newsletter full self-test")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="homeroom-newsletter", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    themes = sub.add_parser("themes", help="list available themes")
    themes.add_argument("--json", action="store_true")
    themes.set_defaults(func=command_themes)

    gen = sub.add_parser("generate", help="render and certify a candidate package")
    gen.add_argument("--plan", required=True)
    gen.add_argument("--out", required=True)
    gen.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    gen.add_argument("--reference", default=str(DEFAULT_REFERENCE))
    gen.add_argument("--theme", default=None, help="render this candidate with a different theme id (preview switching)")
    gen.add_argument("--force", action="store_true", help="allow writing into an existing candidate directory")
    gen.set_defaults(func=command_generate)

    val = sub.add_parser("validate", help="validate an existing fragment")
    val.add_argument("--html", required=True)
    val.add_argument("--plan", required=True)
    val.set_defaults(func=command_validate)

    plan = sub.add_parser("check-plan", help="validate a committed example plan")
    plan.add_argument("--plan", required=True)
    plan.set_defaults(func=command_plan)

    qa = sub.add_parser("record-qa", help="attach a visual QA report to a candidate manifest")
    qa.add_argument("--out", required=True)
    qa.add_argument("--qa", required=True)
    qa.set_defaults(func=command_record_qa)

    test = sub.add_parser("selftest", help="run all module self-tests")
    test.set_defaults(func=command_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
