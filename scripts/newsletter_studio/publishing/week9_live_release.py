"""NS3-T live Week 9 release executor: reconcile, authorize, write, read back.

The executor is the only code path that drives ``Week9LiveCanvas``. It never
writes directly. For every operation it:

1. Reads current Canvas state and reconciles it (read-only).
2. Skips with ``ALREADY_SATISFIED`` when the exact approved object exists.
3. Refuses a conflicting object instead of overwriting it.
4. Issues one signed Ed25519 capability bound to the exact payload, before-state
   and an internally generated technical nonce. The owner-approved release scope
   is the approval boundary; the nonce is never treated as approval evidence.
5. Consumes it through the replay authority (the owner-mediated Keychain claim
   in production) and arms the transport.
6. Executes exactly one operation, which reads back its own result.
7. Records a durable ledger entry and an append-only audit line.

The ledger is bound to the release id, manifest and artifact identity, and is
updated under an exclusive file lock. A failure that provably made no write
request releases the replay claim so a corrected retry is possible; a failure
that may have applied a write is recorded ``UNKNOWN`` and never retried.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from scripts.newsletter_studio.publishing import release_scope as release_scope_module
from scripts.newsletter_studio.publishing import week9_artifact
from scripts.newsletter_studio.publishing import week9_live_authority as authority
from scripts.newsletter_studio.publishing import week9_live_transport as live
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload, sha_text

PENDING = "PENDING"
STARTED = "STARTED"
VERIFIED = "VERIFIED"
ALREADY_SATISFIED = "ALREADY_SATISFIED"
FAILED = "FAILED"
FAILED_CLAIM_HELD = "FAILED_CLAIM_HELD"
UNKNOWN = "UNKNOWN"
TERMINAL = frozenset({VERIFIED, ALREADY_SATISFIED})

SCOPE_ORDER = (
    live.COURSE_FOLDER_CREATE,
    live.COURSE_FILE_UPLOAD,
    live.PAGE_BODY_UPDATE,
    live.FRONT_PAGE_BODY_UPDATE,
    live.FRONT_PAGE_SELECTION,
    live.ASSIGNMENT_CREATE,
    live.ANNOUNCEMENT_CREATE,
    live.ANNOUNCEMENT_UPDATE,
    live.ANNOUNCEMENT_SCHEDULE,
    live.FRONT_PAGE_RESTORE,
)


class ReleaseBlocked(PublishingError):
    def __init__(self, message: str, *, code: str = "RELEASE_BLOCKED") -> None:
        super().__init__(message, code=code, status=409)


def _utc() -> datetime:
    return datetime.now(timezone.utc)


class ReleaseLedger:
    """Append-only ledger bound to one release, updated under an exclusive lock."""

    def __init__(
        self,
        root: Path,
        *,
        release_id: str,
        manifest_sha256: str,
        artifact_identity: str,
    ) -> None:
        self.root = Path(root)
        self.release_id = release_id
        self.manifest_sha256 = manifest_sha256
        self.artifact_identity = artifact_identity
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "ledger.json"
        self.audit_path = self.root / "audit.jsonl"
        self.lock_path = self.root / "ledger.lock"
        self._state: dict[str, dict[str, Any]] = {}
        self._last_hash = "0" * 64
        if self.audit_path.exists():
            try:
                for line in reversed(self.audit_path.read_text(encoding="utf-8").splitlines()):
                    parsed = json.loads(line)
                    if isinstance(parsed, dict) and parsed.get("hash"):
                        self._last_hash = str(parsed["hash"])
                        break
            except (OSError, json.JSONDecodeError):
                self._last_hash = "0" * 64
        if self.state_path.exists():
            try:
                document = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raise ReleaseBlocked("release ledger is corrupt; refusing to continue", code="LEDGER_CORRUPT")
            if isinstance(document, dict) and "entries" in document:
                if document.get("releaseId") != release_id or \
                        document.get("manifestSha256") != manifest_sha256 or \
                        document.get("artifactIdentity") != artifact_identity:
                    raise ReleaseBlocked(
                        "release ledger belongs to a different release or artifact",
                        code="LEDGER_RELEASE_MISMATCH",
                    )
                self._state = dict(document.get("entries") or {})
            else:
                raise ReleaseBlocked("release ledger is malformed", code="LEDGER_CORRUPT")

    def get(self, descriptor_id: str) -> dict[str, Any] | None:
        return self._state.get(descriptor_id)

    def status(self, descriptor_id: str) -> str:
        return str((self._state.get(descriptor_id) or {}).get("status") or PENDING)

    def _locked(self):
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        handle = os.fdopen(fd, "a+")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            os.fchmod(handle.fileno(), 0o600)
        except OSError:
            pass
        return handle

    def record(self, descriptor_id: str, status: str, **detail: Any) -> None:
        entry = {"descriptorId": descriptor_id, "status": status, "at": _utc().isoformat(), **detail}
        handle = self._locked()
        try:
            # Re-read under the lock so concurrent writers never lose updates.
            if self.state_path.exists():
                try:
                    document = json.loads(self.state_path.read_text(encoding="utf-8"))
                    self._state = dict(document.get("entries") or {})
                except (OSError, json.JSONDecodeError):
                    raise ReleaseBlocked("release ledger became corrupt", code="LEDGER_CORRUPT")
            self._state[descriptor_id] = entry
            document = {
                "releaseId": self.release_id,
                "manifestSha256": self.manifest_sha256,
                "artifactIdentity": self.artifact_identity,
                "entries": self._state,
            }
            fd, tmp_name = tempfile.mkstemp(dir=self.root, prefix=".ledger-", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp:
                    json.dump(document, tmp, indent=2, sort_keys=True)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                os.replace(tmp_name, self.state_path)
                try:
                    os.chmod(self.state_path, 0o600)
                except OSError:
                    pass
            finally:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            entry_json = json.dumps(entry, sort_keys=True)
            chained = {
                "prev": self._last_hash,
                "entry": entry,
                "hash": hashlib.sha256((self._last_hash + entry_json).encode("utf-8")).hexdigest(),
            }
            fd = os.open(self.audit_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            try:
                with os.fdopen(fd, "a", encoding="utf-8") as audit:
                    audit.write(json.dumps(chained, sort_keys=True) + "\n")
                    audit.flush()
                    os.fsync(audit.fileno())
            finally:
                self._last_hash = chained["hash"]
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    def snapshot(self) -> dict[str, Any]:
        return json.loads(json.dumps(self._state))


@dataclass
class Operation:
    descriptorId: str
    scope: str
    courseId: int
    target: dict[str, Any]
    payload: Any
    payloadSha256: str
    beforeStateSha256: str | None = None
    scheduleUtc: str | None = None
    requires: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


def operation_from_descriptor(descriptor: dict[str, Any], payload: Any) -> Operation:
    scope = str(descriptor["scope"])
    target = dict(descriptor.get("target") or {})
    if scope in (live.PAGE_BODY_UPDATE, live.FRONT_PAGE_BODY_UPDATE):
        digest = sha_text(str(payload))
    elif scope == live.COURSE_FILE_UPLOAD:
        digest = hashlib.sha256(payload).hexdigest() if isinstance(payload, (bytes, bytearray)) else sha_payload({})
    elif scope == live.ASSIGNMENT_CREATE:
        digest = sha_payload(target.get("settings") or {})
    elif scope in (live.ANNOUNCEMENT_CREATE, live.ANNOUNCEMENT_UPDATE):
        digest = sha_text(str(payload))
    else:
        digest = sha_payload({"descriptorId": descriptor["descriptorId"]})
    return Operation(
        descriptorId=str(descriptor["descriptorId"]),
        scope=scope,
        courseId=int(descriptor["courseId"]),
        target=target,
        payload=payload,
        payloadSha256=digest,
        scheduleUtc=descriptor.get("scheduleUtc") or target.get("scheduleUtc"),
        requires=tuple(descriptor.get("requires") or ()),
    )


class Week9LiveRelease:
    """Executes approved operations one at a time with fail-closed authorization."""

    def __init__(
        self,
        *,
        canvas: live.Week9LiveCanvas,
        ledger: ReleaseLedger,
        release_manifest_path: str | Path,
        artifact_identity: str,
        allowed_scopes: frozenset[str],
        release_scope: release_scope_module.ReleaseScope,
        private_key_path: str | Path | None = None,
        public_key_path: str | Path | None = None,
        replay_authority: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        recovery_validation: Any | None = None,
    ) -> None:
        manifest = Path(release_manifest_path)
        if not manifest.exists():
            raise ReleaseBlocked("release manifest is missing", code="MANIFEST_MISSING")
        self.canvas = canvas
        self.ledger = ledger
        self.release_manifest_path = manifest
        self.release_manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
        self.artifact_identity = artifact_identity
        self.allowed_scopes = frozenset(allowed_scopes)
        unknown = self.allowed_scopes - frozenset(authority.ALLOWED_SCOPES)
        if unknown:
            raise ReleaseBlocked(f"unknown stage scopes: {sorted(unknown)}", code="STAGE_SCOPE_INVALID")
        if not self.allowed_scopes:
            raise ReleaseBlocked("an executor needs at least one allowed scope", code="STAGE_SCOPE_INVALID")
        if release_scope is None or not isinstance(release_scope, release_scope_module.ReleaseScope):
            raise ReleaseBlocked(
                "a trusted release-scope authorization is required before execution",
                code="RELEASE_SCOPE_REQUIRED",
            )
        if release_scope.allowed_scopes != self.allowed_scopes:
            raise ReleaseBlocked(
                "release-scope authorization does not match the executor stage scopes",
                code="RELEASE_SCOPE_SCOPE_MISMATCH",
            )
        if release_scope.release_manifest_sha256 != self.release_manifest_sha256:
            raise ReleaseBlocked(
                "release-scope authorization is not bound to this release manifest",
                code="RELEASE_SCOPE_MANIFEST_MISMATCH",
            )
        if release_scope.artifact_identity != artifact_identity:
            raise ReleaseBlocked(
                "release-scope authorization is not bound to this production artifact",
                code="RELEASE_SCOPE_ARTIFACT_MISMATCH",
            )
        self.release_scope = release_scope
        self.authorization_mode = "release-scope"
        try:
            document = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReleaseBlocked("release manifest is unreadable", code="MANIFEST_INVALID") from exc
        descriptors = document.get("descriptors") if isinstance(document, dict) else None
        if not isinstance(descriptors, list) or not descriptors:
            raise ReleaseBlocked(
                "release manifest must contain a non-empty descriptor allowlist",
                code="MANIFEST_INVALID",
            )
        self._manifest: dict[str, dict[str, Any]] = {}
        for descriptor in descriptors:
            if not isinstance(descriptor, dict) or not descriptor.get("descriptorId"):
                raise ReleaseBlocked("release manifest descriptor is malformed", code="MANIFEST_INVALID")
            descriptor_id = str(descriptor["descriptorId"])
            if descriptor_id in self._manifest:
                raise ReleaseBlocked(
                    f"release manifest repeats descriptor {descriptor_id}",
                    code="MANIFEST_INVALID",
                )
            self._manifest[descriptor_id] = descriptor
        if set(self._manifest) != set(release_scope.descriptor_ids):
            raise ReleaseBlocked(
                "release manifest descriptors do not match the approved release scope",
                code="RELEASE_SCOPE_DESCRIPTOR_MISMATCH",
            )
        epoch_value = document.get("releaseEpoch", 1)
        if isinstance(epoch_value, bool):
            raise ReleaseBlocked("release epoch is invalid", code="RELEASE_EPOCH_INVALID")
        try:
            self.release_epoch = int(epoch_value)
        except (TypeError, ValueError) as exc:
            raise ReleaseBlocked("release epoch is invalid", code="RELEASE_EPOCH_INVALID") from exc
        if self.release_epoch < 1:
            raise ReleaseBlocked("release epoch must be a positive integer", code="RELEASE_EPOCH_INVALID")
        supersedes = document.get("supersedes") or []
        if not isinstance(supersedes, list):
            raise ReleaseBlocked("release recovery evidence is malformed", code="RECOVERY_EVIDENCE_INVALID")
        self.recovery_evidence_sha256 = document.get("recoveryEvidenceSha256")
        self.supersedes = list(supersedes)
        if self.release_epoch > 1:
            if not supersedes:
                raise ReleaseBlocked(
                    "a later release epoch requires validated recovery evidence",
                    code="RECOVERY_EVIDENCE_REQUIRED",
                )
            for item in supersedes:
                if not isinstance(item, dict):
                    raise ReleaseBlocked("recovery evidence entry is malformed", code="RECOVERY_EVIDENCE_INVALID")
                if str(item.get("recoveryDecision") or "") not in (
                    "NOT_APPLIED_ARTIFACT_PRESERVED", "ALREADY_SATISFIED_VERIFIED",
                ):
                    raise ReleaseBlocked(
                        "recovery evidence is not an allowed proceed decision",
                        code="RECOVERY_EVIDENCE_INVALID",
                    )
                for field in ("recoveryReportSha256", "originalLedgerSha256", "revalidatedStateSha256"):
                    if not re.fullmatch(r"[a-f0-9]{64}", str(item.get(field) or "")):
                        raise ReleaseBlocked(
                            f"recovery evidence is missing {field}",
                            code="RECOVERY_EVIDENCE_INVALID",
                        )
            from scripts.newsletter_studio.publishing import week9_recovery

            expected_evidence = week9_recovery.recovery_evidence_sha256(supersedes)
            if str(self.recovery_evidence_sha256 or "") != expected_evidence:
                raise ReleaseBlocked(
                    "release manifest recovery evidence does not match its validated records",
                    code="RECOVERY_EVIDENCE_MISMATCH",
                )
        else:
            if supersedes:
                raise ReleaseBlocked(
                    "release epoch 1 cannot supersede an earlier recovery",
                    code="RELEASE_EPOCH_INVALID",
                )
            if self.recovery_evidence_sha256 not in (None, ""):
                raise ReleaseBlocked(
                    "release epoch 1 cannot carry recovery evidence",
                    code="RELEASE_EPOCH_INVALID",
                )
        self.recovery_validation = recovery_validation
        if self.release_epoch > 1:
            from scripts.newsletter_studio.publishing import week9_recovery

            if not isinstance(recovery_validation, week9_recovery.ValidatedReleaseRecovery):
                raise ReleaseBlocked(
                    "a later release epoch requires sealed recovery validation",
                    code="RELEASE_RECOVERY_UNVERIFIED",
                )
            validated = recovery_validation.data()
            if (
                str(validated.get("manifestSha256") or "") != self.release_manifest_sha256
                or int(validated.get("releaseEpoch") or 0) != self.release_epoch
                or str(validated.get("stage") or "") != release_scope.stage
                or str(validated.get("recoveryEvidenceSha256") or "") != str(self.recovery_evidence_sha256)
            ):
                raise ReleaseBlocked(
                    "sealed recovery validation does not match this release",
                    code="RELEASE_RECOVERY_MISMATCH",
                )
        self.private_key_path = private_key_path
        self.public_key_path = public_key_path
        self.replay_authority = replay_authority
        self.clock = clock or _utc
        activation = week9_artifact.assert_activated()
        if activation.get("artifactIdentity") != artifact_identity:
            raise ReleaseBlocked(
                "executor artifact identity does not match the certified activation record",
                code="ARTIFACT_IDENTITY_MISMATCH",
            )
        self._activation = activation
        allowed = week9_artifact.activation_scope(activation)
        if allowed["stage"] != release_scope.stage:
            raise ReleaseBlocked(
                "release scope and signed activation record are for different stages",
                code="RELEASE_SCOPE_STAGE_MISMATCH",
            )
        if allowed["scopes"] != self.allowed_scopes:
            raise ReleaseBlocked(
                "executor stage scopes do not match the signed activation record",
                code="ACTIVATION_SCOPE_MISMATCH",
            )
        for descriptor in self._manifest.values():
            try:
                week9_artifact.assert_operation_allowed(
                    activation,
                    scope=str(descriptor.get("scope") or ""),
                    course_id=int(descriptor.get("courseId") or 0),
                    descriptor_id=str(descriptor.get("descriptorId") or ""),
                )
            except week9_artifact.ActivationError as exc:
                raise ReleaseBlocked(str(exc), code=exc.code) from exc
        if ledger.manifest_sha256 != self.release_manifest_sha256 or ledger.artifact_identity != artifact_identity:
            raise ReleaseBlocked("ledger is not bound to this release manifest/artifact", code="LEDGER_BINDING_MISMATCH")

    # ---- reconciliation -------------------------------------------------
    def reconcile(self, op: Operation) -> str:
        """Return ALREADY_SATISFIED, PENDING, or raise on a conflict."""
        if op.scope == live.PAGE_BODY_UPDATE:
            page = self.canvas.get_page(op.courseId, str(op.target["pageId"]))
            body = str(page.get("body") or "")
            if sha_text(body) == op.payloadSha256:
                return ALREADY_SATISFIED
            if live.semantic_page_match(body, op.payload):
                return ALREADY_SATISFIED
            return PENDING
        if op.scope == live.FRONT_PAGE_BODY_UPDATE:
            target = op.target
            page = self.canvas.get_page(op.courseId, str(target["pageId"]))
            front = self.canvas.get_front_page(op.courseId)
            page_id = str(page.get("page_id") or page.get("id") or "")
            front_id = str(front.get("page_id") or front.get("id") or "")
            if (
                page_id != str(target["pageId"])
                or front_id != str(target["pageId"])
                or str(page.get("url") or "") != str(target["slug"])
                or str(page.get("title") or "") != str(target["title"])
                or page.get("published") is not bool(target.get("published"))
                or page.get("front_page") is not bool(target.get("frontPage"))
                or front_id != page_id
            ):
                raise ReleaseBlocked(
                    "front page identity/state changed; refusing a speculative body update",
                    code="FRONT_PAGE_CONFLICT",
                )
            if page.get("locked_for_user") is True:
                raise ReleaseBlocked("front page is locked for editing", code="PAGE_LOCKED")
            body = str(page.get("body") or "")
            if sha_text(body) == op.payloadSha256:
                return ALREADY_SATISFIED
            if live.semantic_page_match(body, op.payload):
                return ALREADY_SATISFIED
            if str(target.get("beforeSha256") or "") and sha_text(body) != str(target["beforeSha256"]):
                raise ReleaseBlocked(
                    "live front page body no longer matches the approved before-state",
                    code="FRONT_PAGE_BEFORE_STATE_CHANGED",
                )
            return PENDING
        if op.scope == live.COURSE_FILE_UPLOAD:
            try:
                expected_folder = self.canvas.resolve_folder_id(
                    op.courseId, str(op.target.get("parentFolderPath") or op.target.get("folderPath"))
                )
            except Exception as exc:  # noqa: BLE001
                raise ReleaseBlocked(
                    "upload destination folder cannot be resolved", code="FOLDER_RESOLUTION_FAILED"
                ) from exc
            for record in self.canvas.list_files(op.courseId):
                if str(record.get("display_name") or record.get("filename")) != str(op.target.get("filename")):
                    continue
                if int(record.get("size") or -1) != int(op.target.get("size") or -2):
                    continue
                if str(record.get("folder_id") or "") != expected_folder:
                    # A same-name file elsewhere is not this upload's identity.
                    continue
                # Name and size are not identity. Download and hash the existing
                # file before declaring the upload satisfied.
                digest, size = self.canvas.download_file_sha256(op.courseId, str(record.get("id")))
                if digest == str(op.target.get("sha256")) and size == int(op.target.get("size") or -1):
                    return ALREADY_SATISFIED
                raise ReleaseBlocked(
                    "a different file with the same name and size already exists; refusing to duplicate",
                    code="FILE_CONFLICT",
                )
            return PENDING
        if op.scope == live.COURSE_FOLDER_CREATE:
            wanted = live.Week9LiveCanvas.normalize_folder_name(op.target.get("folderPath"))
            state = self.canvas.inspect_folder_path(op.courseId, str(op.target.get("folderPath")))
            if state["present"] and state["ok"]:
                return ALREADY_SATISFIED
            if state["present"]:
                self.canvas.record_decision({
                    "operation": "CREATE_COURSE_FOLDER", "courseId": op.courseId,
                    "folderId": state.get("folderId"), "conflict": True,
                    "reason": "folder exists outside the approved nested path",
                    "errors": state.get("errors"),
                })
                raise ReleaseBlocked(
                    f"a folder named {wanted!r} exists outside the approved nested path",
                    code="FOLDER_LOCATION_CONFLICT",
                )
            return PENDING
        if op.scope == live.ASSIGNMENT_CREATE:
            matches = [a for a in self.canvas.list_assignments(op.courseId) if str(a.get("name")) == str(op.target["title"])]
            if not matches:
                return PENDING
            if len(matches) > 1:
                raise ReleaseBlocked("multiple assignments share this title", code="ASSIGNMENT_AMBIGUOUS")
            settings = op.target.get("settings") or {}
            if self._assignment_matches(matches[0], settings):
                return ALREADY_SATISFIED
            raise ReleaseBlocked("a conflicting assignment already exists; refusing to overwrite", code="ASSIGNMENT_CONFLICT")
        if op.scope == live.ANNOUNCEMENT_CREATE:
            matches = [a for a in self.canvas.list_announcements(op.courseId) if str(a.get("title")) == str(op.target["title"])]
            if not matches:
                return PENDING
            if len(matches) > 1:
                raise ReleaseBlocked("multiple same-title announcements exist", code="ANNOUNCEMENT_AMBIGUOUS")
            current = matches[0]
            if (
                (sha_text(str(current.get("message") or "")) == op.payloadSha256
                 or live.semantic_page_match(current.get("message"), op.payload))
                and live._same_instant(current.get("delayed_post_at"), op.scheduleUtc)
                and current.get("published") is bool(op.target.get("published"))
            ):
                return ALREADY_SATISFIED
            raise ReleaseBlocked(
                "a conflicting announcement already exists; refusing to overwrite",
                code="ANNOUNCEMENT_CONFLICT",
            )
        if op.scope == live.FRONT_PAGE_SELECTION:
            current = self.canvas.get_front_page(op.courseId)
            current_id = str(current.get("page_id") or current.get("id") or "")
            if current_id == str(op.target["pageId"]):
                return ALREADY_SATISFIED
            if current_id != str(op.target.get("previousFrontPageId")):
                raise ReleaseBlocked("current front page moved; refusing a speculative change", code="FRONT_PAGE_CONFLICT")
            return PENDING
        if op.scope == live.FRONT_PAGE_RESTORE:
            current = self.canvas.get_front_page(op.courseId)
            current_id = str(current.get("page_id") or current.get("id") or "")
            if current_id == str(op.target["pageId"]):
                return ALREADY_SATISFIED
            if current_id != str(op.target.get("currentFrontPageId")):
                raise ReleaseBlocked("current front page moved; refusing a speculative restore", code="FRONT_PAGE_CONFLICT")
            return PENDING
        if op.scope in (live.ANNOUNCEMENT_UPDATE, live.ANNOUNCEMENT_SCHEDULE):
            current = self.canvas.get_announcement(op.courseId, str(op.target["announcementId"]))
            if op.scope == live.ANNOUNCEMENT_UPDATE and \
                    str(current.get("title")) == str(op.target.get("title")) and \
                    sha_text(str(current.get("message") or "")) == op.payloadSha256:
                return ALREADY_SATISFIED
            if op.scope == live.ANNOUNCEMENT_SCHEDULE and live._same_instant(current.get("delayed_post_at"), op.scheduleUtc):
                return ALREADY_SATISFIED
            return PENDING
        return PENDING

    @staticmethod
    def manifest_entry(op: "Operation") -> dict[str, Any]:
        """Canonical descriptor entry for the release manifest."""
        return {
            "descriptorId": op.descriptorId,
            "scope": op.scope,
            "courseId": op.courseId,
            "payloadSha256": op.payloadSha256,
            "targetSha256": sha_payload({key: op.target[key] for key in sorted(op.target)}),
            "scheduleUtc": op.scheduleUtc,
            "requires": sorted(op.requires),
        }

    def _check_manifest(self, op: Operation) -> None:
        if op.scope not in self.allowed_scopes:
            raise ReleaseBlocked(
                f"{op.scope} is not allowed for this release stage",
                code="SCOPE_NOT_ALLOWED_FOR_STAGE",
            )
        expected = self._manifest.get(op.descriptorId)
        if expected is None:
            raise ReleaseBlocked(
                f"{op.descriptorId} is not in the release manifest allowlist",
                code="MANIFEST_DESCRIPTOR_MISSING",
            )
        actual = self.manifest_entry(op)
        for key in ("scope", "courseId", "payloadSha256", "targetSha256", "scheduleUtc", "requires"):
            if expected.get(key) != actual[key]:
                raise ReleaseBlocked(
                    f"{op.descriptorId} does not match the release manifest ({key})",
                    code="MANIFEST_DESCRIPTOR_MISMATCH",
                )
        try:
            self.release_scope.assert_operation(
                descriptor_id=op.descriptorId, scope=op.scope, course_id=op.courseId,
            )
            week9_artifact.assert_operation_allowed(
                self._activation,
                scope=op.scope, course_id=op.courseId, descriptor_id=op.descriptorId,
            )
        except release_scope_module.ReleaseScopeError as exc:
            raise ReleaseBlocked(str(exc), code=exc.code) from exc
        except week9_artifact.ActivationError as exc:
            raise ReleaseBlocked(str(exc), code=exc.code) from exc
        if self._activation.get("releaseStage") == "assets":
            from scripts.newsletter_studio.publishing import week9_stage_a

            try:
                week9_stage_a.assert_operation_target_allowed(
                    descriptor_id=op.descriptorId,
                    scope=op.scope,
                    target=op.target,
                    payload_sha256=op.payloadSha256,
                )
            except week9_stage_a.StageAPolicyError as exc:
                raise ReleaseBlocked(str(exc), code=exc.code) from exc

    @staticmethod
    def _assignment_matches(record: dict[str, Any], settings: dict[str, Any]) -> bool:
        return live.Week9LiveCanvas._assignment_matches(record, settings, str(settings.get("description") or ""))

    def _before_state(self, op: Operation) -> str | None:
        if op.scope == live.PAGE_BODY_UPDATE:
            page = self.canvas.get_page(op.courseId, str(op.target["pageId"]))
            return sha_text(str(page.get("body") or ""))
        if op.scope == live.FRONT_PAGE_BODY_UPDATE:
            target = op.target
            page = self.canvas.get_page(op.courseId, str(target["pageId"]))
            front = self.canvas.get_front_page(op.courseId)
            page_id = str(page.get("page_id") or page.get("id") or "")
            front_id = str(front.get("page_id") or front.get("id") or "")
            if (
                page_id != str(target["pageId"])
                or front_id != str(target["pageId"])
                or str(page.get("url") or "") != str(target["slug"])
                or str(page.get("title") or "") != str(target["title"])
                or page.get("published") is not bool(target.get("published"))
                or page.get("front_page") is not bool(target.get("frontPage"))
            ):
                raise ReleaseBlocked(
                    "front page identity/state changed before capability issuance",
                    code="FRONT_PAGE_CONFLICT",
                )
            if page.get("locked_for_user") is True:
                raise ReleaseBlocked("front page is locked for editing", code="PAGE_LOCKED")
            current = sha_text(str(page.get("body") or ""))
            if current != str(target.get("beforeSha256") or ""):
                raise ReleaseBlocked(
                    "front page before-state does not match the approved target",
                    code="BEFORE_STATE_MISMATCH",
                )
            return current
        if op.scope in (live.FRONT_PAGE_SELECTION, live.FRONT_PAGE_RESTORE):
            current = self.canvas.get_front_page(op.courseId)
            return sha_text(str(current.get("page_id") or current.get("id") or ""))
        if op.scope == live.ANNOUNCEMENT_UPDATE:
            current = self.canvas.get_announcement(op.courseId, str(op.target["announcementId"]))
            return sha_text(str(current.get("message") or ""))
        return op.beforeStateSha256

    # ---- execution ------------------------------------------------------
    def _dependency_ok(self, op: Operation) -> bool:
        for required in op.requires:
            if self.ledger.status(required) not in TERMINAL:
                return False
        return True

    def execute(self, op: Operation) -> dict[str, Any]:
        self._check_manifest(op)
        prior = self.ledger.status(op.descriptorId)
        if prior in TERMINAL:
            return {"descriptorId": op.descriptorId, "status": prior, "skipped": True}
        if prior in (UNKNOWN, FAILED_CLAIM_HELD):
            raise ReleaseBlocked(
                f"{op.descriptorId} is {prior}; manual Canvas reconciliation is required before retry",
                code="MANUAL_RECONCILIATION_REQUIRED",
            )
        if not self._dependency_ok(op):
            raise ReleaseBlocked(
                f"{op.descriptorId} depends on an operation that is not verified: {op.requires}",
                code="DEPENDENCY_NOT_SATISFIED",
            )
        state = self.reconcile(op)
        if state == ALREADY_SATISFIED:
            self.ledger.record(op.descriptorId, ALREADY_SATISFIED, scope=op.scope)
            return {"descriptorId": op.descriptorId, "status": ALREADY_SATISFIED}
        before = self._before_state(op)
        self.ledger.record(op.descriptorId, STARTED, scope=op.scope)
        record = None
        claim = None
        armed = False
        try:
            record = authority.issue_scoped_capability(
                release_scope=self.release_scope,
                scope=op.scope,
                course_id=op.courseId,
                descriptor_id=op.descriptorId,
                target=op.target,
                payload_sha256=op.payloadSha256,
                release_manifest_sha256=self.release_manifest_sha256,
                artifact_identity=self.artifact_identity,
                before_state_sha256=before,
                schedule_utc=op.scheduleUtc,
                private_key_path=self.private_key_path,
                public_key_path=self.public_key_path,
                now=self.clock(),
                release_epoch=self.release_epoch,
                recovery_evidence_sha256=self.recovery_evidence_sha256,
            )
            if record.get("descriptorId") != op.descriptorId:
                raise ReleaseBlocked(
                    "capability descriptor does not match the operation",
                    code="CAPABILITY_DESCRIPTOR_MISMATCH",
                )
            if record.get("releaseManifestSha256") != self.release_manifest_sha256:
                raise ReleaseBlocked(
                    "capability manifest does not match the executing release",
                    code="CAPABILITY_MANIFEST_MISMATCH",
                )
            if record.get("releaseScopeSha256") != self.release_scope.scope_sha256():
                raise ReleaseBlocked(
                    "capability release-scope fingerprint does not match the executing release",
                    code="RELEASE_SCOPE_FINGERPRINT_MISMATCH",
                )
            if record.get("artifactIdentity") != self.artifact_identity:
                raise ReleaseBlocked(
                    "capability artifact identity does not match the executing release",
                    code="CAPABILITY_ARTIFACT_MISMATCH",
                )
            # Owner-mediated boundary in production: the Keychain claim happens here.
            claim = authority.consume_capability(
                record,
                replay_authority=self.replay_authority,
                public_key_path=self.public_key_path,
                now=self.clock(),
            )
            self.canvas.arm(record, expected_scope_sha256=self.release_scope.scope_sha256())
            armed = True
            receipt = self._dispatch(op)
        except Exception as exc:  # noqa: BLE001
            wrote = bool(armed and self.canvas.write_attempted())
            if not wrote:
                # No mutating request was sent. Release the claim so a corrected
                # attempt is possible, and record whether that release worked.
                released = False
                marker_removed = False
                if record is not None and claim is not None:
                    try:
                        released = authority.release_replay_claim(
                            record,
                            claim_token=str(claim.get("claimToken") or ""),
                            replay_authority=self.replay_authority,
                            proof="FAILED_NO_WRITE",
                        )
                    except Exception:  # noqa: BLE001
                        released = False
                    try:
                        marker_removed = authority.release_local_marker(str(record.get("capabilityId")))
                    except Exception:  # noqa: BLE001
                        marker_removed = False
                status = FAILED if (claim is None or released) else FAILED_CLAIM_HELD
                self.ledger.record(
                    op.descriptorId, status, scope=op.scope,
                    errorCode=getattr(exc, "code", type(exc).__name__),
                    writeAttempted=False, claimReleased=released, markerRemoved=marker_removed,
                )
                raise
            if getattr(exc, "definitive_post_write", False):
                # The write response was received but an independent readback
                # proved an invariant violated (for example a moved Front Page).
                # This is a definitive FAILED result, never an auto-repair.
                self.ledger.record(
                    op.descriptorId, FAILED, scope=op.scope,
                    errorCode=getattr(exc, "code", type(exc).__name__), writeAttempted=True,
                    definitivePostWrite=True,
                )
                raise
            # The mutating request was sent. Whether Canvas applied it is now
            # unknown; record UNKNOWN and require manual reconciliation.
            self.ledger.record(
                op.descriptorId, UNKNOWN, scope=op.scope,
                errorCode=getattr(exc, "code", type(exc).__name__), writeAttempted=True,
            )
            raise
        finally:
            self.canvas.disarm()
        self.ledger.record(op.descriptorId, VERIFIED, scope=op.scope, receipt=receipt)
        return {"descriptorId": op.descriptorId, "status": VERIFIED, "receipt": receipt}

    def _dispatch(self, op: Operation) -> dict[str, Any]:
        target = op.target
        if op.scope == live.PAGE_BODY_UPDATE:
            return self.canvas.update_page_body(op.courseId, str(target["pageId"]), str(op.payload))
        if op.scope == live.FRONT_PAGE_BODY_UPDATE:
            return self.canvas.update_front_page_body(op.courseId, str(target["pageId"]), str(op.payload))
        if op.scope == live.FRONT_PAGE_SELECTION:
            return self.canvas.select_front_page(
                op.courseId, str(target["pageId"]), expected_previous_id=str(target["previousFrontPageId"]),
            )
        if op.scope == live.FRONT_PAGE_RESTORE:
            return self.canvas.restore_front_page(
                op.courseId, str(target["pageId"]), expected_current_id=str(target["currentFrontPageId"]),
            )
        if op.scope == live.COURSE_FOLDER_CREATE:
            return self.canvas.create_folder(
                op.courseId, str(target["folderPath"]),
                parent_folder_id=target.get("parentFolderId"),
                parent_folder_path=target.get("parentFolderPath"),
            )
        if op.scope == live.COURSE_FILE_UPLOAD:
            return self.canvas.upload_file(
                op.courseId,
                filename=str(target["filename"]),
                mime=str(target["mime"]),
                data=op.payload,
                folder_path=str(target["folderPath"]),
            )
        if op.scope == live.ASSIGNMENT_CREATE:
            settings = target["settings"]
            return self.canvas.create_assignment(
                op.courseId,
                title=str(target["title"]),
                description=str(settings.get("description") or ""),
                assignment_group_id=str(target["assignmentGroupId"]),
                assignment_group=str(target["assignmentGroup"]),
                points=int(settings["pointsPossible"]),
                grading_type=str(settings["gradingType"]),
                submission_types=list(settings["submissionTypes"]),
                due_at=str(settings["dueAt"]),
                published=bool(settings["published"]),
                omit_from_final_grade=bool(settings["omitFromFinalGrade"]),
            )
        if op.scope == live.ANNOUNCEMENT_CREATE:
            return self.canvas.create_announcement(
                op.courseId,
                title=str(target["title"]),
                message=str(op.payload),
                delayed_post_at=op.scheduleUtc,
                published=bool(target.get("published")),
            )
        if op.scope == live.ANNOUNCEMENT_UPDATE:
            return self.canvas.update_announcement(
                op.courseId, str(target["announcementId"]),
                title=str(target["title"]), message=str(op.payload),
            )
        if op.scope == live.ANNOUNCEMENT_SCHEDULE:
            return self.canvas.schedule_announcement(
                op.courseId, str(target["announcementId"]), str(op.scheduleUtc),
            )
        raise ReleaseBlocked(f"scope {op.scope} has no live dispatch", code="SCOPE_NOT_DISPATCHABLE")


def order_operations(operations: list[Operation]) -> list[Operation]:
    """Stable dependency-friendly ordering; ``requires`` is still enforced."""
    index = {scope: position for position, scope in enumerate(SCOPE_ORDER)}
    return sorted(operations, key=lambda op: (index.get(op.scope, len(SCOPE_ORDER)), op.descriptorId))
