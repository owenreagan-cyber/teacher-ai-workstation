"""Trusted replay authority for Newsletter Studio production releases (NS3-N).

The local ``.local`` markers are durable but not rollback-resistant. This module
adds an OS-backed authority: a macOS Keychain item for the candidate claim and a
second item for the signed authorization. ``security add-generic-password``
without ``-U`` is an atomic create-if-absent operation, so concurrent consumers
cannot both win. A normal restore of ``.local`` does not touch the Keychain, so a
consumed capability cannot be replayed by restoring application state.

The Keychain does **not** provide a general compare-and-swap or an irreversible
counter. The guarantee is per authorization/candidate item plus a process lock.
A full restore of the Keychain itself, or an owner-level deletion of the items,
can remove the evidence; that is documented as the remaining trust limit.

No Canvas token, private key, student data, or release capability is stored in
the Keychain payload. Only public binding metadata and a SHA-256 binding hash are
stored.
"""
from __future__ import annotations

import fcntl
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing.models import (
    PublishingError,
    _now,
    durable_exclusive_write,
    sha_payload,
)

SERVICE = "com.teacher-ai-workstation.newsletter.release-authority"
SCHEMA_VERSION = 1
REPO_ROOT = Path(__file__).resolve().parents[3]
CERTIFICATION_EVIDENCE = REPO_ROOT / ".local" / "ns3n" / "keychain-certification.json"
DEFAULT_STATE_DIR = Path.home() / "Library" / "Application Support" / "TeacherAIWorkstation" / "replay-authority"
AUTHORIZATION_ID_RE = re.compile(r"rel-auth-[a-f0-9]{32}")
SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9._-]+")
SECURITY_PATH = Path("/usr/bin/security")
ALLOWED_RELEASE_PROOFS = frozenset({"FAILED_NO_WRITE"})
CERTIFICATION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

BINDING_FIELDS = (
    "authorizationId",
    "candidateId",
    "manifestHash",
    "htmlSha256",
    "contentHash",
    "verificationHash",
    "canvasEnvironment",
    "courseId",
    "pageId",
    "pageSlug",
    "pageTitle",
    "scope",
    "operation",
    "beforeStateSha256",
    "expectedPublished",
    "expectedFrontPage",
    "issuedAt",
    "expiresAt",
    "nonce",
    "issuer",
    "keyId",
    "approvalId",
    "approvalNonceSha256",
    "releaseScopeSha256",
    "releaseEpoch",
    "recoveryEvidenceSha256",
    "replayIdentityVersion",
    "signatureAlgorithm",
)


class ReplayAuthorityError(PublishingError):
    def __init__(self, message: str, *, code: str = "REPLAY_AUTHORITY_ERROR", status: int = 409) -> None:
        super().__init__(message, code=code, status=status)


def binding_for(record: dict[str, Any]) -> dict[str, Any]:
    payload = {"schemaVersion": SCHEMA_VERSION}
    legacy_optional = frozenset({
        "releaseScopeSha256",
        "releaseEpoch",
        "recoveryEvidenceSha256",
        "replayIdentityVersion",
    })
    for field in BINDING_FIELDS:
        value = record.get(field)
        # Legacy records predate the release-scope and epoch bindings. Omitting
        # a field only when it is absent preserves their existing binding
        # hashes, while every new record binds the values explicitly.
        if field in legacy_optional and value is None:
            continue
        payload[field] = value
    return payload


def binding_sha256(record: dict[str, Any]) -> str:
    return sha_payload(binding_for(record))


def authorization_account(record: dict[str, Any]) -> str:
    authorization_id = str(record.get("authorizationId") or "")
    if not AUTHORIZATION_ID_RE.fullmatch(authorization_id):
        raise ReplayAuthorityError("authorization id is invalid for the replay authority", code="REPLAY_AUTHORITY_BAD_BINDING")
    return f"authorization:{authorization_id}"


def candidate_account(record: dict[str, Any]) -> str:
    candidate = SAFE_TOKEN_RE.sub("_", str(record.get("candidateId") or "unknown")).strip("._") or "unknown"
    operation = SAFE_TOKEN_RE.sub("_", str(record.get("operation") or "unknown")).strip("._") or "unknown"
    return f"candidate:{candidate}:{operation}"


def _payload(record: dict[str, Any], *, actor: str) -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "authorizationId": str(record.get("authorizationId")),
        "candidateId": record.get("candidateId"),
        "operation": record.get("operation"),
        "bindingSha256": binding_sha256(record),
        "claimToken": secrets.token_hex(32),
        "consumedAt": _now(),
        "actor": actor,
    }


class _LockMixin:
    lock_path: Path
    timeout_seconds: float

    def _acquire_lock(self) -> int:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.lock_path.parent, 0o700)
        except OSError:
            pass
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        except OSError as exc:
            raise ReplayAuthorityError("replay authority lock is unavailable", code="REPLAY_AUTHORITY_UNAVAILABLE") from exc
        deadline = time.monotonic() + max(0.1, float(self.timeout_seconds))
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    raise ReplayAuthorityError("another replay authority consumer is active", code="REPLAY_AUTHORITY_BUSY")
                time.sleep(0.05)

    @staticmethod
    def _release_lock(fd: int) -> None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


class KeychainReplayAuthority(_LockMixin):
    """macOS Keychain-backed replay authority.

    ``keychain_path=None`` uses the owner login Keychain. Tests must pass an
    isolated temporary keychain path; synthetic tests must never modify the login
    Keychain.
    """

    kind = "macos-keychain"

    def __init__(
        self,
        *,
        keychain_path: str | Path | None = None,
        lock_path: str | Path | None = None,
        timeout_seconds: float = 2.0,
        service: str = SERVICE,
    ) -> None:
        self.service = str(service)
        self.keychain_path = Path(keychain_path).expanduser() if keychain_path else None
        self.lock_path = Path(lock_path).expanduser() if lock_path else DEFAULT_STATE_DIR / "authority.lock"
        self.timeout_seconds = timeout_seconds
        self.cli = str(SECURITY_PATH) if SECURITY_PATH.exists() else shutil.which("security")

    def _args(self, args: list[str]) -> list[str]:
        if not self.cli:
            raise ReplayAuthorityError("macOS security CLI is unavailable", code="REPLAY_AUTHORITY_UNAVAILABLE")
        result = [self.cli, *args]
        if self.keychain_path is not None:
            result.append(str(self.keychain_path))
        return result

    def _run(self, args: list[str]) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                self._args(args), capture_output=True, text=True, timeout=15, check=False,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReplayAuthorityError("replay authority command failed", code="REPLAY_AUTHORITY_UNAVAILABLE") from exc

    def _find(self, account: str) -> dict[str, Any] | None:
        result = self._run(["find-generic-password", "-a", account, "-s", self.service, "-w"])
        if result.returncode == 0:
            raw = (result.stdout or "").strip()
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ReplayAuthorityError("replay authority item is corrupt", code="REPLAY_AUTHORITY_CORRUPT") from exc
            if not isinstance(value, dict):
                raise ReplayAuthorityError("replay authority item is malformed", code="REPLAY_AUTHORITY_CORRUPT")
            return value
        if result.returncode == 44 or "could not be found" in (result.stderr or "").lower():
            return None
        raise ReplayAuthorityError("replay authority is unavailable or locked", code="REPLAY_AUTHORITY_UNAVAILABLE")

    def _add(self, account: str, payload: dict[str, Any]) -> str:
        value = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        result = self._run([
            "add-generic-password", "-a", account, "-s", self.service,
            "-w", value, "-T", self.cli or "/usr/bin/security",
        ])
        if result.returncode == 0:
            return "added"
        if result.returncode == 45 or "already exists" in (result.stderr or "").lower():
            return "exists"
        raise ReplayAuthorityError("replay authority could not record consumption", code="REPLAY_AUTHORITY_UNAVAILABLE")

    def _delete(self, account: str) -> bool:
        result = self._run(["delete-generic-password", "-a", account, "-s", self.service])
        if result.returncode == 0:
            return True
        if result.returncode == 44 or "could not be found" in (result.stderr or "").lower():
            return False
        raise ReplayAuthorityError("replay authority could not release the candidate claim", code="REPLAY_AUTHORITY_UNAVAILABLE")

    def _cleanup_candidate(self, account: str) -> bool:
        """Best-effort cleanup of a candidate written by this attempt."""
        try:
            self._delete(account)
            return True
        except ReplayAuthorityError:
            return False

    def consume(self, record: dict[str, Any], *, actor: str = "production-release") -> dict[str, Any]:
        candidate = candidate_account(record)
        authorization = authorization_account(record)
        payload = _payload(record, actor=actor)
        binding_sha = payload["bindingSha256"]
        fd = self._acquire_lock()
        try:
            prior_candidate = self._find(candidate)
            if prior_candidate is not None:
                if prior_candidate.get("authorizationId") == payload["authorizationId"] and prior_candidate.get("bindingSha256") == binding_sha:
                    raise ReplayAuthorityError("authorization has already been consumed", code="AUTHORIZATION_REPLAY")
                raise ReplayAuthorityError(
                    f"candidate already has a release claim: {prior_candidate.get('authorizationId')}",
                    code="RELEASE_ALREADY_EXISTS",
                )
            prior_authorization = self._find(authorization)
            if prior_authorization is not None:
                if prior_authorization.get("bindingSha256") == binding_sha:
                    raise ReplayAuthorityError("authorization has already been consumed", code="AUTHORIZATION_REPLAY")
                raise ReplayAuthorityError("authorization replay record does not match the signed binding", code="REPLAY_AUTHORITY_CORRUPT")

            candidate_result = self._add(candidate, payload)
            if candidate_result == "exists":
                raise ReplayAuthorityError("candidate was claimed concurrently", code="RELEASE_ALREADY_EXISTS")
            try:
                authorization_result = self._add(authorization, payload)
            except BaseException:
                # The candidate was written by this attempt but the second item
                # was not. Remove the partial claim so a cancellation does not
                # strand the operation until manual Keychain cleanup.
                self._cleanup_candidate(candidate)
                raise
            if authorization_result == "exists":
                self._cleanup_candidate(candidate)
                raise ReplayAuthorityError("authorization was consumed concurrently", code="AUTHORIZATION_REPLAY")

            if self._find(candidate) != payload or self._find(authorization) != payload:
                raise ReplayAuthorityError("replay authority verification failed", code="REPLAY_AUTHORITY_CORRUPT")
            return {
                "authority": self.kind,
                "authorizationId": payload["authorizationId"],
                "bindingSha256": binding_sha,
                "claimToken": payload["claimToken"],
                "candidateAccount": candidate,
                "consumedAt": payload["consumedAt"],
            }
        finally:
            self._release_lock(fd)

    def release_candidate(self, record: dict[str, Any], *, proof: str, claim_token: str) -> bool:
        if proof not in ALLOWED_RELEASE_PROOFS or not claim_token:
            raise ReplayAuthorityError("candidate release requires the approved proof and consuming claim token", code="REPLAY_AUTHORITY_BAD_BINDING")
        candidate = candidate_account(record)
        fd = self._acquire_lock()
        try:
            existing = self._find(candidate)
            if existing is None:
                return False
            if (
                existing.get("authorizationId") != record.get("authorizationId")
                or existing.get("bindingSha256") != binding_sha256(record)
                or existing.get("claimToken") != claim_token
            ):
                raise ReplayAuthorityError("candidate claim does not match this consuming attempt", code="REPLAY_AUTHORITY_CLAIM_MISMATCH")
            return self._delete(candidate)
        finally:
            self._release_lock(fd)

    def status(self) -> dict[str, Any]:
        available = bool(self.cli) and platform.system() == "Darwin"
        detail = "macOS Keychain replay authority available" if available else "macOS Keychain replay authority is unavailable"
        login_probe = "not_run"
        if available and self.keychain_path is not None:
            try:
                self._find("__ns3n_probe__")
                login_probe = "ok"
            except ReplayAuthorityError as exc:
                available = False
                login_probe = "failed"
                detail = f"macOS Keychain replay authority probe failed: {exc.code}"
        elif available:
            # Never query the owner's login Keychain for status: a search can
            # raise a SecurityAgent password dialog. The actual release consume
            # is the bounded owner-mediated Keychain action.
            detail = "security CLI available; login Keychain not queried by status"
        write_path_proven = False
        certification_source = "read-only-probe"
        if available and CERTIFICATION_EVIDENCE.exists():
            try:
                evidence = json.loads(CERTIFICATION_EVIDENCE.read_text(encoding="utf-8"))
                executed = datetime.fromisoformat(str(evidence.get("executedAt") or "").replace("Z", "+00:00"))
                age = (datetime.now(timezone.utc) - executed).total_seconds()
                if (
                    evidence.get("status") == "CERTIFIED"
                    and evidence.get("keychain") == "isolated-temp-keychain"
                    and 0 <= age <= CERTIFICATION_MAX_AGE_SECONDS
                ):
                    write_path_proven = True
                    certification_source = "isolated-temp-keychain-tests"
            except (OSError, json.JSONDecodeError):
                write_path_proven = False
        return {
            "kind": self.kind,
            "available": available,
            "writePathProven": write_path_proven,
            "certificationSource": certification_source,
            "loginProbe": login_probe,
            "service": self.service,
            "keychainPath": str(self.keychain_path) if self.keychain_path else "login",
            "rollbackResistant": available,
            "fullKeychainRestoreResistant": False,
            "productionActivationBlocked": True,
            "detail": detail,
        }


class FileReplayAuthority(_LockMixin):
    """Test-only replay authority with the same two-claim semantics.

    This is intentionally not rollback-resistant and must never be used for a
    production activation. CI and synthetic rehearsals use it explicitly.
    """

    kind = "file-test"

    def __init__(self, root: str | Path, *, timeout_seconds: float = 2.0) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.root / "authority.lock"
        self.timeout_seconds = timeout_seconds

    def _path(self, account: str) -> Path:
        safe = SAFE_TOKEN_RE.sub("_", account)
        return self.root / f"{safe}.json"

    def _find(self, account: str) -> dict[str, Any] | None:
        path = self._path(account)
        if not path.exists():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReplayAuthorityError("replay authority item is corrupt", code="REPLAY_AUTHORITY_CORRUPT") from exc
        if not isinstance(value, dict):
            raise ReplayAuthorityError("replay authority item is malformed", code="REPLAY_AUTHORITY_CORRUPT")
        return value

    def _add(self, account: str, payload: dict[str, Any]) -> str:
        try:
            durable_exclusive_write(self._path(account), payload)
            return "added"
        except FileExistsError:
            return "exists"

    def consume(self, record: dict[str, Any], *, actor: str = "production-release") -> dict[str, Any]:
        candidate = candidate_account(record)
        authorization = authorization_account(record)
        payload = _payload(record, actor=actor)
        binding_sha = payload["bindingSha256"]
        fd = self._acquire_lock()
        try:
            prior_candidate = self._find(candidate)
            if prior_candidate is not None:
                if prior_candidate.get("authorizationId") == payload["authorizationId"] and prior_candidate.get("bindingSha256") == binding_sha:
                    raise ReplayAuthorityError("authorization has already been consumed", code="AUTHORIZATION_REPLAY")
                raise ReplayAuthorityError(
                    f"candidate already has a release claim: {prior_candidate.get('authorizationId')}",
                    code="RELEASE_ALREADY_EXISTS",
                )
            prior_authorization = self._find(authorization)
            if prior_authorization is not None:
                if prior_authorization.get("bindingSha256") == binding_sha:
                    raise ReplayAuthorityError("authorization has already been consumed", code="AUTHORIZATION_REPLAY")
                raise ReplayAuthorityError("authorization replay record does not match the signed binding", code="REPLAY_AUTHORITY_CORRUPT")
            if self._add(candidate, payload) == "exists":
                raise ReplayAuthorityError("candidate was claimed concurrently", code="RELEASE_ALREADY_EXISTS")
            if self._add(authorization, payload) == "exists":
                raise ReplayAuthorityError("authorization was consumed concurrently", code="AUTHORIZATION_REPLAY")
            return {
                "authority": self.kind,
                "authorizationId": payload["authorizationId"],
                "bindingSha256": binding_sha,
                "claimToken": payload["claimToken"],
                "candidateAccount": candidate,
                "consumedAt": payload["consumedAt"],
            }
        finally:
            self._release_lock(fd)

    def release_candidate(self, record: dict[str, Any], *, proof: str, claim_token: str) -> bool:
        if proof not in ALLOWED_RELEASE_PROOFS or not claim_token:
            raise ReplayAuthorityError("candidate release requires the approved proof and consuming claim token", code="REPLAY_AUTHORITY_BAD_BINDING")
        candidate = candidate_account(record)
        fd = self._acquire_lock()
        try:
            existing = self._find(candidate)
            if existing is None:
                return False
            if (
                existing.get("authorizationId") != record.get("authorizationId")
                or existing.get("bindingSha256") != binding_sha256(record)
                or existing.get("claimToken") != claim_token
            ):
                raise ReplayAuthorityError("candidate claim does not match this consuming attempt", code="REPLAY_AUTHORITY_CLAIM_MISMATCH")
            try:
                self._path(candidate).unlink()
                return True
            except OSError as exc:
                raise ReplayAuthorityError("candidate claim could not be released", code="REPLAY_AUTHORITY_UNAVAILABLE") from exc
        finally:
            self._release_lock(fd)

    def status(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "available": True,
            "service": "file-test",
            "keychainPath": str(self.root),
            "writePathProven": False,
            "certificationSource": "test-only",
            "rollbackResistant": False,
            "fullKeychainRestoreResistant": False,
            "productionActivationBlocked": True,
            "testOnly": True,
            "detail": "test-only file replay authority; not production",
        }


class UnavailableReplayAuthority:
    kind = "unavailable"

    def consume(self, record: dict[str, Any], *, actor: str = "production-release") -> dict[str, Any]:
        raise ReplayAuthorityError("replay authority is unavailable", code="REPLAY_AUTHORITY_UNAVAILABLE")

    def release_candidate(self, record: dict[str, Any], *, proof: str, claim_token: str = "") -> bool:
        return False

    def status(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "available": False,
            "service": SERVICE,
            "keychainPath": "unavailable",
            "writePathProven": False,
            "certificationSource": "unavailable",
            "rollbackResistant": False,
            "fullKeychainRestoreResistant": False,
            "productionActivationBlocked": True,
            "detail": "macOS Keychain replay authority is unavailable on this platform",
        }


def default_replay_authority() -> Any:
    """Return the production replay authority, or a fail-closed unavailable one."""
    if platform.system() == "Darwin" and (SECURITY_PATH.exists() or shutil.which("security")):
        return KeychainReplayAuthority()
    return UnavailableReplayAuthority()
