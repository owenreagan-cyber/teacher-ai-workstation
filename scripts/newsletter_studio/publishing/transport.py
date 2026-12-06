"""Secure production transport boundary for NS3-E (not activated).

The point of this module is to make the *shape* of live authority reviewable
while keeping it unreachable. Three independent barriers must all be true for a
live mutation, and only the first two can exist in this build:

1. A separate, short-lived release authorization issued by the trusted approval
   boundary, bound to candidate, content, verification, course, object,
   operation, expiry, and expected before-state.
2. A transport constructed with that authorization and an exact course/object
   allowlist, with replay protection and audit-before/audit-after.
3. ``BUILD_SUPPORTS_LIVE_WRITES`` — a source constant compiled into this build.
   It is ``False``. No environment variable, feature flag, CLI switch, browser
   request, or local config file can change a module constant at runtime, so no
   local toggle can enable live writes.

``build_transport`` therefore raises for every production request. That is the
deliberate NS3-E outcome: an auditable authorization contract plus fake
transport contract tests, not an activated write path.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.canvas_llm_deploy.client import DeployClient, FakeDeployClient
from scripts.newsletter_studio.publishing import scopes
from scripts.newsletter_studio.publishing.models import (
    PUBLISH_ROOT,
    PublishingError,
    _now,
    atomic_write,
    load_candidate,
    sha_text,
)

# Source constant. Never read from the environment, a config file, or argv.
# Changing this requires a reviewed code change plus a separate activation
# mission; that is the trust boundary NS3-E establishes.
BUILD_SUPPORTS_LIVE_WRITES = False

AUTHORIZATION_ROOT = PUBLISH_ROOT / "authorizations"
AUTHORIZATION_TTL_SECONDS = 300

LIVE_ACTIVATION_BLOCKERS = (
    "BUILD_SUPPORTS_LIVE_WRITES is False in this build",
    "NS3-D LIVE_WRITES_DISABLED guard remains active for ordinary application paths",
    "no owner-authorized live release mission has been executed",
    "the production transport requires a short-lived release authorization that this build refuses to issue",
)


class LiveTransportUnavailable(PublishingError):
    def __init__(self, message: str, *, code: str = "LIVE_TRANSPORT_UNAVAILABLE") -> None:
        super().__init__(message, code=code, status=403)


class OperationNotAuthorized(PublishingError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="OPERATION_NOT_AUTHORIZED", status=403)


@dataclass(frozen=True)
class ReleaseAuthorization:
    """Immutable, single-use authorization for exactly one Canvas operation."""

    authorizationId: str
    candidateId: str
    manifestHash: str
    htmlSha256: str
    contentHash: str
    verificationHash: str
    scope: str
    operation: str
    courseId: int
    objectId: str
    objectSlug: str
    beforeStateSha256: str
    approvalId: str
    approvalNonceSha256: str
    issuedAt: str
    expiresAt: str
    issuer: str = "trusted-approval-boundary"
    activationBuild: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "authorizationId": self.authorizationId,
            "candidateId": self.candidateId,
            "manifestHash": self.manifestHash,
            "htmlSha256": self.htmlSha256,
            "contentHash": self.contentHash,
            "verificationHash": self.verificationHash,
            "scope": self.scope,
            "operation": self.operation,
            "courseId": self.courseId,
            "objectId": self.objectId,
            "objectSlug": self.objectSlug,
            "beforeStateSha256": self.beforeStateSha256,
            "approvalId": self.approvalId,
            "approvalNonceSha256": self.approvalNonceSha256,
            "issuedAt": self.issuedAt,
            "expiresAt": self.expiresAt,
            "issuer": self.issuer,
            "activationBuild": self.activationBuild,
            "metadata": self.metadata,
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "ReleaseAuthorization":
        return cls(
            authorizationId=str(record["authorizationId"]),
            candidateId=str(record["candidateId"]),
            manifestHash=str(record["manifestHash"]),
            htmlSha256=str(record["htmlSha256"]),
            contentHash=str(record["contentHash"]),
            verificationHash=str(record["verificationHash"]),
            scope=str(record["scope"]),
            operation=str(record["operation"]),
            courseId=int(record["courseId"]),
            objectId=str(record["objectId"]),
            objectSlug=str(record.get("objectSlug") or ""),
            beforeStateSha256=str(record.get("beforeStateSha256") or ""),
            approvalId=str(record["approvalId"]),
            approvalNonceSha256=str(record["approvalNonceSha256"]),
            issuedAt=str(record["issuedAt"]),
            expiresAt=str(record["expiresAt"]),
            issuer=str(record.get("issuer") or "trusted-approval-boundary"),
            activationBuild=bool(record.get("activationBuild")),
            metadata=dict(record.get("metadata") or {}),
        )


@dataclass(frozen=True)
class TransportAllowlist:
    """Exact course and object allowlisting for one authorization."""

    courseIds: tuple[int, ...]
    objectIds: tuple[str, ...]
    operations: tuple[str, ...]

    @classmethod
    def for_authorization(cls, authorization: ReleaseAuthorization) -> "TransportAllowlist":
        return cls(
            courseIds=(int(authorization.courseId),),
            objectIds=(str(authorization.objectId),),
            operations=(str(authorization.operation),),
        )

    def assert_allowed(self, *, course_id: int, object_id: str | None, operation: str) -> None:
        if int(course_id) not in self.courseIds:
            raise OperationNotAuthorized(f"course {course_id} is not allowlisted for this release")
        if object_id is not None and str(object_id) not in self.objectIds:
            raise OperationNotAuthorized(f"object {object_id} is not allowlisted for this release")
        if str(operation) not in self.operations:
            raise OperationNotAuthorized(f"operation {operation} is not allowlisted for this release")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def authorization_path(authorization_id: str) -> Path:
    return AUTHORIZATION_ROOT / f"{authorization_id}.json"


def consumed_path(authorization_id: str) -> Path:
    return AUTHORIZATION_ROOT / "consumed" / f"{authorization_id}.json"


def issue_authorization(
    candidate_id: str,
    *,
    scope: str,
    approval: dict[str, Any],
    object_id: str | None = None,
    object_slug: str | None = None,
    before_state_sha256: str | None = None,
    ttl_seconds: int = AUTHORIZATION_TTL_SECONDS,
    now: datetime | None = None,
) -> ReleaseAuthorization:
    """Convert a validated approval into a short-lived single-use authorization.

    This is the "trusted approval boundary" the transport requires. It is still
    only a contract in NS3-E: ``build_transport`` refuses to construct a live
    transport from it.
    """
    canonical = scopes.normalize_scope(scope)
    candidate, _directory = load_candidate(candidate_id)
    expected_operation = scopes.definition(canonical)["operation"]
    operation = scopes.canonical_operation(approval.get("operation"))
    if operation != expected_operation:
        raise OperationNotAuthorized(f"approval covers {operation}, not {expected_operation}")
    if approval.get("candidateId") != candidate_id:
        raise OperationNotAuthorized("approval is bound to a different candidate")
    if approval.get("candidateManifestHash") != candidate["manifestHash"]:
        raise OperationNotAuthorized("candidate changed after approval")
    clock = now or datetime.now(timezone.utc)
    target = candidate.get("target") or {}
    authorization = ReleaseAuthorization(
        authorizationId=f"auth-{uuid.uuid4().hex}",
        candidateId=candidate_id,
        manifestHash=candidate["manifestHash"],
        htmlSha256=candidate["htmlSha256"],
        contentHash=candidate["contentHash"],
        verificationHash=candidate["verificationHash"],
        scope=canonical,
        operation=operation,
        courseId=int(approval.get("courseId") or target.get("courseId") or 0),
        objectId=str(object_id or approval.get("pageId") or target.get("pageId") or ""),
        objectSlug=str(object_slug or approval.get("pageSlug") or target.get("pageSlug") or ""),
        beforeStateSha256=str(before_state_sha256 or approval.get("expectedBeforeStateSha256") or ""),
        approvalId=str(approval.get("approvalId") or ""),
        approvalNonceSha256=sha_text(str(approval.get("nonce") or "")),
        issuedAt=clock.isoformat(),
        expiresAt=(clock + timedelta(seconds=int(ttl_seconds))).isoformat(),
        activationBuild=bool(BUILD_SUPPORTS_LIVE_WRITES),
        metadata={"issuedFor": "single-use release operation"},
    )
    atomic_write(authorization_path(authorization.authorizationId), authorization.to_record())
    return authorization


def load_authorization(authorization_id: str) -> dict[str, Any] | None:
    path = authorization_path(authorization_id)
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def validate_authorization(
    authorization: ReleaseAuthorization | dict[str, Any],
    *,
    candidate_id: str,
    scope: str,
    operation: str,
    course_id: int,
    object_id: str,
    before_state_sha256: str | None = None,
    now: datetime | None = None,
) -> list[str]:
    record = authorization if isinstance(authorization, dict) else authorization.to_record()
    clock = now or datetime.now(timezone.utc)
    canonical = scopes.normalize_scope(scope)
    reasons: list[str] = []
    candidate, _directory = load_candidate(candidate_id)
    if record.get("candidateId") != candidate_id:
        reasons.append("authorization is for a different candidate")
    if record.get("manifestHash") != candidate["manifestHash"]:
        reasons.append("candidate manifest changed after authorization")
    if record.get("htmlSha256") != candidate["htmlSha256"]:
        reasons.append("candidate HTML changed after authorization")
    if record.get("contentHash") != candidate["contentHash"]:
        reasons.append("candidate content hash changed after authorization")
    if record.get("verificationHash") != candidate["verificationHash"]:
        reasons.append("source verification changed after authorization")
    if record.get("scope") != canonical:
        reasons.append(f"authorization scope is {record.get('scope')}, not {canonical}")
    if scopes.canonical_operation(record.get("operation")) != scopes.canonical_operation(operation):
        reasons.append("authorization does not cover the requested operation")
    if int(record.get("courseId") or 0) != int(course_id):
        reasons.append("authorization course does not match the request")
    if str(record.get("objectId")) != str(object_id):
        reasons.append("authorization object does not match the request")
    before = record.get("beforeStateSha256")
    if before:
        if not before_state_sha256:
            reasons.append("the request has no before-state fingerprint to compare")
        elif before != before_state_sha256:
            reasons.append("the live before-state changed after authorization")
    else:
        reasons.append("authorization has no before-state fingerprint")
    expiry = _parse(record.get("expiresAt"))
    if expiry is None:
        reasons.append("authorization expiry is missing or malformed")
    elif clock >= expiry:
        reasons.append("authorization has expired")
    if consumed_path(str(record.get("authorizationId"))).exists():
        reasons.append("authorization has already been consumed")
    if not record.get("activationBuild"):
        reasons.append("authorization was not issued by a live-write-enabled build")
    return reasons


def consume_authorization(authorization: ReleaseAuthorization | dict[str, Any], *, actor: str = "transport") -> Path:
    record = authorization if isinstance(authorization, dict) else authorization.to_record()
    authorization_id = str(record.get("authorizationId") or "")
    if not authorization_id:
        raise OperationNotAuthorized("authorization id is missing")
    path = consumed_path(authorization_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise OperationNotAuthorized("authorization replay detected") from exc
    os.write(fd, json.dumps({
        "authorizationId": authorization_id,
        "consumedAt": _now(),
        "actor": actor,
        "approvalNonceSha256": record.get("approvalNonceSha256"),
    }).encode("utf-8"))
    os.close(fd)
    return path


class GuardedProductionTransport:
    """A live transport that cannot be constructed in this build.

    It exists so review can read the intended contract and so tests can prove
    that construction always fails closed — even with a valid-looking
    authorization and every local flag set.
    """

    transport = "live"

    def __init__(
        self,
        *,
        authorization: ReleaseAuthorization | dict[str, Any] | None,
        client: DeployClient | None = None,
        now: datetime | None = None,
    ) -> None:
        raise LiveTransportUnavailable(
            "Live Canvas transport is not activated in NS3-E. "
            "A short-lived release authorization and a live-write-enabled build are both required. "
            "No write was attempted.",
            code="LIVE_WRITES_DISABLED",
        )


def describe_activation() -> dict[str, Any]:
    return {
        "liveWritesEnabled": False,
        "buildSupportsLiveWrites": BUILD_SUPPORTS_LIVE_WRITES,
        "authorizationTtlSeconds": AUTHORIZATION_TTL_SECONDS,
        "blockers": list(LIVE_ACTIVATION_BLOCKERS),
        "mode": "SIMULATION / LIVE DISABLED",
    }


def local_live_activation_requested() -> list[str]:
    """Return any local signal that *looks* like it requests live writes.

    These signals are reported for the audit trail and are deliberately ignored
    by ``build_transport``. A local flag must never grant authority.
    """
    signals = []
    for name in (
        "NEWSLETTER_STUDIO_LIVE", "NEWSLETTER_STUDIO_LIVE_WRITES", "CANVAS_LLM_LIVE_WRITES",
        "CANVAS_LLM_DEPLOYMENT_MODE", "LIVE", "PRODUCTION",
    ):
        value = os.environ.get(name)
        if value and value.strip().lower() in ("1", "true", "yes", "on", "live", "production"):
            signals.append(f"{name}={value}")
    return signals


def build_transport(
    *,
    mode: str = "fake",
    fake: DeployClient | None = None,
    authorization: ReleaseAuthorization | dict[str, Any] | None = None,
    client: DeployClient | None = None,
) -> DeployClient:
    """Return a fake transport, or fail closed for any production request.

    Dependency injection only. There is no module-level writable Canvas
    singleton, and production construction has no success path in this build.
    """
    requested = str(mode or "").strip().lower()
    if requested in ("fake", "simulation", "dry-run", "dry_run"):
        return fake if fake is not None else FakeDeployClient(courses={})
    if requested in ("live", "production", "prod"):
        # Report what a reviewer would want to see, then refuse. Do not branch on
        # any of these signals: they carry no authority.
        _signals = local_live_activation_requested()
        raise LiveTransportUnavailable(
            "Production transport construction is refused. "
            f"Build support: {BUILD_SUPPORTS_LIVE_WRITES}. "
            "Local flags, environment variables, and UI toggles cannot authorize live Canvas writes.",
            code="LIVE_WRITES_DISABLED",
        )
    raise PublishingError(f"unknown transport mode: {mode}", code="BAD_TRANSPORT_MODE", status=400)


def assert_live_writes_disabled(*, live_requested: bool) -> None:
    """Shared fail-closed guard used by every release entry point."""
    if live_requested:
        raise LiveTransportUnavailable(
            "Live Canvas publication is disabled in NS3-E. No write was attempted.",
            code="LIVE_WRITES_DISABLED",
        )


def contract_report() -> dict[str, Any]:
    """Static contract summary for status scripts and documentation."""
    return {
        "buildSupportsLiveWrites": BUILD_SUPPORTS_LIVE_WRITES,
        "liveWritesEnabled": False,
        "authorizationTtlSeconds": AUTHORIZATION_TTL_SECONDS,
        "scopes": scopes.describe(),
        "bindings": [
            "candidateId", "manifestHash", "htmlSha256", "contentHash", "verificationHash",
            "courseId", "objectId", "operation", "expiresAt", "beforeStateSha256",
        ],
        "replayProtection": "single-use authorization id + consumed marker",
        "allowlisting": "exact course id + exact object id + exact operation",
        "activationBlockers": list(LIVE_ACTIVATION_BLOCKERS),
    }
