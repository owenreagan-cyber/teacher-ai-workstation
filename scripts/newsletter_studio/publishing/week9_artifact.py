"""Explicit, signed production activation for the NS3-T live Week 9 runtime.

Live writes are not enabled by an environment variable, a feature flag, or a
boolean inside an existing artifact. They require a *signed activation record*
that pins:

* the exact SHA-256 of every production runtime file and its security-relevant
  dependencies (one-use replay, models, release authority, scopes, safe HTTP),
* the pinned Ed25519 public key id,
* the complete operation allowlist,
* the source revision the artifact was built from,
* a deterministic artifact identity derived from all of the above,
* an Ed25519 signature over the record.

``Week9LiveCanvas.from_env`` and ``Week9LiveRelease`` refuse to proceed unless
that record verifies. Editing any covered file after certification breaks the
identity and fails closed. Producing the record is a deliberate signed build
step, not runtime configuration.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
    "scripts/newsletter_studio/publishing/week9_stage_a.py",
    "scripts/newsletter_studio/publishing/models.py",
    "scripts/newsletter_studio/publishing/replay_authority.py",
    "scripts/newsletter_studio/publishing/release_authority.py",
    "scripts/newsletter_studio/publishing/scopes.py",
    "scripts/canvas_llm_phase22/safe_http.py",
)
SCHEMA_VERSION = 1
REQUIRED_STATUS = "CERTIFIED"


class ActivationError(PublishingError):
    def __init__(self, message: str, *, code: str = "ACTIVATION_INVALID") -> None:
        super().__init__(message, code=code, status=403)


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


def artifact_identity(
    hashes: dict[str, str] | None = None,
    *,
    public_key_id: str | None = None,
    source_revision: str = "",
) -> str:
    components = hashes or component_hashes()
    key_id = public_key_id or _pinned_key_id()
    return sha_text(
        "week9-live-artifact:v1:"
        + str(source_revision)
        + ":"
        + sha_payload({"components": components, "publicKeyId": key_id,
                       "scopes": sorted(authority.ALLOWED_SCOPES)})
    )


def _signature_payload(record: dict[str, Any]) -> bytes:
    body = {key: value for key, value in record.items() if key != "signature"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def build_activation_record(
    *,
    source_revision: str,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
) -> dict[str, Any]:
    hashes = component_hashes()
    key_id = _pinned_key_id(public_key_path)
    record: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "status": REQUIRED_STATUS,
        "artifactIdentity": artifact_identity(hashes, public_key_id=key_id, source_revision=source_revision),
        "sourceRevision": str(source_revision),
        "publicKeyId": key_id,
        "componentSha256": hashes,
        "allowedScopes": sorted(authority.ALLOWED_SCOPES),
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "activation": "signed-certified-record",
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
    path: str | Path | None = None,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
) -> Path:
    target = Path(path) if path else ACTIVATION_PATH
    record = build_activation_record(
        source_revision=source_revision,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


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
    if sorted(record.get("allowedScopes") or []) != sorted(authority.ALLOWED_SCOPES):
        reasons.append("activation record operation allowlist does not match the runtime")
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
    expected_identity = artifact_identity(
        hashes, public_key_id=key_id, source_revision=str(record.get("sourceRevision") or "")
    )
    if record.get("artifactIdentity") != expected_identity:
        reasons.append("activation artifact identity does not match the certified value")
    return reasons


def assert_activated(path: str | Path | None = None) -> dict[str, Any]:
    reasons = verify_activation(path)
    if reasons:
        raise ActivationError("; ".join(reasons), code="PRODUCTION_NOT_ACTIVATED")
    target = Path(path) if path else ACTIVATION_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="NS3-T Week 9 production activation")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status")
    status.add_argument("--path", default=None)
    status.add_argument("--public-key", default=None)
    build = sub.add_parser("build")
    build.add_argument("--source-revision", required=True)
    build.add_argument("--path", default=None)
    build.add_argument("--private-key", default=None)
    build.add_argument("--public-key", default=None)
    args = parser.parse_args(argv)
    if args.command == "status":
        reasons = verify_activation(args.path, public_key_path=args.public_key)
        print(json.dumps({"certified": not reasons, "reasons": reasons}, indent=2))
        return 0 if not reasons else 1
    path = write_activation_record(
        source_revision=args.source_revision,
        path=args.path,
        private_key_path=args.private_key,
        public_key_path=args.public_key,
    )
    print(json.dumps({"path": str(path), "reasons": verify_activation(path, public_key_path=args.public_key)}, indent=2))
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_cli(sys.argv[1:]))
