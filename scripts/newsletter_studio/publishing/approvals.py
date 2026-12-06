"""Scope-specific teacher approvals bound to a frozen candidate (NS3-D)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing.models import APPROVAL_ROOT, PublishingError, _now, atomic_write, load_candidate, sha_payload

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
