#!/usr/bin/env python3
"""NS3-F production verification and first-release readiness tests.

Fake transport and synthetic local artifacts only. No live Canvas calls and no
live Canvas writes are made by this suite.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORK_PARENT = REPO_ROOT / ".local" / "tmp"
WORK_PARENT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3f-test-", dir=WORK_PARENT))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")
os.environ["NEWSLETTER_STUDIO_OUTBOX"] = str(WORK / "outbox")
os.environ["NEWSLETTER_STUDIO_DEPLOYMENTS"] = str(WORK / "deployments")

from scripts.canvas_llm_deploy.client import FakeDeployClient  # noqa: E402
from scripts.newsletter_studio import release_packet  # noqa: E402
from scripts.newsletter_studio.publishing import (  # noqa: E402
    models,
    release,
    scopes,
    targets,
    verification,
)

FAILURES: list[str] = []
WEEK = "Q2W9"
COURSE = 26429
PAGE_ID = "synthetic-page-q2w9"
SLUG = "q2w9-december-14-18-2026"
TITLE = "Q2W9 - December 14–18, 2026"
BASELINE = "<p>agenda placeholder</p>"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def ok(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


class FakeReadOnly(FakeDeployClient):
    transport = "fixture"


class NoBodyIndexClient(FakeReadOnly):
    """Page index omits body, direct page GET carries it (Canvas behavior)."""

    def list_pages(self, course_id):
        return [{k: v for k, v in page.items() if k != "body"} for (cid, _slug), page in self.pages.items() if cid == course_id]


class StrictFailureClient(FakeReadOnly):
    def get_course_strict(self, course_id):
        raise RuntimeError("unauthorized")

    def get_course(self, course_id):
        return None


class StrictOnlyClient(NoBodyIndexClient):
    def get_course_strict(self, course_id):
        return self.courses[course_id]

    def find_page_strict(self, course_id, slug):
        return self.pages.get((course_id, slug))

    def list_pages_strict(self, course_id):
        return NoBodyIndexClient.list_pages(self, course_id)


def seed_client(cls=FakeReadOnly, *, body: str = BASELINE, front: bool = False):
    client = cls(courses={COURSE: {"id": COURSE, "name": "Homeroom - 4th Grade", "workflow_state": "available"}})
    client.pages[(COURSE, SLUG)] = {
        "page_id": PAGE_ID, "url": SLUG, "course_id": COURSE, "title": TITLE,
        "body": body, "published": True, "front_page": front,
    }
    client.pages[(COURSE, "q2w8-december-7-11-2026")] = {
        "page_id": "synthetic-page-q2w8", "url": "q2w8-december-7-11-2026", "course_id": COURSE,
        "title": "Q2W8", "body": "<p>q2w8</p>", "published": True, "front_page": True,
    }
    if front:
        client.pages[(COURSE, "q2w8-december-7-11-2026")]["front_page"] = False
    return client


def contract_for(client=FakeReadOnly, *, body: str = BASELINE, front: bool = False) -> dict:
    report = verification.verify_target(WEEK, client=seed_client(client, body=body, front=front), evidence="live", cache=False)
    return verification.build_target_contract(report)


def expect_error(func, code: str, label: str) -> None:
    try:
        func()
        ok(False, f"{label} should have failed")
    except models.PublishingError as exc:
        ok(exc.code == code, f"{label} code: {exc.code} (expected {code})")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"{label} raised {type(exc).__name__}: {exc}")


def synthetic_artifact() -> Path:
    from scripts.homeroom_newsletter import content

    directory = Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]) / WEEK.lower() / "premium-candidate-gold"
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


# --------------------------------------------------------------------------- verification


def test_verification_uses_the_direct_page_body_and_strict_reads() -> None:
    report = verification.verify_target(WEEK, client=seed_client(NoBodyIndexClient), evidence="live", cache=False)
    ok(report["page"]["status"] == verification.STATUS_PAGE_VERIFIED, "page verified")
    ok(report["page"]["bodySha256"] == sha(BASELINE), f"body fingerprint comes from the direct page GET: {report['page'].get('bodySha256')}")
    ok(report["page"]["bodyPresent"] is True, "body present")
    ok(report["liveVerified"] is True, "live evidence with a body is live verified")
    ok(report["frontPage"]["currentFrontPageId"] == "synthetic-page-q2w8", "current front page is Q2W8")
    ok(report["frontPage"]["targetIsFrontPage"] is False, "target is not the front page")

    strict = verification.verify_target(WEEK, client=seed_client(StrictOnlyClient), evidence="live", cache=False)
    ok(strict["page"]["bodySha256"] == sha(BASELINE), "strict methods carry the body")
    ok(strict["liveVerified"] is True, "strict client verifies")

    failed = verification.verify_target(WEEK, client=StrictFailureClient(courses={COURSE: {"id": COURSE}}), evidence="live", cache=False)
    ok(failed["targetStatus"] == verification.STATUS_SOURCE_UNAVAILABLE, "auth failure is SOURCE_UNAVAILABLE, not TARGET_MISMATCH")
    ok(failed["liveVerified"] is False, "auth failure is not live verified")


def test_fixture_evidence_is_never_live() -> None:
    report = verification.verify_target(WEEK, client=seed_client(), evidence="fixture", cache=False)
    ok(report["liveVerified"] is False and report["verificationClass"] == "FIXTURE", "fixture evidence is labelled")
    implicit = verification.verify_target(WEEK, client=seed_client(), cache=False)
    ok(implicit["evidence"] == "fixture" and implicit["liveVerified"] is False, "an injected client defaults to fixture")


# --------------------------------------------------------------------------- contract


def test_contract_binds_identity_and_front_page_state() -> None:
    contract = contract_for()
    ok(contract["status"] == "VERIFIED_TARGET", f"contract verified: {contract.get('blockers')}")
    ok(contract["courseId"] == COURSE, "course bound")
    ok(contract["pageId"] == PAGE_ID and contract["pageSlug"] == SLUG and contract["pageTitle"] == TITLE, "page identity bound")
    ok(contract["bodySha256"] == sha(BASELINE), "body hash bound")
    ok(contract["frontPage"] is False and contract["currentFrontPageId"] == "synthetic-page-q2w8", "front-page state bound")
    ok(contract["frontPageSelectionRequired"] is True, "front-page selection is flagged as a separate operation")
    ok(contract["evidence"] == "live" and contract["liveVerified"] is True, "provenance bound")
    ok(contract["contractFingerprint"] and contract["contractId"], "contract fingerprint issued")

    fixture = verification.build_target_contract(verification.verify_target(WEEK, client=seed_client(), evidence="fixture", cache=False))
    ok(fixture["status"] == "BLOCKED" and fixture["blockers"], "a fixture cannot produce a verified contract")


def test_contract_reverification_detects_changes() -> None:
    contract = contract_for()
    client = seed_client()
    valid = verification.verify_contract(contract, client=client, now=NOW)
    ok(valid["valid"], f"unchanged contract valid: {valid['reasons']}")
    ok(valid["canvasWrites"] == 0, "re-verification performs no write")

    changed_body = seed_client(body="<p>teacher edited the agenda</p>")
    stale_body = verification.verify_contract(contract, client=changed_body, now=NOW)
    ok(not stale_body["valid"] and any("body" in reason for reason in stale_body["reasons"]), "body change invalidates the contract")

    moved = seed_client()
    moved.pages[(COURSE, SLUG)]["title"] = "Renamed"
    stale_title = verification.verify_contract(contract, client=moved, now=NOW)
    ok(not stale_title["valid"] and any("title" in reason for reason in stale_title["reasons"]), "title change invalidates the contract")

    front_moved = seed_client()
    front_moved.pages[(COURSE, SLUG)]["front_page"] = True
    front_moved.pages[(COURSE, "q2w8-december-7-11-2026")]["front_page"] = False
    stale_front = verification.verify_contract(contract, client=front_moved, now=NOW)
    ok(not stale_front["valid"], "front-page change invalidates the contract")


def test_target_from_contract_fails_closed() -> None:
    fixture = verification.build_target_contract(verification.verify_target(WEEK, client=seed_client(), evidence="fixture", cache=False))
    expect_error(lambda: targets.target_from_contract(fixture), "TARGET_CONTRACT_UNVERIFIED", "fixture contract")
    contract = contract_for()
    target = targets.target_from_contract(contract)
    ok(target["pageId"] == PAGE_ID and target["liveVerified"] is True, "verified contract becomes a live target")
    ok(target["baselineBodySha256"] == sha(BASELINE), "target binds the live before-state")
    ok(target["verificationContractId"] == contract["contractId"], "target records the contract")
    expect_error(lambda: targets.target_from_contract(dict(contract, evidence="fixture")), "TARGET_CONTRACT_UNVERIFIED", "contract without live evidence")
    expect_error(lambda: targets.target_from_contract(contract, week="Q2W8"), "TARGET_CONTRACT_WEEK_MISMATCH", "contract for another week")
    ok(targets.validate_target(target, week=WEEK)["valid"], "target passes canonical slug/course validation")


# --------------------------------------------------------------------------- artifact freeze and packet


def test_canonical_artifact_freeze_preserves_exact_bytes() -> None:
    directory = synthetic_artifact()
    contract = contract_for()
    candidate, artifact = release_packet.freeze_canonical_candidate(WEEK, contract)
    canonical = (directory / "Homeroom.html").read_text(encoding="utf-8")
    frozen = (models.candidate_dir(candidate["candidateId"]) / "newsletter.html").read_text(encoding="utf-8")
    ok(frozen == canonical, "frozen candidate is the byte-exact canonical artifact")
    ok(candidate["htmlSha256"] == sha(canonical), "candidate HTML hash matches the artifact")
    ok(candidate["printFingerprint"]["sourceFingerprint"] == candidate["contentHash"], "print and digital fingerprints agree")
    ok(candidate["target"]["pageId"] == PAGE_ID, "candidate binds the verified target")
    ok(candidate["target"]["baselineBodySha256"] == sha(BASELINE), "candidate binds the live before-state")
    ok(artifact["sha256"] == sha(canonical), "artifact hash verified")


def seed_verification_flags() -> None:
    from scripts.newsletter_studio import service

    plan = service.state(WEEK).get("draft") or {}
    plan["verification"] = [{
        "id": "synthetic-check", "item": "Synthetic verification item",
        "detail": "Confirm this synthetic fact before publishing.", "status": "NEEDS_VERIFICATION",
    }]
    plan["importantDates"] = [{
        "dateLabel": "MONDAY, DECEMBER 14", "event": "Synthetic event",
        "note": "Synthetic note", "verificationRequired": True,
    }]
    service.save_draft(WEEK, plan)


def test_packet_is_not_an_approval_and_lists_blockers() -> None:
    synthetic_artifact()
    seed_verification_flags()
    contract = contract_for()
    contract["baselineEvidencePath"] = None
    packet = release_packet.build_packet(WEEK, contract=contract)
    ok(packet["authorization"]["livePublicationAuthorized"] is False, "packet is not live-authorized")
    ok(packet["authorization"]["teacherApprovalIssued"] is False, "packet is not a teacher approval")
    ok("NOT AUTHORIZED" in packet["authorization"]["statement"], "packet states NOT AUTHORIZED")
    ok(packet["status"] in ("NOT_READY", "BLOCKED_TARGET"), "packet is not READY without approvals and editorial verification")
    codes = {item["code"] for item in packet["blockers"]}
    ok("TEACHER_APPROVAL_REQUIRED" in {item["code"] for item in packet.get("nextSteps") or []}, "teacher approval is the next step, not a content blocker")
    ok("TARGET_NOT_REVALIDATED" in codes, "packet blocks when the target was not re-verified in this session")
    invalid = release_packet.build_packet(
        WEEK, contract=contract,
        contract_check={"valid": False, "reasons": ["page body changed"], "canvasWrites": 0},
    )
    ok("TARGET_CHANGED" in {item["code"] for item in invalid["blockers"]}, "a failed re-verification blocks the packet")
    mismatched_print = release_packet.build_packet(
        WEEK, contract=contract,
        contract_check={"valid": True, "reasons": [], "canvasWrites": 0},
        print_certification={"status": "PASS", "printHtmlSha256": "0" * 64},
    )
    ok("PRINT_CERTIFICATION_MISMATCH" in {item["code"] for item in mismatched_print["blockers"]}, "print certification must match the frozen artifact")
    ok("UNRESOLVED_VERIFICATION" in codes, "packet preserves unresolved verification flags")
    ok(any(item["code"] == "FRONT_PAGE_SELECTION_REQUIRED" for item in packet["warnings"]), "front-page selection is a separate warning")
    ok(packet["candidate"]["htmlSha256"] == sha((Path(os.environ["NEWSLETTER_STUDIO_OUTBOX"]) / WEEK.lower() / "premium-candidate-gold" / "Homeroom.html").read_text()), "packet binds the exact artifact")
    ok(packet["operations"]["required"] == ["PAGE_BODY_UPDATE"], "packet names the required operation")
    ok("FRONT_PAGE_SELECTION" in packet["operations"]["optionalSeparateOwnerDecision"], "packet keeps front-page selection separate")
    ok(packet["redaction"]["studentDetailsIncluded"] is False, "packet excludes student details")
    markdown = release_packet.render_redacted_markdown(packet)
    ok("NOT AUTHORIZED FOR LIVE PUBLICATION" in markdown, "redacted report states NOT AUTHORIZED")


def test_packet_ready_requires_no_blockers_and_records_print() -> None:
    synthetic_artifact()
    seed_verification_flags()
    contract = contract_for()
    packet = release_packet.build_packet(
        WEEK, contract=contract,
        contract_check={"valid": True, "reasons": [], "canvasWrites": 0},
        print_certification={"status": "PASS", "pages": 4, "pageSize": {"width": 612, "height": 792}, "findings": []},
    )
    ok(packet["print"]["certification"]["status"] == "PASS", "print certification recorded")
    ok(all(item["code"] != "PRINT_NOT_CERTIFIED" for item in packet["warnings"]), "certified print clears the print warning")
    ok(packet["status"] == "NOT_READY", "unresolved editorial flags still block readiness")


# --------------------------------------------------------------------------- simulated release


def test_canonical_scope_release_reconciles_and_says_simulated() -> None:
    directory = synthetic_artifact()
    contract = contract_for()
    candidate, _artifact = release_packet.freeze_canonical_candidate(WEEK, contract)
    from scripts.newsletter_studio.publishing import approvals, preflight

    transport = FakeDeployClient(courses={COURSE: {"id": COURSE, "name": "Homeroom", "workflow_state": "available"}})
    for key, page in seed_client().pages.items():
        transport.pages[key] = dict(page)
    approvals.approve_operation(
        candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
        operation=scopes.OPERATION_UPDATE_PAGE_BODY,
        approver="test fixture",
        expected_before_state_sha256=sha(BASELINE),
    )
    report = preflight.run_preflight(candidate["candidateId"], scope=scopes.PAGE_BODY_UPDATE, transport=transport, now=NOW)
    ok(report["ready"], f"fixture preflight ready: {[c['id'] for c in report['failures']]}")
    result = release.execute_page_release(
        candidate["candidateId"], preflight_id=report["preflightId"],
        confirmation=f"PUBLISH {WEEK} PAGE", transport=transport, now=NOW,
        scope=scopes.PAGE_BODY_UPDATE,
    )
    ok(result["status"] == "PUBLISHED_VERIFIED", "simulated release verified")
    ok(result["displayStatus"].startswith("SIMULATED VERIFIED"), f"display is simulated: {result['displayStatus']}")
    ok("LIVE PUBLISHED" not in result["displayStatus"], "display never says live published")
    ok(result["transport"] == "fake", "fake transport recorded")
    reconciled = release.reconcile(result["releaseId"], transport=transport)
    ok(reconciled["status"] == "PUBLISHED_VERIFIED", "canonical-scope release reconciles")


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
    print(f"PASS {len(tests)} NS3-F verification tests")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
