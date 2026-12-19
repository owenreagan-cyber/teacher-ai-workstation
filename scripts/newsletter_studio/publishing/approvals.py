"""Scope-specific teacher approvals bound to a frozen candidate (NS3-D/NS3-E).

NS3-D recorded one approval per broad scope (``page``, ``announcement``).
NS3-E adds operation-specific scopes (see ``scopes.py``), a single-use nonce,
an explicit before-state binding, and a separate front-page/rollback/update
scope so approvals are never interchangeable.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import scopes
from scripts.newsletter_studio.publishing.models import APPROVAL_ROOT, PublishingError, _now, atomic_write, durable_exclusive_write, load_candidate, sha_payload

APPROVAL_TTL_MINUTES = 24 * 60
PAGE_SCOPE = "page"
ANNOUNCEMENT_SCOPE = "announcement"
ROLLBACK_SCOPE = "rollback"


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def approval_path(candidate_id: str, scope: str) -> Path:
    return APPROVAL_ROOT / f"{candidate_id}-{scope}.json"


def announcement_hash(announcement: dict[str, Any]) -> str:
    return sha_payload({
        "courseId": announcement.get("courseId"), "title": announcement.get("title"),
        "body": announcement.get("body"), "messageHtml": announcement.get("messageHtml"),
        "scheduledUtc": announcement.get("scheduledUtc"),
        "scheduledLocal": announcement.get("scheduledLocal"), "policy": announcement.get("policy"),
    })


def _base_record(candidate: dict[str, Any], scope: str, approver: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "schemaVersion": 1, "approvalId": f"appr-{candidate['candidateId']}-{scope}-{uuid.uuid4().hex[:8]}",
        "candidateId": candidate["candidateId"], "scope": scope, "status": "APPROVED",
        "candidateManifestHash": candidate["manifestHash"], "candidateHtmlSha256": candidate["htmlSha256"],
        "contentHash": candidate["contentHash"], "verificationHash": candidate["verificationHash"],
        "courseId": (candidate.get("target") or {}).get("courseId"),
        "pageId": (candidate.get("target") or {}).get("pageId"),
        "pageSlug": (candidate.get("target") or {}).get("pageSlug"),
        "operation": "UPDATE_PAGE" if scope == PAGE_SCOPE else scope.upper(),
        "nonce": uuid.uuid4().hex,
        "approvedBy": approver or "teacher", "approvedAt": now.isoformat(),
        "expiresAt": (now + timedelta(minutes=APPROVAL_TTL_MINUTES)).isoformat(), "history": [],
    }


def approve_page(candidate_id: str, *, approver: str = "teacher") -> dict[str, Any]:
    candidate, _directory = load_candidate(candidate_id)
    if candidate.get("status") != "FROZEN":
        raise PublishingError("Only a frozen candidate can be approved.", code="CANDIDATE_NOT_FROZEN", status=409)
    target = candidate.get("target") or {}
    if target.get("pageId") is None:
        raise PublishingError("Cannot approve: the existing Canvas page identity is unresolved.", code="TARGET_UNRESOLVED", status=409)
    if target.get("frontPage") is True:
        raise PublishingError("Front-page selection requires a separate scope-specific approval.", code="FRONT_PAGE_SCOPE", status=409)
    record = _base_record(candidate, PAGE_SCOPE, approver)
    record["targetNote"] = "approval based on read-only Canvas identity" if target.get("liveVerified") else "approval based on local read-only baseline; live preflight required"
    record["operation"] = "UPDATE_PAGE"
    record["scopeDescription"] = "Update the existing Homeroom weekly page body."
    record["history"].append({"at": record["approvedAt"], "action": "approve", "by": record["approvedBy"]})
    atomic_write(approval_path(candidate_id, PAGE_SCOPE), record)
    return record


def approve_announcement(candidate_id: str, announcement: dict[str, Any], *, approver: str = "teacher") -> dict[str, Any]:
    candidate, _directory = load_candidate(candidate_id)
    if candidate.get("status") != "FROZEN":
        raise PublishingError("Only a frozen candidate can be approved.", code="CANDIDATE_NOT_FROZEN", status=409)
    if not announcement.get("title") or not announcement.get("body"):
        raise PublishingError("Announcement title and body are required.", code="BAD_ANNOUNCEMENT")
    record = _base_record(candidate, ANNOUNCEMENT_SCOPE, approver)
    record["operation"] = "CREATE_ANNOUNCEMENT"
    record["announcement"] = {
        "title": announcement["title"], "body": announcement["body"],
        "messageHtml": announcement.get("messageHtml"),
        "courseId": announcement.get("courseId") or (candidate.get("target") or {}).get("courseId"),
        "scheduledUtc": announcement.get("scheduledUtc"), "scheduledLocal": announcement.get("scheduledLocal"),
        "policy": announcement.get("policy") or "create_if_new",
    }
    record["announcementHash"] = announcement_hash(record["announcement"])
    record["scopeDescription"] = "Create one Homeroom announcement after separate review."
    record["history"].append({"at": record["approvedAt"], "action": "approve", "by": record["approvedBy"]})
    atomic_write(approval_path(candidate_id, ANNOUNCEMENT_SCOPE), record)
    return record


def load_approval(candidate_id: str, scope: str) -> dict[str, Any] | None:
    path = approval_path(candidate_id, scope)
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def revoke(candidate_id: str, scope: str, *, actor: str = "teacher", reason: str = "") -> dict[str, Any]:
    record = load_approval(candidate_id, scope)
    if not record:
        raise PublishingError("Approval not found.", code="APPROVAL_NOT_FOUND", status=404)
    record["status"] = "REVOKED"
    record["revokedAt"] = _now()
    record["history"].append({"at": record["revokedAt"], "action": "revoke", "by": actor, "reason": reason})
    atomic_write(approval_path(candidate_id, scope), record)
    return record


def validate_approval(
    candidate: dict[str, Any], scope: str, *, now: datetime | None = None,
    current_target: dict[str, Any] | None = None,
    current_verification_hash: str | None = None,
    current_announcement: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = load_approval(candidate["candidateId"], scope)
    clock = now or datetime.now(timezone.utc)
    reasons: list[str] = []
    if not record:
        return {"valid": False, "reasons": ["approval record missing"], "approval": None}
    if record.get("status") != "APPROVED":
        reasons.append(f"approval status is {record.get('status')}")
    if record.get("candidateId") != candidate["candidateId"]:
        reasons.append("approval is for a different candidate")
    if record.get("candidateManifestHash") != candidate["manifestHash"]:
        reasons.append("candidate manifest changed after approval")
    if record.get("candidateHtmlSha256") != candidate["htmlSha256"]:
        reasons.append("candidate HTML changed after approval")
    if record.get("contentHash") != candidate["contentHash"]:
        reasons.append("candidate content hash changed after approval")
    if current_verification_hash and record.get("verificationHash") != current_verification_hash:
        reasons.append("editorial verification state changed after approval")
    elif record.get("verificationHash") != candidate["verificationHash"]:
        reasons.append("approval verification hash does not match candidate")
    expiry = _parse(record.get("expiresAt"))
    if expiry is None:
        reasons.append("approval expiry is missing or malformed")
    elif clock >= expiry:
        reasons.append("approval has expired")
    if scope == PAGE_SCOPE:
        if record.get("operation") != "UPDATE_PAGE":
            reasons.append("approval does not cover UPDATE_PAGE")
        target = current_target or candidate.get("target") or {}
        if record.get("courseId") != target.get("courseId"):
            reasons.append("approval course does not match current target")
        if str(record.get("pageId")) != str(target.get("pageId")):
            reasons.append("approval page does not match current target")
        if record.get("pageSlug") != target.get("pageSlug"):
            reasons.append("approval slug does not match current target")
    elif scope == ANNOUNCEMENT_SCOPE:
        if record.get("operation") != "CREATE_ANNOUNCEMENT":
            reasons.append("approval does not cover CREATE_ANNOUNCEMENT")
        approved = record.get("announcement") or {}
        if record.get("announcementHash") != announcement_hash(approved):
            reasons.append("approved announcement contents changed")
        if current_announcement is not None and announcement_hash(current_announcement) != announcement_hash(approved):
            reasons.append("the announcement draft changed after approval")
    elif scope == ROLLBACK_SCOPE:
        if record.get("operation") != "RESTORE_PAGE":
            reasons.append("approval does not cover RESTORE_PAGE")
    else:
        reasons.append("unknown approval scope")
    return {"valid": not reasons, "reasons": reasons, "approval": record}


# --------------------------------------------------------------------------- NS3-E operation approvals


CONSUMED_ROOT = APPROVAL_ROOT / "consumed"
NONCE_RE = re.compile(r"[a-f0-9]{32}")


def consumed_path(nonce: str) -> Path:
    value = str(nonce or "")
    if not NONCE_RE.fullmatch(value):
        raise PublishingError("approval nonce is invalid", code="BAD_APPROVAL_NONCE", status=409)
    return CONSUMED_ROOT / f"{value}.json"


def nonce_consumed(nonce: str | None) -> bool:
    if not nonce:
        return True
    return consumed_path(str(nonce)).exists()


def consume_nonce(record: dict[str, Any], *, actor: str = "release") -> Path:
    """Mark an approval nonce used exactly once.

    Uses ``O_CREAT|O_EXCL`` so two concurrent releases cannot both consume the
    same nonce. The presence of any consumed marker is proof of replay.
    """
    nonce = str(record.get("nonce") or "")
    if not nonce:
        raise PublishingError("approval has no nonce and cannot be consumed", code="APPROVAL_NONCE_MISSING", status=409)
    path = consumed_path(nonce)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {
            "nonce": nonce,
            "approvalId": record.get("approvalId"),
            "consumedAt": _now(),
            "actor": actor,
        })
    except FileExistsError as exc:
        raise PublishingError("approval nonce has already been used; obtain a new approval", code="APPROVAL_REPLAY", status=409) from exc
    return path


def announcement_binding(announcement: dict[str, Any]) -> dict[str, Any]:
    """The exact announcement fields an approval binds."""
    return {
        "title": announcement.get("title"),
        "body": announcement.get("body"),
        "messageHtml": announcement.get("messageHtml"),
        "courseId": announcement.get("courseId"),
        "scheduledUtc": announcement.get("scheduledUtc"),
        "scheduledLocal": announcement.get("scheduledLocal"),
        "policy": announcement.get("policy"),
        "existingAnnouncementId": announcement.get("existingAnnouncementId"),
        "beforeMessageSha256": announcement.get("beforeMessageSha256"),
        "beforeScheduledUtc": announcement.get("beforeScheduledUtc"),
    }


def _parse_iso(value: str | None) -> datetime | None:
    return _parse(value)


def approve_operation(
    candidate_id: str,
    scope: str,
    *,
    operation: str | None = None,
    approver: str = "teacher",
    announcement: dict[str, Any] | None = None,
    expected_before_state_sha256: str | None = None,
    front_page_request: bool = False,
    current_front_page_id: str | None = None,
    release_id: str | None = None,
    backup_sha256: str | None = None,
    ttl_minutes: int | None = None,
) -> dict[str, Any]:
    """Create a short-lived, single-use, operation-specific approval."""
    canonical = scopes.normalize_scope(scope)
    expected_operation = scopes.assert_operation(canonical, operation or scopes.definition(canonical)["operation"])
    candidate, _directory = load_candidate(candidate_id)
    if candidate.get("status") != "FROZEN":
        raise PublishingError("Only a frozen candidate can be approved.", code="CANDIDATE_NOT_FROZEN", status=409)
    target = candidate.get("target") or {}
    now = datetime.now(timezone.utc)
    ttl = int(ttl_minutes if ttl_minutes is not None else scopes.definition(canonical)["ttlMinutes"])
    record = {
        "schemaVersion": 2,
        "approvalId": f"appr-{candidate['candidateId']}-{canonical}-{uuid.uuid4().hex[:8]}",
        "candidateId": candidate["candidateId"],
        "scope": canonical,
        "canonicalScope": canonical,
        "operation": expected_operation,
        "status": "APPROVED",
        "nonce": uuid.uuid4().hex,
        "candidateManifestHash": candidate["manifestHash"],
        "candidateHtmlSha256": candidate["htmlSha256"],
        "contentHash": candidate["contentHash"],
        "verificationHash": candidate["verificationHash"],
        "approvedBy": approver or "teacher",
        "approvedAt": now.isoformat(),
        "expiresAt": (now + timedelta(minutes=ttl)).isoformat(),
        "ttlMinutes": ttl,
        "scopeDescription": scopes.definition(canonical)["label"],
        "history": [{"at": now.isoformat(), "action": "approve", "by": approver or "teacher"}],
    }
    if scopes.definition(canonical)["targetBound"]:
        if target.get("pageId") is None:
            raise PublishingError("Cannot approve: the Canvas page identity is unresolved.", code="TARGET_UNRESOLVED", status=409)
        record.update({
            "courseId": target.get("courseId"),
            "pageId": str(target.get("pageId")),
            "pageSlug": target.get("pageSlug"),
            "pageTitle": target.get("pageTitle"),
            "expectedBeforeStateSha256": expected_before_state_sha256 or target.get("baselineBodySha256"),
        })
    if canonical == scopes.PAGE_BODY_UPDATE and target.get("frontPage") is True:
        raise PublishingError("Front-page selection requires FRONT_PAGE_SELECTION approval.", code="FRONT_PAGE_SCOPE", status=409)
    if canonical == scopes.FRONT_PAGE_BODY_UPDATE:
        if target.get("frontPage") is not True:
            raise PublishingError(
                "FRONT_PAGE_BODY_UPDATE requires a page currently designated as the Front Page.",
                code="FRONT_PAGE_TARGET_REQUIRED",
                status=409,
            )
        if target.get("published") is not True:
            raise PublishingError(
                "FRONT_PAGE_BODY_UPDATE requires a published Front Page.",
                code="FRONT_PAGE_NOT_PUBLISHED",
                status=409,
            )
        if not record.get("expectedBeforeStateSha256"):
            raise PublishingError(
                "FRONT_PAGE_BODY_UPDATE requires a before-state binding.",
                code="BEFORE_STATE_REQUIRED",
                status=409,
            )
        record["expectedFrontPage"] = True
        record["expectedPublished"] = True
        record["preserveFrontPage"] = True
    if canonical == scopes.FRONT_PAGE_SELECTION:
        if not front_page_request:
            raise PublishingError("Front-page selection must be requested explicitly.", code="FRONT_PAGE_NOT_REQUESTED", status=409)
        record["frontPageRequest"] = True
        record["currentFrontPageId"] = current_front_page_id if current_front_page_id is not None else target.get("currentFrontPageId")
    if canonical in (scopes.ANNOUNCEMENT_CREATE, scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE):
        if not announcement:
            raise PublishingError("Announcement approval requires the exact announcement draft.", code="BAD_ANNOUNCEMENT", status=409)
        if canonical != scopes.ANNOUNCEMENT_CREATE:
            existing_id = announcement.get("existingAnnouncementId")
            if not existing_id:
                raise PublishingError("This scope requires the existing announcement id.", code="ANNOUNCEMENT_TARGET_REQUIRED", status=409)
            if not announcement.get("beforeMessageSha256"):
                raise PublishingError("This scope requires the existing announcement body hash.", code="ANNOUNCEMENT_BASELINE_REQUIRED", status=409)
        if not announcement.get("title") or not announcement.get("body"):
            raise PublishingError("Announcement title and body are required.", code="BAD_ANNOUNCEMENT", status=409)
        if canonical == scopes.ANNOUNCEMENT_SCHEDULE and announcement.get("scheduledUtc") is None:
            raise PublishingError("Scheduling approval requires a proposed delivery time.", code="BAD_SCHEDULE", status=409)
        binding = announcement_binding(announcement)
        record["announcement"] = binding
        record["announcementHash"] = announcement_hash(binding)
        record["courseId"] = announcement.get("courseId") or target.get("courseId")
    if canonical == scopes.ROLLBACK_EXECUTE:
        if not release_id or not backup_sha256:
            raise PublishingError("Rollback approval requires the release id and backup hash.", code="ROLLBACK_BINDING_REQUIRED", status=409)
        record["releaseId"] = release_id
        record["backupSha256"] = backup_sha256
    atomic_write(approval_path(candidate_id, canonical), record)
    return record


def revoke_operation(candidate_id: str, scope: str, *, actor: str = "teacher", reason: str = "") -> dict[str, Any]:
    canonical = scopes.normalize_scope(scope)
    return revoke(candidate_id, canonical, actor=actor, reason=reason)


def list_approvals(candidate_id: str) -> dict[str, Any]:
    found = {}
    for scope in scopes.all_scopes():
        record = load_approval(candidate_id, scope)
        if record:
            found[scope] = record
    return found


def validate_operation_approval(
    candidate: dict[str, Any],
    scope: str,
    *,
    operation: str | None = None,
    now: datetime | None = None,
    target: dict[str, Any] | None = None,
    announcement: dict[str, Any] | None = None,
    before_state_sha256: str | None = None,
    approval: dict[str, Any] | None = None,
    require_unused_nonce: bool = True,
) -> dict[str, Any]:
    """Fail-closed validation of one operation-specific approval.

    Every reason is collected so the preflight can show the teacher exactly why
    the approval no longer authorizes the proposed operation.
    """
    canonical = scopes.normalize_scope(scope)
    expected_operation = scopes.definition(canonical)["operation"]
    wanted_operation = scopes.canonical_operation(operation or expected_operation)
    clock = now or datetime.now(timezone.utc)
    reasons: list[str] = []
    stored = load_approval(candidate["candidateId"], canonical)
    record = approval if approval is not None else stored
    if not record:
        return {"valid": False, "reasons": ["approval record missing"], "approval": None, "scope": canonical}
    if approval is not None:
        # A caller-supplied approval is only usable when it is the approval the
        # trusted boundary actually stored. This closes the injection seam.
        if not stored:
            reasons.append("approval record is not stored")
        else:
            for key in ("approvalId", "nonce", "candidateManifestHash", "expiresAt"):
                if record.get(key) != stored.get(key):
                    reasons.append("approval record does not match the stored approval")
                    break
    if record.get("status") != "APPROVED":
        reasons.append(f"approval status is {record.get('status')}")
    if record.get("candidateId") != candidate["candidateId"]:
        reasons.append("approval is for a different candidate")
    if record.get("candidateManifestHash") != candidate["manifestHash"]:
        reasons.append("candidate manifest changed after approval")
    if record.get("candidateHtmlSha256") != candidate["htmlSha256"]:
        reasons.append("candidate HTML changed after approval")
    if record.get("contentHash") != candidate["contentHash"]:
        reasons.append("candidate content hash changed after approval")
    if record.get("verificationHash") != candidate["verificationHash"]:
        reasons.append("editorial verification state changed after approval")
    record_scope = record.get("canonicalScope") or scopes.normalize_scope(record.get("scope"))
    if record_scope != canonical:
        reasons.append(f"approval scope is {record.get('scope')}, not {canonical}")
    record_operation = scopes.canonical_operation(record.get("operation"))
    if record_operation != wanted_operation:
        reasons.append(f"approval authorizes {record_operation}, not {wanted_operation}")
    expiry = _parse(record.get("expiresAt"))
    if expiry is None:
        reasons.append("approval expiry is missing or malformed")
    elif clock >= expiry:
        reasons.append("approval has expired")
    if require_unused_nonce:
        if not record.get("nonce"):
            reasons.append("approval nonce is missing")
        elif nonce_consumed(record.get("nonce")):
            reasons.append("approval nonce has already been used")
    definition = scopes.definition(canonical)
    if definition["targetBound"]:
        live_target = target or candidate.get("target") or {}
        if record.get("courseId") != live_target.get("courseId"):
            reasons.append("approval course does not match the current target")
        if str(record.get("pageId")) != str(live_target.get("pageId")):
            reasons.append("approval page does not match the current target")
        if record.get("pageSlug") != live_target.get("pageSlug"):
            reasons.append("approval slug does not match the current target")
        expected_before = record.get("expectedBeforeStateSha256")
        if expected_before and before_state_sha256 and expected_before != before_state_sha256:
            reasons.append("the live before-state changed after approval")
        if not expected_before and canonical in (
            scopes.PAGE_BODY_UPDATE, scopes.FRONT_PAGE_BODY_UPDATE, scopes.ROLLBACK_EXECUTE,
        ):
            reasons.append("approval has no before-state binding")
    if canonical == scopes.FRONT_PAGE_BODY_UPDATE:
        live_target = target or candidate.get("target") or {}
        if record.get("expectedFrontPage") is not True:
            reasons.append("approval does not preserve the Front Page designation")
        if live_target.get("frontPage") is not True:
            reasons.append("the target is not currently the Front Page")
        if record.get("expectedPublished") is not True or live_target.get("published") is not True:
            reasons.append("the Front Page published state changed or is not bound")
    if canonical == scopes.FRONT_PAGE_SELECTION:
        if not record.get("frontPageRequest"):
            reasons.append("front-page selection was not explicitly requested")
        if target is not None and str(record.get("currentFrontPageId")) != str(target.get("currentFrontPageId")):
            reasons.append("the current front page changed after approval")
    if canonical in (scopes.ANNOUNCEMENT_CREATE, scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE):
        approved = record.get("announcement") or {}
        if record.get("announcementHash") != announcement_hash(approved):
            reasons.append("approved announcement contents changed")
        if announcement is not None:
            current = announcement_binding(announcement)
            if canonical == scopes.ANNOUNCEMENT_CREATE and announcement_hash(current) != announcement_hash(approved):
                reasons.append("the announcement draft changed after approval")
            if canonical in (scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE):
                if str(current.get("existingAnnouncementId")) != str(approved.get("existingAnnouncementId")):
                    reasons.append("the announcement being edited changed after approval")
                if current.get("beforeMessageSha256") != approved.get("beforeMessageSha256"):
                    reasons.append("the existing announcement body changed after approval")
                if canonical == scopes.ANNOUNCEMENT_UPDATE and announcement_hash(current) != announcement_hash(approved):
                    reasons.append("the proposed announcement body changed after approval")
                if canonical == scopes.ANNOUNCEMENT_SCHEDULE and str(current.get("scheduledUtc")) != str(approved.get("scheduledUtc")):
                    reasons.append("the proposed delivery time changed after approval")
    if canonical == scopes.ROLLBACK_EXECUTE:
        if not record.get("releaseId"):
            reasons.append("rollback approval is not bound to a release")
        if not record.get("backupSha256"):
            reasons.append("rollback approval is not bound to a backup hash")
        if before_state_sha256 and record.get("backupSha256") != before_state_sha256:
            reasons.append("backup hash does not match the approved backup")
    return {"valid": not reasons, "reasons": reasons, "approval": record, "scope": canonical, "operation": wanted_operation}
