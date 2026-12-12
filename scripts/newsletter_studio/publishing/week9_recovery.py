"""NS3-V.2 auditable recovery for an ``UNKNOWN`` Week 9 operation.

An ``UNKNOWN`` ledger entry means a mutating request was sent but Canvas did not
prove the result. The recovery procedure in this module is deliberately
read-only:

* It never writes to Canvas.
* It never rewrites the original ledger or ``audit.jsonl``. The ledger files are
  hashed and quoted as evidence, and the recovery record is written to a
  separate append-only journal.
* It records every same-name folder outside the approved path as an unrelated
  partial artifact for the owner to inspect. Nothing is deleted or relocated.
* A corrected operation may only run in a later release epoch, and only when a
  fresh reconciliation proves the intended object is absent (or already
  correct) and Canvas has not changed since the record was written.

Fail-closed codes are part of the operator contract:

``RECOVERY_REQUIRED``
    No recovery record exists for an ``UNKNOWN`` descriptor.
``RECOVERY_BLOCKED``
    Canvas shows a conflicting or ambiguous object; a human must decide.
``RECOVERY_STATE_CHANGED``
    Canvas changed after reconciliation; reconcile again.
``RECOVERY_LEDGER_CHANGED``
    The original ledger/audit evidence changed; preserve and investigate.
``RECOVERY_RECORD_INVALID``
    A recovery record is truncated, tampered with, or incomplete.
``RECOVERY_EPOCH_REQUIRED``
    The corrected operation must use a new release epoch.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import week9_live_transport as live
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload

SCHEMA_VERSION = 1
KIND = "NS3_V2_UNKNOWN_OPERATION_RECOVERY"

DECISION_NOT_APPLIED = "NOT_APPLIED_ARTIFACT_PRESERVED"
DECISION_ALREADY_SATISFIED = "ALREADY_SATISFIED_VERIFIED"
DECISION_BLOCKED = "BLOCKED_CONFLICT"
ALLOW_PROCEED = frozenset({DECISION_NOT_APPLIED, DECISION_ALREADY_SATISFIED})

_OWNERSHIP_CODES = frozenset({
    "FOLDER_OWNERSHIP_UNKNOWN",
    "FOLDER_OWNERSHIP_CONFLICT",
    "FOLDER_COURSE_MISMATCH",
})
_BLOCKING_CODES = _OWNERSHIP_CODES | frozenset({
    "FOLDER_AMBIGUOUS",
    "FOLDER_IDENTITY_AMBIGUOUS",
    "FOLDER_IDENTITY_INVALID",
    "FOLDER_CHAIN_CYCLE",
    "FOLDER_CHAIN_INCOMPLETE",
    "FOLDER_LOCATION_CONFLICT",
    "FOLDER_PATH_CONTRADICTION",
    "FOLDER_ROOT_INVALID",
    "FOLDER_ROOT_AMBIGUOUS",
    "FOLDER_ROOT_MISMATCH",
})


class RecoveryError(PublishingError):
    def __init__(self, message: str, *, code: str = "RECOVERY_ERROR", status: int = 409) -> None:
        super().__init__(message, code=code, status=status)


_RECOVERY_SEAL = object()


class ValidatedReleaseRecovery:
    """In-process proof that a later epoch's recovery evidence was checked.

    The executor refuses a later epoch unless it receives this sealed object for
    the exact manifest fingerprint and epoch. It cannot be constructed outside
    this module; callers must run the real recovery validation, which re-reads
    the append-only journal, the original ledger, and live Canvas state.
    """

    __slots__ = ("_data", "_seal")

    def __init__(self, data: dict[str, Any], *, _seal: object) -> None:
        if _seal is not _RECOVERY_SEAL:
            raise RecoveryError("recovery validation was not sealed", code="RECOVERY_EVIDENCE_INVALID")
        self._data = dict(data)

    def data(self) -> dict[str, Any]:
        return dict(self._data)


def _seal_release_recovery(
    *,
    manifest_sha256: str,
    release_epoch: int,
    stage: str,
    supersedes: list[dict[str, Any]],
    validated: int,
    ledger_roots: list[str],
) -> ValidatedReleaseRecovery:
    return ValidatedReleaseRecovery({
        "schemaVersion": 1,
        "manifestSha256": str(manifest_sha256),
        "releaseEpoch": int(release_epoch),
        "stage": str(stage),
        "recoveryEvidenceSha256": recovery_evidence_sha256(supersedes),
        "validated": int(validated),
        "ledgerRoots": list(ledger_roots),
    }, _seal=_RECOVERY_SEAL)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _public_folder(folder: dict[str, Any]) -> dict[str, Any]:
    """Deterministic, non-secret subset of a Canvas folder record."""
    return {
        "id": str(folder.get("id") or ""),
        "name": folder.get("name"),
        "fullName": folder.get("full_name"),
        "parentFolderId": (
            None if folder.get("parent_folder_id") in (None, "")
            else str(folder.get("parent_folder_id"))
        ),
        "courseId": None if folder.get("course_id") in (None, "") else str(folder.get("course_id")),
        "contextType": folder.get("context_type"),
        "contextId": None if folder.get("context_id") in (None, "") else str(folder.get("context_id")),
    }


def observe_folders(canvas: live.Week9LiveCanvas, course_id: int) -> list[dict[str, Any]]:
    """Read every course folder and return a sorted, deterministic snapshot."""
    records = [_public_folder(folder) for folder in canvas.list_folders(course_id)]
    return sorted(records, key=lambda item: item["id"])


def observe_files(canvas: live.Week9LiveCanvas, course_id: int) -> list[dict[str, Any]]:
    """Read every course file and return a sorted, non-secret snapshot."""
    records = []
    for record in canvas.list_files(course_id):
        records.append({
            "id": str(record.get("id") or ""),
            "name": str(record.get("display_name") or record.get("filename") or ""),
            "size": int(record.get("size") or -1),
            "folderId": str(record.get("folder_id") or ""),
            "contentType": record.get("content-type") or record.get("content_type"),
        })
    return sorted(records, key=lambda item: item["id"])


def observed_state_sha256(course_id: int, records: list[dict[str, Any]]) -> str:
    return sha_payload({"courseId": int(course_id), "folders": records})


def observed_file_state_sha256(
    course_id: int,
    folders: list[dict[str, Any]],
    files: list[dict[str, Any]],
) -> str:
    return sha_payload({"courseId": int(course_id), "folders": folders, "files": files})


def classify_canvas_state(
    canvas: live.Week9LiveCanvas,
    *,
    course_id: int,
    intended_path: str,
    expected_root_id: str | None,
    records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Describe the intended path and every same-name artifact elsewhere."""
    if records is None:
        records = observe_folders(canvas, course_id)
    public_records = [dict(record) for record in records]
    canvas_records = [
        {
            "id": record["id"],
            "name": record.get("name"),
            "full_name": record.get("fullName"),
            "parent_folder_id": record.get("parentFolderId"),
            "course_id": record.get("courseId"),
            "context_type": record.get("contextType"),
            "context_id": record.get("contextId"),
        }
        for record in public_records
    ]
    try:
        state = canvas.inspect_folder_path(
            course_id, intended_path, expected_root_id=expected_root_id, folders=canvas_records,
        )
    except live.Week9LiveError as exc:
        state = {
            "present": False, "ok": False, "folderId": None, "folder": None,
            "chainIds": [], "rootFolderId": None, "errors": [exc.code],
            "duplicateNameArtifacts": [],
        }
    leaf = live.Week9LiveCanvas.normalize_folder_name(intended_path).split("/")[-1]
    def _public_leaf(record: dict[str, Any]) -> str:
        parts = [part.strip() for part in str(record.get("fullName") or "").split("/") if part.strip()]
        return parts[-1] if parts else ""
    misplaced = [
        record for record in public_records
        if leaf
        and _public_leaf(record) == leaf
        and live.Week9LiveCanvas.normalize_folder_name(record.get("fullName"))
        != live.Week9LiveCanvas.normalize_folder_name(intended_path)
    ]
    errors = list(state.get("errors") or [])
    if state.get("present") and not state.get("ok") and not errors:
        errors.append("FOLDER_LOCATION_CONFLICT")
    if any(code in _BLOCKING_CODES for code in errors):
        decision = DECISION_BLOCKED
    elif state.get("present") and state.get("ok"):
        decision = DECISION_ALREADY_SATISFIED
    elif state.get("present"):
        decision = DECISION_BLOCKED
    else:
        decision = DECISION_NOT_APPLIED
    return {
        "intendedPath": intended_path,
        "normalizedPath": live.Week9LiveCanvas.normalize_folder_name(intended_path),
        "expectedRootFolderId": expected_root_id,
        "stateSha256": observed_state_sha256(course_id, public_records),
        "folders": public_records,
        "intended": {
            "present": bool(state.get("present")),
            "ok": bool(state.get("ok")),
            "folderId": state.get("folderId"),
            "folder": _public_folder(state["folder"]) if state.get("folder") else None,
            "chainIds": list(state.get("chainIds") or []),
            "rootFolderId": state.get("rootFolderId"),
            "errors": errors,
        },
        "misplacedArtifacts": misplaced,
        "decision": decision,
    }


def classify_canvas_file_state(
    canvas: live.Week9LiveCanvas,
    *,
    course_id: int,
    intended_path: str,
    expected_root_id: str | None,
    filename: str,
    size: int,
    sha256: str,
    records: list[dict[str, Any]] | None = None,
    files: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only reconciliation of one possibly-applied course file upload."""
    folder_records = list(records) if records is not None else observe_folders(canvas, course_id)
    file_records = list(files) if files is not None else observe_files(canvas, course_id)
    canvas_folders = [
        {
            "id": record["id"],
            "name": record.get("name"),
            "full_name": record.get("fullName"),
            "parent_folder_id": record.get("parentFolderId"),
            "course_id": record.get("courseId"),
            "context_type": record.get("contextType"),
            "context_id": record.get("contextId"),
        }
        for record in folder_records
    ]
    errors: list[str] = []
    folder_state: dict[str, Any]
    try:
        folder_state = canvas.inspect_folder_path(
            course_id, intended_path, expected_root_id=expected_root_id, folders=canvas_folders,
        )
    except live.Week9LiveError as exc:
        folder_state = {
            "present": False, "ok": False, "folderId": None, "folder": None,
            "chainIds": [], "rootFolderId": None, "errors": [exc.code],
        }
    errors.extend(folder_state.get("errors") or [])
    folder_id = str(folder_state.get("folderId") or "")
    candidates = [record for record in file_records if record.get("name") == filename]
    in_folder = [record for record in candidates if str(record.get("folderId") or "") == folder_id]
    misplaced = [record for record in candidates if str(record.get("folderId") or "") != folder_id]
    decision = DECISION_NOT_APPLIED
    matched: dict[str, Any] | None = None
    folder_present = bool(folder_state.get("present"))
    folder_ok = bool(folder_state.get("ok"))
    if folder_present and not folder_ok:
        if not errors:
            errors.append("FOLDER_PATH_CONTRADICTION")
        decision = DECISION_BLOCKED
    elif not folder_present or not folder_id:
        decision = DECISION_NOT_APPLIED
    elif len(in_folder) > 1:
        errors.append("FILE_AMBIGUOUS")
        decision = DECISION_BLOCKED
    elif len(in_folder) == 1:
        matched = in_folder[0]
        if int(matched.get("size") or -1) != int(size):
            errors.append("FILE_SIZE_CONFLICT")
            decision = DECISION_BLOCKED
        else:
            try:
                digest, downloaded_size = canvas.download_file_sha256(course_id, str(matched["id"]))
            except live.Week9LiveError as exc:
                errors.append(exc.code)
                decision = DECISION_BLOCKED
            else:
                if int(downloaded_size) != int(size):
                    errors.append("FILE_SIZE_CONFLICT")
                    decision = DECISION_BLOCKED
                elif digest != sha256:
                    errors.append("FILE_BYTES_CONFLICT")
                    decision = DECISION_BLOCKED
                else:
                    decision = DECISION_ALREADY_SATISFIED
    if decision != DECISION_BLOCKED and any(code in _BLOCKING_CODES for code in errors):
        decision = DECISION_BLOCKED
    return {
        "intendedPath": intended_path,
        "normalizedPath": live.Week9LiveCanvas.normalize_folder_name(intended_path),
        "expectedRootFolderId": expected_root_id,
        "stateSha256": observed_file_state_sha256(course_id, folder_records, file_records),
        "folders": folder_records,
        "files": file_records,
        "file": {"filename": filename, "size": int(size), "sha256": sha256},
        "intended": {
            "present": bool(folder_state.get("present")),
            "ok": bool(folder_state.get("ok")),
            "folderId": folder_id or None,
            "chainIds": list(folder_state.get("chainIds") or []),
            "rootFolderId": folder_state.get("rootFolderId"),
            "errors": errors,
        },
        "matchedFile": matched,
        "misplacedArtifacts": misplaced,
        "decision": decision,
    }


def classify_canvas_page_state(
    canvas: live.Week9LiveCanvas,
    *,
    course_id: int,
    page_id: str,
    payload: str,
    before_sha256: str,
    expected_title: str,
    expected_slug: str,
    expected_published: bool = True,
) -> dict[str, Any]:
    """Read-only reconciliation of one possibly-applied page body update."""
    errors: list[str] = []
    try:
        page = canvas.get_page(course_id, page_id)
    except live.Week9LiveError as exc:
        return {
            "stateSha256": sha_payload({
                "courseId": int(course_id), "pageId": str(page_id), "error": exc.code,
            }),
            "page": None,
            "decision": DECISION_BLOCKED,
            "errors": [exc.code],
        }
    body = str(page.get("body") or "")
    body_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    observed = {
        "pageId": str(page.get("page_id") or ""),
        "slug": page.get("url"),
        "title": page.get("title"),
        "published": page.get("published"),
        "bodySha256": body_sha,
    }
    if observed["pageId"] != str(page_id):
        errors.append("PAGE_ID_MISMATCH")
    if str(observed["slug"]) != str(expected_slug):
        errors.append("PAGE_SLUG_MISMATCH")
    if str(observed["title"]) != str(expected_title):
        errors.append("PAGE_TITLE_MISMATCH")
    if observed["published"] is not bool(expected_published):
        errors.append("PAGE_STATE_MISMATCH")
    payload_sha = hashlib.sha256(str(payload).encode("utf-8")).hexdigest()
    if errors:
        decision = DECISION_BLOCKED
    elif body_sha == payload_sha or live.semantic_page_match(body, payload):
        decision = DECISION_ALREADY_SATISFIED
    elif body_sha == str(before_sha256):
        decision = DECISION_NOT_APPLIED
    else:
        decision = DECISION_BLOCKED
        errors.append("PAGE_CONTENT_CONFLICT")
    return {
        "stateSha256": sha_payload({
            "courseId": int(course_id),
            "pageId": str(page_id),
            "page": observed,
        }),
        "page": observed,
        "payloadSha256": payload_sha,
        "beforeSha256": str(before_sha256),
        "decision": decision,
        "errors": errors,
    }


def classify_canvas_assignment_state(
    canvas: live.Week9LiveCanvas,
    *,
    course_id: int,
    settings: dict[str, Any],
    description: str,
) -> dict[str, Any]:
    """Read-only reconciliation of one possibly-created assignment."""
    title = str(settings.get("title") or "")
    matches = [
        record for record in canvas.list_assignments(course_id)
        if str(record.get("name")) == title
    ]
    stable = [{
        "id": str(record.get("id") or ""),
        "name": record.get("name"),
        "assignmentGroupId": str(record.get("assignment_group_id")),
        "pointsPossible": record.get("points_possible"),
        "gradingType": record.get("grading_type"),
        "submissionTypes": list(record.get("submission_types") or []),
        "dueAt": record.get("due_at"),
        "published": record.get("published"),
        "omitFromFinalGrade": record.get("omit_from_final_grade"),
        "descriptionSha256": hashlib.sha256(str(record.get("description") or "").encode("utf-8")).hexdigest(),
    } for record in matches]
    errors: list[str] = []
    matched = None
    if len(matches) > 1:
        errors.append("ASSIGNMENT_AMBIGUOUS")
        decision = DECISION_BLOCKED
    elif len(matches) == 1:
        matched = matches[0]
        if live.Week9LiveCanvas._assignment_matches(matched, settings, description):
            decision = DECISION_ALREADY_SATISFIED
        else:
            errors.append("ASSIGNMENT_CONTENT_CONFLICT")
            decision = DECISION_BLOCKED
    else:
        decision = DECISION_NOT_APPLIED
    return {
        "stateSha256": sha_payload({
            "courseId": int(course_id), "title": title, "assignments": stable,
        }),
        "assignments": stable,
        "matchedAssignmentId": str((matched or {}).get("id") or "") or None,
        "decision": decision,
        "errors": errors,
    }


def classify_canvas_announcement_state(
    canvas: live.Week9LiveCanvas,
    *,
    course_id: int,
    title: str,
    message: str,
    schedule_utc: str | None,
    published: bool,
) -> dict[str, Any]:
    """Read-only reconciliation of one possibly-created announcement."""
    matches = [
        record for record in canvas.list_announcements(course_id)
        if str(record.get("title")) == str(title)
    ]
    stable = [{
        "id": str(record.get("id") or ""),
        "title": record.get("title"),
        "messageSha256": hashlib.sha256(str(record.get("message") or "").encode("utf-8")).hexdigest(),
        "delayedPostAt": record.get("delayed_post_at"),
        "postedAt": record.get("posted_at"),
        "published": record.get("published"),
    } for record in matches]
    errors: list[str] = []
    matched = None
    if len(matches) > 1:
        errors.append("ANNOUNCEMENT_AMBIGUOUS")
        decision = DECISION_BLOCKED
    elif len(matches) == 1:
        matched = matches[0]
        message_matches = (
            hashlib.sha256(str(matched.get("message") or "").encode("utf-8")).hexdigest()
            == hashlib.sha256(str(message).encode("utf-8")).hexdigest()
            or live.semantic_page_match(matched.get("message"), message)
        )
        if (
            message_matches
            and live._same_instant(matched.get("delayed_post_at"), schedule_utc)
            and matched.get("published") is bool(published)
        ):
            decision = DECISION_ALREADY_SATISFIED
        else:
            errors.append("ANNOUNCEMENT_CONTENT_CONFLICT")
            decision = DECISION_BLOCKED
    else:
        decision = DECISION_NOT_APPLIED
    return {
        "stateSha256": sha_payload({
            "courseId": int(course_id), "title": str(title), "announcements": stable,
        }),
        "announcements": stable,
        "matchedAnnouncementId": str((matched or {}).get("id") or "") or None,
        "decision": decision,
        "errors": errors,
    }


def classify_canvas_front_page_state(
    canvas: live.Week9LiveCanvas,
    *,
    course_id: int,
    page_id: str,
    previous_front_page_id: str,
) -> dict[str, Any]:
    """Read-only reconciliation of one possibly-applied Front Page selection."""
    try:
        current = canvas.get_front_page(course_id)
    except live.Week9LiveError as exc:
        return {
            "stateSha256": sha_payload({"courseId": int(course_id), "error": exc.code}),
            "currentFrontPageId": None,
            "decision": DECISION_BLOCKED,
            "errors": [exc.code],
        }
    current_id = str(current.get("page_id") or current.get("id") or "")
    errors: list[str] = []
    if current_id == str(page_id):
        decision = DECISION_ALREADY_SATISFIED
    elif current_id == str(previous_front_page_id):
        decision = DECISION_NOT_APPLIED
    else:
        decision = DECISION_BLOCKED
        errors.append("FRONT_PAGE_CONTENT_CONFLICT")
    return {
        "stateSha256": sha_payload({
            "courseId": int(course_id),
            "currentFrontPageId": current_id,
            "targetPageId": str(page_id),
            "previousFrontPageId": str(previous_front_page_id),
        }),
        "currentFrontPageId": current_id,
        "page": {
            "pageId": current_id,
            "slug": current.get("url"),
            "title": current.get("title"),
        },
        "decision": decision,
        "errors": errors,
    }


def ledger_evidence(ledger_root: str | Path) -> dict[str, Any]:
    """Read the original ledger and audit chain without modifying them."""
    root = Path(ledger_root)
    ledger_path = root / "ledger.json"
    audit_path = root / "audit.jsonl"
    if not ledger_path.exists():
        raise RecoveryError(
            f"release ledger is missing: {ledger_path}", code="RECOVERY_LEDGER_MISSING",
        )
    try:
        document = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError("release ledger is unreadable", code="RECOVERY_LEDGER_MISSING") from exc
    if not isinstance(document, dict) or not isinstance(document.get("entries"), dict):
        raise RecoveryError("release ledger is malformed", code="RECOVERY_LEDGER_MISSING")
    unknown = sorted(
        str(descriptor)
        for descriptor, entry in document["entries"].items()
        if isinstance(entry, dict) and entry.get("status") == "UNKNOWN"
    )
    audit_lines: list[str] = []
    tail_hash = "0" * 64
    if audit_path.exists():
        try:
            audit_lines = audit_path.read_text(encoding="utf-8").splitlines()
            if audit_lines:
                tail = json.loads(audit_lines[-1])
                if isinstance(tail, dict) and tail.get("hash"):
                    tail_hash = str(tail["hash"])
        except (OSError, json.JSONDecodeError):
            raise RecoveryError("release audit chain is unreadable", code="RECOVERY_LEDGER_MISSING")
    return {
        "ledgerPath": str(ledger_path),
        "ledgerSha256": _sha_file(ledger_path),
        "auditPath": str(audit_path) if audit_path.exists() else None,
        "auditSha256": _sha_file(audit_path),
        "auditLineCount": len(audit_lines),
        "auditTailHash": tail_hash,
        "releaseId": document.get("releaseId"),
        "manifestSha256": document.get("manifestSha256"),
        "artifactIdentity": document.get("artifactIdentity"),
        "unknownDescriptors": unknown,
        "entries": document["entries"],
    }


def _recovery_root(out_dir: str | Path) -> Path:
    root = Path(out_dir) / "recovery"
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _journal_append(root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    journal = root / "audit.jsonl"
    lock = root / "recovery.lock"
    handle = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    fh = os.fdopen(handle, "a+")
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    try:
        previous = "0" * 64
        if journal.exists():
            try:
                lines = journal.read_text(encoding="utf-8").splitlines()
                if lines:
                    parsed = json.loads(lines[-1])
                    if isinstance(parsed, dict) and parsed.get("hash"):
                        previous = str(parsed["hash"])
            except (OSError, json.JSONDecodeError):
                raise RecoveryError("recovery journal is corrupt", code="RECOVERY_RECORD_INVALID")
        chained = {
            "prev": previous,
            "entry": entry,
            "hash": hashlib.sha256(
                (previous + json.dumps(entry, sort_keys=True)).encode("utf-8")
            ).hexdigest(),
        }
        fd = os.open(journal, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(chained, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            pass
        return chained
    finally:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def _journal_records(root: Path, report_sha256: str) -> bool:
    journal = root / "audit.jsonl"
    if not journal.exists():
        return False
    expected = "0" * 64
    recorded = False
    try:
        for line in journal.read_text(encoding="utf-8").splitlines():
            parsed = json.loads(line)
            if not isinstance(parsed, dict):
                return False
            entry = parsed.get("entry")
            if parsed.get("prev") != expected or not isinstance(entry, dict):
                return False
            digest = hashlib.sha256(
                (expected + json.dumps(entry, sort_keys=True)).encode("utf-8")
            ).hexdigest()
            if parsed.get("hash") != digest:
                return False
            expected = digest
            if entry.get("reportSha256") == report_sha256:
                recorded = True
        return recorded
    except (OSError, json.JSONDecodeError):
        return False


def _seal_report(report: dict[str, Any]) -> dict[str, Any]:
    body = {key: value for key, value in report.items() if key != "reportSha256"}
    sealed = dict(body)
    sealed["reportSha256"] = sha_payload(body)
    return sealed


def _write_recovery_report(
    root: Path, descriptor_id: str, report: dict[str, Any],
) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    safe_descriptor = "".join(char if char.isalnum() or char in "-_" else "_" for char in descriptor_id)
    report_path = root / f"{stamp}-{safe_descriptor}.json"
    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=root, prefix=".report-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, report_path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return report_path


def recovery_evidence_sha256(supersedes: list[dict[str, Any]]) -> str:
    """Deterministic fingerprint of the validated recovery decisions.

    The release manifest and every later-epoch capability bind this value. Only
    fields that are independently re-derived from Canvas and the preserved
    ledger are included, so a reordered or doctored manifest cannot silently
    change which recovery evidence authorized the epoch.
    """
    canonical = []
    for item in supersedes:
        canonical.append({
            "epoch": int(item.get("epoch") or 0),
            "descriptorId": str(item.get("descriptorId") or ""),
            "recoveryReportSha256": str(item.get("recoveryReportSha256") or ""),
            "recoveryDecision": str(item.get("recoveryDecision") or ""),
            "originalLedgerSha256": str(item.get("originalLedgerSha256") or ""),
            "revalidatedStateSha256": str(item.get("revalidatedStateSha256") or ""),
        })
    canonical.sort(key=lambda entry: (entry["epoch"], entry["descriptorId"]))
    return sha_payload({"schemaVersion": 1, "supersedes": canonical})


def verify_report(report: dict[str, Any]) -> None:
    if not isinstance(report, dict) or report.get("kind") != KIND:
        raise RecoveryError("recovery record is not an NS3-V.2 recovery report", code="RECOVERY_RECORD_INVALID")
    expected = report.get("reportSha256")
    body = {
        key: value for key, value in report.items()
        if key not in ("reportSha256", "reportPath")
    }
    if not expected or sha_payload(body) != expected:
        raise RecoveryError("recovery record hash does not match its contents", code="RECOVERY_RECORD_INVALID")
    for key in ("descriptorId", "courseId", "intendedPath", "ledger", "canvas", "decision"):
        if key not in report:
            raise RecoveryError(f"recovery record is missing {key}", code="RECOVERY_RECORD_INVALID")


def reconcile_unknown_folder(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    intended_path: str,
    expected_root_id: str | None,
    ledger_root: str | Path,
    out_dir: str | Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reconcile one ``UNKNOWN`` operation and write an audit record."""
    evidence_before = ledger_evidence(ledger_root)
    if descriptor_id not in evidence_before["unknownDescriptors"]:
        raise RecoveryError(
            f"{descriptor_id} is not UNKNOWN in the original ledger",
            code="RECOVERY_NOT_REQUIRED",
        )
    observed = classify_canvas_state(
        canvas, course_id=course_id, intended_path=intended_path,
        expected_root_id=expected_root_id,
    )
    report = _seal_report({
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "descriptorId": str(descriptor_id),
        "courseId": int(course_id),
        "intendedPath": intended_path,
        "expectedRootFolderId": expected_root_id,
        "createdAt": (now or datetime.now(timezone.utc)).isoformat(),
        "decision": observed["decision"],
        "allowedToProceed": observed["decision"] in ALLOW_PROCEED,
        "ledger": evidence_before,
        "canvas": observed,
        "originalLedgerEntry": evidence_before["entries"].get(str(descriptor_id)),
        "preservedArtifacts": observed["misplacedArtifacts"],
        "action": {
            "deleteOrRelocateMisplaced": False,
            "reuseConsumedCapability": False,
            "retryInOriginalLedger": False,
            "requiresNewReleaseEpoch": True,
        },
    })
    root = _recovery_root(out_dir)
    report_path = _write_recovery_report(root, str(descriptor_id), report)
    after = ledger_evidence(ledger_root)
    if (
        after["ledgerSha256"] != evidence_before["ledgerSha256"]
        or after["auditSha256"] != evidence_before["auditSha256"]
    ):
        raise RecoveryError(
            "the original ledger changed during reconciliation; no recovery may proceed",
            code="RECOVERY_LEDGER_CHANGED",
        )
    _journal_append(root, {
        "descriptorId": str(descriptor_id),
        "report": report_path.name,
        "reportSha256": report["reportSha256"],
        "decision": report["decision"],
        "at": report["createdAt"],
    })
    return {**report, "reportPath": str(report_path)}


def reconcile_unknown_file(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    intended_path: str,
    expected_root_id: str | None,
    filename: str,
    size: int,
    sha256: str,
    ledger_root: str | Path,
    out_dir: str | Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reconcile one ``UNKNOWN`` file upload and write an audit record."""
    evidence_before = ledger_evidence(ledger_root)
    if descriptor_id not in evidence_before["unknownDescriptors"]:
        raise RecoveryError(
            f"{descriptor_id} is not UNKNOWN in the original ledger",
            code="RECOVERY_NOT_REQUIRED",
        )
    observed = classify_canvas_file_state(
        canvas, course_id=course_id, intended_path=intended_path,
        expected_root_id=expected_root_id, filename=filename,
        size=int(size), sha256=str(sha256),
    )
    report = _seal_report({
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "descriptorId": str(descriptor_id),
        "courseId": int(course_id),
        "intendedPath": intended_path,
        "expectedRootFolderId": expected_root_id,
        "file": {"filename": str(filename), "size": int(size), "sha256": str(sha256)},
        "createdAt": (now or datetime.now(timezone.utc)).isoformat(),
        "decision": observed["decision"],
        "allowedToProceed": observed["decision"] in ALLOW_PROCEED,
        "ledger": evidence_before,
        "canvas": observed,
        "originalLedgerEntry": evidence_before["entries"].get(str(descriptor_id)),
        "preservedArtifacts": observed["misplacedArtifacts"],
        "action": {
            "deleteOrRelocateMisplaced": False,
            "reuseConsumedCapability": False,
            "retryInOriginalLedger": False,
            "requiresNewReleaseEpoch": True,
        },
    })
    root = _recovery_root(out_dir)
    report_path = _write_recovery_report(root, str(descriptor_id), report)
    after = ledger_evidence(ledger_root)
    if (
        after["ledgerSha256"] != evidence_before["ledgerSha256"]
        or after["auditSha256"] != evidence_before["auditSha256"]
    ):
        raise RecoveryError(
            "the original ledger changed during reconciliation; no recovery may proceed",
            code="RECOVERY_LEDGER_CHANGED",
        )
    _journal_append(root, {
        "descriptorId": str(descriptor_id),
        "report": report_path.name,
        "reportSha256": report["reportSha256"],
        "decision": report["decision"],
        "at": report["createdAt"],
    })
    return {**report, "reportPath": str(report_path)}


def reconcile_unknown_page(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    page_id: str,
    payload: str,
    before_sha256: str,
    expected_title: str,
    expected_slug: str,
    ledger_root: str | Path,
    out_dir: str | Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reconcile one ``UNKNOWN`` page body update and write an audit record."""
    evidence_before = ledger_evidence(ledger_root)
    if descriptor_id not in evidence_before["unknownDescriptors"]:
        raise RecoveryError(
            f"{descriptor_id} is not UNKNOWN in the original ledger",
            code="RECOVERY_NOT_REQUIRED",
        )
    observed = classify_canvas_page_state(
        canvas, course_id=course_id, page_id=page_id, payload=payload,
        before_sha256=before_sha256, expected_title=expected_title,
        expected_slug=expected_slug,
    )
    intended_path = f"page:{page_id}"
    report = _seal_report({
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "descriptorId": str(descriptor_id),
        "courseId": int(course_id),
        "intendedPath": intended_path,
        "expectedRootFolderId": None,
        "content": {
            "kind": "page",
            "pageId": str(page_id),
            "payloadSha256": observed.get("payloadSha256"),
            "beforeSha256": str(before_sha256),
            "title": str(expected_title),
            "slug": str(expected_slug),
        },
        "createdAt": (now or datetime.now(timezone.utc)).isoformat(),
        "decision": observed["decision"],
        "allowedToProceed": observed["decision"] in ALLOW_PROCEED,
        "ledger": evidence_before,
        "canvas": observed,
        "originalLedgerEntry": evidence_before["entries"].get(str(descriptor_id)),
        "preservedArtifacts": [],
        "action": {
            "deleteOrRelocateMisplaced": False,
            "reuseConsumedCapability": False,
            "retryInOriginalLedger": False,
            "requiresNewReleaseEpoch": True,
        },
    })
    root = _recovery_root(out_dir)
    report_path = _write_recovery_report(root, str(descriptor_id), report)
    after = ledger_evidence(ledger_root)
    if (
        after["ledgerSha256"] != evidence_before["ledgerSha256"]
        or after["auditSha256"] != evidence_before["auditSha256"]
    ):
        raise RecoveryError(
            "the original ledger changed during reconciliation; no recovery may proceed",
            code="RECOVERY_LEDGER_CHANGED",
        )
    _journal_append(root, {
        "descriptorId": str(descriptor_id),
        "report": report_path.name,
        "reportSha256": report["reportSha256"],
        "decision": report["decision"],
        "at": report["createdAt"],
    })
    return {**report, "reportPath": str(report_path)}


def reconcile_unknown_assignment(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    settings: dict[str, Any],
    description: str,
    ledger_root: str | Path,
    out_dir: str | Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reconcile one ``UNKNOWN`` assignment create and write an audit record."""
    evidence_before = ledger_evidence(ledger_root)
    if descriptor_id not in evidence_before["unknownDescriptors"]:
        raise RecoveryError(
            f"{descriptor_id} is not UNKNOWN in the original ledger",
            code="RECOVERY_NOT_REQUIRED",
        )
    observed = classify_canvas_assignment_state(
        canvas, course_id=course_id, settings=settings, description=description,
    )
    title = str(settings.get("title") or "")
    intended_path = f"assignment:{title}"
    report = _seal_report({
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "descriptorId": str(descriptor_id),
        "courseId": int(course_id),
        "intendedPath": intended_path,
        "expectedRootFolderId": None,
        "content": {
            "kind": "assignment",
            "title": title,
            "settingsSha256": sha_payload(settings),
            "descriptionSha256": hashlib.sha256(str(description).encode("utf-8")).hexdigest(),
        },
        "createdAt": (now or datetime.now(timezone.utc)).isoformat(),
        "decision": observed["decision"],
        "allowedToProceed": observed["decision"] in ALLOW_PROCEED,
        "ledger": evidence_before,
        "canvas": observed,
        "originalLedgerEntry": evidence_before["entries"].get(str(descriptor_id)),
        "preservedArtifacts": [],
        "action": {
            "deleteOrRelocateMisplaced": False,
            "reuseConsumedCapability": False,
            "retryInOriginalLedger": False,
            "requiresNewReleaseEpoch": True,
        },
    })
    root = _recovery_root(out_dir)
    report_path = _write_recovery_report(root, str(descriptor_id), report)
    after = ledger_evidence(ledger_root)
    if (
        after["ledgerSha256"] != evidence_before["ledgerSha256"]
        or after["auditSha256"] != evidence_before["auditSha256"]
    ):
        raise RecoveryError(
            "the original ledger changed during reconciliation; no recovery may proceed",
            code="RECOVERY_LEDGER_CHANGED",
        )
    _journal_append(root, {
        "descriptorId": str(descriptor_id),
        "report": report_path.name,
        "reportSha256": report["reportSha256"],
        "decision": report["decision"],
        "at": report["createdAt"],
    })
    return {**report, "reportPath": str(report_path)}


def reconcile_unknown_announcement(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    title: str,
    message: str,
    schedule_utc: str | None,
    published: bool,
    ledger_root: str | Path,
    out_dir: str | Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reconcile one ``UNKNOWN`` announcement create and write an audit record."""
    evidence_before = ledger_evidence(ledger_root)
    if descriptor_id not in evidence_before["unknownDescriptors"]:
        raise RecoveryError(
            f"{descriptor_id} is not UNKNOWN in the original ledger",
            code="RECOVERY_NOT_REQUIRED",
        )
    observed = classify_canvas_announcement_state(
        canvas, course_id=course_id, title=title, message=message,
        schedule_utc=schedule_utc, published=published,
    )
    intended_path = f"announcement:{title}"
    report = _seal_report({
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "descriptorId": str(descriptor_id),
        "courseId": int(course_id),
        "intendedPath": intended_path,
        "expectedRootFolderId": None,
        "content": {
            "kind": "announcement",
            "title": str(title),
            "messageSha256": hashlib.sha256(str(message).encode("utf-8")).hexdigest(),
            "scheduleUtc": str(schedule_utc) if schedule_utc else None,
            "published": bool(published),
        },
        "createdAt": (now or datetime.now(timezone.utc)).isoformat(),
        "decision": observed["decision"],
        "allowedToProceed": observed["decision"] in ALLOW_PROCEED,
        "ledger": evidence_before,
        "canvas": observed,
        "originalLedgerEntry": evidence_before["entries"].get(str(descriptor_id)),
        "preservedArtifacts": [],
        "action": {
            "deleteOrRelocateMisplaced": False,
            "reuseConsumedCapability": False,
            "retryInOriginalLedger": False,
            "requiresNewReleaseEpoch": True,
        },
    })
    root = _recovery_root(out_dir)
    report_path = _write_recovery_report(root, str(descriptor_id), report)
    after = ledger_evidence(ledger_root)
    if (
        after["ledgerSha256"] != evidence_before["ledgerSha256"]
        or after["auditSha256"] != evidence_before["auditSha256"]
    ):
        raise RecoveryError(
            "the original ledger changed during reconciliation; no recovery may proceed",
            code="RECOVERY_LEDGER_CHANGED",
        )
    _journal_append(root, {
        "descriptorId": str(descriptor_id),
        "report": report_path.name,
        "reportSha256": report["reportSha256"],
        "decision": report["decision"],
        "at": report["createdAt"],
    })
    return {**report, "reportPath": str(report_path)}


def reconcile_unknown_front_page(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    page_id: str,
    previous_front_page_id: str,
    ledger_root: str | Path,
    out_dir: str | Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reconcile one ``UNKNOWN`` Front Page selection and write an audit record."""
    evidence_before = ledger_evidence(ledger_root)
    if descriptor_id not in evidence_before["unknownDescriptors"]:
        raise RecoveryError(
            f"{descriptor_id} is not UNKNOWN in the original ledger",
            code="RECOVERY_NOT_REQUIRED",
        )
    observed = classify_canvas_front_page_state(
        canvas, course_id=course_id, page_id=page_id,
        previous_front_page_id=previous_front_page_id,
    )
    intended_path = f"front_page:{course_id}"
    report = _seal_report({
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "descriptorId": str(descriptor_id),
        "courseId": int(course_id),
        "intendedPath": intended_path,
        "expectedRootFolderId": None,
        "content": {
            "kind": "front_page",
            "pageId": str(page_id),
            "previousFrontPageId": str(previous_front_page_id),
        },
        "createdAt": (now or datetime.now(timezone.utc)).isoformat(),
        "decision": observed["decision"],
        "allowedToProceed": observed["decision"] in ALLOW_PROCEED,
        "ledger": evidence_before,
        "canvas": observed,
        "originalLedgerEntry": evidence_before["entries"].get(str(descriptor_id)),
        "preservedArtifacts": [],
        "action": {
            "deleteOrRelocateMisplaced": False,
            "reuseConsumedCapability": False,
            "retryInOriginalLedger": False,
            "requiresNewReleaseEpoch": True,
        },
    })
    root = _recovery_root(out_dir)
    report_path = _write_recovery_report(root, str(descriptor_id), report)
    after = ledger_evidence(ledger_root)
    if (
        after["ledgerSha256"] != evidence_before["ledgerSha256"]
        or after["auditSha256"] != evidence_before["auditSha256"]
    ):
        raise RecoveryError(
            "the original ledger changed during reconciliation; no recovery may proceed",
            code="RECOVERY_LEDGER_CHANGED",
        )
    _journal_append(root, {
        "descriptorId": str(descriptor_id),
        "report": report_path.name,
        "reportSha256": report["reportSha256"],
        "decision": report["decision"],
        "at": report["createdAt"],
    })
    return {**report, "reportPath": str(report_path)}


def load_recovery_records(out_dir: str | Path, descriptor_id: str) -> list[dict[str, Any]]:
    root = Path(out_dir) / "recovery"
    if not root.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(report, dict) and report.get("descriptorId") == descriptor_id:
            records.append({**report, "reportPath": str(path)})
    return records


def latest_recovery_record(out_dir: str | Path, descriptor_id: str) -> dict[str, Any] | None:
    records = load_recovery_records(out_dir, descriptor_id)
    return records[-1] if records else None


def assert_recovery_allows_proceed(
    canvas: live.Week9LiveCanvas,
    *,
    descriptor_id: str,
    course_id: int,
    intended_path: str,
    expected_root_id: str | None,
    ledger_root: str | Path,
    out_dir: str | Path,
    file_target: dict[str, Any] | None = None,
    content_target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Require a fresh, matching recovery decision before a corrected run."""
    evidence = ledger_evidence(ledger_root)
    records = load_recovery_records(out_dir, descriptor_id)
    if not records:
        raise RecoveryError(
            f"{descriptor_id} is UNKNOWN and has no recovery record",
            code="RECOVERY_REQUIRED",
        )
    record = None
    examined = 0
    corrupt = False
    for candidate in reversed(records):
        try:
            verify_report(candidate)
        except RecoveryError:
            corrupt = True
            continue
        examined += 1
        recorded_ledger = candidate.get("ledger") or {}
        if (
            recorded_ledger.get("ledgerSha256") == evidence.get("ledgerSha256")
            and recorded_ledger.get("auditSha256") == evidence.get("auditSha256")
        ):
            record = candidate
            break
    if record is None:
        if examined:
            raise RecoveryError(
                "the original ledger or audit evidence changed after reconciliation",
                code="RECOVERY_LEDGER_CHANGED",
            )
        if corrupt:
            raise RecoveryError(
                "recovery record is truncated, tampered with, or incomplete",
                code="RECOVERY_RECORD_INVALID",
            )
        raise RecoveryError(
            f"{descriptor_id} has no usable recovery record",
            code="RECOVERY_REQUIRED",
        )
    if not _journal_records(Path(out_dir) / "recovery", str(record.get("reportSha256") or "")):
        raise RecoveryError(
            "recovery record is not present in the append-only recovery journal",
            code="RECOVERY_RECORD_INVALID",
        )
    if int(record.get("courseId") or 0) != int(course_id):
        raise RecoveryError(
            "recovery record was written for a different course",
            code="RECOVERY_RECORD_INVALID",
        )
    if str(record.get("intendedPath")) != str(intended_path):
        raise RecoveryError(
            "recovery record was written for a different intended path",
            code="RECOVERY_RECORD_INVALID",
        )
    recorded_root = record.get("expectedRootFolderId")
    if (recorded_root is None) != (expected_root_id is None) or \
            (recorded_root is not None and str(recorded_root) != str(expected_root_id)):
        raise RecoveryError(
            "recovery record was written against a different Course Files root",
            code="RECOVERY_RECORD_INVALID",
        )
    is_file = str(descriptor_id).startswith("file:")
    if is_file != (file_target is not None):
        raise RecoveryError(
            "recovery record descriptor kind does not match the authorized target",
            code="RECOVERY_RECORD_INVALID",
        )
    if content_target is not None and file_target is not None:
        raise RecoveryError(
            "recovery record cannot be both a file and a content operation",
            code="RECOVERY_RECORD_INVALID",
        )
    if content_target is not None:
        recorded_content = record.get("content")
        kind = str(content_target.get("kind") or "")
        fields = {
            "page": ("kind", "pageId", "payloadSha256", "beforeSha256", "title", "slug"),
            "assignment": ("kind", "title", "settingsSha256", "descriptionSha256"),
            "announcement": ("kind", "title", "messageSha256", "scheduleUtc", "published"),
            "front_page": ("kind", "pageId", "previousFrontPageId"),
        }.get(kind)
        if fields is None:
            raise RecoveryError(
                "recovery record content kind is not supported",
                code="RECOVERY_RECORD_INVALID",
            )
        if not isinstance(recorded_content, dict) or any(
            str(recorded_content.get(key)) != str(content_target.get(key))
            for key in fields
        ):
            raise RecoveryError(
                "recovery record was written for a different content target",
                code="RECOVERY_RECORD_INVALID",
            )
    if file_target is not None:
        recorded_file = record.get("file")
        if not isinstance(recorded_file, dict) or any(
            str(recorded_file.get(key)) != str(file_target.get(key))
            for key in ("filename", "size", "sha256")
        ):
            raise RecoveryError(
                "recovery record was written for a different file target",
                code="RECOVERY_RECORD_INVALID",
            )
    evidence = ledger_evidence(ledger_root)
    recorded = record.get("ledger") or {}
    if (
        recorded.get("ledgerSha256") != evidence.get("ledgerSha256")
        or recorded.get("auditSha256") != evidence.get("auditSha256")
        or descriptor_id not in (evidence.get("unknownDescriptors") or [])
    ):
        raise RecoveryError(
            "the original ledger or audit evidence changed after reconciliation",
            code="RECOVERY_LEDGER_CHANGED",
        )
    if record.get("decision") not in ALLOW_PROCEED:
        raise RecoveryError(
            f"recovery for {descriptor_id} is {record.get('decision')}; a human must resolve the conflict",
            code="RECOVERY_BLOCKED",
        )
    if content_target is not None:
        kind = str(content_target.get("kind") or "")
        if kind == "page":
            observed = classify_canvas_page_state(
                canvas, course_id=course_id, page_id=str(content_target.get("pageId")),
                payload=str(content_target.get("payload") or ""),
                before_sha256=str(content_target.get("beforeSha256")),
                expected_title=str(content_target.get("title")),
                expected_slug=str(content_target.get("slug")),
            )
        elif kind == "assignment":
            observed = classify_canvas_assignment_state(
                canvas, course_id=course_id,
                settings=dict(content_target.get("settings") or {}),
                description=str(content_target.get("description") or ""),
            )
        elif kind == "announcement":
            observed = classify_canvas_announcement_state(
                canvas, course_id=course_id,
                title=str(content_target.get("title")),
                message=str(content_target.get("message") or ""),
                schedule_utc=content_target.get("scheduleUtc"),
                published=bool(content_target.get("published")),
            )
        elif kind == "front_page":
            observed = classify_canvas_front_page_state(
                canvas, course_id=course_id,
                page_id=str(content_target.get("pageId")),
                previous_front_page_id=str(content_target.get("previousFrontPageId")),
            )
        else:
            raise RecoveryError(
                "recovery record content kind is not supported",
                code="RECOVERY_RECORD_INVALID",
            )
    elif file_target is not None:
        observed = classify_canvas_file_state(
            canvas, course_id=course_id, intended_path=intended_path,
            expected_root_id=expected_root_id,
            filename=str(file_target.get("filename")),
            size=int(file_target.get("size")),
            sha256=str(file_target.get("sha256")),
        )
    else:
        observed = classify_canvas_state(
            canvas, course_id=course_id, intended_path=intended_path,
            expected_root_id=expected_root_id,
        )
    recorded_canvas = record.get("canvas") or {}
    if recorded_canvas.get("stateSha256") != observed.get("stateSha256"):
        raise RecoveryError(
            "Canvas state changed after reconciliation; reconcile again before proceeding",
            code="RECOVERY_STATE_CHANGED",
        )
    if observed.get("decision") != record.get("decision"):
        raise RecoveryError(
            "the reconciled decision no longer matches Canvas state",
            code="RECOVERY_STATE_CHANGED",
        )
    return {
        "descriptorId": descriptor_id,
        "decision": record.get("decision"),
        "reportSha256": record.get("reportSha256"),
        "reportPath": record.get("reportPath"),
        "originalLedgerSha256": recorded.get("ledgerSha256"),
        "originalLedgerEntry": record.get("originalLedgerEntry"),
        "preservedArtifacts": record.get("preservedArtifacts") or [],
        "revalidatedStateSha256": observed.get("stateSha256"),
    }
