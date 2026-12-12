"""NS3-Q Week 9 operation-bound release capability (fake transport + certification).

This is additive to the existing PAGE_BODY_UPDATE and COURSE_FILE_UPLOAD
controls. It implements separate scopes for page updates, folder creation,
assignment creation, and announcement create/update/schedule, with signed
one-use authorizations, durable replay protection, exact target/payload
binding, readback verification, and an append-only audit.

Live writes are disabled in this build. The only service here is deterministic
and in-memory; every receipt is labeled SIMULATED VERIFIED.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import threading
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import models

BUILD_SUPPORTS_LIVE_WEEK9_WRITES = False

PAGE_BODY_UPDATE = "PAGE_BODY_UPDATE"
COURSE_FILE_UPLOAD = "COURSE_FILE_UPLOAD"
COURSE_FOLDER_CREATE = "COURSE_FOLDER_CREATE"
ASSIGNMENT_CREATE = "ASSIGNMENT_CREATE"
ANNOUNCEMENT_CREATE = "ANNOUNCEMENT_CREATE"
ANNOUNCEMENT_UPDATE = "ANNOUNCEMENT_UPDATE"
ANNOUNCEMENT_SCHEDULE = "ANNOUNCEMENT_SCHEDULE"
FRONT_PAGE_SELECTION = "FRONT_PAGE_SELECTION"
FRONT_PAGE_RESTORE = "FRONT_PAGE_RESTORE"

SCOPE_OPERATIONS = {
    PAGE_BODY_UPDATE: "UPDATE_PAGE_BODY",
    COURSE_FILE_UPLOAD: "UPLOAD_COURSE_FILE",
    COURSE_FOLDER_CREATE: "CREATE_COURSE_FOLDER",
    ASSIGNMENT_CREATE: "CREATE_ASSIGNMENT",
    ANNOUNCEMENT_CREATE: "CREATE_ANNOUNCEMENT",
    ANNOUNCEMENT_UPDATE: "UPDATE_ANNOUNCEMENT",
    ANNOUNCEMENT_SCHEDULE: "SCHEDULE_ANNOUNCEMENT",
    FRONT_PAGE_SELECTION: "SELECT_FRONT_PAGE",
    FRONT_PAGE_RESTORE: "RESTORE_FRONT_PAGE",
}
ALLOWED_SCOPES = frozenset(SCOPE_OPERATIONS)
_MINT_TOKEN = object()
_TEST_HOOK_TOKEN = object()
APPROVED_COURSES = frozenset({26429, 26404, 26442, 28171, 28166})
APPROVED_FOLDER = "Course Files / Q2W9 Newsletter / Spirit Week"
APPROVED_FOLDER_PATHS = frozenset({"Course Files / Q2W9 Newsletter", APPROVED_FOLDER})


class Week9Error(RuntimeError):
    def __init__(self, message: str, *, code: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_payload(payload: Any) -> str:
    return sha_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


@dataclass(frozen=True)
class Week9Authorization:
    authorizationId: str
    packageId: str
    scope: str
    operation: str
    courseId: int
    descriptorId: str
    descriptorHash: str
    payloadSha256: str
    beforeSha256: str | None
    scheduleUtc: str | None
    issuer: str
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
        try:
            expiry = datetime.fromisoformat(self.expiresAt)
        except (TypeError, ValueError) as exc:
            raise Week9Error("authorization expiry is invalid", code="AUTHORIZATION_INVALID", status=403) from exc
        return now >= expiry

    def validate_shape(self) -> None:
        if self.scope not in ALLOWED_SCOPES:
            raise Week9Error("scope is not allowed", code="SCOPE_NOT_ALLOWED", status=403)
        if self.operation != SCOPE_OPERATIONS[self.scope]:
            raise Week9Error("operation does not match scope", code="WRONG_OPERATION_SCOPE", status=403)
        if self.courseId not in APPROVED_COURSES:
            raise Week9Error("course is not approved", code="COURSE_NOT_APPROVED", status=403)
        for value, name in ((self.descriptorHash, "descriptor"), (self.payloadSha256, "payload")):
            if len(value) != 64:
                raise Week9Error(f"{name} hash is invalid", code="BAD_AUTHORIZATION", status=403)
        if self.beforeSha256 is not None and len(self.beforeSha256) != 64:
            raise Week9Error("before-state hash is invalid", code="BAD_AUTHORIZATION", status=403)


class Week9TestAuthority:
    """Test-only HMAC signer plus durable one-use replay authority."""

    def __init__(self, *, state_root: Path, key: bytes, clock=None) -> None:
        self.state_root = Path(state_root)
        self.key = key
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.state_root.mkdir(parents=True, exist_ok=True)

    def issue(
        self,
        *,
        packageId: str,
        descriptor: dict[str, Any],
        payloadSha256: str,
        beforeSha256: str | None = None,
        scheduleUtc: str | None = None,
        ttl_seconds: int = 300,
        nonce: str | None = None,
    ) -> Week9Authorization:
        now = self.clock()
        auth = Week9Authorization(
            authorizationId=f"ns3q-auth-{sha_payload([descriptor['descriptorId'], payloadSha256, nonce])[:16]}",
            packageId=packageId,
            scope=descriptor["scope"],
            operation=descriptor["operation"],
            courseId=int(descriptor["courseId"]),
            descriptorId=descriptor["descriptorId"],
            descriptorHash=sha_payload(descriptor),
            payloadSha256=payloadSha256,
            beforeSha256=beforeSha256,
            scheduleUtc=scheduleUtc,
            issuer="ns3q-test-authority",
            issuedAt=now.isoformat(),
            expiresAt=(now + timedelta(seconds=ttl_seconds)).isoformat(),
            nonce=nonce or os.urandom(16).hex(),
        )
        auth.validate_shape()
        return Week9Authorization(**{**asdict(auth), "signature": self._sign(auth)})

    def _sign(self, auth: Week9Authorization) -> str:
        return hmac.new(self.key, json.dumps(auth.binding(), sort_keys=True).encode(), hashlib.sha256).hexdigest()

    def verify(self, auth: Week9Authorization) -> None:
        auth.validate_shape()
        if auth.is_expired(self.clock()):
            raise Week9Error("authorization expired", code="AUTHORIZATION_EXPIRED", status=403)
        if not hmac.compare_digest(auth.signature, self._sign(auth)):
            raise Week9Error("authorization signature is invalid", code="AUTHORIZATION_SIGNATURE_INVALID", status=403)

    def consume(self, auth: Week9Authorization) -> None:
        self.verify(auth)
        marker = self.state_root / "replay" / f"{auth.binding_sha256()}.json"
        try:
            models.durable_exclusive_write(
                marker,
                {
                    "authorizationId": auth.authorizationId,
                    "packageId": auth.packageId,
                    "descriptorId": auth.descriptorId,
                    "nonce": auth.nonce,
                    "consumedAt": self.clock().isoformat(),
                },
            )
        except FileExistsError as exc:
            raise Week9Error("authorization was already consumed", code="REPLAY_DETECTED", status=403) from exc


_current: ContextVar[dict[str, Any] | None] = ContextVar("ns3q_capability", default=None)


def _mint(auth: Week9Authorization, *, _token: Any = None) -> None:
    if _token is not _MINT_TOKEN:
        raise Week9Error("capability minting is private", code="CAPABILITY_REQUIRED", status=403)
    _current.set({"binding": auth.binding_sha256(), "used": False})


def _consume_capability(auth: Week9Authorization) -> None:
    value = _current.get()
    if not value or value["binding"] != auth.binding_sha256():
        raise Week9Error("operation capability is required", code="CAPABILITY_REQUIRED", status=403)
    if value["used"]:
        raise Week9Error("operation capability already consumed", code="CAPABILITY_CONSUMED", status=403)
    value["used"] = True


def _clear() -> None:
    _current.set(None)


@dataclass
class PageRecord:
    page_id: str
    course_id: int
    url: str
    title: str
    body: str
    published: bool
    front_page: bool


@dataclass
class AssignmentRecord:
    id: int
    course_id: int
    name: str
    assignment_group_id: int
    points_possible: float
    grading_type: str
    submission_types: list[str]
    due_at: str
    published: bool
    omit_from_final_grade: bool
    description: str
    group: str = ""


@dataclass
class AnnouncementRecord:
    id: int
    course_id: int
    title: str
    message: str
    published: bool
    delayed_post_at: str | None
    posted_at: str | None


@dataclass
class FolderRecord:
    id: int
    course_id: int
    full_name: str
    parent_id: int | None = None


@dataclass
class FileRecord:
    id: int
    course_id: int
    filename: str
    mime: str
    size: int
    sha256: str
    folder: str
    url: str


class Week9FakeCanvas:
    """Deterministic in-memory Canvas with adversarial injection hooks."""

    is_fake = True

    def __init__(self, *, preflight: dict[str, Any], now: datetime | None = None) -> None:
        self.now = now or datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)
        self.pages: dict[tuple[int, str], PageRecord] = {}
        self.assignments: dict[int, AssignmentRecord] = {}
        self.announcements: dict[int, AnnouncementRecord] = {}
        self.folders: dict[int, FolderRecord] = {}
        self.assignment_groups: dict[int, dict[int, str]] = {}
        self.files: dict[int, FileRecord] = {}
        self.write_counts = {scope: 0 for scope in ALLOWED_SCOPES}
        self._next_assignment = 1_200_000
        self._next_announcement = 180_000
        self._next_folder = 700_000
        self._next_file = 9001
        self._lock = threading.Lock()
        for subject, course in preflight["courses"].items():
            cid = course["courseId"]
            for page in course["pages"]:
                self.pages[(cid, str(page["page_id"]))] = PageRecord(
                    page_id=str(page["page_id"]), course_id=cid, url=page["url"], title=page["title"],
                    body=page["body"], published=bool(page["published"]), front_page=bool(page["front_page"]),
                )
            groups = {g["id"]: g["name"] for g in course["assignmentGroups"]}
            self.assignment_groups[cid] = dict(groups)
            for a in course["assignments"]:
                self.assignments[a["id"]] = AssignmentRecord(
                    id=a["id"], course_id=cid, name=a["name"], assignment_group_id=a["assignment_group_id"],
                    points_possible=a["points_possible"], grading_type=a["grading_type"],
                    submission_types=list(a["submission_types"] or []), due_at=a["due_at"],
                    published=bool(a["published"]), omit_from_final_grade=bool(a["omit_from_final_grade"]),
                    description=a.get("description") or "", group=groups.get(a["assignment_group_id"], ""),
                )
            for a in course["announcements"]:
                self.announcements[a["id"]] = AnnouncementRecord(
                    id=a["id"], course_id=cid, title=a["title"], message=a["message"],
                    published=bool(a["published"]), delayed_post_at=a["delayed_post_at"], posted_at=a["posted_at"],
                )
            for f in course["folders"]:
                self.folders[f["id"]] = FolderRecord(id=f["id"], course_id=cid, full_name=f["full_name"])

    # ---- exact write primitives ----
    def front_page(self, course_id: int) -> PageRecord | None:
        matches = [p for p in self.pages.values() if p.course_id == course_id and p.front_page]
        if len(matches) > 1:
            raise Week9Error("multiple front pages exist", code="FRONT_PAGE_AMBIGUOUS", status=409)
        return matches[0] if matches else None

    def select_front_page(self, course_id: int, page_id: str, *, expected_previous_id: str) -> dict[str, Any]:
        with self._lock:
            target = self.pages.get((course_id, str(page_id)))
            if not target:
                raise Week9Error("front-page target not found", code="PAGE_NOT_FOUND", status=404)
            if target.published is not True:
                raise Week9Error("front-page target is not published", code="PAGE_NOT_PUBLISHED", status=409)
            current = self.front_page(course_id)
            current_id = str(current.page_id) if current else ""
            if current_id != str(expected_previous_id):
                raise Week9Error("previous front page does not match", code="FRONT_PAGE_BEFORE_STATE", status=409)
            for page in self.pages.values():
                if page.course_id == course_id:
                    page.front_page = page.page_id == target.page_id
            self.write_counts[FRONT_PAGE_SELECTION] += 1
            return {"previousFrontPageId": current_id, "frontPageId": target.page_id, "slug": target.url, "title": target.title}

    def restore_front_page(self, course_id: int, previous_page_id: str, *, expected_current_id: str) -> dict[str, Any]:
        with self._lock:
            previous = self.pages.get((course_id, str(previous_page_id)))
            if not previous:
                raise Week9Error("restore target not found", code="PAGE_NOT_FOUND", status=404)
            if previous.published is not True:
                raise Week9Error("restore target is not published", code="PAGE_NOT_PUBLISHED", status=409)
            current = self.front_page(course_id)
            current_id = str(current.page_id) if current else ""
            if current_id != str(expected_current_id):
                raise Week9Error("current front page does not match", code="FRONT_PAGE_BEFORE_STATE", status=409)
            for page in self.pages.values():
                if page.course_id == course_id:
                    page.front_page = page.page_id == previous.page_id
            self.write_counts[FRONT_PAGE_RESTORE] += 1
            return {"previousFrontPageId": current_id, "frontPageId": previous.page_id, "slug": previous.url, "title": previous.title}

    def update_page_body(self, course_id: int, page_id: str, body: str) -> PageRecord:
        with self._lock:
            page = self.pages.get((course_id, str(page_id)))
            if not page:
                raise Week9Error("page not found", code="PAGE_NOT_FOUND", status=404)
            page.body = body
            self.write_counts[PAGE_BODY_UPDATE] += 1
            return page

    def create_folder(self, course_id: int, full_name: str, parent_folder_id: int | None = None) -> FolderRecord:
        with self._lock:
            for folder in self.folders.values():
                if folder.course_id == course_id and folder.full_name.lower() == full_name.lower():
                    return folder
            folder = FolderRecord(id=self._next_folder, course_id=course_id, full_name=full_name, parent_id=parent_folder_id)
            self._next_folder += 1
            self.folders[folder.id] = folder
            self.write_counts[COURSE_FOLDER_CREATE] += 1
            return folder

    def upload_file(self, course_id: int, *, filename: str, mime: str, data: bytes, folder: str,
                    interrupt_at: int | None = None, redirect_to: str | None = None) -> FileRecord:
        if redirect_to and redirect_to != "fake.canvas.local":
            raise Week9Error("upload host is not allowed", code="REDIRECT_REFUSED", status=403)
        if interrupt_at is not None and len(data) > interrupt_at:
            raise Week9Error("upload interrupted", code="UPLOAD_INTERRUPTED", status=503)
        if not data:
            raise Week9Error("empty upload", code="ASSET_CHANGED", status=409)
        digest = sha_bytes(data)
        with self._lock:
            for f in self.files.values():
                if f.course_id == course_id and f.folder == folder and f.filename == filename:
                    if f.sha256 == digest:
                        return f
                    raise Week9Error("file exists with different content", code="FILE_CONFLICT", status=409)
            record = FileRecord(
                id=self._next_file, course_id=course_id, filename=filename, mime=mime,
                size=len(data), sha256=digest, folder=folder,
                url=f"https://fake.canvas.local/courses/{course_id}/files/{self._next_file}",
            )
            self._next_file += 1
            self.files[record.id] = record
            self.write_counts[COURSE_FILE_UPLOAD] += 1
            return record

    def create_assignment(self, course_id: int, settings: dict[str, Any], description: str) -> AssignmentRecord:
        if int(settings.get("courseId") or 0) != course_id:
            raise Week9Error("assignment course does not match", code="COURSE_MISMATCH", status=403)
        if (
            float(settings.get("pointsPossible")) != 100.0
            or settings.get("gradingType") != "percent"
            or list(settings.get("submissionTypes") or []) != ["on_paper"]
            or bool(settings.get("omitFromFinalGrade"))
        ):
            raise Week9Error("assignment settings are not approved", code="SETTINGS_NOT_APPROVED", status=409)
        groups = self.assignment_groups.get(course_id, {})
        if groups.get(int(settings["assignmentGroupId"])) != settings["assignmentGroup"]:
            raise Week9Error("assignment group is not approved for this course", code="WRONG_ASSIGNMENT_GROUP", status=409)
        with self._lock:
            existing = [a for a in self.assignments.values() if a.course_id == course_id and a.name == settings["title"]]
            if len(existing) > 1:
                raise Week9Error("multiple assignments share this title", code="ASSIGNMENT_AMBIGUOUS", status=409)
            if existing:
                a = existing[0]
                if self._settings_match(a, settings) and a.description == description:
                    return a
                raise Week9Error("assignment exists with different settings", code="ASSIGNMENT_CONFLICT", status=409)
            record = AssignmentRecord(
                id=self._next_assignment, course_id=course_id, name=settings["title"],
                assignment_group_id=int(settings["assignmentGroupId"]), points_possible=float(settings["pointsPossible"]),
                grading_type=settings["gradingType"], submission_types=list(settings["submissionTypes"]),
                due_at=settings["dueAt"], published=bool(settings["published"]),
                omit_from_final_grade=bool(settings["omitFromFinalGrade"]), description=description,
                group=settings["assignmentGroup"],
            )
            self._next_assignment += 1
            self.assignments[record.id] = record
            self.write_counts[ASSIGNMENT_CREATE] += 1
            return record

    def _settings_match(self, a: AssignmentRecord, settings: dict[str, Any]) -> bool:
        return (
            a.assignment_group_id == int(settings["assignmentGroupId"])
            and a.points_possible == float(settings["pointsPossible"])
            and a.grading_type == settings["gradingType"]
            and list(a.submission_types) == list(settings["submissionTypes"])
            and a.due_at == settings["dueAt"]
            and a.published is bool(settings["published"])
            and a.omit_from_final_grade is bool(settings["omitFromFinalGrade"])
        )

    def create_announcement(self, course_id: int, *, title: str, message: str,
                            delayed_post_at: str | None = None, published: bool = True) -> AnnouncementRecord:
        with self._lock:
            same_title = [a for a in self.announcements.values() if a.course_id == course_id and a.title == title]
            if same_title:
                if len(same_title) > 1:
                    raise Week9Error("multiple same-title announcements", code="ANNOUNCEMENT_AMBIGUOUS", status=409)
                a = same_title[0]
                if a.message == message and (a.delayed_post_at or None) == (delayed_post_at or None):
                    return a
                raise Week9Error("same-title announcement has a different body or schedule", code="ANNOUNCEMENT_CONFLICT", status=409)
            record = AnnouncementRecord(
                id=self._next_announcement, course_id=course_id, title=title, message=message,
                published=published, delayed_post_at=delayed_post_at, posted_at=None,
            )
            self._next_announcement += 1
            self.announcements[record.id] = record
            self.write_counts[ANNOUNCEMENT_CREATE] += 1
            return record

    def update_announcement(self, course_id: int, announcement_id: int, *, title: str, message: str) -> AnnouncementRecord:
        with self._lock:
            a = self.announcements.get(int(announcement_id))
            if not a or a.course_id != course_id:
                raise Week9Error("announcement not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
            a.title = title
            a.message = message
            self.write_counts[ANNOUNCEMENT_UPDATE] += 1
            return a

    def schedule_announcement(self, course_id: int, announcement_id: int, delayed_post_at: str) -> AnnouncementRecord:
        with self._lock:
            a = self.announcements.get(int(announcement_id))
            if not a or a.course_id != course_id:
                raise Week9Error("announcement not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
            a.delayed_post_at = delayed_post_at
            self.write_counts[ANNOUNCEMENT_SCHEDULE] += 1
            return a


class Week9Release:
    """Validates, consumes, executes, and reads back exactly one operation."""

    def __init__(self, *, package: dict[str, Any], authority: Week9TestAuthority,
                 service: Week9FakeCanvas, audit_path: Path) -> None:
        self.package = package
        self.authority = authority
        self.service = service
        self.audit_path = Path(audit_path)
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self._audit_lock = threading.Lock()
        self._descriptors = {d["descriptorId"]: d for d in package["descriptors"]}

    def execute(self, auth: Week9Authorization, payload: Any, *, _test_token: Any = None,
                interrupt_at: int | None = None, redirect_to: str | None = None,
                ambiguous: bool = False, readback_override: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.service.is_fake is not True and not BUILD_SUPPORTS_LIVE_WEEK9_WRITES:
            raise Week9Error("live Week 9 writes are disabled", code="LIVE_WRITES_DISABLED", status=403)
        hooks = interrupt_at is not None or redirect_to is not None or readback_override is not None or ambiguous
        if hooks and (self.service.is_fake is not True or _test_token is not _TEST_HOOK_TOKEN):
            raise Week9Error("test hooks are not available on the production entrypoint", code="TEST_HOOK_REJECTED", status=403)
        if auth.packageId != self.package["packageId"]:
            raise Week9Error("authorization package does not match", code="PACKAGE_MISMATCH", status=403)
        descriptor = self._descriptors.get(auth.descriptorId)
        if not descriptor:
            raise Week9Error("operation descriptor not found", code="DESCRIPTOR_NOT_FOUND", status=404)
        if sha_payload(descriptor) != auth.descriptorHash:
            raise Week9Error("operation descriptor changed", code="DESCRIPTOR_TAMPERED", status=409)
        if int(descriptor["courseId"]) != auth.courseId:
            raise Week9Error("course binding mismatch", code="COURSE_MISMATCH", status=403)
        if auth.payloadSha256 != descriptor.get("payloadSha256"):
            raise Week9Error("authorization payload does not match the package", code="PAYLOAD_MISMATCH", status=409)
        expected_before = descriptor["target"].get("beforeSha256")
        if expected_before is not None and auth.beforeSha256 != expected_before:
            raise Week9Error("authorization before-state does not match the package", code="BEFORE_STATE_MISMATCH", status=409)
        payload_hash = self._payload_hash(descriptor["scope"], payload)
        if payload_hash != auth.payloadSha256:
            raise Week9Error("payload does not match authorization", code="PAYLOAD_MISMATCH", status=409)
        self.authority.consume(auth)
        _mint(auth, _token=_MINT_TOKEN)
        before_counts = dict(self.service.write_counts)
        try:
            _consume_capability(auth)
            receipt = self._dispatch(auth, descriptor, payload, interrupt_at=interrupt_at,
                                     redirect_to=redirect_to, ambiguous=ambiguous)
            self._readback(auth, descriptor, receipt, override=readback_override)
            if ambiguous:
                raise Week9Error("ambiguous Canvas response after write", code="AMBIGUOUS_RESPONSE", status=502)
            result = {
                "descriptorId": auth.descriptorId,
                "authorizationId": auth.authorizationId,
                "scope": auth.scope,
                "operation": auth.operation,
                "courseId": auth.courseId,
                "receipt": receipt,
                "outcome": "SUCCESS",
                "issuer": auth.issuer,
                "status": "SIMULATED VERIFIED",
                "transport": "fake",
                "liveCanvasWrites": 0,
                "writeCount": self.service.write_counts[auth.scope] - before_counts.get(auth.scope, 0),
            }
            self._audit(result)
            return result
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", type(exc).__name__)
            self._audit(
                {
                    "descriptorId": auth.descriptorId,
                    "authorizationId": auth.authorizationId,
                    "scope": auth.scope,
                    "operation": auth.operation,
                    "courseId": auth.courseId,
                    "outcome": "FAILED",
                    "errorCode": code,
                    "issuer": auth.issuer,
                    "transport": "fake",
                    "liveCanvasWrites": 0,
                    "writeCount": self.service.write_counts[auth.scope] - before_counts.get(auth.scope, 0),
                }
            )
            raise
        finally:
            _clear()

    def _payload_hash(self, scope: str, payload: Any) -> str:
        if scope in (PAGE_BODY_UPDATE, ANNOUNCEMENT_CREATE, ANNOUNCEMENT_UPDATE):
            if not isinstance(payload, str):
                raise Week9Error("payload type is invalid for this scope", code="PAYLOAD_TYPE_INVALID", status=400)
            return sha_text(payload)
        if scope == COURSE_FILE_UPLOAD:
            if not isinstance(payload, bytes):
                raise Week9Error("upload payload must be bytes", code="PAYLOAD_TYPE_INVALID", status=400)
            return sha_bytes(payload)
        if scope == ASSIGNMENT_CREATE:
            if not isinstance(payload, dict):
                raise Week9Error("assignment payload must be an object", code="PAYLOAD_TYPE_INVALID", status=400)
            return sha_payload(payload)
        return sha_payload(payload)

    def _dispatch(self, auth, descriptor, payload, *, interrupt_at, redirect_to, ambiguous):
        scope = descriptor["scope"]
        target = descriptor["target"]
        if scope == PAGE_BODY_UPDATE:
            if sha_text(payload) != target["candidateSha256"]:
                raise Week9Error("page candidate hash mismatch", code="CANDIDATE_HASH_MISMATCH", status=409)
            page = self.service.pages.get((auth.courseId, str(target["pageId"])))
            if not page:
                raise Week9Error("page not found", code="PAGE_NOT_FOUND", status=404)
            if page.url != target["slug"] or page.title != target["title"]:
                raise Week9Error("page identity mismatch", code="PAGE_MISMATCH", status=409)
            if sha_text(page.body) != target["beforeSha256"]:
                raise Week9Error("before-state changed", code="BEFORE_STATE_CHANGED", status=409)
            if page.published is not bool(target["published"]) or page.front_page is not bool(target["frontPage"]):
                raise Week9Error("page state mismatch", code="PAGE_STATE_MISMATCH", status=409)
            updated = self.service.update_page_body(auth.courseId, target["pageId"], payload)
            return {"pageId": updated.page_id, "title": updated.title, "published": updated.published,
                    "frontPage": updated.front_page, "bodySha256": sha_text(updated.body)}
        if scope == COURSE_FILE_UPLOAD:
            if not target["filename"].lower().endswith(".png") or target["mime"] != "image/png":
                raise Week9Error("asset MIME does not match the approved PNG", code="ASSET_MIME_MISMATCH", status=409)
            if target["folder"] != "Course Files / Q2W9 Newsletter / Spirit Week":
                raise Week9Error("upload folder is not approved", code="FOLDER_NOT_APPROVED", status=409)
            record = self.service.upload_file(
                auth.courseId, filename=target["filename"], mime=target["mime"], data=payload,
                folder=target["folder"], interrupt_at=interrupt_at, redirect_to=redirect_to,
            )
            return {"fileId": record.id, "filename": record.filename, "mime": record.mime,
                    "size": record.size, "sha256": record.sha256, "folder": record.folder, "url": record.url}
        if scope == COURSE_FOLDER_CREATE:
            if target["folderPath"] not in APPROVED_FOLDER_PATHS:
                raise Week9Error("folder path is not approved", code="FOLDER_NOT_APPROVED", status=403)
            parent_id = None
            if target.get("parentFolderPath"):
                if target["parentFolderPath"] != "Course Files / Q2W9 Newsletter":
                    raise Week9Error("parent folder path is not approved", code="FOLDER_NOT_APPROVED", status=403)
                parent = next((f for f in self.service.folders.values() if f.course_id == auth.courseId and f.full_name == target["parentFolderPath"]), None)
                if not parent:
                    raise Week9Error("parent folder is missing", code="PARENT_FOLDER_MISSING", status=409)
                parent_id = parent.id
            folder = self.service.create_folder(auth.courseId, target["folderPath"], parent_folder_id=parent_id)
            return {"folderId": folder.id, "fullName": folder.full_name}
        if scope == ASSIGNMENT_CREATE:
            if target.get("settingsHash") and sha_payload(target["settings"]) != target["settingsHash"]:
                raise Week9Error("assignment settings hash mismatch", code="SETTINGS_HASH_MISMATCH", status=409)
            record = self.service.create_assignment(auth.courseId, target["settings"], payload["descriptionHtml"])
            return {"assignmentId": record.id, "name": record.name, "groupId": record.assignment_group_id,
                    "points": record.points_possible, "gradingType": record.grading_type,
                    "submissionTypes": record.submission_types, "dueAt": record.due_at,
                    "published": record.published, "omitFromFinalGrade": record.omit_from_final_grade,
                    "descriptionSha256": sha_text(record.description)}
        if scope == ANNOUNCEMENT_CREATE:
            proposed = auth.scheduleUtc or target.get("scheduleUtc")
            if proposed:
                try:
                    if datetime.fromisoformat(proposed.replace("Z", "+00:00")) <= self.service.now:
                        raise Week9Error("schedule is in the past", code="SCHEDULE_IN_PAST", status=409)
                except ValueError as exc:
                    raise Week9Error("schedule is invalid", code="SCHEDULE_INVALID", status=409) from exc
            if target.get("messageSha256") and sha_text(payload) != target["messageSha256"]:
                raise Week9Error("announcement message hash mismatch", code="MESSAGE_HASH_MISMATCH", status=409)
            schedule = auth.scheduleUtc or target.get("scheduleUtc")
            if target.get("scheduleUtc") and schedule != target["scheduleUtc"]:
                raise Week9Error("announcement schedule does not match the package", code="SCHEDULE_MISMATCH", status=409)
            record = self.service.create_announcement(
                auth.courseId, title=target["title"], message=payload, delayed_post_at=schedule,
                published=bool(target.get("published", True)),
            )
            return {"announcementId": record.id, "title": record.title, "message": record.message,
                    "delayedPostAt": record.delayed_post_at, "published": record.published}
        if scope == ANNOUNCEMENT_UPDATE:
            current = self.service.announcements.get(int(target["announcementId"]))
            if not current or current.course_id != auth.courseId:
                raise Week9Error("announcement not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
            if sha_text(current.message) != target["beforeMessageSha"] or current.title != target["beforeTitle"]:
                raise Week9Error("announcement before-state changed", code="BEFORE_STATE_CHANGED", status=409)
            record = self.service.update_announcement(
                auth.courseId, int(target["announcementId"]), title=target["title"], message=payload,
            )
            return {"announcementId": record.id, "title": record.title, "message": record.message}
        if scope == ANNOUNCEMENT_SCHEDULE:
            current = self._resolve_announcement(auth.courseId, target)
            if not current:
                raise Week9Error("announcement not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
            if (current.delayed_post_at or None) != (target.get("beforeSchedule") or None):
                raise Week9Error("announcement schedule changed", code="BEFORE_STATE_CHANGED", status=409)
            schedule = auth.scheduleUtc or target["scheduleUtc"]
            if target.get("scheduleUtc") and schedule != target["scheduleUtc"]:
                raise Week9Error("schedule does not match the package", code="SCHEDULE_MISMATCH", status=409)
            try:
                if datetime.fromisoformat(schedule.replace("Z", "+00:00")) <= self.service.now:
                    raise Week9Error("schedule is in the past", code="SCHEDULE_IN_PAST", status=409)
            except (TypeError, ValueError) as exc:
                raise Week9Error("schedule is invalid", code="SCHEDULE_INVALID", status=409) from exc
            record = self.service.schedule_announcement(
                auth.courseId, int(current.id), schedule,
            )
            return {"announcementId": record.id, "delayedPostAt": record.delayed_post_at}
        if scope == FRONT_PAGE_SELECTION:
            page = self.service.pages.get((auth.courseId, str(target["pageId"])))
            if not page:
                raise Week9Error("front-page page not found", code="PAGE_NOT_FOUND", status=404)
            if page.url != target["slug"] or page.title != target["title"]:
                raise Week9Error("front-page identity mismatch", code="PAGE_MISMATCH", status=409)
            if page.published is not True:
                raise Week9Error("front-page page is not published", code="PAGE_NOT_PUBLISHED", status=409)
            if auth.beforeSha256 != sha_text(str(target["currentFrontPageId"])):
                raise Week9Error("front-page before-state binding mismatch", code="BEFORE_STATE_MISMATCH", status=409)
            result = self.service.select_front_page(
                auth.courseId, str(target["pageId"]), expected_previous_id=str(target["currentFrontPageId"]),
            )
            return result
        if scope == FRONT_PAGE_RESTORE:
            previous = self.service.pages.get((auth.courseId, str(target["previousPageId"])))
            if not previous:
                raise Week9Error("restore target not found", code="PAGE_NOT_FOUND", status=404)
            if previous.url != target["previousPageSlug"] or previous.title != target["previousPageTitle"]:
                raise Week9Error("restore target identity mismatch", code="PAGE_MISMATCH", status=409)
            if previous.published is not True:
                raise Week9Error("restore target is not published", code="PAGE_NOT_PUBLISHED", status=409)
            if auth.beforeSha256 != sha_text(str(target["currentFrontPageId"])):
                raise Week9Error("front-page restore before-state binding mismatch", code="BEFORE_STATE_MISMATCH", status=409)
            result = self.service.restore_front_page(
                auth.courseId, str(target["previousPageId"]), expected_current_id=str(target["currentFrontPageId"]),
            )
            return result
        raise Week9Error("operation is not allowed", code="OPERATION_NOT_ALLOWED", status=403)

    def _resolve_announcement(self, course_id: int, target: dict[str, Any]):
        if target.get("announcementId") is not None:
            return self.service.announcements.get(int(target["announcementId"]))
        title = target.get("announcementTitle")
        if not title:
            return None
        matches = [a for a in self.service.announcements.values() if a.course_id == course_id and a.title == title]
        if len(matches) > 1:
            raise Week9Error("announcement title is ambiguous", code="ANNOUNCEMENT_AMBIGUOUS", status=409)
        return matches[0] if matches else None

    def _readback(self, auth, descriptor, receipt, *, override):
        scope = descriptor["scope"]
        if scope == PAGE_BODY_UPDATE:
            page = self.service.pages[(auth.courseId, str(descriptor["target"]["pageId"]))]
            expected = override.get("bodySha256") if override else descriptor["target"]["candidateSha256"]
            if sha_text(page.body) != expected:
                raise Week9Error("page readback mismatch", code="READBACK_MISMATCH", status=409)
            if page.title != descriptor["target"]["title"] or page.published is not bool(descriptor["target"]["published"]):
                raise Week9Error("page readback changed protected fields", code="READBACK_MISMATCH", status=409)
            if page.front_page is not bool(descriptor["target"]["frontPage"]):
                raise Week9Error("front page changed", code="UNAUTHORIZED_FRONT_PAGE", status=409)
        elif scope == COURSE_FILE_UPLOAD:
            f = self.service.files[receipt["fileId"]]
            expected = override.get("sha256") if override else descriptor["target"]["sha256"]
            if (
                f.sha256 != expected
                or f.size != descriptor["target"]["size"]
                or f.filename != descriptor["target"]["filename"]
                or f.mime != descriptor["target"]["mime"]
                or f.folder != descriptor["target"]["folder"]
            ):
                raise Week9Error("file readback mismatch", code="READBACK_MISMATCH", status=409)
        elif scope == ASSIGNMENT_CREATE:
            a = self.service.assignments[receipt["assignmentId"]]
            if not self.service._settings_match(a, descriptor["target"]["settings"]) or a.description != descriptor["target"]["descriptionHtml"]:
                raise Week9Error("assignment readback mismatch", code="READBACK_MISMATCH", status=409)
        elif scope == ANNOUNCEMENT_CREATE:
            a = self.service.announcements[receipt["announcementId"]]
            if (
                a.message != descriptor["target"]["messageHtml"]
                or a.title != descriptor["target"]["title"]
                or a.delayed_post_at != (auth.scheduleUtc or descriptor["target"].get("scheduleUtc"))
                or a.published is not bool(descriptor["target"].get("published", True))
            ):
                raise Week9Error("announcement readback mismatch", code="READBACK_MISMATCH", status=409)
        elif scope == ANNOUNCEMENT_UPDATE:
            a = self.service.announcements[receipt["announcementId"]]
            if a.message != descriptor["target"]["messageHtml"] or a.title != descriptor["target"]["title"]:
                raise Week9Error("announcement update readback mismatch", code="READBACK_MISMATCH", status=409)
        elif scope == ANNOUNCEMENT_SCHEDULE:
            a = self._resolve_announcement(auth.courseId, descriptor["target"])
            if not a or a.delayed_post_at != (auth.scheduleUtc or descriptor["target"]["scheduleUtc"]):
                raise Week9Error("announcement schedule readback mismatch", code="READBACK_MISMATCH", status=409)
        elif scope == FRONT_PAGE_SELECTION:
            current = self.service.front_page(auth.courseId)
            if not current or current.page_id != str(descriptor["target"]["pageId"]):
                raise Week9Error("front-page readback mismatch", code="READBACK_MISMATCH", status=409)
            matches = [p for p in self.service.pages.values() if p.course_id == auth.courseId and p.front_page]
            if len(matches) != 1:
                raise Week9Error("front page is not unique", code="READBACK_MISMATCH", status=409)
        elif scope == FRONT_PAGE_RESTORE:
            current = self.service.front_page(auth.courseId)
            if (
                not current
                or current.page_id != str(descriptor["target"]["previousPageId"])
                or current.url != descriptor["target"]["previousPageSlug"]
                or current.title != descriptor["target"]["previousPageTitle"]
            ):
                raise Week9Error("front-page restore readback mismatch", code="READBACK_MISMATCH", status=409)
            matches = [p for p in self.service.pages.values() if p.course_id == auth.courseId and p.front_page]
            if len(matches) != 1:
                raise Week9Error("front page is not unique", code="READBACK_MISMATCH", status=409)
        elif scope == COURSE_FOLDER_CREATE:
            match = [
                f for f in self.service.folders.values()
                if f.course_id == auth.courseId and f.full_name == descriptor["target"]["folderPath"]
            ]
            if not match:
                raise Week9Error("folder readback mismatch", code="READBACK_MISMATCH", status=409)
            if descriptor["target"].get("parentFolderPath"):
                parent = next((f for f in self.service.folders.values() if f.course_id == auth.courseId and f.full_name == descriptor["target"]["parentFolderPath"]), None)
                if not parent or match[0].parent_id != parent.id:
                    raise Week9Error("folder parent readback mismatch", code="READBACK_MISMATCH", status=409)

    def _audit(self, result: dict[str, Any]) -> None:
        with self._audit_lock:
            with self.audit_path.open("a+", encoding="utf-8") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    handle.seek(0)
                    lines = handle.read().splitlines()
                    previous = ""
                    if lines:
                        try:
                            previous = json.loads(lines[-1]).get("recordHash", "")
                        except json.JSONDecodeError:
                            previous = ""
                    record = {**result, "prevHash": previous, "recordedAt": datetime.now(timezone.utc).isoformat()}
                    record["recordHash"] = sha_payload(record)
                    handle.seek(0, os.SEEK_END)
                    handle.write(json.dumps(record, sort_keys=True) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
