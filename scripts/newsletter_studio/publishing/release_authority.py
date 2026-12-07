"""Trusted, signed release authority for page-body updates (NS3-K).

The existing NS3-E authorization contract is unsigned local JSON. This module
adds the missing trust root: an owner-held Ed25519 signing key and a signed,
single-use release capability. Ordinary application requests, browser payloads,
local configuration, and environment variables cannot forge it.

Threat model (honest scope):

- Protected against: forged approval JSON, browser/API payload tampering, env
  flag injection, accidental release reuse, edited candidate/target/before-state,
  wrong operation, expired or future-dated capability, replay, and a second
  application process racing the same authorization.
- Not protected against: an attacker who controls the owner's OS account and can
  read the 0600 private key, replace the pinned public key in a reviewed commit,
  or rewrite the local audit ledger. The last two are explicit trust anchors.
- The private key is never stored in the repository, a release packet, a
  candidate manifest, or a Canvas credential store.
"""
from __future__ import annotations

import base64
import json
import os
import re
import stat
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import approvals, scopes
from scripts.newsletter_studio.publishing.models import (
    PUBLISH_ROOT,
    PublishingError,
    _now,
    atomic_write,
    durable_exclusive_write,
    load_candidate,
    sha_text,
)
from scripts.newsletter_studio.publishing import replay_authority as replay_authority_module
from scripts.newsletter_studio.publishing import write_capability
from scripts.newsletter_studio.publishing import transport as transport_boundary

REPO_ROOT = Path(__file__).resolve().parents[3]
AUTHORITY_ROOT = PUBLISH_ROOT / "release-authority"
PUBLIC_KEY_PATH = REPO_ROOT / "config" / "curriculum" / "canvas" / "production-release-authorization-public-key.pem"
PRIVATE_KEY_PATH = Path.home() / ".config" / "teacher-ai-workstation" / "release-authorization-private-key.pem"
DEFAULT_TTL_SECONDS = 300
MAX_TTL_SECONDS = 900
CLOCK_SKEW_SECONDS = 60
SIGNATURE_ALGORITHM = "ed25519"
ISSUER = "owner-release-authority"
OPERATION = scopes.OPERATION_UPDATE_PAGE_BODY
SCOPE = scopes.PAGE_BODY_UPDATE


class ReleaseAuthorityError(PublishingError):
    def __init__(self, message: str, *, code: str = "RELEASE_AUTHORITY_ERROR") -> None:
        super().__init__(message, code=code, status=403)


def _openssl() -> str | None:
    import shutil

    return shutil.which("openssl")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _public_key_id(pem: str) -> str:
    return sha_text(pem.strip() + "\n")


def _private_key_ok(path: Path) -> list[str]:
    reasons: list[str] = []
    if not path.exists():
        reasons.append("owner release-signing private key is not installed")
        return reasons
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        uid = path.stat().st_uid
    except OSError:
        reasons.append("owner release-signing private key is unreadable")
        return reasons
    if mode != 0o600:
        reasons.append(f"owner release-signing private key permissions are {oct(mode)}, expected 0o600")
    if uid != os.getuid():
        reasons.append("owner release-signing private key is owned by another user")
    return reasons


def _run_openssl(args: list[str], *, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    executable = _openssl()
    if not executable:
        raise ReleaseAuthorityError("openssl is unavailable; Ed25519 release authority cannot be used", code="OPENSSL_UNAVAILABLE")
    try:
        return subprocess.run(
            [executable, *args], input=stdin, capture_output=True, timeout=20, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReleaseAuthorityError("openssl signing/verification timed out", code="AUTHORITY_TIMEOUT") from exc


def generate_keypair(private_key_path: Path | None = None, public_key_path: Path | None = None) -> dict[str, Any]:
    """Create an owner Ed25519 keypair. This is an explicit owner action."""
    private = Path(private_key_path) if private_key_path else PRIVATE_KEY_PATH
    public = Path(public_key_path) if public_key_path else PUBLIC_KEY_PATH
    private.parent.mkdir(parents=True, exist_ok=True)
    public.parent.mkdir(parents=True, exist_ok=True)
    if private.exists():
        raise ReleaseAuthorityError("refusing to overwrite an existing release-signing private key", code="KEY_EXISTS")
    if public.exists():
        raise ReleaseAuthorityError(
            "refusing to overwrite the pinned release-authorization public key; replace it in a reviewed commit",
            code="KEY_EXISTS",
        )
    previous_umask = os.umask(0o077)
    try:
        result = _run_openssl(["genpkey", "-algorithm", "ED25519", "-out", str(private)])
    finally:
        os.umask(previous_umask)
    if result.returncode != 0 or not private.exists():
        raise ReleaseAuthorityError("Ed25519 key generation failed", code="KEYGEN_FAILED")
    os.chmod(private, 0o600)
    result = _run_openssl(["pkey", "-in", str(private), "-pubout", "-out", str(public)])
    if result.returncode != 0 or not public.exists():
        raise ReleaseAuthorityError("public key export failed", code="KEYGEN_FAILED")
    os.chmod(public, 0o644)
    pem = public.read_text(encoding="utf-8")
    return {"privateKeyPath": str(private), "publicKeyPath": str(public), "keyId": _public_key_id(pem)}


def _sign(data: bytes, private_key_path: Path) -> str:
    reasons = _private_key_ok(private_key_path)
    if reasons:
        raise ReleaseAuthorityError("; ".join(reasons), code="PRIVATE_KEY_UNAVAILABLE")
    with tempfile.TemporaryDirectory(prefix="ns3k-sign-") as tmp:
        msg = Path(tmp) / "payload"
        sig = Path(tmp) / "signature"
        msg.write_bytes(data)
        result = _run_openssl(["pkeyutl", "-sign", "-rawin", "-inkey", str(private_key_path), "-in", str(msg), "-out", str(sig)])
        if result.returncode != 0 or not sig.exists():
            raise ReleaseAuthorityError("Ed25519 signing failed", code="SIGNING_FAILED")
        return base64.b64encode(sig.read_bytes()).decode("ascii")


def _verify(data: bytes, signature_b64: str, public_key_path: Path) -> list[str]:
    if not public_key_path.exists():
        return ["pinned release authorization public key is not installed"]
    try:
        signature = base64.b64decode(signature_b64, validate=True)
    except Exception:  # noqa: BLE001
        return ["release authorization signature is not valid base64"]
    with tempfile.TemporaryDirectory(prefix="ns3k-verify-") as tmp:
        msg = Path(tmp) / "payload"
        sig = Path(tmp) / "signature"
        msg.write_bytes(data)
        sig.write_bytes(signature)
        result = _run_openssl([
            "pkeyutl", "-verify", "-pubin", "-inkey", str(public_key_path),
            "-rawin", "-in", str(msg), "-sigfile", str(sig),
        ])
        if result.returncode != 0:
            return ["release authorization signature does not verify"]
    return []


def payload_for_signature(record: dict[str, Any]) -> bytes:
    body = {key: value for key, value in record.items() if key != "signature"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


AUTHORIZATION_ID_RE = re.compile(r"rel-auth-[a-f0-9]{32}")


def record_path(authorization_id: str) -> Path:
    if not AUTHORIZATION_ID_RE.fullmatch(str(authorization_id or "")):
        raise ReleaseAuthorityError("invalid release authorization id", code="BAD_AUTHORIZATION_ID")
    return AUTHORITY_ROOT / f"{authorization_id}.json"


def consumed_path(authorization_id: str) -> Path:
    if not AUTHORIZATION_ID_RE.fullmatch(str(authorization_id or "")):
        raise ReleaseAuthorityError("invalid release authorization id", code="BAD_AUTHORIZATION_ID")
    return AUTHORITY_ROOT / "consumed" / f"{authorization_id}.json"


def load_signed_authorization(authorization_id: str) -> dict[str, Any] | None:
    path = record_path(authorization_id)
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def issue_signed_authorization(
    candidate_id: str,
    *,
    before_state_sha256: str,
    target: dict[str, Any],
    confirmation: str,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Issue one signed, single-use PAGE_BODY_UPDATE capability.

    This is the trusted owner boundary. It requires an existing operation
    approval, the exact owner confirmation phrase, and the owner private key.
    """
    clock = now or datetime.now(timezone.utc)
    candidate, _directory = load_candidate(candidate_id)
    if candidate.get("status") != "FROZEN":
        raise ReleaseAuthorityError("only a frozen candidate can be released", code="CANDIDATE_NOT_FROZEN")
    expected_phrase = f"AUTHORIZE PAGE_BODY_UPDATE {candidate_id} {target.get('pageId')}"
    if (confirmation or "").strip() != expected_phrase:
        raise ReleaseAuthorityError(f"confirmation must be exactly: {expected_phrase}", code="CONFIRMATION_REQUIRED")
    for key in ("courseId", "pageId", "pageSlug", "pageTitle"):
        if target.get(key) in (None, ""):
            raise ReleaseAuthorityError(f"target is missing {key}", code="TARGET_INCOMPLETE")
    for key in ("published", "frontPage"):
        if key not in target:
            raise ReleaseAuthorityError(f"target is missing {key}", code="TARGET_INCOMPLETE")
    if not before_state_sha256:
        raise ReleaseAuthorityError("before-state fingerprint is required", code="BEFORE_STATE_REQUIRED")
    ttl = int(ttl_seconds)
    if ttl <= 0 or ttl > MAX_TTL_SECONDS:
        raise ReleaseAuthorityError(f"authorization TTL must be between 1 and {MAX_TTL_SECONDS} seconds", code="TTL_INVALID")
    if bool(target.get("frontPage")):
        raise ReleaseAuthorityError("PAGE_BODY_UPDATE cannot target the course front page", code="FRONT_PAGE_FORBIDDEN")
    candidate_target = candidate.get("target") or {}
    for key in ("courseId", "pageId", "pageSlug", "pageTitle"):
        if key in candidate_target and str(target.get(key)) != str(candidate_target.get(key)):
            raise ReleaseAuthorityError(f"target {key} does not match the frozen candidate", code="TARGET_MISMATCH")
    approval = approvals.load_approval(candidate_id, SCOPE)
    if not approval:
        raise ReleaseAuthorityError("a PAGE_BODY_UPDATE approval is required before authorization", code="APPROVAL_MISSING")
    approval_state = approvals.validate_operation_approval(
        candidate, SCOPE, operation=OPERATION, now=clock, target=target,
        before_state_sha256=before_state_sha256, require_unused_nonce=True,
    )
    if not approval_state["valid"]:
        raise ReleaseAuthorityError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID")
    private = Path(private_key_path) if private_key_path else PRIVATE_KEY_PATH
    public = Path(public_key_path) if public_key_path else PUBLIC_KEY_PATH
    if not public.exists():
        raise ReleaseAuthorityError("pinned release authorization public key is not installed", code="PUBLIC_KEY_MISSING")
    pem = public.read_text(encoding="utf-8")
    key_id = _public_key_id(pem)
    record = {
        "schemaVersion": 1,
        "authorizationId": f"rel-auth-{uuid.uuid4().hex}",
        "nonce": uuid.uuid4().hex,
        "candidateId": candidate_id,
        "manifestHash": candidate["manifestHash"],
        "htmlSha256": candidate["htmlSha256"],
        "contentHash": candidate["contentHash"],
        "verificationHash": candidate["verificationHash"],
        "canvasEnvironment": "production",
        "courseId": int(target["courseId"]),
        "pageId": str(target["pageId"]),
        "pageSlug": str(target["pageSlug"]),
        "pageTitle": str(target["pageTitle"]),
        "scope": SCOPE,
        "operation": OPERATION,
        "beforeStateSha256": str(before_state_sha256),
        "expectedPublished": bool(target.get("published")),
        "expectedFrontPage": bool(target.get("frontPage")),
        "approvalId": str(approval.get("approvalId")),
        "approvalNonceSha256": sha_text(str(approval.get("nonce") or "")),
        "issuedAt": clock.isoformat(),
        "expiresAt": (clock + timedelta(seconds=ttl)).isoformat(),
        "ttlSeconds": ttl,
        "issuer": ISSUER,
        "keyId": key_id,
        "signatureAlgorithm": SIGNATURE_ALGORITHM,
    }
    record["signature"] = _sign(payload_for_signature(record), private)
    mismatch = _verify(payload_for_signature(record), record["signature"], public)
    if mismatch:
        raise ReleaseAuthorityError("private key does not match the pinned public key", code="KEY_MISMATCH")
    path = record_path(record["authorizationId"])
    atomic_write(path, record)
    os.chmod(path, 0o600)
    return record


def verify_authorization_signature(record: dict[str, Any], *, public_key_path: str | Path | None = None) -> list[str]:
    public = Path(public_key_path) if public_key_path else PUBLIC_KEY_PATH
    reasons: list[str] = []
    if not public.exists():
        return ["pinned release authorization public key is not installed"]
    pem = public.read_text(encoding="utf-8")
    if record.get("keyId") != _public_key_id(pem):
        reasons.append("authorization key id does not match the pinned public key")
    if record.get("signatureAlgorithm") != SIGNATURE_ALGORITHM:
        reasons.append("authorization signature algorithm is not ed25519")
    reasons.extend(_verify(payload_for_signature(record), str(record.get("signature") or ""), public))
    return reasons


def validate_signed_authorization(
    record: dict[str, Any],
    *,
    candidate_id: str,
    target: dict[str, Any],
    before_state_sha256: str,
    now: datetime | None = None,
    public_key_path: str | Path | None = None,
    require_unused: bool = True,
) -> list[str]:
    clock = now or datetime.now(timezone.utc)
    reasons = verify_authorization_signature(record, public_key_path=public_key_path)
    if reasons:
        return reasons
    if record.get("candidateId") != candidate_id:
        reasons.append("authorization is for a different candidate")
    candidate, _directory = load_candidate(candidate_id)
    for field, candidate_field in (
        ("manifestHash", "manifestHash"), ("htmlSha256", "htmlSha256"),
        ("contentHash", "contentHash"), ("verificationHash", "verificationHash"),
    ):
        if record.get(field) != candidate[candidate_field]:
            reasons.append(f"candidate {field} changed after authorization")
    if record.get("scope") != SCOPE:
        reasons.append("authorization scope is not PAGE_BODY_UPDATE")
    if scopes.canonical_operation(record.get("operation")) != OPERATION:
        reasons.append("authorization operation is not UPDATE_PAGE_BODY")
    if record.get("canvasEnvironment") != "production":
        reasons.append("authorization was not issued for the production Canvas environment")
    for key in ("courseId", "pageId", "pageSlug", "pageTitle"):
        if record.get(key) != target.get(key):
            reasons.append(f"authorization {key} does not match the current target")
    if bool(record.get("expectedPublished")) != bool(target.get("published")):
        reasons.append("authorization expected published state does not match the current target")
    if bool(record.get("expectedFrontPage")) != bool(target.get("frontPage")):
        reasons.append("authorization expected front-page state does not match the current target")
    if bool(target.get("frontPage")):
        reasons.append("PAGE_BODY_UPDATE cannot target the course front page")
    candidate_target = candidate.get("target") or {}
    for key in ("courseId", "pageId", "pageSlug", "pageTitle"):
        if key in candidate_target and str(target.get(key)) != str(candidate_target.get(key)):
            reasons.append(f"target {key} does not match the frozen candidate")
    if record.get("beforeStateSha256") != before_state_sha256:
        reasons.append("the live before-state changed after authorization")
    issued = _parse(record.get("issuedAt"))
    expiry = _parse(record.get("expiresAt"))
    if issued is None:
        reasons.append("authorization issuedAt is missing or malformed")
    elif issued > clock + timedelta(seconds=CLOCK_SKEW_SECONDS):
        reasons.append("authorization is future-dated")
    if expiry is None:
        reasons.append("authorization expiry is missing or malformed")
    elif clock >= expiry:
        reasons.append("authorization has expired")
    if issued is not None and expiry is not None:
        if (expiry - issued).total_seconds() > MAX_TTL_SECONDS + CLOCK_SKEW_SECONDS:
            reasons.append("authorization TTL exceeds the allowed maximum")
    if require_unused and consumed_path(str(record.get("authorizationId") or "")).exists():
        reasons.append("authorization has already been consumed")
    approval = approvals.load_approval(candidate_id, SCOPE)
    if not approval:
        reasons.append("the underlying owner approval is missing")
    else:
        if record.get("approvalId") != approval.get("approvalId"):
            reasons.append("authorization approval id does not match the stored approval")
        if record.get("approvalNonceSha256") != sha_text(str(approval.get("nonce") or "")):
            reasons.append("authorization approval nonce does not match the stored approval")
        state = approvals.validate_operation_approval(
            candidate, SCOPE, operation=OPERATION, now=clock, target=target,
            before_state_sha256=before_state_sha256, require_unused_nonce=True,
        )
        reasons.extend(f"approval: {reason}" for reason in state["reasons"])
    if record.get("issuer") != ISSUER:
        reasons.append("authorization issuer is not trusted")
    return reasons


def consume_signed_authorization(
    record: dict[str, Any],
    *,
    actor: str = "production-release",
    replay_authority: Any | None = None,
    arm_write_capability: bool = False,
    public_key_path: str | Path | None = None,
) -> dict[str, Any]:
    """Consume a signed capability through the authoritative replay registry.

    The Keychain (or an explicitly injected test authority) is consumed first;
    the local marker is secondary evidence. If the local marker write fails, the
    capability is already unavailable in the authority, so the release still
    fails closed.
    """
    authorization_id = str(record.get("authorizationId") or "")
    if arm_write_capability:
        signature_reasons = verify_authorization_signature(record, public_key_path=public_key_path)
        if signature_reasons:
            raise ReleaseAuthorityError("; ".join(signature_reasons), code="RELEASE_NOT_AUTHORIZED")
    path = consumed_path(authorization_id)
    if path.exists():
        raise ReleaseAuthorityError("release authorization replay detected", code="AUTHORIZATION_REPLAY")
    authority = replay_authority or replay_authority_module.default_replay_authority()
    result = authority.consume(record, actor=actor)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {
            "authorizationId": authorization_id,
            "nonce": record.get("nonce"),
            "consumedAt": _now(),
            "actor": actor,
            "replayAuthority": result.get("authority"),
            "bindingSha256": result.get("bindingSha256"),
        })
    except FileExistsError as exc:
        raise ReleaseAuthorityError("release authorization replay detected", code="AUTHORIZATION_REPLAY") from exc
    except OSError as exc:
        failure = ReleaseAuthorityError(
            "replay consumption recorded but local evidence could not be written",
            code="REPLAY_MARKER_FAILED",
        )
        failure.replay_result = result
        raise failure from exc
    armed = False
    if arm_write_capability:
        write_capability._mint(
            record,
            operation=str(record.get("operation") or ""),
            course_id=int(record.get("courseId")),
            page_id=str(record.get("pageId")),
            page_slug=str(record.get("pageSlug")),
            before_state_sha256=str(record.get("beforeStateSha256")),
            expected_published=bool(record.get("expectedPublished")),
            expected_front_page=bool(record.get("expectedFrontPage")),
            binding_sha256=result.get("bindingSha256"),
            _token=write_capability._MINT_TOKEN,
        )
        armed = True
    return {
        "path": str(path),
        "authority": result.get("authority"),
        "bindingSha256": result.get("bindingSha256"),
        "claimToken": result.get("claimToken"),
        "writeCapabilityArmed": armed,
    }


def release_replay_claim(
    record: dict[str, Any],
    *,
    claim_token: str,
    replay_authority: Any | None = None,
    proof: str = "FAILED_NO_WRITE",
) -> bool:
    """Release only a candidate claim created by this consuming attempt.

    The per-consumption claim token is the proof of ownership. An attempt that
    never consumed (for example a before-state mismatch after a restored
    ``.local``) has no token and cannot release a prior claim.
    """
    authority = replay_authority or replay_authority_module.default_replay_authority()
    return authority.release_candidate(record, proof=proof, claim_token=claim_token)


def _scan_consumed_markers(root: Path) -> tuple[int, list[str]]:
    if not root.exists():
        return 0, []
    files = sorted(root.glob("*.json"))
    corrupt: list[str] = []
    for path in files:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                corrupt.append(path.name)
        except (OSError, json.JSONDecodeError):
            corrupt.append(path.name)
    return len(files), corrupt


def replay_registry_status() -> dict[str, Any]:
    """Report the authoritative replay registry and the local evidence state.

    A macOS Keychain candidate/authorization claim is the authoritative record.
    The local markers remain useful evidence but are not rollback-resistant. A
    normal ``.local`` restore does not remove the Keychain claims; a full
    Keychain restore or owner-level item deletion remains the trust limit.
    """
    authority = replay_authority_module.default_replay_authority().status()
    authorization_count, authorization_corrupt = _scan_consumed_markers(AUTHORITY_ROOT / "consumed")
    approval_count, approval_corrupt = _scan_consumed_markers(approvals.CONSUMED_ROOT)
    corrupt = authorization_corrupt + approval_corrupt
    available = bool(authority.get("available"))
    return {
        "localMarkerRoot": str(PUBLISH_ROOT),
        "authorizationMarkers": authorization_count,
        "approvalMarkers": approval_count,
        "corruptMarkers": corrupt,
        "authority": authority,
        "kind": authority.get("kind"),
        "available": available,
        "writePathProven": bool(authority.get("writePathProven")),
        "certificationSource": authority.get("certificationSource"),
        "atomicExclusiveWrite": True,
        "fileAndDirectoryFsync": True,
        "rollbackResistant": bool(available and authority.get("writePathProven")),
        "fullKeychainRestoreResistant": False,
        "rollbackLimitation": (
            "A normal .local restore does not remove macOS Keychain claims. A full Keychain "
            "restore or owner-level item deletion can remove them; that remains the trust limit."
            if available else
            "No OS-backed replay authority is available; production activation is blocked."
        ),
        "requiredForActivation": "macOS Keychain replay authority available and a separately reviewed activation mission",
        "productionActivationBlocked": True,
    }


def authority_status(public_key_path: str | Path | None = None, private_key_path: str | Path | None = None) -> dict[str, Any]:
    public = Path(public_key_path) if public_key_path else PUBLIC_KEY_PATH
    private = Path(private_key_path) if private_key_path else PRIVATE_KEY_PATH
    public_present = public.exists()
    key_id = None
    if public_present:
        try:
            key_id = _public_key_id(public.read_text(encoding="utf-8"))
        except OSError:
            key_id = None
    private_reasons = _private_key_ok(private)
    private_matches: bool | None = None
    if public_present and not private_reasons:
        probe = b"ns3-l authority status key-match probe"
        try:
            probe_signature = _sign(probe, private)
            private_matches = not _verify(probe, probe_signature, public)
        except ReleaseAuthorityError as exc:
            private_reasons.append(f"owner private key self-test failed: {exc.code}")
            private_matches = False
        if private_matches is False and not any("does not match" in reason for reason in private_reasons):
            private_reasons.append("owner private key does not match the pinned public key")
    replay = replay_registry_status()
    replay_available = bool(replay.get("available"))
    replay_write_proven = bool(replay.get("writePathProven"))
    blockers = []
    if not _openssl():
        blockers.append("openssl is unavailable")
    if not public_present:
        blockers.append("pinned release authorization public key is not installed")
    if not transport_boundary.BUILD_SUPPORTS_LIVE_WRITES:
        blockers.append("BUILD_SUPPORTS_LIVE_WRITES is False in this build")
    if private_reasons:
        blockers.extend(private_reasons)
    if replay["corruptMarkers"]:
        blockers.append("replay registry contains corrupt consumed markers")
    if not replay_available:
        blockers.append("macOS Keychain replay authority is unavailable")
    blockers.append("production activation mission has not been performed")
    if replay["corruptMarkers"]:
        display = "BLOCKED / REPLAY REGISTRY CORRUPT / LIVE RELEASE NOT AUTHORIZED"
    elif private_matches is False:
        display = "BLOCKED / KEY SELF-TEST FAILED / LIVE RELEASE NOT AUTHORIZED"
    elif not public_present or not _openssl():
        display = "BLOCKED"
    elif private_reasons:
        display = "ENGINEERING READY / KEY SETUP INCOMPLETE / LIVE RELEASE NOT AUTHORIZED"
    elif not replay_available:
        display = "KEY SETUP COMPLETE / TRUST ANCHOR VERIFIED / REPLAY AUTHORITY UNAVAILABLE / PRODUCTION ACTIVATION BLOCKED / LIVE RELEASE NOT AUTHORIZED"
    elif not replay_write_proven:
        display = "KEY SETUP COMPLETE / TRUST ANCHOR VERIFIED / REPLAY AUTHORITY AVAILABLE / WRITE PATH UNPROVEN / PRODUCTION ACTIVATION BLOCKED / LIVE RELEASE NOT AUTHORIZED"
    else:
        display = "KEY SETUP COMPLETE / TRUST ANCHOR VERIFIED / REPLAY AUTHORITY CERTIFIED / PRODUCTION ACTIVATION BLOCKED / LIVE RELEASE NOT AUTHORIZED"
    return {
        "mode": "PRODUCTION-CAPABLE / NOT ACTIVATED",
        "displayStatus": display,
        "liveReleaseAuthorized": False,
        "productionActivationBlocked": True,
        "replayBlockerResolved": bool(replay_available and replay_write_proven),
        "replayWritePathProven": replay_write_proven,
        "productionBuildCertified": False,
        "productionActivationBlockers": list(blockers),
        "replayRegistry": replay,
        "replayAuthority": replay.get("authority"),
        "liveWritesEnabled": False,
        "buildSupportsLiveWrites": transport_boundary.BUILD_SUPPORTS_LIVE_WRITES,
        "publicKeyInstalled": public_present,
        "privateKeyReady": not private_reasons,
        "privateKeyMatchesPin": private_matches,
        "keyId": key_id,
        "opensslAvailable": bool(_openssl()),
        "authorizationTtlSeconds": DEFAULT_TTL_SECONDS,
        "maximumTtlSeconds": MAX_TTL_SECONDS,
        "blockers": blockers,
    }


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Newsletter Studio signed release authority")
    sub = parser.add_subparsers(dest="command", required=True)
    keygen = sub.add_parser("keygen")
    keygen.add_argument("--private-key", default=str(PRIVATE_KEY_PATH))
    keygen.add_argument("--public-key", default=str(PUBLIC_KEY_PATH))
    issue = sub.add_parser("issue")
    issue.add_argument("--candidate", required=True)
    issue.add_argument("--before", required=True)
    issue.add_argument("--course", type=int, required=True)
    issue.add_argument("--page", required=True)
    issue.add_argument("--slug", required=True)
    issue.add_argument("--title", required=True)
    issue.add_argument("--published", action="store_true")
    issue.add_argument("--front-page", action="store_true")
    issue.add_argument("--confirmation", required=True)
    issue.add_argument("--private-key", default=str(PRIVATE_KEY_PATH))
    issue.add_argument("--public-key", default=str(PUBLIC_KEY_PATH))
    issue.add_argument("--ttl", type=int, default=DEFAULT_TTL_SECONDS)
    verify = sub.add_parser("verify")
    verify.add_argument("--authorization", required=True)
    verify.add_argument("--candidate", required=True)
    verify.add_argument("--before", required=True)
    verify.add_argument("--course", type=int, required=True)
    verify.add_argument("--page", required=True)
    verify.add_argument("--slug", required=True)
    verify.add_argument("--title", required=True)
    verify.add_argument("--published", action="store_true")
    verify.add_argument("--front-page", action="store_true")
    verify.add_argument("--public-key", default=str(PUBLIC_KEY_PATH))
    status = sub.add_parser("status")
    status.add_argument("--public-key", default=str(PUBLIC_KEY_PATH))
    args = parser.parse_args(argv)
    if args.command == "keygen":
        print(json.dumps(generate_keypair(Path(args.private_key), Path(args.public_key)), indent=2))
        return 0
    if args.command == "status":
        print(json.dumps(authority_status(args.public_key), indent=2))
        return 0
    if args.command == "issue":
        record = issue_signed_authorization(
            args.candidate, before_state_sha256=args.before,
            target={"courseId": args.course, "pageId": args.page, "pageSlug": args.slug,
                    "pageTitle": args.title, "published": bool(args.published), "frontPage": bool(args.front_page)},
            confirmation=args.confirmation, private_key_path=args.private_key,
            public_key_path=args.public_key, ttl_seconds=args.ttl,
        )
        print(json.dumps({"authorizationId": record["authorizationId"], "expiresAt": record["expiresAt"], "keyId": record["keyId"]}, indent=2))
        return 0
    record = load_signed_authorization(args.authorization)
    if not record:
        print(json.dumps({"status": "NOT_FOUND"}, indent=2))
        return 1
    reasons = validate_signed_authorization(
        record, candidate_id=args.candidate,
        target={"courseId": args.course, "pageId": args.page, "pageSlug": args.slug,
                "pageTitle": args.title, "published": bool(args.published), "frontPage": bool(args.front_page)},
        before_state_sha256=args.before, public_key_path=args.public_key,
    )
    print(json.dumps({"valid": not reasons, "reasons": reasons, "authorizationId": args.authorization}, indent=2))
    return 0 if not reasons else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(_cli(sys.argv[1:]))
