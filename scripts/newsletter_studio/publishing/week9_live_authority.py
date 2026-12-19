"""Production Ed25519 authorization for the NS3-T live Week 9 operation set.

This module extends the NS3-O trusted release authority to the complete Week 9
operation allowlist: page body update, Front Page selection/restore, course
folder creation, course file upload, assignment creation, and announcement
create/update/schedule.

Design rules (all enforced here, not optional):

* The signing identity is the existing owner-held Ed25519 release key. The
  verification key is the existing pinned public key. No new trust root is
  introduced and no HMAC test signer is reachable from this module.
* Every capability binds one exact operation, course, Canvas target, descriptor
  id, release-manifest fingerprint, release-scope fingerprint, payload SHA-256,
  before-state hash, optional schedule, issuer, technical nonce, issue/expiry
  window, and production artifact identity.
* Issuance is governed by the signed, stage-specific activation record. The
  scoped production path generates its technical nonce and confirmation phrase
  internally; no user-entered nonce is required. ``issue_capability`` remains
  available for legacy record verification/tests, but it also checks the signed
  activation allowlist and is not the normal release path.
* A capability is single-use. Consumption goes through the same replay
  authority used by NS3-N, so a normal ``.local`` restore cannot replay it.
* A test signer is only reachable by passing an explicit private-key path to
  the plain functions. Those capabilities never verify against the pinned key,
  so a test-signed capability cannot arm a production write.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import replay_authority as replay_authority_module
from scripts.newsletter_studio.publishing import release_authority as ed25519
from scripts.newsletter_studio.publishing.models import (
    PUBLISH_ROOT,
    PublishingError,
    _now,
    atomic_write,
    durable_exclusive_write,
    sha_payload,
    sha_text,
)

AUTHORITY_ROOT = PUBLISH_ROOT / "week9-release-authority"
SIGNATURE_ALGORITHM = "ed25519"
ISSUER = "owner-release-authority"
DEFAULT_TTL_SECONDS = 300
MAX_TTL_SECONDS = 900
CLOCK_SKEW_SECONDS = 60
CANVAS_ENVIRONMENT = "production"
MIN_APPROVAL_NONCE_LENGTH = 16

APPROVED_COURSE_IDS = frozenset({26429, 26404, 26442, 28171, 28166})

PAGE_BODY_UPDATE = "PAGE_BODY_UPDATE"
FRONT_PAGE_BODY_UPDATE = "FRONT_PAGE_BODY_UPDATE"
FRONT_PAGE_SELECTION = "FRONT_PAGE_SELECTION"
FRONT_PAGE_RESTORE = "FRONT_PAGE_RESTORE"
COURSE_FOLDER_CREATE = "COURSE_FOLDER_CREATE"
COURSE_FILE_UPLOAD = "COURSE_FILE_UPLOAD"
ASSIGNMENT_CREATE = "ASSIGNMENT_CREATE"
ANNOUNCEMENT_CREATE = "ANNOUNCEMENT_CREATE"
ANNOUNCEMENT_UPDATE = "ANNOUNCEMENT_UPDATE"
ANNOUNCEMENT_SCHEDULE = "ANNOUNCEMENT_SCHEDULE"

SCOPE_OPERATIONS = {
    PAGE_BODY_UPDATE: "UPDATE_PAGE_BODY",
    FRONT_PAGE_BODY_UPDATE: "UPDATE_FRONT_PAGE_BODY",
    FRONT_PAGE_SELECTION: "SELECT_FRONT_PAGE",
    FRONT_PAGE_RESTORE: "RESTORE_FRONT_PAGE",
    COURSE_FOLDER_CREATE: "CREATE_COURSE_FOLDER",
    COURSE_FILE_UPLOAD: "UPLOAD_COURSE_FILE",
    ASSIGNMENT_CREATE: "CREATE_ASSIGNMENT",
    ANNOUNCEMENT_CREATE: "CREATE_ANNOUNCEMENT",
    ANNOUNCEMENT_UPDATE: "UPDATE_ANNOUNCEMENT",
    ANNOUNCEMENT_SCHEDULE: "SCHEDULE_ANNOUNCEMENT",
}
ALLOWED_SCOPES = frozenset(SCOPE_OPERATIONS)

CAPABILITY_ID_RE = re.compile(r"rel-auth-[a-f0-9]{32}")
_HEX64_RE = re.compile(r"[a-f0-9]{64}")
REPLAY_IDENTITY_VERSION = 1

REQUIRED_TARGET_FIELDS = {
    PAGE_BODY_UPDATE: ("pageId", "slug", "title", "published", "frontPage"),
    FRONT_PAGE_BODY_UPDATE: (
        "pageId", "slug", "title", "published", "frontPage", "beforeSha256", "afterSha256",
    ),
    FRONT_PAGE_SELECTION: ("pageId", "slug", "title", "previousFrontPageId"),
    FRONT_PAGE_RESTORE: ("pageId", "slug", "title", "currentFrontPageId"),
    COURSE_FOLDER_CREATE: ("folderPath",),
    COURSE_FILE_UPLOAD: ("filename", "mime", "size", "sha256", "folderPath", "parentFolderPath"),
    ASSIGNMENT_CREATE: ("title", "assignmentGroupId", "assignmentGroup", "settingsSha256"),
    ANNOUNCEMENT_CREATE: ("title", "messageSha256", "published"),
    ANNOUNCEMENT_UPDATE: ("announcementId", "title", "beforeTitle", "beforeMessageSha256", "messageSha256"),
    ANNOUNCEMENT_SCHEDULE: ("announcementId", "beforeSchedule", "scheduleUtc"),
}

STRICT_BOOL_FIELDS = frozenset({"published", "frontPage"})


class Week9AuthorityError(PublishingError):
    def __init__(self, message: str, *, code: str = "WEEK9_AUTHORITY_ERROR") -> None:
        super().__init__(message, code=code, status=403)


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def capability_path(capability_id: str) -> Path:
    if not CAPABILITY_ID_RE.fullmatch(str(capability_id or "")):
        raise Week9AuthorityError("invalid capability id", code="BAD_CAPABILITY_ID")
    return AUTHORITY_ROOT / f"{capability_id}.json"


def consumed_path(capability_id: str) -> Path:
    if not CAPABILITY_ID_RE.fullmatch(str(capability_id or "")):
        raise Week9AuthorityError("invalid capability id", code="BAD_CAPABILITY_ID")
    return AUTHORITY_ROOT / "consumed" / f"{capability_id}.json"


def canonical_payload(record: dict[str, Any]) -> bytes:
    body = {key: value for key, value in record.items() if key != "signature"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def target_sha256(target: dict[str, Any]) -> str:
    return sha_payload(target)


def replay_candidate_id(
    *,
    descriptor_id: str,
    operation: str,
    course_id: int,
    release_manifest_sha256: str,
    release_scope_sha256: str | None,
    artifact_identity: str,
    release_epoch: int,
    recovery_evidence_sha256: str | None = None,
) -> str:
    """Return the signed replay identity for one authorized release epoch.

    Epoch 1 keeps the historical identity (the operation descriptor id) so every
    claim recorded before epochs existed remains effective and protected. A
    later epoch must use a distinct identity derived from the release epoch and
    every release binding, and must present independently validated recovery
    evidence. A caller cannot turn a higher epoch into a generic bypass: the
    identity is signed, re-derived during verification, and only the executor's
    validated manifest can supply the epoch and evidence.
    """
    epoch = _safe_int(release_epoch)
    if epoch is None or epoch < 1:
        raise Week9AuthorityError("release epoch must be a positive integer", code="RELEASE_EPOCH_INVALID")
    if not str(descriptor_id or ""):
        raise Week9AuthorityError("descriptor id is required for replay identity", code="DESCRIPTOR_REQUIRED")
    if epoch == 1:
        # Historical identity. It must never incorporate mutable release data,
        # or a fresh manifest could be used to sidestep the original claim.
        return str(descriptor_id)
    if not _HEX64_RE.fullmatch(str(release_scope_sha256 or "")):
        raise Week9AuthorityError(
            "a later release epoch requires a signed release scope fingerprint",
            code="RELEASE_SCOPE_REQUIRED",
        )
    if not _HEX64_RE.fullmatch(str(recovery_evidence_sha256 or "")):
        raise Week9AuthorityError(
            "a later release epoch requires validated recovery evidence",
            code="RECOVERY_EVIDENCE_REQUIRED",
        )
    return f"epoch{epoch}-" + sha_payload({
        "replayIdentityVersion": REPLAY_IDENTITY_VERSION,
        "artifactIdentity": str(artifact_identity),
        "releaseEpoch": epoch,
        "descriptorId": str(descriptor_id),
        "operation": str(operation),
        "courseId": int(course_id),
        "releaseManifestSha256": str(release_manifest_sha256),
        "releaseScopeSha256": str(release_scope_sha256),
        "recoveryEvidenceSha256": str(recovery_evidence_sha256),
    })


def confirm_phrase(scope: str, course_id: int, target: dict[str, Any], approval_nonce: str) -> str:
    key = (
        target.get("pageId")
        or target.get("filename")
        or target.get("folderPath")
        or target.get("title")
        or target.get("announcementId")
        or ""
    )
    return f"AUTHORIZE {scope} {int(course_id)} {key} {approval_nonce}"


def generate_approval_nonce() -> str:
    """Return a cryptographically secure technical nonce.

    This value binds one capability and makes the owner confirmation phrase
    unguessable. It is **not** proof of owner approval; the trusted release-scope
    authorization and the owner signing key remain the approval boundary.
    """
    return secrets.token_urlsafe(32)


def _validate_target_shape(scope: str, target: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if not isinstance(target, dict) or not target:
        return ["target is missing"]
    required = REQUIRED_TARGET_FIELDS.get(scope)
    if required is None:
        return [f"scope {scope} is not allowed"]
    allow_empty = frozenset({"beforeSchedule"})
    for field in required:
        if field not in target:
            reasons.append(f"target is missing {field}")
        elif target.get(field) in (None, "") and field not in allow_empty:
            reasons.append(f"target {field} is empty")
    for field in STRICT_BOOL_FIELDS:
        if field in target and not isinstance(target[field], bool):
            reasons.append(f"target {field} must be a boolean")
    if scope in (PAGE_BODY_UPDATE, FRONT_PAGE_BODY_UPDATE, FRONT_PAGE_SELECTION, FRONT_PAGE_RESTORE):
        page_id = str(target.get("pageId") or "")
        if not page_id.isdigit():
            reasons.append("target pageId must be numeric")
    if scope == PAGE_BODY_UPDATE:
        if target.get("frontPage") is True:
            reasons.append("PAGE_BODY_UPDATE cannot target the current front page")
        if target.get("published") is not True:
            reasons.append("PAGE_BODY_UPDATE target must be published")
    if scope == FRONT_PAGE_BODY_UPDATE:
        if target.get("frontPage") is not True:
            reasons.append("FRONT_PAGE_BODY_UPDATE target must be the current front page")
        if target.get("published") is not True:
            reasons.append("FRONT_PAGE_BODY_UPDATE target must be published")
        slug = str(target.get("slug") or "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            reasons.append("target slug is malformed")
        for field in ("beforeSha256", "afterSha256"):
            if not _HEX64_RE.fullmatch(str(target.get(field) or "")):
                reasons.append(f"target {field} must be a 64-character lowercase SHA-256")
    if scope == COURSE_FILE_UPLOAD:
        if str(target.get("mime")) != "image/png":
            reasons.append("upload MIME must be image/png")
        if not str(target.get("filename", "")).lower().endswith(".png"):
            reasons.append("upload filename must end with .png")
        size = _safe_int(target.get("size"))
        if size is None or size <= 0:
            reasons.append("upload size must be a positive integer")
        if not re.fullmatch(r"[a-f0-9]{64}", str(target.get("sha256") or "")):
            reasons.append("upload sha256 is malformed")
    if scope == ANNOUNCEMENT_SCHEDULE:
        if _parse(target.get("scheduleUtc")) is None:
            reasons.append("scheduleUtc must be an ISO-8601 timestamp with an offset")
    return reasons


def _canonical_target(target: dict[str, Any]) -> dict[str, Any]:
    return {str(key): target[key] for key in sorted(target)}


def issue_capability(
    *,
    scope: str,
    course_id: int,
    descriptor_id: str,
    target: dict[str, Any],
    payload_sha256: str,
    release_manifest_sha256: str,
    artifact_identity: str,
    approval_nonce: str,
    confirmation: str,
    before_state_sha256: str | None = None,
    schedule_utc: str | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    now: datetime | None = None,
    release_scope_sha256: str | None = None,
    release_epoch: int = 1,
    recovery_evidence_sha256: str | None = None,
) -> dict[str, Any]:
    """Issue one signed, single-use capability for exactly one operation.

    The normal production path is :func:`issue_scoped_capability`, which
    generates the technical nonce and confirmation phrase internally. This
    lower-level entrypoint remains for legacy records and tests, but it always
    checks the signed, stage-specific activation allowlist. ``private_key_path``
    is only overridden by synthetic tests, and cannot verify against the pinned
    key.
    """
    canonical_scope = str(scope or "")
    if canonical_scope not in ALLOWED_SCOPES:
        raise Week9AuthorityError(f"scope {scope} is not part of the Week 9 allowlist", code="SCOPE_NOT_ALLOWED")
    operation = SCOPE_OPERATIONS[canonical_scope]
    if int(course_id) not in APPROVED_COURSE_IDS:
        raise Week9AuthorityError(f"course {course_id} is not approved", code="COURSE_NOT_APPROVED")
    if not descriptor_id:
        raise Week9AuthorityError("descriptor id is required", code="DESCRIPTOR_REQUIRED")
    from scripts.newsletter_studio.publishing import week9_artifact

    try:
        active_activation = week9_artifact.assert_activated()
    except Exception as exc:  # noqa: BLE001 - fail closed
        raise Week9AuthorityError(
            f"production activation is not certified: {exc}",
            code="PRODUCTION_NOT_ACTIVATED",
        ) from exc
    try:
        week9_artifact.assert_operation_allowed(
            active_activation, scope=canonical_scope,
            course_id=int(course_id), descriptor_id=str(descriptor_id),
        )
    except week9_artifact.ActivationError as exc:
        raise Week9AuthorityError(str(exc), code=exc.code) from exc
    if str(artifact_identity or "") != str(active_activation.get("artifactIdentity") or ""):
        raise Week9AuthorityError(
            "artifact identity does not match the certified activation record",
            code="ARTIFACT_MISMATCH",
        )
    if active_activation.get("releaseStage") == "assets":
        from scripts.newsletter_studio.publishing import week9_stage_a

        try:
            week9_stage_a.assert_operation_target_allowed(
                descriptor_id=str(descriptor_id),
                scope=canonical_scope,
                target=target,
                payload_sha256=str(payload_sha256),
            )
        except week9_stage_a.StageAPolicyError as exc:
            raise Week9AuthorityError(str(exc), code=exc.code) from exc
    if release_scope_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", str(release_scope_sha256)):
        raise Week9AuthorityError("release scope fingerprint must be a 64-character SHA-256", code="RELEASE_SCOPE_REQUIRED")
    epoch = _safe_int(release_epoch)
    if epoch is None or epoch < 1:
        raise Week9AuthorityError("release epoch must be a positive integer", code="RELEASE_EPOCH_INVALID")
    if epoch > 1:
        if not _HEX64_RE.fullmatch(str(release_scope_sha256 or "")):
            raise Week9AuthorityError(
                "a later release epoch requires a signed release scope fingerprint",
                code="RELEASE_SCOPE_REQUIRED",
            )
        if not _HEX64_RE.fullmatch(str(recovery_evidence_sha256 or "")):
            raise Week9AuthorityError(
                "a later release epoch requires validated recovery evidence",
                code="RECOVERY_EVIDENCE_REQUIRED",
            )
    elif recovery_evidence_sha256 is not None and not _HEX64_RE.fullmatch(str(recovery_evidence_sha256)):
        raise Week9AuthorityError("recovery evidence fingerprint is malformed", code="RECOVERY_EVIDENCE_INVALID")
    if not re.fullmatch(r"[a-f0-9]{64}", str(release_manifest_sha256 or "")):
        raise Week9AuthorityError("release manifest fingerprint must be a 64-character SHA-256", code="MANIFEST_REQUIRED")
    if not re.fullmatch(r"[a-f0-9]{64}", str(payload_sha256 or "")):
        raise Week9AuthorityError("payload SHA-256 is required", code="PAYLOAD_REQUIRED")
    if not artifact_identity:
        raise Week9AuthorityError("production artifact identity is required", code="ARTIFACT_REQUIRED")
    nonce = str(approval_nonce or "")
    if len(nonce) < MIN_APPROVAL_NONCE_LENGTH or re.search(r"\s", nonce):
        raise Week9AuthorityError(
            f"approval nonce must be at least {MIN_APPROVAL_NONCE_LENGTH} non-space characters",
            code="APPROVAL_NONCE_REQUIRED",
        )
    shape = _validate_target_shape(canonical_scope, target)
    if shape:
        raise Week9AuthorityError("; ".join(shape), code="TARGET_INVALID")
    if canonical_scope in (PAGE_BODY_UPDATE, FRONT_PAGE_BODY_UPDATE, FRONT_PAGE_SELECTION, FRONT_PAGE_RESTORE, ANNOUNCEMENT_UPDATE):
        if not re.fullmatch(r"[a-f0-9]{64}", str(before_state_sha256 or "")):
            raise Week9AuthorityError("before-state SHA-256 is required by this scope", code="BEFORE_STATE_REQUIRED")
    if canonical_scope == FRONT_PAGE_BODY_UPDATE:
        if str(before_state_sha256) != str(target.get("beforeSha256")):
            raise Week9AuthorityError("before-state SHA-256 does not match the signed target", code="BEFORE_STATE_MISMATCH")
        if str(payload_sha256) != str(target.get("afterSha256")):
            raise Week9AuthorityError("payload SHA-256 does not match the signed target after-state", code="PAYLOAD_MISMATCH")
    if canonical_scope == ANNOUNCEMENT_SCHEDULE:
        schedule_utc = schedule_utc or target.get("scheduleUtc")
        if _parse(schedule_utc) is None:
            raise Week9AuthorityError("schedule timestamp is required", code="SCHEDULE_REQUIRED")
    expected = confirm_phrase(canonical_scope, course_id, target, nonce)
    if (confirmation or "").strip() != expected:
        # Never echo the phrase: it contains the out-of-band approval nonce.
        raise Week9AuthorityError(
            "confirmation does not match the approved phrase for this operation",
            code="CONFIRMATION_REQUIRED",
        )
    ttl = int(ttl_seconds)
    if ttl <= 0 or ttl > MAX_TTL_SECONDS:
        raise Week9AuthorityError(f"capability TTL must be between 1 and {MAX_TTL_SECONDS} seconds", code="TTL_INVALID")
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    private = Path(private_key_path) if private_key_path else ed25519.PRIVATE_KEY_PATH
    if not public.exists():
        raise Week9AuthorityError("pinned release authorization public key is not installed", code="PUBLIC_KEY_MISSING")
    key_id = ed25519._public_key_id(public.read_text(encoding="utf-8"))
    clock = now or datetime.now(timezone.utc)
    capability_id = f"rel-auth-{uuid.uuid4().hex}"
    record: dict[str, Any] = {
        "schemaVersion": 1,
        "capabilityId": capability_id,
        # The shared replay authority keys its claims on ``authorizationId``.
        "authorizationId": capability_id,
        "nonce": uuid.uuid4().hex,
        "scope": canonical_scope,
        "operation": operation,
        "courseId": int(course_id),
        "descriptorId": str(descriptor_id),
        # The replay authority keys its candidate claim on candidateId+operation.
        # Epoch 1 keeps the historical descriptor identity; later epochs use a
        # signed, per-epoch identity bound to the release and recovery evidence.
        "candidateId": replay_candidate_id(
            descriptor_id=str(descriptor_id),
            operation=operation,
            course_id=int(course_id),
            release_manifest_sha256=str(release_manifest_sha256),
            release_scope_sha256=str(release_scope_sha256) if release_scope_sha256 else None,
            artifact_identity=str(artifact_identity),
            release_epoch=epoch,
            recovery_evidence_sha256=str(recovery_evidence_sha256) if recovery_evidence_sha256 else None,
        ),
        "releaseEpoch": epoch,
        "recoveryEvidenceSha256": str(recovery_evidence_sha256) if recovery_evidence_sha256 else None,
        "replayIdentityVersion": REPLAY_IDENTITY_VERSION,
        "releaseManifestSha256": str(release_manifest_sha256),
        "releaseScopeSha256": str(release_scope_sha256) if release_scope_sha256 else None,
        "payloadSha256": str(payload_sha256),
        "beforeStateSha256": str(before_state_sha256) if before_state_sha256 else None,
        "scheduleUtc": str(schedule_utc) if schedule_utc else None,
        "canvasEnvironment": CANVAS_ENVIRONMENT,
        "target": _canonical_target(target),
        "targetSha256": target_sha256(_canonical_target(target)),
        "artifactIdentity": str(artifact_identity),
        "approvalNonceSha256": sha_text(nonce),
        "issuer": ISSUER,
        "issuedAt": clock.isoformat(),
        "expiresAt": (clock + timedelta(seconds=ttl)).isoformat(),
        "ttlSeconds": ttl,
        "keyId": key_id,
        "signatureAlgorithm": SIGNATURE_ALGORITHM,
    }
    record["signature"] = ed25519._sign(canonical_payload(record), private)
    mismatch = ed25519._verify(canonical_payload(record), record["signature"], public)
    if mismatch:
        raise Week9AuthorityError("private key does not match the pinned public key", code="KEY_MISMATCH")
    path = capability_path(capability_id)
    atomic_write(path, record)
    try:
        import os

        os.chmod(path, 0o600)
    except OSError:
        pass
    return record


def issue_scoped_capability(
    *,
    release_scope: Any,
    scope: str,
    course_id: int,
    descriptor_id: str,
    target: dict[str, Any],
    payload_sha256: str,
    release_manifest_sha256: str,
    artifact_identity: str,
    before_state_sha256: str | None = None,
    schedule_utc: str | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    now: datetime | None = None,
    release_epoch: int = 1,
    recovery_evidence_sha256: str | None = None,
) -> dict[str, Any]:
    """Issue one capability for an operation covered by a release scope.

    The owner-scope boundary is the signed, stage-specific activation record and
    the ``release_scope`` derived from it. The nonce and confirmation phrase are
    generated here, inside the trusted authority, and are never read from a
    prompt or a CLI option.
    """
    # Import locally: release_scope imports this module at load time.
    from scripts.newsletter_studio.publishing import release_scope as scope_module

    if not isinstance(release_scope, scope_module.ReleaseScope):
        raise Week9AuthorityError(
            "a trusted release-scope authorization is required before issuing a live capability",
            code="RELEASE_SCOPE_REQUIRED",
        )
    try:
        release_scope.assert_operation(
            descriptor_id=descriptor_id, scope=scope, course_id=course_id,
        )
    except Exception as exc:  # noqa: BLE001 - convert to the authority error surface
        raise Week9AuthorityError(
            str(exc), code=getattr(exc, "code", "RELEASE_SCOPE_INVALID"),
        ) from exc
    if str(getattr(release_scope, "release_manifest_sha256", "")) != str(release_manifest_sha256):
        raise Week9AuthorityError(
            "release scope is not bound to this release manifest",
            code="RELEASE_SCOPE_MANIFEST_MISMATCH",
        )
    if str(getattr(release_scope, "artifact_identity", "")) != str(artifact_identity):
        raise Week9AuthorityError(
            "release scope is not bound to this production artifact",
            code="RELEASE_SCOPE_ARTIFACT_MISMATCH",
        )
    nonce = generate_approval_nonce()
    return issue_capability(
        scope=scope,
        course_id=course_id,
        descriptor_id=descriptor_id,
        target=target,
        payload_sha256=payload_sha256,
        release_manifest_sha256=release_manifest_sha256,
        artifact_identity=artifact_identity,
        approval_nonce=nonce,
        confirmation=confirm_phrase(scope, course_id, target, nonce),
        before_state_sha256=before_state_sha256,
        schedule_utc=schedule_utc,
        ttl_seconds=ttl_seconds,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
        now=now,
        release_scope_sha256=release_scope.scope_sha256(),
        release_epoch=release_epoch,
        recovery_evidence_sha256=recovery_evidence_sha256,
    )


def verify_capability(
    record: dict[str, Any],
    *,
    public_key_path: str | Path | None = None,
    now: datetime | None = None,
    require_unused: bool = True,
) -> list[str]:
    """Return every binding/validity problem; an empty list means verified."""
    clock = now or datetime.now(timezone.utc)
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    if not public.exists():
        return ["pinned release authorization public key is not installed"]
    reasons: list[str] = []
    reasons.extend(ed25519._verify(canonical_payload(record), str(record.get("signature") or ""), public))
    try:
        expected_key_id = ed25519._public_key_id(public.read_text(encoding="utf-8"))
    except OSError:
        return ["pinned release authorization public key is unreadable"]
    if record.get("keyId") != expected_key_id:
        reasons.append("capability key id does not match the pinned public key")
    if record.get("signatureAlgorithm") != SIGNATURE_ALGORITHM:
        reasons.append("capability signature algorithm is not ed25519")
    if record.get("issuer") != ISSUER:
        reasons.append("capability issuer is not trusted")
    if record.get("canvasEnvironment") != CANVAS_ENVIRONMENT:
        reasons.append("capability was not issued for the production Canvas environment")
    scope = str(record.get("scope") or "")
    if scope not in ALLOWED_SCOPES:
        reasons.append(f"capability scope {scope or '<missing>'} is not allowed")
        return reasons
    if str(record.get("operation") or "") != SCOPE_OPERATIONS[scope]:
        reasons.append("capability operation does not match its scope")
    course_id = _safe_int(record.get("courseId"))
    if course_id is None or course_id not in APPROVED_COURSE_IDS:
        reasons.append("capability course is not approved")
    target = record.get("target")
    if not isinstance(target, dict):
        reasons.append("capability target is missing")
    else:
        reasons.extend(_validate_target_shape(scope, target))
        if record.get("targetSha256") != target_sha256(_canonical_target(target)):
            reasons.append("capability target was modified after signing")
    if not re.fullmatch(r"[a-f0-9]{64}", str(record.get("releaseManifestSha256") or "")):
        reasons.append("capability has no release manifest fingerprint")
    if not re.fullmatch(r"[a-f0-9]{64}", str(record.get("payloadSha256") or "")):
        reasons.append("capability payload SHA-256 is malformed")
    scope_sha = record.get("releaseScopeSha256")
    if scope_sha is not None and not re.fullmatch(r"[a-f0-9]{64}", str(scope_sha)):
        reasons.append("capability release-scope fingerprint is malformed")
    epoch_value = record.get("releaseEpoch", 1)
    epoch = None if isinstance(epoch_value, bool) else _safe_int(epoch_value)
    if epoch is None or epoch < 1:
        reasons.append("capability release epoch is missing or invalid")
    else:
        identity_version = record.get("replayIdentityVersion")
        if identity_version is not None and identity_version != REPLAY_IDENTITY_VERSION:
            reasons.append("capability replay identity version is not supported")
        if epoch > 1:
            if not _HEX64_RE.fullmatch(str(record.get("recoveryEvidenceSha256") or "")):
                reasons.append("capability is missing its recovery evidence binding")
            if not _HEX64_RE.fullmatch(str(scope_sha or "")):
                reasons.append("capability is missing its signed release scope binding")
        try:
            expected_candidate = replay_candidate_id(
                descriptor_id=str(record.get("descriptorId") or ""),
                operation=str(record.get("operation") or ""),
                course_id=int(course_id or 0),
                release_manifest_sha256=str(record.get("releaseManifestSha256") or ""),
                release_scope_sha256=str(scope_sha) if scope_sha else None,
                artifact_identity=str(record.get("artifactIdentity") or ""),
                release_epoch=epoch,
                recovery_evidence_sha256=(
                    str(record.get("recoveryEvidenceSha256"))
                    if record.get("recoveryEvidenceSha256") else None
                ),
            )
        except (Week9AuthorityError, TypeError, ValueError) as exc:
            reasons.append(f"capability replay identity is invalid: {getattr(exc, 'code', 'ERROR')}")
        else:
            if str(record.get("candidateId") or "") != expected_candidate:
                reasons.append("capability replay identity does not match the signed release epoch")
    if not str(record.get("artifactIdentity") or ""):
        reasons.append("capability has no production artifact identity")
    if not re.fullmatch(r"[a-f0-9]{64}", str(record.get("approvalNonceSha256") or "")):
        reasons.append("capability has no approval nonce binding")
    if scope in (PAGE_BODY_UPDATE, FRONT_PAGE_BODY_UPDATE, FRONT_PAGE_SELECTION, FRONT_PAGE_RESTORE, ANNOUNCEMENT_UPDATE):
        if not re.fullmatch(r"[a-f0-9]{64}", str(record.get("beforeStateSha256") or "")):
            reasons.append("capability before-state SHA-256 is missing or malformed")
    if scope == FRONT_PAGE_BODY_UPDATE and isinstance(target, dict):
        if str(record.get("beforeStateSha256") or "") != str(target.get("beforeSha256") or ""):
            reasons.append("capability before-state SHA-256 does not match the signed target")
        if str(record.get("payloadSha256") or "") != str(target.get("afterSha256") or ""):
            reasons.append("capability payload SHA-256 does not match the signed target after-state")
    issued = _parse(record.get("issuedAt"))
    expiry = _parse(record.get("expiresAt"))
    if issued is None:
        reasons.append("capability issuedAt is missing or malformed")
    elif issued > clock + timedelta(seconds=CLOCK_SKEW_SECONDS):
        reasons.append("capability is future-dated")
    if expiry is None:
        reasons.append("capability expiry is missing or malformed")
    elif clock >= expiry:
        reasons.append("capability has expired")
    if issued is not None and expiry is not None:
        if (expiry - issued).total_seconds() > MAX_TTL_SECONDS + CLOCK_SKEW_SECONDS:
            reasons.append("capability TTL exceeds the allowed maximum")
    capability_id = str(record.get("capabilityId") or "")
    if not CAPABILITY_ID_RE.fullmatch(capability_id):
        reasons.append("capability id is malformed")
    elif require_unused and consumed_path(capability_id).exists():
        reasons.append("capability has already been consumed")
    return reasons


def consume_capability(
    record: dict[str, Any],
    *,
    actor: str = "week9-live-release",
    replay_authority: Any | None = None,
    public_key_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Consume one verified capability through the replay authority.

    The Keychain claim (or the explicitly injected test authority) is the
    authoritative one-use record. The local marker is secondary evidence.
    """
    reasons = verify_capability(record, public_key_path=public_key_path, now=now)
    if reasons:
        raise Week9AuthorityError("; ".join(reasons), code="CAPABILITY_INVALID")
    capability_id = str(record.get("capabilityId"))
    path = consumed_path(capability_id)
    if path.exists():
        raise Week9AuthorityError("capability replay detected", code="CAPABILITY_REPLAY")
    authority = replay_authority or replay_authority_module.default_replay_authority()
    try:
        result = authority.consume(record, actor=actor)
    except replay_authority_module.ReplayAuthorityError as exc:
        raise Week9AuthorityError(str(exc), code=getattr(exc, "code", "REPLAY_AUTHORITY_ERROR")) from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {
            "capabilityId": capability_id,
            "nonce": record.get("nonce"),
            "consumedAt": _now(),
            "actor": actor,
            "replayAuthority": result.get("authority"),
            "bindingSha256": result.get("bindingSha256"),
            "approvalNonceSha256": record.get("approvalNonceSha256"),
            "releaseScopeSha256": record.get("releaseScopeSha256"),
        })
    except FileExistsError as exc:
        raise Week9AuthorityError("capability replay detected", code="CAPABILITY_REPLAY") from exc
    except OSError as exc:
        # The replay authority accepted the claim but the local evidence could
        # not be written. No write has occurred, so release the claim instead of
        # leaving the candidate permanently claimed.
        try:
            authority.release_candidate(
                record,
                proof="FAILED_NO_WRITE",
                claim_token=str(result.get("claimToken") or ""),
            )
        except Exception:  # noqa: BLE001
            pass
        raise Week9AuthorityError(
            "replay consumption recorded but local evidence could not be written; claim released",
            code="REPLAY_MARKER_FAILED",
        ) from exc
    archive_capability(record)
    return {
        "path": str(path),
        "authority": result.get("authority"),
        "bindingSha256": result.get("bindingSha256"),
        "claimToken": result.get("claimToken"),
    }


def consume_marker(capability_id: str) -> dict[str, Any] | None:
    """Return the local consumption marker, or None when absent/corrupt."""
    try:
        path = consumed_path(capability_id)
    except Week9AuthorityError:
        return None
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def was_consumed(capability_id: str) -> bool:
    """True only when a durable, matching consumption marker exists."""
    marker = consume_marker(capability_id)
    return bool(marker and marker.get("capabilityId") == capability_id)


def archive_capability(record: dict[str, Any]) -> Path | None:
    """Move a consumed capability out of the active directory.

    The signed record is public metadata, but leaving an in-TTL capability on
    disk makes a fabricated local marker more useful to a local attacker. The
    replay authority remains the authoritative one-use guard.
    """
    capability_id = str(record.get("capabilityId") or "")
    try:
        source = capability_path(capability_id)
    except Week9AuthorityError:
        return None
    if not source.exists():
        return None
    target = AUTHORITY_ROOT / "archive" / f"{capability_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
        return target
    except OSError:
        return None


def release_local_marker(capability_id: str) -> bool:
    """Remove a local consumption marker after a proven no-write failure."""
    try:
        path = consumed_path(capability_id)
    except Week9AuthorityError:
        return False
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def release_replay_claim(
    record: dict[str, Any],
    *,
    claim_token: str,
    replay_authority: Any | None = None,
    proof: str = "FAILED_NO_WRITE",
) -> bool:
    authority = replay_authority or replay_authority_module.default_replay_authority()
    return authority.release_candidate(record, proof=proof, claim_token=claim_token)
