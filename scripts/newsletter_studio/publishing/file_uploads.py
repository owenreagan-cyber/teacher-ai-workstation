"""NS3-P — separately scoped COURSE_FILE_UPLOAD capability (design + fake transport).

This module does not activate live Canvas uploads. The repo build constant is
False, and only the deterministic fake service can be used. The existing
PAGE_BODY_UPDATE capability in ``write_capability.py`` is untouched.

Scope: exactly four approved Q2W9 Spirit Week PNG assets, course 26429, one
exact folder. Every upload is bound to the candidate, filename, MIME, byte size,
SHA-256, folder, a one-use authorization, expiry, and an audit record.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import models

SCOPE = "COURSE_FILE_UPLOAD"
OPERATION = "UPLOAD_COURSE_FILE"
BUILD_SUPPORTS_LIVE_FILE_UPLOADS = False
APPROVED_COURSE_ID = 26429
APPROVED_FOLDER = "Course Files / Q2W9 Newsletter / Spirit Week"
ALLOWED_UPLOAD_HOSTS = frozenset({"fake.canvas.local"})
ALLOWED_CANVAS_API_HOST = "thalesacademy.instructure.com"
ALLOWED_CANVAS_STORAGE_HOSTS = frozenset({"instructure-uploads.s3.amazonaws.com"})
MAX_ASSET_BYTES = 2_000_000

APPROVED_ASSETS: dict[str, dict[str, Any]] = {
    "spirit-twinkle-tuesday": {
        "filename": "spirit-twinkle-tuesday.png",
        "sha256": "56ff5ada3f8b1dbba22bffab1c56968d2789a878594d6a769d1f73be6536c73f",
        "size": 113590,
        "mime": "image/png",
    },
    "spirit-winter-wonderland-wednesday": {
        "filename": "spirit-winter-wonderland-wednesday.png",
        "sha256": "50bcbf61e3539002c7798a7a4aa94918213d3e36752f16bf79d81855596b58d2",
        "size": 111818,
        "mime": "image/png",
    },
    "spirit-tinsel-toes-thursday": {
        "filename": "spirit-tinsel-toes-thursday.png",
        "sha256": "d43586ae4bdf347d3b4b55e2c8cbc4186411a7f81d367adcc0eca92016c3b2a5",
        "size": 76133,
        "mime": "image/png",
    },
    "spirit-festive-friday": {
        "filename": "spirit-festive-friday.png",
        "sha256": "582c9b52bc9d767b56f920c2517436f051f723faa669be4af1030f6fb2b0506f",
        "size": 100344,
        "mime": "image/png",
    },
}


class UploadError(RuntimeError):
    def __init__(self, message: str, *, code: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_payload(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class AssetSpec:
    assetKey: str
    candidateId: str
    filename: str
    mime: str
    size: int
    sha256: str
    folder: str = APPROVED_FOLDER
    courseId: int = APPROVED_COURSE_ID

    def validate(self) -> None:
        approved = APPROVED_ASSETS.get(self.assetKey)
        if not approved:
            raise UploadError("asset is not approved", code="ASSET_NOT_APPROVED", status=403)
        if self.courseId != APPROVED_COURSE_ID:
            raise UploadError("course is not approved", code="COURSE_NOT_APPROVED", status=403)
        if self.folder != APPROVED_FOLDER:
            raise UploadError("folder is not approved", code="FOLDER_NOT_APPROVED", status=403)
        for field in ("filename", "mime", "size", "sha256"):
            if getattr(self, field) != approved[field]:
                raise UploadError(f"{field} does not match the approved asset", code="ASSET_BINDING_MISMATCH", status=409)
        if not self.candidateId.startswith("ns3d-q2w9-r6-"):
            raise UploadError("candidate is not the approved r6 artifact", code="CANDIDATE_NOT_APPROVED", status=403)


@dataclass(frozen=True)
class UploadAuthorization:
    authorizationId: str
    scope: str
    operation: str
    candidateId: str
    assetKey: str
    courseId: int
    filename: str
    mime: str
    size: int
    sha256: str
    folder: str
    issuedAt: str
    expiresAt: str
    nonce: str
    signature: str = ""

    def binding(self) -> dict[str, Any]:
        body = asdict(self)
        body.pop("signature", None)
        return body

    def binding_sha256(self) -> str:
        return sha_payload(self.binding())

    def is_expired(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        return now >= datetime.fromisoformat(self.expiresAt)

    def validate_shape(self) -> None:
        if self.scope != SCOPE or self.operation != OPERATION:
            raise UploadError("authorization scope is wrong", code="SCOPE_MISMATCH", status=403)
        if self.courseId != APPROVED_COURSE_ID:
            raise UploadError("authorization course is wrong", code="COURSE_NOT_APPROVED", status=403)
        if self.folder != APPROVED_FOLDER:
            raise UploadError("authorization folder is wrong", code="FOLDER_NOT_APPROVED", status=403)
        approved = APPROVED_ASSETS.get(self.assetKey)
        if not approved:
            raise UploadError("authorization asset is not approved", code="ASSET_NOT_APPROVED", status=403)
        if (self.filename, self.mime, self.size, self.sha256) != (
            approved["filename"], approved["mime"], approved["size"], approved["sha256"]
        ):
            raise UploadError("authorization metadata is wrong", code="ASSET_BINDING_MISMATCH", status=409)
        if not self.candidateId.startswith("ns3d-q2w9-r6-"):
            raise UploadError("authorization candidate is wrong", code="CANDIDATE_NOT_APPROVED", status=403)


def live_upload_contract() -> dict[str, Any]:
    """Return the reviewed multipart contract without performing any upload.

    The build constant is False, so this function fails closed before the
    canonical credential loader is touched. When a future reviewed build flips
    the constant, the contract is: initiate via the Canvas API, read the
    one-time upload URL, POST multipart only to the returned allowlisted host,
    never send the bearer token to storage, then read back and hash the file.
    """
    if not BUILD_SUPPORTS_LIVE_FILE_UPLOADS:
        raise UploadError("live file uploads are disabled in this build", code="LIVE_UPLOADS_DISABLED", status=403)
    from scripts.canvas_llm_phase22 import canvas_credentials  # imported only when enabled

    credentials = canvas_credentials.load_credentials()
    if credentials.get("CANVAS_BASE_URL") != f"https://{ALLOWED_CANVAS_API_HOST}":
        raise UploadError("Canvas base URL is not the approved host", code="UPLOAD_HOST_REFUSED", status=403)
    return {
        "initiate": f"POST https://{ALLOWED_CANVAS_API_HOST}/api/v1/courses/{APPROVED_COURSE_ID}/files",
        "multipart": ["name", "size", "content_type", "parent_folder_id", "file"],
        "uploadHosts": sorted(ALLOWED_CANVAS_STORAGE_HOSTS | {ALLOWED_CANVAS_API_HOST}),
        "authHeader": "Canvas API host only; never sent to storage hosts",
        "redirects": "refused unless the redirect target is the same allowlisted Canvas API host",
        "readback": f"GET https://{ALLOWED_CANVAS_API_HOST}/api/v1/courses/{APPROVED_COURSE_ID}/files/:id + download hash",
    }


class TestUploadAuthority:
    """Test-only signer and one-use replay authority. Never used for live uploads."""

    def __init__(self, *, state_root: Path, key: bytes, clock=None) -> None:
        self.state_root = Path(state_root)
        self.key = key
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.state_root.mkdir(parents=True, exist_ok=True)

    def issue(self, spec: AssetSpec, *, ttl_seconds: int = 300, nonce: str | None = None) -> UploadAuthorization:
        spec.validate()
        now = self.clock()
        auth = UploadAuthorization(
            authorizationId=f"upload-auth-{sha_payload([spec.assetKey, spec.sha256, nonce])[:16]}",
            scope=SCOPE,
            operation=OPERATION,
            candidateId=spec.candidateId,
            assetKey=spec.assetKey,
            courseId=spec.courseId,
            filename=spec.filename,
            mime=spec.mime,
            size=spec.size,
            sha256=spec.sha256,
            folder=spec.folder,
            issuedAt=now.isoformat(),
            expiresAt=(now + timedelta(seconds=ttl_seconds)).isoformat(),
            nonce=nonce or os.urandom(16).hex(),
        )
        return UploadAuthorization(**{**asdict(auth), "signature": self._sign(auth)})

    def _sign(self, auth: UploadAuthorization) -> str:
        return hmac.new(self.key, json.dumps(auth.binding(), sort_keys=True).encode(), hashlib.sha256).hexdigest()

    def verify(self, auth: UploadAuthorization) -> None:
        auth.validate_shape()
        if auth.is_expired(self.clock()):
            raise UploadError("authorization expired", code="AUTHORIZATION_EXPIRED", status=403)
        if not hmac.compare_digest(auth.signature, self._sign(auth)):
            raise UploadError("authorization signature is invalid", code="AUTHORIZATION_SIGNATURE_INVALID", status=403)

    def consume(self, auth: UploadAuthorization) -> None:
        self.verify(auth)
        marker = self.state_root / "replay" / f"{auth.binding_sha256()}.json"
        try:
            models.durable_exclusive_write(
                marker,
                {
                    "authorizationId": auth.authorizationId,
                    "candidateId": auth.candidateId,
                    "assetKey": auth.assetKey,
                    "nonce": auth.nonce,
                    "consumedAt": self.clock().isoformat(),
                },
            )
        except FileExistsError as exc:
            raise UploadError("authorization was already consumed", code="REPLAY_DETECTED", status=403) from exc


# Process-local one-use capability context.
_local = threading.local()
_MINT_TOKEN = object()


def _mint_capability(auth: UploadAuthorization, *, _token: Any = None) -> dict[str, str]:
    if _token is not _MINT_TOKEN:
        raise UploadError("upload capability minting is private", code="UPLOAD_CAPABILITY_REQUIRED", status=403)
    context = {"binding": auth.binding_sha256(), "authorizationId": auth.authorizationId, "used": "0"}
    _local.context = context
    return dict(context)


def _consume_capability(auth: UploadAuthorization) -> None:
    context = getattr(_local, "context", None)
    if not context or context.get("binding") != auth.binding_sha256():
        raise UploadError("upload capability is required", code="UPLOAD_CAPABILITY_REQUIRED", status=403)
    if context.get("used") == "1":
        raise UploadError("upload capability was already consumed", code="UPLOAD_CAPABILITY_CONSUMED", status=403)
    context["used"] = "1"


def _clear_capability() -> None:
    _local.context = None


@dataclass(frozen=True)
class CanvasFileRecord:
    fileId: int
    courseId: int
    filename: str
    mime: str
    size: int
    sha256: str
    folder: str
    url: str
    fake: bool = True


class FakeCanvasFileService:
    """Deterministic in-memory Canvas file service. Never performs network I/O."""

    is_fake = True

    def __init__(self) -> None:
        self.files: dict[int, CanvasFileRecord] = {}
        self.by_key: dict[tuple[int, str, str], CanvasFileRecord] = {}
        self.partials: list[dict[str, Any]] = []
        self.write_count = 0
        self._next_id = 9001
        self._lock = threading.Lock()

    def upload(
        self,
        auth: UploadAuthorization,
        data: bytes,
        *,
        multipart: bool = True,
        interrupt_at: int | None = None,
        redirect_to: str | None = None,
    ) -> CanvasFileRecord:
        host = redirect_to or "fake.canvas.local"
        if host not in ALLOWED_UPLOAD_HOSTS:
            raise UploadError("upload host is not allowed", code="REDIRECT_REFUSED", status=403)
        if not multipart:
            raise UploadError("multipart upload is required", code="MULTIPART_REQUIRED", status=400)
        if len(data) != auth.size or sha_bytes(data) != auth.sha256:
            raise UploadError("upload bytes do not match the authorization", code="ASSET_CHANGED", status=409)
        if interrupt_at is not None and len(data) > interrupt_at:
            self.partials.append(
                {"courseId": auth.courseId, "filename": auth.filename, "bytesReceived": interrupt_at, "sha256": sha_bytes(data[:interrupt_at])}
            )
            raise UploadError("multipart upload interrupted", code="UPLOAD_INTERRUPTED", status=503)
        with self._lock:
            key = (auth.courseId, auth.folder, auth.filename)
            existing = self.by_key.get(key)
            if existing:
                if existing.sha256 == auth.sha256:
                    return CanvasFileRecord(**{**asdict(existing), "fileId": existing.fileId})
                raise UploadError("a different file already uses this name", code="FILE_CONFLICT", status=409)
            file_id = self._next_id
            self._next_id += 1
            record = CanvasFileRecord(
                fileId=file_id,
                courseId=auth.courseId,
                filename=auth.filename,
                mime=auth.mime,
                size=auth.size,
                sha256=auth.sha256,
                folder=auth.folder,
                url=f"https://fake.canvas.local/courses/{auth.courseId}/files/{file_id}",
            )
            self.files[file_id] = record
            self.by_key[key] = record
            self.write_count += 1
            return record

    def readback(self, record: CanvasFileRecord, *, override_sha256: str | None = None) -> dict[str, Any]:
        stored = self.files.get(record.fileId)
        if not stored:
            raise UploadError("file record is missing", code="READBACK_MISSING", status=409)
        return {
            "fileId": stored.fileId,
            "courseId": stored.courseId,
            "filename": stored.filename,
            "mime": stored.mime,
            "size": stored.size,
            "sha256": override_sha256 or stored.sha256,
            "folder": stored.folder,
            "url": stored.url,
        }

    def folder_exists(self, course_id: int, folder: str) -> bool:
        return any(r.courseId == course_id and r.folder == folder for r in self.files.values())


class TrustedCourseFileUploader:
    """Consumes the signed, one-use capability and performs exactly one upload."""

    def __init__(self, *, authority: TestUploadAuthority, service: FakeCanvasFileService, audit_path: Path) -> None:
        self.authority = authority
        self.service = service
        self.audit_path = Path(audit_path)
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)

    def upload(
        self,
        auth: UploadAuthorization,
        data: bytes,
        *,
        interrupt_at: int | None = None,
        redirect_to: str | None = None,
        readback_override: str | None = None,
    ) -> dict[str, Any]:
        if not self.service.is_fake and not BUILD_SUPPORTS_LIVE_FILE_UPLOADS:
            raise UploadError("live file uploads are disabled in this build", code="LIVE_UPLOADS_DISABLED", status=403)
        self.authority.consume(auth)
        _mint_capability(auth, _token=_MINT_TOKEN)
        try:
            _consume_capability(auth)
            record = self.service.upload(
                auth,
                data,
                multipart=True,
                interrupt_at=interrupt_at,
                redirect_to=redirect_to,
            )
            readback = self.service.readback(record, override_sha256=readback_override)
            if readback["sha256"] != auth.sha256 or readback["size"] != auth.size:
                raise UploadError("readback does not match the uploaded asset", code="READBACK_MISMATCH", status=409)
            receipt = {
                "authorizationId": auth.authorizationId,
                "candidateId": auth.candidateId,
                "assetKey": auth.assetKey,
                "record": readback,
                "status": "FAKE_VERIFIED",
                "transport": "fake",
                "liveCanvasWrites": 0,
                "completedAt": self.authority.clock().isoformat(),
            }
            self._audit(receipt)
            return receipt
        finally:
            _clear_capability()

    def _audit(self, receipt: dict[str, Any]) -> None:
        line = json.dumps(receipt, sort_keys=True)
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
