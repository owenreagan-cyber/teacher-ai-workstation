"""Explicit, fail-closed owner release-scope authorization for the live runtime.

A :class:`ReleaseScope` is **not** a secret and is **not** a nonce. It is the
explicit declaration of which stage, course, descriptors and exact operation
scope set the owner approved before a live run starts. The automatic nonce used
inside a signed capability is only a technical anti-replay/binding value; it is
never treated as proof that the owner approved a release.

The trust anchors remain unchanged:

* the owner-held Ed25519 private key signs every capability,
* the pinned public key verifies it,
* the signed production activation record certifies the runtime and its scopes,
* the macOS Keychain replay authority makes every capability single-use.

``authorize_release_scope`` is the only intended constructor. It validates the
requested stage, courses, scopes and descriptors against the signed,
stage-specific activation record, so a caller cannot silently widen Stage A (or
any other stage) beyond the reviewed scope set. Python cannot make an in-process
object un-forgeable; the signed activation record, the owner Ed25519 key and the
capability/replay checks remain the security boundary. Direct construction of
:class:`ReleaseScope` is refused as defense-in-depth.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from scripts.newsletter_studio.publishing import week9_live_authority as authority
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload

ASSETS = "assets"
CONTENT = "content"
FRONT_PAGE_BODY = "front_page_body"

ASSET_COURSES = frozenset({26429})
CONTENT_COURSES = frozenset(authority.APPROVED_COURSE_IDS)
FRONT_PAGE_BODY_COURSES = frozenset(authority.APPROVED_COURSE_IDS)

ASSET_SCOPES = frozenset({
    authority.COURSE_FOLDER_CREATE,
    authority.COURSE_FILE_UPLOAD,
})
CONTENT_SCOPES = frozenset({
    authority.PAGE_BODY_UPDATE,
    authority.FRONT_PAGE_SELECTION,
    authority.FRONT_PAGE_RESTORE,
    authority.ASSIGNMENT_CREATE,
    authority.ANNOUNCEMENT_CREATE,
    authority.ANNOUNCEMENT_UPDATE,
    authority.ANNOUNCEMENT_SCHEDULE,
})
FRONT_PAGE_BODY_SCOPES = frozenset({
    authority.FRONT_PAGE_BODY_UPDATE,
})

STAGE_SCOPES: dict[str, frozenset[str]] = {
    ASSETS: ASSET_SCOPES,
    CONTENT: CONTENT_SCOPES,
    FRONT_PAGE_BODY: FRONT_PAGE_BODY_SCOPES,
}
STAGE_COURSES: dict[str, frozenset[int]] = {
    ASSETS: ASSET_COURSES,
    CONTENT: CONTENT_COURSES,
    FRONT_PAGE_BODY: FRONT_PAGE_BODY_COURSES,
}
ISSUER = "owner-release-scope"
_HEX64 = re.compile(r"[a-f0-9]{64}")
_SEALED = object()


class ReleaseScopeError(PublishingError):
    def __init__(self, message: str, *, code: str = "RELEASE_SCOPE_ERROR") -> None:
        super().__init__(message, code=code, status=403)


@dataclass(frozen=True)
class ReleaseScope:
    """One immutable declaration of an approved live release scope.

    Instances can only be produced by :func:`authorize_release_scope`. The
    ``_seal`` field is a module-private sentinel, not a caller-controlled flag.
    """

    approval_id: str
    stage: str
    course_ids: frozenset[int]
    allowed_scopes: frozenset[str]
    descriptor_ids: frozenset[str]
    release_manifest_sha256: str
    artifact_identity: str
    issued_at: str
    issuer: str = ISSUER
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEALED:
            raise ReleaseScopeError(
                "ReleaseScope must be created by authorize_release_scope()",
                code="RELEASE_SCOPE_UNSEALED",
            )
        if self.stage not in STAGE_SCOPES:
            raise ReleaseScopeError("release stage is not recognised", code="RELEASE_SCOPE_STAGE_INVALID")
        if self.allowed_scopes != STAGE_SCOPES[self.stage]:
            raise ReleaseScopeError(
                "release scope set is not the approved set for this stage",
                code="RELEASE_SCOPE_SET_MISMATCH",
            )
        if not self.course_ids or not self.course_ids <= STAGE_COURSES[self.stage]:
            raise ReleaseScopeError(
                "release courses are not approved for this stage",
                code="RELEASE_SCOPE_COURSE_NOT_APPROVED",
            )
        if not self.descriptor_ids or any(not str(item) for item in self.descriptor_ids):
            raise ReleaseScopeError(
                "release scope must name at least one exact descriptor",
                code="RELEASE_SCOPE_DESCRIPTOR_REQUIRED",
            )
        if not _HEX64.fullmatch(str(self.release_manifest_sha256 or "")):
            raise ReleaseScopeError(
                "release manifest fingerprint must be a 64-character SHA-256",
                code="RELEASE_SCOPE_MANIFEST_INVALID",
            )
        if not str(self.artifact_identity or ""):
            raise ReleaseScopeError(
                "release scope must bind the production artifact identity",
                code="RELEASE_SCOPE_ARTIFACT_REQUIRED",
            )
        if self.issuer != ISSUER:
            raise ReleaseScopeError("release scope issuer is not trusted", code="RELEASE_SCOPE_ISSUER_INVALID")

    def assert_operation(self, *, descriptor_id: str, scope: str, course_id: int) -> None:
        """Fail closed unless this grant covers the exact operation."""
        if str(scope) not in self.allowed_scopes:
            raise ReleaseScopeError(
                f"{scope} is not allowed by the approved release scope",
                code="RELEASE_SCOPE_SCOPE_NOT_ALLOWED",
            )
        if int(course_id) not in self.course_ids:
            raise ReleaseScopeError(
                f"course {course_id} is not covered by the approved release scope",
                code="RELEASE_SCOPE_COURSE_MISMATCH",
            )
        if str(descriptor_id) not in self.descriptor_ids:
            raise ReleaseScopeError(
                f"{descriptor_id} is not covered by the approved release scope",
                code="RELEASE_SCOPE_DESCRIPTOR_NOT_ALLOWED",
            )

    def scope_sha256(self) -> str:
        """Deterministic fingerprint of the approved release scope."""
        return sha_payload({
            "stage": self.stage,
            "courseIds": sorted(self.course_ids),
            "allowedScopes": sorted(self.allowed_scopes),
            "descriptorIds": sorted(self.descriptor_ids),
            "releaseManifestSha256": self.release_manifest_sha256,
            "artifactIdentity": self.artifact_identity,
        })

    def as_record(self) -> dict[str, Any]:
        """Public, non-secret audit representation."""
        return {
            "approvalId": self.approval_id,
            "stage": self.stage,
            "courseIds": sorted(self.course_ids),
            "allowedScopes": sorted(self.allowed_scopes),
            "descriptorIds": sorted(self.descriptor_ids),
            "releaseManifestSha256": self.release_manifest_sha256,
            "artifactIdentity": self.artifact_identity,
            "issuedAt": self.issued_at,
            "issuer": self.issuer,
            "scopeSha256": self.scope_sha256(),
        }


def authorize_release_scope(
    *,
    stage: str,
    course_ids: Iterable[int],
    allowed_scopes: Iterable[str],
    descriptor_ids: Iterable[str],
    release_manifest_sha256: str,
    artifact_identity: str,
    now: datetime | None = None,
) -> ReleaseScope:
    """Create the one trusted release-scope authorization for a live run.

    This checks the static stage policy *and* the signed activation record. It
    does not accept a nonce or a caller-provided confirmation phrase: those are
    not owner-approval evidence.
    """
    canonical_stage = str(stage or "")
    if canonical_stage not in STAGE_SCOPES:
        raise ReleaseScopeError(f"release stage {stage!r} is not allowed", code="RELEASE_SCOPE_STAGE_INVALID")
    scopes = frozenset(str(item) for item in allowed_scopes)
    if scopes != STAGE_SCOPES[canonical_stage]:
        raise ReleaseScopeError(
            f"{canonical_stage} release must use exactly {sorted(STAGE_SCOPES[canonical_stage])}",
            code="RELEASE_SCOPE_SET_MISMATCH",
        )
    try:
        canonical_courses = frozenset(int(item) for item in course_ids)
    except (TypeError, ValueError) as exc:
        raise ReleaseScopeError("release course is not an integer", code="RELEASE_SCOPE_COURSE_NOT_APPROVED") from exc
    if not canonical_courses or not canonical_courses <= STAGE_COURSES[canonical_stage]:
        raise ReleaseScopeError(
            f"courses {sorted(canonical_courses)} are not approved for {canonical_stage}",
            code="RELEASE_SCOPE_COURSE_NOT_APPROVED",
        )
    descriptors = frozenset(str(item) for item in descriptor_ids)
    if not descriptors or any(not item for item in descriptors):
        raise ReleaseScopeError(
            "release scope must name at least one exact descriptor",
            code="RELEASE_SCOPE_DESCRIPTOR_REQUIRED",
        )
    if not _HEX64.fullmatch(str(release_manifest_sha256 or "")):
        raise ReleaseScopeError(
            "release manifest fingerprint must be a 64-character SHA-256",
            code="RELEASE_SCOPE_MANIFEST_INVALID",
        )
    if not str(artifact_identity or ""):
        raise ReleaseScopeError(
            "release scope must bind the production artifact identity",
            code="RELEASE_SCOPE_ARTIFACT_REQUIRED",
        )

    # Import locally to keep the production activation module the sole trust
    # anchor without introducing an import cycle at module load time.
    from scripts.newsletter_studio.publishing import week9_artifact

    try:
        activation = week9_artifact.assert_activated()
    except Exception as exc:  # noqa: BLE001 - fail closed with a stable code
        detail = str(exc) or "production activation is not certified"
        raise ReleaseScopeError(
            f"live release scope cannot be authorized: {detail}",
            code="RELEASE_SCOPE_ACTIVATION_INVALID",
        ) from exc
    if str(activation.get("artifactIdentity") or "") != str(artifact_identity):
        raise ReleaseScopeError(
            "release scope artifact identity does not match the certified activation record",
            code="RELEASE_SCOPE_ARTIFACT_MISMATCH",
        )
    if str(activation.get("releaseStage") or "") != canonical_stage:
        raise ReleaseScopeError(
            "signed activation record is for a different release stage",
            code="RELEASE_SCOPE_STAGE_MISMATCH",
        )
    if scopes != frozenset(str(item) for item in (activation.get("allowedScopes") or [])):
        raise ReleaseScopeError(
            "release scope is not the operation set in the signed activation record",
            code="RELEASE_SCOPE_ACTIVATION_SCOPE_MISMATCH",
        )
    activation_courses = frozenset(int(item) for item in (activation.get("allowedCourseIds") or []))
    if not canonical_courses <= activation_courses:
        raise ReleaseScopeError(
            "release courses are not covered by the signed activation record",
            code="RELEASE_SCOPE_ACTIVATION_COURSE_MISMATCH",
        )
    activation_descriptors = frozenset(str(item) for item in (activation.get("allowedDescriptorIds") or []))
    if descriptors != activation_descriptors:
        raise ReleaseScopeError(
            "release descriptors are not exactly the signed activation descriptor allowlist",
            code="RELEASE_SCOPE_ACTIVATION_DESCRIPTOR_MISMATCH",
        )
    clock = now or datetime.now(timezone.utc)
    return ReleaseScope(
        approval_id=f"rel-scope-{secrets.token_hex(16)}",
        stage=canonical_stage,
        course_ids=canonical_courses,
        allowed_scopes=scopes,
        descriptor_ids=descriptors,
        release_manifest_sha256=str(release_manifest_sha256),
        artifact_identity=str(artifact_identity),
        issued_at=clock.isoformat(),
        issuer=ISSUER,
        _seal=_SEALED,
    )
