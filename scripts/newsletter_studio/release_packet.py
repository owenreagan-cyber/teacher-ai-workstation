"""NS3-F first-release approval packet (local, read-only, not an approval).

Builds a precise packet for the next intended Homeroom publication from:
- a live read-only target contract,
- the canonical candidate artifact (byte-exact),
- the studio's local editorial verification state,
- live announcement duplicate metadata.

The packet is explicitly NOT AUTHORIZED FOR LIVE PUBLICATION. It never issues an
approval, never creates a live authorization, and never writes to Canvas.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.homeroom_newsletter import content
from scripts.newsletter_studio import integrity, print_edition, service
from scripts.newsletter_studio.publishing import models, targets
from scripts.newsletter_studio.publishing.models import PublishingError

PACKET_ROOT = models.STUDIO_HOME / "release-packet"

STATUS_READY = "READY_FOR_OWNER_REVIEW"
STATUS_NOT_READY = "NOT_READY"
STATUS_BLOCKED = "BLOCKED_TARGET"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def artifact_dir(week: str, override: str | Path | None = None) -> Path:
    if override:
        return Path(override).expanduser()
    return targets.OUTBOX_ROOT / week.lower() / "premium-candidate-gold"


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def load_artifact(week: str, artifact_override: str | Path | None = None) -> dict[str, Any]:
    """Load and hash-verify a candidate artifact for a week."""
    directory = artifact_dir(week, artifact_override)
    html_path = directory / "Homeroom.html"
    manifest = _read_json(directory / "homeroom-manifest.json")
    if not html_path.exists():
        raise PublishingError(f"candidate artifact not found for {week}", code="ARTIFACT_MISSING", status=404)
    if not manifest:
        raise PublishingError("candidate manifest is missing", code="ARTIFACT_MANIFEST_MISSING", status=409)
    if str(manifest.get("week") or "") != week:
        raise PublishingError("candidate manifest is for a different week", code="ARTIFACT_WEEK_MISMATCH", status=409)
    html = html_path.read_text(encoding="utf-8")
    sha = hashlib.sha256(html.encode("utf-8")).hexdigest()
    expected = (manifest.get("hashes") or {}).get("candidateSha256")
    if not expected:
        raise PublishingError("candidate manifest has no artifact hash", code="ARTIFACT_UNVERIFIED", status=409)
    if expected != sha:
        raise PublishingError("candidate changed after generation", code="ARTIFACT_TAMPERED", status=409)
    validation = _read_json(directory / "validation-report.json") or manifest.get("validation") or {}
    return {
        "week": week,
        "path": str(html_path),
        "sha256": sha,
        "htmlLength": len(html),
        "manifest": manifest,
        "validation": validation,
        "html": html,
    }


def _family_quick_links(html: str) -> int:
    marker = 'data-hn-section="family-quick-links"'
    start = html.find(marker)
    if start < 0:
        return 0
    next_section = html.find('data-hn-section="', start + len(marker))
    block = html[start: next_section if next_section > 0 else len(html)]
    return len(re.findall(r"<a\b", block, re.I))


def _section_ids(html: str) -> list[str]:
    return re.findall(r'data-hn-section="([^"]+)"', html)


def build_preview(week: str, artifact: dict[str, Any] | None = None, *, artifact_override: str | Path | None = None) -> dict[str, Any]:
    """Build a freeze payload from the byte-exact canonical artifact.

    The studio's seeded render can differ from the generated candidate when a
    private source (for example the birthday roster) is unavailable. Freezing the
    artifact avoids silently dropping a section.
    """
    artifact = artifact or load_artifact(week, artifact_override)
    html = artifact["html"]
    fingerprint = integrity.fingerprint(html)
    print_html = print_edition.render_print_document(html, title=f"{week} Homeroom Newsletter")
    section_ids = _section_ids(html)
    registry = content.load_section_registry()
    required = [item["id"] for item in registry.get("sections") or [] if item.get("requirement") == "required"]
    missing = [item for item in required if item not in section_ids]
    validation = artifact.get("validation") or {}
    checks = validation.get("checks") or []
    by_code = {item.get("code"): item.get("status") for item in checks if isinstance(item, dict)}
    contrast_failures = None
    if "contrast-aa" in by_code:
        contrast_failures = 0 if by_code.get("contrast-aa") == "PASS" else 1
    seen: dict[str, int] = {}
    for section_id in section_ids:
        seen[section_id] = seen.get(section_id, 0) + 1
    duplicates = sorted([section_id for section_id, count in seen.items() if count > 1])
    print_fragment = ""
    marker = '<main aria-label="Compact family print edition">'
    if marker in print_html and "</main>" in print_html:
        print_fragment = print_html.split(marker, 1)[1].rsplit("</main>", 1)[0]
    print_fingerprint = integrity.fingerprint(print_fragment) if print_fragment else {}
    quick_links = _family_quick_links(html)
    return {
        "html": html,
        "printPreview": print_html,
        "fingerprint": fingerprint,
        "printFingerprint": {
            "sourceFingerprint": print_fingerprint.get("contentHash"),
            "contentHash": print_fingerprint.get("contentHash"),
            "structureHash": print_fingerprint.get("structureHash"),
        },
        "summary": {
            "validationResult": validation.get("result") or "UNKNOWN",
            "quickLinks": quick_links,
            "contrastFailures": contrast_failures,
            "checks": checks,
            "sections": {
                "required": len(required),
                "found": len([item for item in required if item in section_ids]),
                "missing": missing,
                "duplicates": duplicates,
                "all": section_ids,
            },
        },
    }


def freeze_canonical_candidate(
    week: str,
    contract: dict[str, Any],
    *,
    print_certification: dict[str, Any] | None = None,
    artifact_override: str | Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Freeze an exact candidate artifact against the verified live target."""
    artifact = load_artifact(week, artifact_override)
    preview_payload = build_preview(week, artifact)
    plan = service.state(week).get("draft") or {}
    preparation = service.preparation(week)
    target = targets.target_from_contract(contract, week=week)
    candidate = models.freeze_candidate(
        week=week, plan=plan, preview=preview_payload, preparation=preparation, target=target,
        print_certification=print_certification,
    )
    return candidate, artifact


def _unresolved_verification(week: str) -> list[dict[str, Any]]:
    plan = service.state(week).get("draft") or {}
    items = []
    for item in plan.get("verification") or []:
        if str(item.get("status") or "").upper() in ("NEEDS_VERIFICATION", "CONFLICT", "UNVERIFIED", "SOURCE_UNAVAILABLE"):
            items.append({"id": item.get("id"), "item": item.get("item"), "detail": item.get("detail"), "status": item.get("status")})
    for event in plan.get("importantDates") or []:
        if event.get("verificationRequired"):
            items.append({
                "id": f"date:{event.get('event')}",
                "item": event.get("event"),
                "detail": event.get("note"),
                "status": "NEEDS_VERIFICATION",
            })
    return items


def _internal_wording(html: str) -> list[str]:
    phrases = []
    for phrase in ("Verify with the school before publishing", "The school will confirm final uniform details"):
        if phrase.lower() in html.lower():
            phrases.append(phrase)
    return phrases


def _announcement_duplicates(report: dict[str, Any] | None, proposed_title: str | None) -> dict[str, Any]:
    announcement = (report or {}).get("announcement") or {}
    matches = announcement.get("matches") or []
    return {
        "liveAnnouncementCount": announcement.get("liveCount"),
        "proposedTitle": proposed_title,
        "sameTitleCount": announcement.get("sameTitleCount") if proposed_title else 0,
        "sameTitleMatches": [
            {"id": item.get("id"), "title": item.get("title"), "published": item.get("published")}
            for item in matches
        ] if proposed_title else [],
        "duplicateStatus": announcement.get("status"),
        "note": "Announcement titles for other weeks are not reproduced in the redacted packet.",
    }


def build_packet(
    week: str,
    *,
    contract: dict[str, Any],
    contract_check: dict[str, Any] | None = None,
    verification_report: dict[str, Any] | None = None,
    proposed_announcement_title: str | None = None,
    print_certification: dict[str, Any] | None = None,
    candidate_id: str | None = None,
    artifact_override: str | Path | None = None,
    editorial_register: dict[str, Any] | None = None,
) -> dict[str, Any]:
    artifact = load_artifact(week, artifact_override)
    preview_payload = build_preview(week, artifact)
    plan = service.state(week).get("draft") or {}
    preparation = service.preparation(week)
    candidate_public = None
    if candidate_id:
        candidate, _directory = models.load_candidate(candidate_id)
        candidate_public = models.candidate_public(candidate)

    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def block(code: str, label: str, detail: str = "") -> None:
        blockers.append({"code": code, "label": label, "detail": detail})

    def warn(code: str, label: str, detail: str = "") -> None:
        warnings.append({"code": code, "label": label, "detail": detail})

    if contract.get("status") != "VERIFIED_TARGET":
        block("TARGET_NOT_VERIFIED", "Verified live target", "; ".join(contract.get("blockers") or []))
    if contract_check is None:
        block("TARGET_NOT_REVALIDATED", "Target not re-verified in this session", "Build the packet with --live so the contract is re-read and compared before release evidence is issued.")
    elif not contract_check.get("valid"):
        block("TARGET_CHANGED", "Target re-verification", "; ".join(contract_check.get("reasons") or []))
    if contract.get("frontPageSelectionRequired"):
        warn(
            "FRONT_PAGE_SELECTION_REQUIRED",
            "Q2W9 is not the current course front page",
            f"Current front page is {contract.get('currentFrontPageSlug')}. Selecting Q2W9 as the front page is a separate FRONT_PAGE_SELECTION operation and an owner decision.",
        )
    unresolved = _unresolved_verification(week)
    for item in unresolved:
        block("UNRESOLVED_VERIFICATION", item.get("item") or item.get("id") or "verification item", item.get("detail") or "")
    internal = _internal_wording(artifact["html"])
    if internal:
        block(
            "INTERNAL_VERIFICATION_WORDING",
            "Candidate contains internal verification language",
            "; ".join(internal),
        )
    if (artifact.get("validation") or {}).get("result") != "PASS":
        block("CANDIDATE_VALIDATION", "Canonical candidate validation", str((artifact.get("validation") or {}).get("result")))
    if (preparation.get("readiness") or "").upper() == "FAIL":
        block("EDITORIAL_READINESS", "Editorial verification readiness", "Preparation readiness is FAIL; resolve the unresolved verification items before release.")
    expected_print_hash = models.sha_text(preview_payload["printPreview"])
    if preview_payload["printFingerprint"].get("sourceFingerprint") != preview_payload["fingerprint"]["contentHash"]:
        block("PRINT_FRAGMENT_MISMATCH", "Print and digital semantic fingerprints", "The print document fragment does not match the digital content fingerprint.")
    if preview_payload["summary"]["sections"]["missing"]:
        block("MISSING_SECTIONS", "Required sections", ", ".join(preview_payload["summary"]["sections"]["missing"]))
    if preview_payload["summary"]["quickLinks"] != 11:
        block("QUICK_LINKS", "Family Quick Links", f"{preview_payload['summary']['quickLinks']}/11")
    if print_certification is None:
        warnings.append({"code": "PRINT_NOT_CERTIFIED", "label": "Print PDF certification for this candidate", "detail": "NOT RUN in the packet build; run the print certification step before release."})
    elif print_certification.get("status") != "PASS":
        block("PRINT_CERTIFICATION", "Print PDF certification", str(print_certification.get("status")))
    elif not print_certification.get("printHtmlSha256"):
        block("PRINT_CERTIFICATION_UNBOUND", "Print certification is not bound to an artifact", "The certification does not include the certified print HTML hash.")
    elif print_certification["printHtmlSha256"] != expected_print_hash:
        block("PRINT_CERTIFICATION_MISMATCH", "Print certification is for a different artifact", "The certified print HTML does not match the frozen candidate.")
    try:
        studio_matches = service.preview(week).get("fingerprint", {}).get("contentHash") == preview_payload["fingerprint"]["contentHash"]
    except Exception:  # noqa: BLE001 - a failed studio render is a packet warning, not a crash
        studio_matches = False
    if not studio_matches:
        warn(
            "STUDIO_RENDER_DIFFERS",
            "Studio render differs from the canonical artifact",
            "A private source is unavailable to the studio render (the birthday section is the observed difference). The packet freezes the byte-exact artifact; do not freeze from the studio preview for this week.",
        )
    if not candidate_public:
        block("CANDIDATE_NOT_FROZEN", "Candidate not frozen", "Freeze the verified artifact before requesting owner approval.")
    elif candidate_public.get("htmlSha256") != artifact["sha256"]:
        block("CANDIDATE_ARTIFACT_MISMATCH", "Frozen candidate does not match the artifact", "Re-freeze the versioned artifact before packaging.")
    # Teacher approval is the next step, not a content defect. The packet is
    # explicitly not an approval and carries no live authority.

    if proposed_announcement_title:
        duplicates = _announcement_duplicates(verification_report, proposed_announcement_title)
        if duplicates["sameTitleCount"]:
            block("ANNOUNCEMENT_DUPLICATE", "Announcement title already exists", str(duplicates["sameTitleCount"]))
    else:
        warn("ANNOUNCEMENT_NOT_PREPARED", "Announcement not prepared", "No announcement draft or title was proposed for this packet.")
        duplicates = _announcement_duplicates(verification_report, None)

    status = STATUS_BLOCKED if contract.get("status") != "VERIFIED_TARGET" else (STATUS_NOT_READY if blockers else STATUS_READY)
    return {
        "schemaVersion": 1,
        "packetId": f"packet-{week.lower()}-{_now().replace(':', '').replace('-', '')[:15]}",
        "generatedAt": _now(),
        "week": week,
        "status": status,
        "authorization": {
            "livePublicationAuthorized": False,
            "teacherApprovalIssued": False,
            "liveAuthorizationTokenIssued": False,
            "statement": "NOT AUTHORIZED FOR LIVE PUBLICATION. This packet is evidence for owner review, not an approval.",
        },
        "target": {
            "contractId": contract.get("contractId"),
            "contractFingerprint": contract.get("contractFingerprint"),
            "courseId": contract.get("courseId"),
            "courseName": contract.get("courseName"),
            "pageId": contract.get("pageId"),
            "pageSlug": contract.get("pageSlug"),
            "pageTitle": contract.get("pageTitle"),
            "published": contract.get("published"),
            "frontPage": contract.get("frontPage"),
            "currentFrontPageId": contract.get("currentFrontPageId"),
            "currentFrontPageSlug": contract.get("currentFrontPageSlug"),
            "frontPageSelectionRequired": contract.get("frontPageSelectionRequired"),
            "verifiedAt": contract.get("verifiedAt"),
            "evidence": contract.get("evidence"),
            "liveVerified": contract.get("liveVerified"),
            "contractCheck": contract_check,
        },
        "candidate": {
            "artifactId": artifact["sha256"],
            "candidateId": (candidate_public or {}).get("candidateId"),
            "revision": (candidate_public or {}).get("revision"),
            "htmlSha256": artifact["sha256"],
            "contentHash": preview_payload["fingerprint"]["contentHash"],
            "structureHash": preview_payload["fingerprint"]["structureHash"],
            "sectionCount": preview_payload["fingerprint"]["sectionCount"],
            "linkCount": preview_payload["fingerprint"]["linkCount"],
            "quickLinks": preview_payload["summary"]["quickLinks"],
            "validationResult": preview_payload["summary"]["validationResult"],
            "requiredSections": preview_payload["summary"]["sections"],
            "printSourceFingerprint": preview_payload["printFingerprint"]["sourceFingerprint"],
            "beforeStateSha256": contract.get("bodySha256"),
            "expectedAfterStateSha256": artifact["sha256"],
            "studioRenderMatchesArtifact": studio_matches,
        },
        "editorial": {
            "readiness": (preparation.get("eventSummary") or {}).get("readiness"),
            "eventSummary": preparation.get("eventSummary"),
            "unresolvedVerification": unresolved,
            "register": (editorial_register or {}).get("claims") or [],
            "verificationRegister": [
                {
                    "id": item.get("id"),
                    "item": item.get("item"),
                    "detail": item.get("detail"),
                    "status": item.get("status"),
                    "source": item.get("source"),
                    "effectiveDate": item.get("effectiveDate"),
                }
                for item in plan.get("verification") or [] if isinstance(item, dict)
            ],
            "internalWording": internal,
            "theme": (plan.get("theme") or {}).get("id"),
            "layout": plan.get("layout"),
            "instructionalDates": plan.get("dates"),
        },
        "announcement": duplicates,
        "print": {
            "certification": print_certification,
            "note": "Print certification is bound to the frozen print artifact by hash." if print_certification else "Print certification has not been supplied.",
        },
        "nextSteps": [
            {
                "code": "TEACHER_APPROVAL_REQUIRED",
                "label": "Teacher approval",
                "detail": f"Review the exact candidate and target, then approve PAGE_BODY_UPDATE separately for {week}. This packet is not an approval.",
            },
            *([{
                "code": "FRONT_PAGE_DECISION",
                "label": "Front-page decision",
                "detail": f"Decide whether {week} should become the course front page; if yes, approve FRONT_PAGE_SELECTION separately.",
            }] if contract.get("frontPageSelectionRequired") else []),
            {
                "code": "ANNOUNCEMENT_DECISION",
                "label": "Announcement decision",
                "detail": "Decide whether a separate announcement is needed; if yes, prepare and approve ANNOUNCEMENT_CREATE.",
            },
        ],
        "operations": {
            "required": ["PAGE_BODY_UPDATE"],
            "optionalSeparateOwnerDecision": ["FRONT_PAGE_SELECTION"] if contract.get("frontPageSelectionRequired") else [],
            "announcement": "ANNOUNCEMENT_CREATE only if a separate announcement is approved",
            "note": "Each operation needs its own short-lived approval. None is granted by this packet.",
        },
        "blockers": blockers,
        "warnings": warnings,
        "evidence": {
            "candidateValidationReport": str(artifact_dir(week, artifact_override) / "validation-report.json"),
            "candidateChecklist": str(artifact_dir(week, artifact_override) / "content-checklist.md"),
            "candidateDifferenceReport": str(artifact_dir(week, artifact_override) / "difference-report.md"),
            "studioRender": "studio preview differs when a private source (for example the birthday roster) is unavailable; this packet freezes the canonical artifact instead",
        },
        "redaction": {
            "studentDetailsIncluded": False,
            "credentialsIncluded": False,
            "liveCanvasMetadataLocation": ".local/newsletter-studio/verification",
            "note": "Birthday and family names, if present in the candidate, are not reproduced in this packet or its redacted report.",
        },
    }


def write_packet(packet: dict[str, Any]) -> dict[str, str]:
    week = str(packet["week"]).lower()
    directory = PACKET_ROOT / week
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "packet.json"
    md_path = directory / "packet-redacted.md"
    models.atomic_write(json_path, packet)
    models.atomic_write_text(md_path, render_redacted_markdown(packet))
    return {"json": str(json_path), "markdown": str(md_path)}


def render_redacted_markdown(packet: dict[str, Any]) -> str:
    target = packet["target"]
    candidate = packet["candidate"]
    editorial = packet["editorial"]
    lines = [
        f"# First-Release Approval Packet — {packet['week']}",
        "",
        f"**Status: {packet['status']}**",
        "",
        "> **NOT AUTHORIZED FOR LIVE PUBLICATION.** This packet is evidence for owner review. It is not an approval, and no live authorization token has been issued.",
        "",
        "## Target",
        "",
        f"- Course: {target.get('courseName')} ({target.get('courseId')})",
        f"- Page: {target.get('pageTitle')} · `{target.get('pageSlug')}`",
        f"- Published: {target.get('published')} · Target is current front page: {target.get('frontPage')}",
        f"- Current front page: `{target.get('currentFrontPageSlug')}`",
        f"- Front-page selection required: {target.get('frontPageSelectionRequired')}",
        f"- Verified: {target.get('verifiedAt')} · live={target.get('liveVerified')}",
        f"- Contract: {target.get('contractId')} · re-verified in this build: {bool((target.get('contractCheck') or {}).get('valid'))}",
        "",
        "## Candidate",
        "",
        f"- Artifact SHA-256: `{candidate.get('htmlSha256')}`",
        f"- Content fingerprint: `{candidate.get('contentHash')}`",
        f"- Structure fingerprint: `{candidate.get('structureHash')}`",
        f"- Sections: {candidate.get('sectionCount')} · links: {candidate.get('linkCount')} · Family Quick Links: {candidate.get('quickLinks')}/11",
        f"- Validation: {candidate.get('validationResult')}",
        f"- Before-state SHA-256: `{candidate.get('beforeStateSha256')}`",
        f"- Expected after-state SHA-256: `{candidate.get('expectedAfterStateSha256')}`",
        f"- Studio render matches artifact: {candidate.get('studioRenderMatchesArtifact')}",
        "",
        "## Editorial",
        "",
        f"- Readiness: {editorial.get('readiness')}",
        f"- Theme: {editorial.get('theme')} · Layout: {editorial.get('layout')}",
        f"- Instructional dates: {json.dumps(editorial.get('instructionalDates'))}",
        "",
    ]
    if editorial.get("unresolvedVerification"):
        lines.append("### Unresolved verification")
        lines.append("")
        for item in editorial["unresolvedVerification"]:
            lines.append(f"- {item.get('item')}: {item.get('detail')} ({item.get('status')})")
        lines.append("")
    register = [item for item in editorial.get("register") or [] if item.get("status")]
    if not register:
        register = [item for item in editorial.get("verificationRegister") or [] if item.get("status")]
    if register:
        lines.append("### Verification register")
        lines.append("")
        for item in register:
            sources = []
            for source in item.get("sources") or []:
                if isinstance(source, dict):
                    label = source.get("id") or ""
                    extra = source.get("range") or source.get("date") or ""
                    sources.append(f"{label}{' (' + extra + ')' if extra else ''}")
                elif source:
                    sources.append(str(source))
            source_text = f" · sources: {', '.join(sources)}" if sources else (f" · source: {item.get('source')}" if item.get("source") else "")
            disposition = f" · disposition: {item.get('disposition')}" if item.get("disposition") else ""
            lines.append(f"- **{item.get('status')}** — {item.get('claim') or item.get('item')}: {item.get('familyText') or item.get('detail') or ''}{source_text}{disposition}")
        lines.append("")
    if editorial.get("internalWording"):
        lines.append("### Internal wording present in the candidate")
        lines.append("")
        for phrase in editorial["internalWording"]:
            lines.append(f"- `{phrase}`")
        lines.append("")
    lines.extend([
        "## Announcement",
        "",
        f"- Live announcements: {packet['announcement'].get('liveAnnouncementCount')}",
        f"- Proposed title: {packet['announcement'].get('proposedTitle') or 'none'}",
        f"- Same-title matches: {packet['announcement'].get('sameTitleCount')}",
        "",
        "## Proposed operations",
        "",
        f"- Required: {', '.join(packet['operations']['required'])}",
        f"- Separate owner decision: {', '.join(packet['operations']['optionalSeparateOwnerDecision']) or 'none'}",
        "",
        "## Blockers",
        "",
    ])
    if packet["blockers"]:
        for item in packet["blockers"]:
            lines.append(f"- **{item['code']}** — {item['label']}" + (f": {item['detail']}" if item.get("detail") else ""))
    else:
        lines.append("- None")
    lines.append("")
    lines.append("## Warnings")
    lines.append("")
    if packet["warnings"]:
        for item in packet["warnings"]:
            lines.append(f"- **{item['code']}** — {item['label']}" + (f": {item['detail']}" if item.get("detail") else ""))
    else:
        lines.append("- None")
    lines.append("")
    lines.append("## Next teacher decisions")
    lines.append("")
    for item in packet.get("nextSteps") or []:
        lines.append(f"- **{item['code']}** — {item['label']}: {item['detail']}")
    lines.extend([
        "",
        "## Redaction",
        "",
        "No student names, family details, credentials, or live Canvas tokens are included. Private live metadata stays under `.local/`.",
        "",
        "## Required approvals before any live release",
        "",
        "1. `PAGE_BODY_UPDATE` for the exact candidate and target above.",
        "2. `FRONT_PAGE_SELECTION` only if the owner decides Q2W9 should become the course home page.",
        "3. `ANNOUNCEMENT_CREATE` only if a separate announcement is approved.",
        "",
        "Each approval is short-lived, single-use, and bound to this candidate and target. Live writes remain disabled in the current build.",
        "",
    ])
    return "\n".join(lines)


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="NS3-F local release packet (read-only, not an approval)")
    parser.add_argument("--week", default="Q2W9")
    parser.add_argument("--live", action="store_true", help="verify the target with the authorized read-only Canvas connection")
    parser.add_argument("--announcement-title", default=None)
    parser.add_argument("--no-freeze", action="store_true")
    parser.add_argument("--print-certification", default=None, help="path to a print certification JSON")
    parser.add_argument("--artifact-dir", default=None, help="explicit versioned candidate artifact directory")
    parser.add_argument("--editorial-register", default=None, help="path to a local editorial verification register")
    parser.add_argument("--status", action="store_true", help="print cached verification/contract/packet status (no network)")
    args = parser.parse_args(argv)

    if args.status:
        print(json.dumps(status_report(args.week), indent=2))
        return 0

    from scripts.newsletter_studio.publishing import verification

    client = None
    report = verification.verification_summary(args.week)
    contract = None if args.live else verification.load_contract(args.week)
    contract_check = None
    if args.live:
        client, error = verification.open_live_readonly_client()
        if client is None:
            print(json.dumps({"week": args.week, "status": STATUS_BLOCKED, "reason": error}, indent=2))
            return 1
        report = verification.verify_target(
            args.week, client=client, evidence="live",
            announcement_title=args.announcement_title,
        )
        if report.get("targetStatus") != verification.STATUS_PAGE_VERIFIED or report.get("liveVerified") is not True:
            print(json.dumps({
                "week": args.week, "status": STATUS_BLOCKED,
                "reason": f"live target verification is {report.get('targetStatus')}; no packet was built from stale evidence",
                "verification": {"targetStatus": report.get("targetStatus"), "liveVerified": report.get("liveVerified")},
            }, indent=2))
            return 1
        contract = verification.build_target_contract(report)
        baseline = targets.baseline_evidence_path(args.week, str(contract.get("bodySha256") or ""))
        if baseline:
            contract["baselineEvidencePath"] = baseline
        contract_check = verification.verify_contract(contract, client=client, cache=False)
        if not contract_check.get("valid"):
            print(json.dumps({
                "week": args.week, "status": STATUS_BLOCKED,
                "reason": "target contract failed immediate re-verification",
                "reasons": contract_check.get("reasons"),
            }, indent=2))
            return 1
        verification.save_contract(contract)
    if contract is None:
        print(json.dumps({"week": args.week, "status": STATUS_BLOCKED, "reason": "no verified target contract; run with --live"}, indent=2))
        return 1
    print_cert = None
    if args.print_certification:
        try:
            print_cert = json.loads(Path(args.print_certification).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print_cert = None
    candidate_id = None
    if not args.no_freeze and contract_check and contract_check.get("valid") and contract.get("status") == "VERIFIED_TARGET":
        try:
            candidate, _artifact = freeze_canonical_candidate(
                args.week, contract, print_certification=print_cert,
                artifact_override=args.artifact_dir,
            )
            candidate_id = candidate["candidateId"]
        except PublishingError as exc:
            print(json.dumps({"week": args.week, "status": STATUS_BLOCKED, "reason": f"{exc.code}: {exc}"}, indent=2))
            return 1
    editorial_register = None
    if args.editorial_register:
        try:
            editorial_register = json.loads(Path(args.editorial_register).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print(json.dumps({"week": args.week, "status": STATUS_BLOCKED, "reason": "editorial register is unreadable"}, indent=2))
            return 1
        if editorial_register.get("week") not in (None, args.week):
            print(json.dumps({"week": args.week, "status": STATUS_BLOCKED, "reason": "editorial register is for a different week"}, indent=2))
            return 1
    packet = build_packet(
        args.week, contract=contract, contract_check=contract_check,
        verification_report=report, proposed_announcement_title=args.announcement_title,
        print_certification=print_cert, candidate_id=candidate_id,
        artifact_override=args.artifact_dir, editorial_register=editorial_register,
    )
    paths = write_packet(packet)
    print(json.dumps({
        "week": args.week,
        "status": packet["status"],
        "blockers": [item["code"] for item in packet["blockers"]],
        "warnings": [item["code"] for item in packet["warnings"]],
        "candidateId": candidate_id,
        "packet": paths,
    }, indent=2))
    return 0


def status_report(week: str = "Q2W9") -> dict[str, Any]:
    """Read-only status of cached verification, contract, and packet (no network)."""
    from scripts.newsletter_studio.publishing import verification

    cached = verification.load_cached(week)
    contract = verification.load_contract(week)
    packet_path = PACKET_ROOT / week.lower() / "packet.json"
    packet = _read_json(packet_path)
    return {
        "week": week,
        "liveWritesEnabled": False,
        "verification": None if not cached else {
            "targetStatus": cached.get("targetStatus"),
            "evidence": cached.get("evidence"),
            "liveVerified": cached.get("liveVerified"),
            "verifiedAt": cached.get("verifiedAt"),
            "canvasWrites": cached.get("canvasWrites"),
            "pageSlug": (cached.get("page") or {}).get("pageSlug"),
            "frontPageSlug": (cached.get("frontPage") or {}).get("currentFrontPageSlug"),
        },
        "contract": None if not contract else {
            "status": contract.get("status"),
            "contractId": contract.get("contractId"),
            "liveVerified": contract.get("liveVerified"),
            "frontPageSelectionRequired": contract.get("frontPageSelectionRequired"),
            "verifiedAt": contract.get("verifiedAt"),
        },
        "packet": None if not packet else {
            "status": packet.get("status"),
            "blockers": [item.get("code") for item in packet.get("blockers") or []],
            "warnings": [item.get("code") for item in packet.get("warnings") or []],
            "livePublicationAuthorized": (packet.get("authorization") or {}).get("livePublicationAuthorized"),
            "path": str(packet_path),
        },
    }


if __name__ == "__main__":
    import sys

    raise SystemExit(_cli(sys.argv[1:]))
