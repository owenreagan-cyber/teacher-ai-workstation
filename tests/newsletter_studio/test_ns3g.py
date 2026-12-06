#!/usr/bin/env python3
"""NS3-G editorial completion tests.

Synthetic rosters and artifacts only. No private student data, no network, no
Canvas writes.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3g-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
os.environ["NEWSLETTER_STUDIO_DEPLOYMENTS"] = str(WORK / "deployments")

from scripts.canvas_llm_rollover import birthdays  # noqa: E402
from scripts.homeroom_newsletter import content  # noqa: E402
from scripts.newsletter_studio import release_packet, service  # noqa: E402
from scripts.newsletter_studio.publishing import models, targets  # noqa: E402

FAILURES: list[str] = []
WEEK = "Q2W9"
COURSE = 26429
SLUG = "q2w9-december-14-18-2026"
TITLE = "Q2W9 - December 14–18, 2026"
BASELINE = "<p>agenda placeholder</p>"


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def synthetic_artifact() -> Path:
    directory = Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]) / WEEK.lower() / "editorial-v4"
    directory.mkdir(parents=True, exist_ok=True)
    links = "".join(f'<a href="https://example.test/{index}">Link {index}</a>' for index in range(1, 12))
    required = [item["id"] for item in content.load_section_registry().get("sections") or [] if item.get("requirement") == "required"]
    sections = []
    for section_id in required:
        inner = links if section_id == "family-quick-links" else f"<p>{section_id}</p>"
        sections.append(f'<div data-hn-section="{section_id}">{inner}</div>')
    html = '<div data-hn-theme="synthetic">' + "".join(sections) + "</div>"
    (directory / "Homeroom.html").write_text(html, encoding="utf-8")
    (directory / "homeroom-manifest.json").write_text(json.dumps({
        "week": WEEK, "hashes": {"candidateSha256": sha(html)}, "validation": {"result": "PASS"},
    }), encoding="utf-8")
    (directory / "validation-report.json").write_text(json.dumps({"result": "PASS", "checks": [{"code": "synthetic", "status": "PASS"}]}), encoding="utf-8")
    return directory


def contract() -> dict:
    return {
        "status": "VERIFIED_TARGET",
        "week": WEEK,
        "courseId": COURSE,
        "courseName": "Homeroom - 4th Grade",
        "pageId": "synthetic-page-q2w9",
        "pageSlug": SLUG,
        "pageTitle": TITLE,
        "published": True,
        "bodySha256": sha(BASELINE),
        "frontPage": False,
        "currentFrontPageId": "synthetic-page-q2w8",
        "currentFrontPageSlug": "q2w8-december-7-11-2026",
        "frontPageSelectionRequired": True,
        "verifiedAt": "2026-12-06T18:00:00+00:00",
        "evidence": "live",
        "liveVerified": True,
        "contractId": "tc-test-q2w9",
        "contractFingerprint": "test-fingerprint",
    }


def test_private_roster_override_is_explicit_and_synthetic() -> None:
    roster_path = WORK / "synthetic-roster.json"
    roster_path.write_text(json.dumps({
        "authorized": True, "classLabel": "4-A",
        "entries": [{"name": "Synthetic Student A", "month": 12, "day": 12}, {"name": "Synthetic Student B", "month": 12, "day": 18}],
    }), encoding="utf-8")
    old = os.environ.get(birthdays.ROSTER_PATH_ENV)
    try:
        os.environ[birthdays.ROSTER_PATH_ENV] = str(roster_path)
        roster = birthdays.load_roster()
        ok(len(roster) == 2, "roster override loads the authorized synthetic roster")
        ok(len(birthdays.roster_version(roster)) == 64, "roster version is a non-reversible hash")
        ok(str(roster_path) not in json.dumps([b.name for b in roster]), "roster values do not include the path")
        os.environ[birthdays.ROSTER_PATH_ENV] = "relative/path.json"
        try:
            birthdays.load_roster()
            ok(False, "relative roster override should be rejected")
        except birthdays.BirthdayRosterError:
            ok(True, "relative roster override is rejected")
    finally:
        if old is None:
            os.environ.pop(birthdays.ROSTER_PATH_ENV, None)
        else:
            os.environ[birthdays.ROSTER_PATH_ENV] = old


def test_studio_preserves_accepted_highlight_sections() -> None:
    ok(service._normalise_highlights(["holiday-track-out", "important-dates"]) == ["holiday-track-out", "important-dates"], "both accepted highlights are preserved")
    ok(service._normalise_highlights(["unknown"]) == ["important-dates"], "unknown highlights fall back safely")
    ok(service._normalise_highlights(None) == ["important-dates"], "missing highlights use the default")
    plan = service.state(WEEK).get("draft") or {}
    plan["sectionsToHighlight"] = ["important-dates", "holiday-track-out"]
    service.save_draft(WEEK, plan)
    saved = json.loads((WORK / "studio" / "drafts" / "q2w9.json").read_text())
    ok(saved.get("sectionsToHighlight") == ["important-dates", "holiday-track-out"], "saved draft preserves both highlights")
    # Simulate an older UI payload that omits the field; the prior selection must survive.
    service.save_draft(WEEK, {
        "theme": saved.get("theme"), "layout": saved.get("layout"), "teacherGreeting": saved.get("teacherGreeting"),
        "importantDates": saved.get("importantDates"), "birthdays": {"include": False},
        "teacherNote": saved.get("teacherNote"), "holidayTrackOut": saved.get("holidayTrackOut"),
    })
    fallback = json.loads((WORK / "studio" / "drafts" / "q2w9.json").read_text())
    ok(fallback.get("sectionsToHighlight") == ["important-dates", "holiday-track-out"], "previous highlights survive an older UI save")


def test_versioned_artifact_override_loads_and_verifies() -> None:
    directory = synthetic_artifact()
    artifact = release_packet.load_artifact(WEEK, directory)
    manifest_path = directory / "homeroom-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["week"] = "Q2W8"
    manifest_path.write_text(json.dumps(manifest))
    try:
        release_packet.load_artifact(WEEK, directory)
        ok(False, "artifact for another week should be rejected")
    except models.PublishingError as exc:
        ok(exc.code == "ARTIFACT_WEEK_MISMATCH", f"artifact week mismatch code: {exc.code}")
    manifest["week"] = WEEK
    manifest_path.write_text(json.dumps(manifest))
    ok(artifact["sha256"] == sha((directory / "Homeroom.html").read_text()), "versioned artifact loads and hashes")
    (directory / "Homeroom.html").write_text("<div>tampered</div>", encoding="utf-8")
    try:
        release_packet.load_artifact(WEEK, directory)
        ok(False, "tampered artifact should be rejected")
    except models.PublishingError as exc:
        ok(exc.code == "ARTIFACT_TAMPERED", f"tampered versioned artifact code: {exc.code}")


def test_ready_packet_has_no_blockers_and_keeps_teacher_approval_as_next_step() -> None:
    directory = synthetic_artifact()
    preview = release_packet.build_preview(WEEK, artifact_override=directory)
    target = targets.target_from_contract(contract(), week=WEEK)
    candidate = models.freeze_candidate(
        week=WEEK, plan={"theme": {"id": "synthetic"}},
        preview=preview,
        preparation={"events": [], "eventSummary": {"verified": 0, "needsVerification": 0, "conflicts": 0}, "sources": []},
        target=target,
    )
    print_hash = sha(preview["printPreview"])
    content_hash = preview["fingerprint"]["contentHash"]
    with mock.patch.object(release_packet.service, "state", return_value={"draft": {"verification": [], "importantDates": []}}), \
         mock.patch.object(release_packet.service, "preparation", return_value={"readiness": "PASS", "eventSummary": {}}), \
         mock.patch.object(release_packet.service, "preview", return_value={"fingerprint": {"contentHash": content_hash}}):
        packet = release_packet.build_packet(
            WEEK,
            contract=contract(),
            contract_check={"valid": True, "reasons": [], "canvasWrites": 0},
            print_certification={"status": "PASS", "pages": 4, "printHtmlSha256": print_hash},
            artifact_override=directory,
            candidate_id=candidate["candidateId"],
        )
    ok(packet["status"] == "READY_FOR_OWNER_REVIEW", f"packet ready: {packet['status']} {packet['blockers']}")
    ok(packet["blockers"] == [], "ready packet has no blockers")
    codes = {item["code"] for item in packet["nextSteps"]}
    ok("TEACHER_APPROVAL_REQUIRED" in codes, "teacher approval is a next step")
    ok(packet["authorization"]["teacherApprovalIssued"] is False, "packet is not an approval")
    ok(packet["authorization"]["livePublicationAuthorized"] is False, "packet is not live authorized")
    ok(packet["candidate"]["htmlSha256"] == sha((directory / "Homeroom.html").read_text()), "packet binds the versioned artifact")
    ok(packet["candidate"]["studioRenderMatchesArtifact"] is True, "studio and artifact agree in the ready path")
    ok(packet["target"]["frontPageSelectionRequired"] is True, "front-page selection remains separate")

    no_candidate = release_packet.build_packet(
        WEEK, contract=contract(),
        contract_check={"valid": True, "reasons": [], "canvasWrites": 0},
        print_certification={"status": "PASS", "printHtmlSha256": print_hash},
        artifact_override=directory,
    )
    ok("CANDIDATE_NOT_FROZEN" in {item["code"] for item in no_candidate["blockers"]}, "a packet without a frozen candidate is not ready")


def test_print_certification_must_be_bound_to_the_artifact() -> None:
    directory = synthetic_artifact()
    preview = release_packet.build_preview(WEEK, artifact_override=directory)
    with mock.patch.object(release_packet.service, "state", return_value={"draft": {}}), \
         mock.patch.object(release_packet.service, "preparation", return_value={"readiness": "PASS", "eventSummary": {}}), \
         mock.patch.object(release_packet.service, "preview", return_value={"fingerprint": {"contentHash": preview["fingerprint"]["contentHash"]}}):
        packet = release_packet.build_packet(
            WEEK, contract=contract(),
            contract_check={"valid": True, "reasons": [], "canvasWrites": 0},
            print_certification={"status": "PASS", "printHtmlSha256": "0" * 64},
            artifact_override=directory,
        )
    ok("PRINT_CERTIFICATION_MISMATCH" in {item["code"] for item in packet["blockers"]}, "a mismatched print artifact blocks the packet")


def test_no_temp_files_or_stray_locks() -> None:
    locks = list((models.RELEASE_ROOT / "locks").glob("*.lock")) if (models.RELEASE_ROOT / "locks").exists() else []
    ok(not locks, f"no stray locks: {[p.name for p in locks]}")
    leftovers = list(models.PUBLISH_ROOT.rglob(".tmp-*")) if models.PUBLISH_ROOT.exists() else []
    ok(not leftovers, f"no temp files: {[p.name for p in leftovers]}")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-G editorial completion tests")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
