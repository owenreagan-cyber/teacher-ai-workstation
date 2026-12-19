"""Explicit, signed, stage-specific production activation for Week 9.

Live writes are not enabled by an environment variable, a feature flag, or a
boolean inside an existing artifact. They require a *signed activation record*
that pins:

* the exact release stage (``assets`` or ``content``),
* the exact operation scope set for that stage,
* the exact course set for that stage,
* the exact descriptor allowlist for that stage,
* the exact SHA-256 of every production runtime file and its security-relevant
  dependencies (one-use replay, models, release authority, scopes, safe HTTP),
* the pinned Ed25519 public key id,
* the source revision the artifact was built from,
* a deterministic artifact identity derived from all of the above,
* an Ed25519 signature over the record.

``Week9LiveCanvas.from_env``, ``Week9LiveRelease``, capability issuance, and
transport arming all refuse to proceed unless the signed record covers the
requested stage, scope, course, and descriptor. Editing any covered file after
certification breaks the identity and fails closed. Producing the record is a
deliberate owner-signed build step, not runtime configuration.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from scripts.newsletter_studio.publishing import release_scope as scope_module
from scripts.newsletter_studio.publishing import release_authority as ed25519
from scripts.newsletter_studio.publishing import week9_live_authority as authority
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload, sha_text

REPO_ROOT = Path(__file__).resolve().parents[3]
ACTIVATION_PATH = REPO_ROOT / "config" / "curriculum" / "canvas" / "week9-production-activation.json"
SIGNATURE_ALGORITHM = "ed25519"

# Paths relative to the repository root. ``week9_artifact.py`` cannot hash
# itself without a fixed point; it is protected by the reviewed commit and the
# pinned signature, which is the documented trust limit (same as NS3-K).
COVERED_FILES = (
    "scripts/newsletter_studio/publishing/week9_live_authority.py",
    "scripts/newsletter_studio/publishing/week9_live_transport.py",
    "scripts/newsletter_studio/publishing/week9_live_release.py",
    "scripts/newsletter_studio/publishing/week9_recovery.py",
    "scripts/newsletter_studio/publishing/week9_stage_a.py",
    "scripts/newsletter_studio/publishing/week9_stage_a_runner.py",
    "scripts/newsletter_studio/publishing/week9_content_runner.py",
    "scripts/newsletter_studio/publishing/front_page_release.py",
    "scripts/newsletter_studio/publishing/release_scope.py",
    "scripts/newsletter_studio/publishing/models.py",
    "scripts/newsletter_studio/publishing/replay_authority.py",
    "scripts/newsletter_studio/publishing/release_authority.py",
    "scripts/newsletter_studio/publishing/scopes.py",
    "scripts/canvas_llm_phase22/safe_http.py",
)
SCHEMA_VERSION = 2
REQUIRED_STATUS = "CERTIFIED"


class ActivationError(PublishingError):
    def __init__(self, message: str, *, code: str = "ACTIVATION_INVALID") -> None:
        super().__init__(message, code=code, status=403)


_ACTIVATION_SEAL = object()
_ACTIVATION_MAC_KEY = secrets.token_bytes(32)


class VerifiedActivation:
    """Opaque, immutable activation record produced only by assert_activated().

    A plain dict is never accepted by the authority/executor/transport helpers.
    The object carries an in-process MAC over its record so mutation is detected.
    Python cannot stop a determined in-process attacker, but the public API no
    longer accepts caller-supplied activation dictionaries.
    """

    __slots__ = ("_record", "_mac")

    def __init__(self, record: dict[str, Any], *, _seal: object) -> None:
        if _seal is not _ACTIVATION_SEAL:
            raise ActivationError("activation record is not verified", code="ACTIVATION_UNVERIFIED")
        object.__setattr__(self, "_record", dict(record))
        object.__setattr__(self, "_mac", self._compute_mac())

    def __setattr__(self, name: str, value: Any) -> None:
        raise ActivationError("verified activation is immutable", code="ACTIVATION_IMMUTABLE")

    def _compute_mac(self) -> bytes:
        body = json.dumps(self._record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hmac.new(_ACTIVATION_MAC_KEY, body, hashlib.sha256).digest()

    def _verify(self) -> None:
        record = getattr(self, "_record", None)
        mac = getattr(self, "_mac", None)
        if not isinstance(record, dict) or not isinstance(mac, bytes):
            raise ActivationError("activation record is not verified", code="ACTIVATION_UNVERIFIED")
        if not hmac.compare_digest(mac, self._compute_mac()):
            raise ActivationError("activation record integrity check failed", code="ACTIVATION_UNVERIFIED")

    def record(self) -> dict[str, Any]:
        self._verify()
        return dict(self._record)

    def get(self, key: str, default: Any = None) -> Any:
        self._verify()
        return self._record.get(key, default)

    def __getitem__(self, key: str) -> Any:
        self._verify()
        return self._record[key]

    def __contains__(self, key: str) -> bool:
        self._verify()
        return key in self._record


def _verified_activation_for_tests(record: dict[str, Any]) -> VerifiedActivation:
    """Private test fixture constructor; production code uses assert_activated()."""
    return VerifiedActivation(record, _seal=_ACTIVATION_SEAL)


def component_hashes() -> dict[str, str]:
    hashes: dict[str, str] = {}
    for relative in COVERED_FILES:
        path = REPO_ROOT / relative
        if not path.exists():
            raise ActivationError(f"production component is missing: {relative}", code="ACTIVATION_COMPONENT_MISSING")
        hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def _pinned_key_id(public_key_path: str | Path | None = None) -> str:
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    if not public.exists():
        raise ActivationError("pinned release authorization public key is not installed", code="PUBLIC_KEY_MISSING")
    return ed25519._public_key_id(public.read_text(encoding="utf-8"))


def _canonical_descriptors(descriptor_ids: Iterable[str]) -> list[str]:
    values = sorted({str(item) for item in descriptor_ids})
    if not values or any(not item for item in values):
        raise ActivationError(
            "activation record must name at least one exact descriptor",
            code="ACTIVATION_DESCRIPTOR_REQUIRED",
        )
    return values


def _stage_policy(stage: str) -> tuple[str, frozenset[str], frozenset[int]]:
    canonical = str(stage or "")
    if canonical not in scope_module.STAGE_SCOPES:
        raise ActivationError(f"release stage {stage!r} is not recognised", code="ACTIVATION_STAGE_INVALID")
    return (
        canonical,
        scope_module.STAGE_SCOPES[canonical],
        scope_module.STAGE_COURSES[canonical],
    )


def artifact_identity(
    hashes: dict[str, str] | None = None,
    *,
    public_key_id: str | None = None,
    source_revision: str = "",
    stage: str,
    descriptor_ids: Iterable[str],
) -> str:
    components = hashes or component_hashes()
    key_id = public_key_id or _pinned_key_id()
    canonical_stage, scopes, courses = _stage_policy(stage)
    descriptors = _canonical_descriptors(descriptor_ids)
    return sha_text(
        "week9-live-artifact:v2:"
        + str(source_revision)
        + ":"
        + sha_payload({
            "components": components,
            "publicKeyId": key_id,
            "stage": canonical_stage,
            "scopes": sorted(scopes),
            "courseIds": sorted(int(item) for item in courses),
            "descriptorIds": descriptors,
        })
    )


def _signature_payload(record: dict[str, Any]) -> bytes:
    body = {key: value for key, value in record.items() if key != "signature"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def build_activation_record(
    *,
    source_revision: str,
    stage: str,
    descriptor_ids: Iterable[str],
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
) -> dict[str, Any]:
    canonical_stage, scopes, courses = _stage_policy(stage)
    descriptors = _canonical_descriptors(descriptor_ids)
    descriptor_reasons = _descriptor_policy_reasons(canonical_stage, descriptors)
    if descriptor_reasons:
        raise ActivationError("; ".join(descriptor_reasons), code="ACTIVATION_DESCRIPTOR_INVALID")
    hashes = component_hashes()
    key_id = _pinned_key_id(public_key_path)
    record: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "status": REQUIRED_STATUS,
        "releaseStage": canonical_stage,
        "allowedScopes": sorted(scopes),
        "allowedCourseIds": sorted(int(item) for item in courses),
        "allowedDescriptorIds": descriptors,
        "artifactIdentity": artifact_identity(
            hashes, public_key_id=key_id, source_revision=source_revision,
            stage=canonical_stage, descriptor_ids=descriptors,
        ),
        "sourceRevision": str(source_revision),
        "publicKeyId": key_id,
        "componentSha256": hashes,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "activation": "signed-certified-stage-record",
        "signatureAlgorithm": SIGNATURE_ALGORITHM,
    }
    private = Path(private_key_path) if private_key_path else ed25519.PRIVATE_KEY_PATH
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    record["signature"] = ed25519._sign(_signature_payload(record), private)
    if ed25519._verify(_signature_payload(record), record["signature"], public):
        raise ActivationError("activation record signature does not match the pinned key", code="KEY_MISMATCH")
    return record


def write_activation_record(
    *,
    source_revision: str,
    stage: str,
    descriptor_ids: Iterable[str],
    path: str | Path | None = None,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
) -> Path:
    target = Path(path) if path else ACTIVATION_PATH
    record = build_activation_record(
        source_revision=source_revision,
        stage=stage,
        descriptor_ids=descriptor_ids,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def _descriptor_policy_reasons(stage: str, descriptors: Any) -> list[str]:
    if not isinstance(descriptors, list):
        return ["activation descriptor allowlist is missing or malformed"]
    values = [str(item) for item in descriptors]
    if not values or any(not item for item in values):
        return ["activation descriptor allowlist is empty"]
    if values != sorted(set(values)):
        return ["activation descriptor allowlist is not canonical"]
    if stage == scope_module.ASSETS:
        # Local import avoids a module-load cycle through the Stage A policy.
        from scripts.newsletter_studio.publishing import week9_stage_a

        if set(values) != set(week9_stage_a.STAGE_A_DESCRIPTOR_IDS):
            return ["activation descriptor allowlist is not the approved Stage A set"]
    return []


def verify_activation(path: str | Path | None = None, *, public_key_path: str | Path | None = None) -> list[str]:
    target = Path(path) if path else ACTIVATION_PATH
    reasons: list[str] = []
    if not target.exists():
        return [f"production activation record is missing: {target.name}"]
    try:
        record = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ["production activation record is unreadable"]
    if not isinstance(record, dict):
        return ["production activation record is malformed"]
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    if not public.exists():
        return ["pinned release authorization public key is not installed"]
    reasons.extend(ed25519._verify(_signature_payload(record), str(record.get("signature") or ""), public))
    if record.get("signatureAlgorithm") != SIGNATURE_ALGORITHM:
        reasons.append("activation record signature algorithm is not ed25519")
    if record.get("schemaVersion") != SCHEMA_VERSION:
        reasons.append("activation record schema version is not supported")
    if record.get("status") != REQUIRED_STATUS:
        reasons.append("activation record is not CERTIFIED")
    stage = str(record.get("releaseStage") or "")
    if stage not in scope_module.STAGE_SCOPES:
        reasons.append("activation record release stage is not recognised")
        return reasons
    expected_scopes = sorted(scope_module.STAGE_SCOPES[stage])
    expected_courses = sorted(int(item) for item in scope_module.STAGE_COURSES[stage])
    if sorted(record.get("allowedScopes") or []) != expected_scopes:
        reasons.append("activation record operation allowlist does not match the release stage")
    try:
        recorded_courses = sorted(int(item) for item in (record.get("allowedCourseIds") or []))
    except (TypeError, ValueError):
        recorded_courses = None
        reasons.append("activation record course allowlist is malformed")
    if recorded_courses != expected_courses:
        reasons.append("activation record course allowlist does not match the release stage")
    reasons.extend(_descriptor_policy_reasons(stage, record.get("allowedDescriptorIds")))
    try:
        hashes = component_hashes()
        key_id = _pinned_key_id(public)
    except ActivationError as exc:
        return [str(exc)]
    recorded = record.get("componentSha256") or {}
    for name, digest in hashes.items():
        if recorded.get(name) != digest:
            reasons.append(f"production component {name} does not match the certified artifact")
    if record.get("publicKeyId") != key_id:
        reasons.append("activation record public key id does not match the pinned trust anchor")
    try:
        expected_identity = artifact_identity(
            hashes, public_key_id=key_id,
            source_revision=str(record.get("sourceRevision") or ""),
            stage=stage,
            descriptor_ids=record.get("allowedDescriptorIds") or [],
        )
    except ActivationError as exc:
        reasons.append(str(exc))
    else:
        if record.get("artifactIdentity") != expected_identity:
            reasons.append("activation artifact identity does not match the certified value")
    return reasons


def assert_activated(path: str | Path | None = None) -> VerifiedActivation:
    reasons = verify_activation(path)
    if reasons:
        raise ActivationError("; ".join(reasons), code="PRODUCTION_NOT_ACTIVATED")
    target = Path(path) if path else ACTIVATION_PATH
    return VerifiedActivation(json.loads(target.read_text(encoding="utf-8")), _seal=_ACTIVATION_SEAL)


def activation_scope(record: VerifiedActivation) -> dict[str, Any]:
    """Return the signed stage/scope/course/descriptor allowlist."""
    if not isinstance(record, VerifiedActivation):
        raise ActivationError("activation record is not verified", code="ACTIVATION_UNVERIFIED")
    data = record.record()
    stage = str(data.get("releaseStage") or "")
    if stage not in scope_module.STAGE_SCOPES:
        raise ActivationError("activation record release stage is not recognised", code="ACTIVATION_STAGE_INVALID")
    try:
        course_ids = frozenset(int(item) for item in (data.get("allowedCourseIds") or []))
        descriptor_ids = frozenset(str(item) for item in (data.get("allowedDescriptorIds") or []))
    except (TypeError, ValueError) as exc:
        raise ActivationError("activation allowlist is malformed", code="ACTIVATION_ALLOWLIST_INVALID") from exc
    return {
        "stage": stage,
        "scopes": frozenset(str(item) for item in (data.get("allowedScopes") or [])),
        "courseIds": course_ids,
        "descriptorIds": descriptor_ids,
    }


def assert_operation_allowed(
    record: VerifiedActivation,
    *,
    scope: str,
    course_id: int,
    descriptor_id: str,
) -> None:
    """Fail closed unless the signed activation covers this exact operation."""
    allowed = activation_scope(record)
    if str(scope) not in allowed["scopes"]:
        raise ActivationError(
            f"{scope} is not allowed by the signed {allowed['stage']} activation record",
            code="SCOPE_NOT_IN_ACTIVATION",
        )
    if int(course_id) not in allowed["courseIds"]:
        raise ActivationError(
            f"course {course_id} is not allowed by the signed {allowed['stage']} activation record",
            code="COURSE_NOT_IN_ACTIVATION",
        )
    if str(descriptor_id) not in allowed["descriptorIds"]:
        raise ActivationError(
            f"{descriptor_id} is not allowed by the signed {allowed['stage']} activation record",
            code="DESCRIPTOR_NOT_IN_ACTIVATION",
        )


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Week 9 production activation")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status")
    status.add_argument("--path", default=None)
    status.add_argument("--public-key", default=None)
    build = sub.add_parser("build")
    build.add_argument("--source-revision", required=True)
    build.add_argument("--stage", choices=tuple(scope_module.STAGE_SCOPES), required=True)
    build.add_argument("--descriptor-id", action="append", default=None)
    build.add_argument("--path", default=None)
    build.add_argument("--private-key", default=None)
    build.add_argument("--public-key", default=None)
    args = parser.parse_args(argv)
    if args.command == "status":
        reasons = verify_activation(args.path, public_key_path=args.public_key)
        print(json.dumps({"certified": not reasons, "reasons": reasons}, indent=2))
        return 0 if not reasons else 1
    descriptors = args.descriptor_id
    if descriptors is None and args.stage == scope_module.ASSETS:
        from scripts.newsletter_studio.publishing import week9_stage_a

        descriptors = sorted(week9_stage_a.STAGE_A_DESCRIPTOR_IDS)
    if not descriptors:
        print(json.dumps({
            "certified": False,
            "reasons": ["--descriptor-id is required for the content stage"],
        }, indent=2))
        return 2
    path = write_activation_record(
        source_revision=args.source_revision,
        stage=args.stage,
        descriptor_ids=descriptors,
        path=args.path,
        private_key_path=args.private_key,
        public_key_path=args.public_key,
    )
    print(json.dumps({
        "path": str(path),
        "reasons": verify_activation(path, public_key_path=args.public_key),
    }, indent=2))
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_cli(sys.argv[1:]))
