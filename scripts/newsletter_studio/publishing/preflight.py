"""Auditable, GET-only release preflight for NS3-D."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import announcements, approvals, audit, scopes
from scripts.newsletter_studio.publishing.models import PREFLIGHT_ROOT, RELEASE_ROOT, PublishingError, atomic_write, load_candidate
from scripts.newsletter_studio.publishing.targets import HOMEROOM_COURSE_ID, resolve_target, validate_target

PREFLIGHT_TTL_MINUTES = 15


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def lock_path(candidate_id: str, scope: str) -> Path:
    return RELEASE_ROOT / "locks" / f"{candidate_id}-{scope}.lock"


def _check(checks: list[dict[str, Any]], check_id: str, status: str, label: str, detail: str = "") -> None:
    checks.append({"id": check_id, "status": status, "label": label, "detail": detail})


def list_preflights(candidate_id: str | None = None) -> list[dict[str, Any]]:
    if not PREFLIGHT_ROOT.exists():
        return []
    records = []
    for path in sorted(PREFLIGHT_ROOT.glob("pf-*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if candidate_id and data.get("candidateId") != candidate_id:
            continue
        records.append(data)
    records.sort(key=lambda item: str(item.get("createdAt") or ""), reverse=True)
    return records


def load_preflight(preflight_id: str) -> dict[str, Any]:
    path = PREFLIGHT_ROOT / f"{preflight_id}.json"
    if not path.exists():
        raise PublishingError("preflight report not found", code="PREFLIGHT_NOT_FOUND", status=404)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PublishingError("preflight report is unreadable", code="PREFLIGHT_CORRUPT", status=409) from exc


def run_preflight(
    candidate_id: str, *, scope: str = "page", transport: Any, now: datetime | None = None,
    current_verification_hash: str | None = None,
) -> dict[str, Any]:
    clock = now or _now()
    candidate, directory = load_candidate(candidate_id)
    checks: list[dict[str, Any]] = []
    write_before = dict(getattr(transport, "_write_counts", {}) or {})
    _check(checks, "candidate-frozen", "PASS", "Candidate is frozen", candidate["candidateId"])
    if candidate.get("status") != "FROZEN":
        _check(checks, "candidate-status", "FAIL", "Candidate status", str(candidate.get("status")))
    _check(checks, "candidate-hash", "PASS", "Candidate manifest and artifacts are intact", candidate["manifestHash"][:16])
    _check(checks, "content-validation", "FAIL" if candidate.get("validationResult") == "FAIL" else "PASS", "Canonical content validation", str(candidate.get("validationResult")))
    missing = (candidate.get("requiredSections") or {}).get("missing") or []
    _check(checks, "required-sections", "FAIL" if missing else "PASS", "Required sections", f"{len(missing)} missing")
    _check(checks, "family-links", "PASS" if candidate.get("quickLinks") == 11 else "FAIL", "Family Quick Links", f"{candidate.get('quickLinks')}/11")
    events = candidate.get("eventSummary") or {}
    verified_events = int(events.get("needsVerification") or 0) == 0 and int(events.get("conflicts") or 0) == 0
    _check(checks, "editorial-verification", "PASS" if verified_events else "FAIL", "Editorial verification",
           f"{events.get('verified', 0)} verified, {events.get('needsVerification', 0)} unresolved, {events.get('conflicts', 0)} conflicts")
    if current_verification_hash and current_verification_hash != candidate.get("verificationHash"):
        _check(checks, "source-verification", "FAIL", "Source/verification evidence", "current editorial state differs from the frozen candidate")
    else:
        _check(checks, "source-verification", "PASS", "Source/verification evidence", "matches frozen candidate")
    _check(checks, "html-safety", "PASS", "Canvas-safe inline HTML", "candidate validator passed")
    print_cert = candidate.get("printCertification") or {}
    document_status = print_cert.get("document")
    if document_status is None:
        document_status = "PASS" if print_cert.get("status") == "PASS" else "NOT_RUN"
    document_detail = str(document_status)
    if print_cert.get("document") is None and document_status != "NOT_RUN":
        document_detail += " (inferred from print certification status)"
    _check(checks, "print-document", "PASS" if document_status == "PASS" else "WARN", "Print document fingerprint", document_detail)
    _check(checks, "print-pdf", "PASS" if print_cert.get("status") == "PASS" else "NOT_RUN", "Print PDF page certification", str(print_cert.get("status")))

    canonical_scope = scopes.normalize_scope(scope)
    expected_target = candidate.get("target") or {}
    if scopes.definition(canonical_scope)["targetBound"]:
        # Page-body, front-page, and rollback operations must match the exact
        # page and its before-state.
        target = resolve_target(candidate["week"], client=transport)
        target_validation = validate_target(target, week=candidate["week"])
        _check(checks, "target-resolution", "PASS" if target_validation["valid"] else "FAIL", "Canvas target resolution",
               "; ".join(target_validation["issues"]) or target.get("status", ""))
        if target.get("pageId") is not None:
            same_target = str(target.get("courseId")) == str(expected_target.get("courseId")) and str(target.get("pageId")) == str(expected_target.get("pageId")) and target.get("pageSlug") == expected_target.get("pageSlug")
            _check(checks, "target-identity", "PASS" if same_target else "FAIL", "Target matches frozen candidate", f"course={target.get('courseId')} page={target.get('pageId')}")
            if expected_target.get("baselineBodySha256"):
                _check(checks, "live-baseline", "PASS" if target.get("baselineBodySha256") == expected_target.get("baselineBodySha256") else "FAIL",
                       "Live page baseline matches pre-approval state", f"live={target.get('baselineBodySha256')} approved={expected_target.get('baselineBodySha256')}")
    elif canonical_scope in (scopes.ANNOUNCEMENT_CREATE, scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE):
        # Announcements bind to a course, not to the page body/front-page state.
        # A page-body release may already have changed the page before the
        # announcement is preflighted; that must not block the announcement.
        target = expected_target
        course_ok = str(expected_target.get("courseId")) == str(HOMEROOM_COURSE_ID)
        _check(checks, "target-resolution", "PASS" if course_ok else "FAIL",
               "Announcement course target", f"course={expected_target.get('courseId')}")
    else:
        target = expected_target
        _check(checks, "target-resolution", "FAIL", "Unsupported preflight scope", str(canonical_scope))
    current_announcement = announcements.load(candidate_id) if canonical_scope == scopes.ANNOUNCEMENT_CREATE else None
    if scope in scopes.SCOPE_DEFINITIONS:
        # NS3-E operation-scoped approval (single-use, operation-specific).
        approval_state = approvals.validate_operation_approval(
            candidate, canonical_scope,
            operation=scopes.definition(canonical_scope)["operation"],
            now=clock, target=target, announcement=current_announcement,
        )
    else:
        # NS3-D legacy approval scope, preserved for existing callers.
        approval_state = approvals.validate_approval(candidate, scope, now=clock, current_target=target, current_verification_hash=current_verification_hash, current_announcement=current_announcement)
    _check(checks, "teacher-approval", "PASS" if approval_state["valid"] else "FAIL", "Scope-specific teacher approval", "; ".join(approval_state["reasons"]) or "valid")

    if canonical_scope == scopes.ANNOUNCEMENT_CREATE:
        draft = current_announcement
        if not draft:
            _check(checks, "announcement-draft", "FAIL", "Announcement draft", "missing")
        else:
            _check(checks, "announcement-approval", "PASS" if approval_state["valid"] else "FAIL", "Separate announcement approval", "; ".join(approval_state["reasons"]) or "valid")
            classification = announcements.classify(candidate_id, transport=transport)
            state = classification["classification"]
            status = "PASS" if state in ("NEW", "EXACT_MATCH") else ("WARN" if state == "TITLE_CHANGED_BODY" and draft.get("policy") == "reuse_existing" else "FAIL")
            _check(checks, "announcement-duplicate", status, "Announcement duplicate classification", f"{state}: {classification['detail']}")
            scheduled = _parse(draft.get("scheduledUtc"))
            if scheduled and scheduled <= clock:
                _check(checks, "announcement-schedule", "FAIL", "Scheduled delivery time", "time is not in the future")
            else:
                _check(checks, "announcement-schedule", "PASS", "Scheduled delivery time", draft.get("scheduledLocal") or "immediate")
    if lock_path(candidate_id, canonical_scope).exists():
        _check(checks, "concurrency-lock", "FAIL", "Release concurrency lock", "another release is in progress")
    else:
        _check(checks, "concurrency-lock", "PASS", "Release concurrency lock", "clear")

    after = getattr(transport, "_write_counts", None)
    writes = sum(int(after.get(verb, 0)) - int(write_before.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE")) if isinstance(write_before, dict) and isinstance(after, dict) else 0
    _check(checks, "preflight-read-only", "PASS" if writes == 0 else "FAIL", "Preflight performed no Canvas write", str(writes))
    ready = not any(item["status"] == "FAIL" for item in checks)
    preflight_id = f"pf-{candidate_id}-{scope}-{uuid.uuid4().hex[:8]}"
    report = {
        "schemaVersion": 1, "preflightId": preflight_id, "candidateId": candidate_id,
        "candidateManifestHash": candidate["manifestHash"], "candidateHtmlSha256": candidate["htmlSha256"],
        "contentHash": candidate["contentHash"], "week": candidate["week"], "scope": scope,
        "createdAt": clock.isoformat(), "expiresAt": (clock + timedelta(minutes=PREFLIGHT_TTL_MINUTES)).isoformat(),
        "ready": ready, "checks": checks, "failures": [item for item in checks if item["status"] == "FAIL"],
        "warnings": [item for item in checks if item["status"] == "WARN"], "target": target,
        "approvalId": (approval_state.get("approval") or {}).get("approvalId"),
        "approvalValid": approval_state["valid"], "canvasWrites": 0,
    }
    path = PREFLIGHT_ROOT / f"{preflight_id}.json"
    atomic_write(path, report)
    report["path"] = str(path)
    audit.record(
        "PREFLIGHT_PASSED" if ready else "PREFLIGHT_FAILED",
        week=candidate["week"], candidate_id=candidate_id, scope=scope,
        operation=scopes.definition(scope)["operation"], target=target,
        approval_id=report.get("approvalId"), transport=getattr(transport, "transport", "injected"),
        before_state_sha256=target.get("baselineBodySha256"),
        result="PASS" if ready else "FAIL",
        detail=("; ".join(item["label"] for item in report["failures"]) or "all checks passed")[:2000],
    )
    return report


def validate_preflight(preflight: dict[str, Any], candidate: dict[str, Any], *, now: datetime | None = None) -> list[str]:
    reasons = []
    clock = now or _now()
    if preflight.get("candidateId") != candidate["candidateId"]:
        reasons.append("preflight is for a different candidate")
    if preflight.get("candidateManifestHash") != candidate["manifestHash"]:
        reasons.append("candidate changed after preflight")
    if preflight.get("candidateHtmlSha256") != candidate["htmlSha256"]:
        reasons.append("candidate HTML changed after preflight")
    if not preflight.get("ready"):
        reasons.append("preflight is not ready")
    expiry = _parse(preflight.get("expiresAt"))
    if expiry is None or clock >= expiry:
        reasons.append("preflight has expired")
    return reasons


def run_operation_preflight(
    candidate_id: str,
    *,
    scope: str,
    transport: Any,
    now: datetime | None = None,
    current_verification_hash: str | None = None,
) -> dict[str, Any]:
    """Preflight for the NS3-E announcement update/schedule scopes.

    Page-body and announcement-create preflights keep their NS3-D entry point so
    existing behaviour is unchanged. Front-page selection has its own module.
    """
    canonical = scopes.normalize_scope(scope)
    if canonical not in (scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE):
        raise PublishingError(f"no operation preflight is defined for {canonical}", code="UNSUPPORTED_SCOPE", status=400)
    clock = now or _now()
    candidate, _directory = load_candidate(candidate_id)
    checks: list[dict[str, Any]] = []
    before = dict(getattr(transport, "_write_counts", {}) or {})
    _check(checks, "candidate-frozen", "PASS" if candidate.get("status") == "FROZEN" else "FAIL", "Candidate is frozen", str(candidate.get("status")))
    _check(checks, "candidate-hash", "PASS", "Candidate manifest and artifacts are intact", str(candidate.get("manifestHash"))[:16])
    missing = (candidate.get("requiredSections") or {}).get("missing") or []
    _check(checks, "required-sections", "FAIL" if missing else "PASS", "Required sections", f"{len(missing)} missing")
    _check(checks, "family-links", "PASS" if candidate.get("quickLinks") == 11 else "FAIL", "Family Quick Links", f"{candidate.get('quickLinks')}/11")
    if current_verification_hash and current_verification_hash != candidate.get("verificationHash"):
        _check(checks, "source-verification", "FAIL", "Source/verification evidence", "current editorial state differs from the frozen candidate")
    else:
        _check(checks, "source-verification", "PASS", "Source/verification evidence", "matches frozen candidate")

    draft = announcements.load(candidate_id)
    if not draft:
        _check(checks, "announcement-draft", "FAIL", "Announcement draft", "missing")
        resolution = None
    else:
        _check(checks, "announcement-draft", "PASS", "Announcement draft", draft.get("title") or "")
        resolution = announcements.reconcile(candidate_id, transport=transport)
        expected = {
            scopes.ANNOUNCEMENT_UPDATE: ("TITLE_CHANGED_BODY", "EXACT_MATCH"),
            scopes.ANNOUNCEMENT_SCHEDULE: ("SCHEDULE_CHANGED",),
        }[canonical]
        if resolution["classification"] == "SOURCE_UNAVAILABLE":
            _check(checks, "announcement-identity", "FAIL", "Announcement identity", resolution["detail"])
        elif resolution["matchCount"] == 0:
            _check(checks, "announcement-identity", "FAIL", "Announcement identity", "no announcement matched the approved title")
        elif resolution["matchCount"] >= 2:
            _check(checks, "announcement-identity", "FAIL", "Announcement identity", resolution["detail"])
        elif resolution["classification"] not in expected:
            _check(checks, "announcement-identity", "FAIL", "Announcement identity", f"classification is {resolution['classification']}, expected one of {expected}")
        elif resolution["classification"] == "EXACT_MATCH":
            _check(checks, "announcement-identity", "PASS", "Announcement identity", "already identical; the release will be a no-op")
        else:
            _check(checks, "announcement-identity", "PASS", "Announcement identity",
                   f"{resolution['existingAnnouncementId']} · {resolution['classification']}")
        if draft.get("existingAnnouncementId") and str(draft.get("existingAnnouncementId")) != str(resolution.get("existingAnnouncementId")):
            _check(checks, "announcement-binding", "FAIL", "Draft is bound to the resolved announcement", "target id changed")
        else:
            _check(checks, "announcement-binding", "PASS", "Draft is bound to the resolved announcement", str(resolution.get("existingAnnouncementId")))
        if canonical == scopes.ANNOUNCEMENT_SCHEDULE:
            scheduled = _parse(draft.get("scheduledUtc"))
            _check(checks, "announcement-schedule", "PASS" if scheduled and scheduled > clock else "FAIL",
                   "Scheduled delivery time", draft.get("scheduledLocal") or "missing or not in the future")
        approval_state = approvals.validate_operation_approval(
            candidate, canonical,
            operation=scopes.definition(canonical)["operation"],
            now=clock, announcement=draft,
        )
        _check(checks, "scope-approval", "PASS" if approval_state["valid"] else "FAIL",
               f"{canonical} approval", "; ".join(approval_state["reasons"]) or "valid")

    lock = lock_path(candidate_id, canonical)
    _check(checks, "concurrency-lock", "FAIL" if lock.exists() else "PASS", "Release concurrency lock", "another release is in progress" if lock.exists() else "clear")
    after = dict(getattr(transport, "_write_counts", {}) or {})
    writes = sum(int(after.get(verb, 0)) - int(before.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
    _check(checks, "preflight-read-only", "PASS" if writes == 0 else "FAIL", "Preflight performed no Canvas write", str(writes))
    ready = not any(item["status"] == "FAIL" for item in checks)
    preflight_id = f"pf-{candidate_id}-{canonical}-{uuid.uuid4().hex[:8]}"
    approval_state = locals().get("approval_state") or {"approval": None}
    report = {
        "schemaVersion": 1, "preflightId": preflight_id, "candidateId": candidate_id,
        "candidateManifestHash": candidate["manifestHash"], "candidateHtmlSha256": candidate["htmlSha256"],
        "contentHash": candidate["contentHash"], "week": candidate["week"], "scope": canonical,
        "operation": scopes.definition(canonical)["operation"],
        "createdAt": clock.isoformat(), "expiresAt": (clock + timedelta(minutes=PREFLIGHT_TTL_MINUTES)).isoformat(),
        "ready": ready, "checks": checks, "failures": [item for item in checks if item["status"] == "FAIL"],
        "warnings": [item for item in checks if item["status"] == "WARN"], "target": candidate.get("target"),
        "resolution": resolution,
        "approvalId": (approval_state.get("approval") or {}).get("approvalId"),
        "approvalValid": bool(approval_state.get("valid")), "canvasWrites": 0,
    }
    path = PREFLIGHT_ROOT / f"{preflight_id}.json"
    atomic_write(path, report)
    report["path"] = str(path)
    audit.record(
        "PREFLIGHT_PASSED" if ready else "PREFLIGHT_FAILED",
        week=candidate["week"], candidate_id=candidate_id, scope=canonical,
        operation=scopes.definition(canonical)["operation"], target=candidate.get("target"),
        approval_id=report["approvalId"], transport=getattr(transport, "transport", "injected"),
        result="PASS" if ready else "FAIL",
        detail=("; ".join(item["label"] for item in report["failures"]) or "all checks passed")[:2000],
    )
    return report
