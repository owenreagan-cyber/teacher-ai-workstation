"""Generic, manifest-driven Canvas asset hosting for the weekly publisher.

The shipped Q2W9 Stage A policy (``week9_stage_a.py``) pins five exact
illustrations and two exact folders. That was correct for one certified release
but it is not a reusable publishing capability: a new week or a new course page
would need code edits and a new activation signature.

This module replaces the *policy* half with a manifest contract. An approved
week plan may declare assets:

    "assets": [{
      "descriptorId": "asset:q2w11:spirit-monday",
      "courseId": 26429,
      "filename": "spirit-monday.png",
      "mime": "image/png",
      "size": 118204,
      "sha256": "<64 hex>",
      "sourceFile": "assets/spirit-monday.png",
      "folderPath": "Course Files / Q2W11 Newsletter / Spirit Week",
      "parentFolderPath": "Course Files / Q2W11 Newsletter",
      "requires": ["folder:q2w11:spirit"]
    }]

Every field is bound into the signed operation capability, so an approved upload
cannot drift in course, destination folder, parent, filename, MIME type, size or
byte hash.

What this module does **today** (no new owner signature required)
---------------------------------------------------------------
* validates the manifest structure, the safe filename, the MIME allowlist, the
  declared size/SHA-256 and the local source artifact bytes;
* resolves the exact destination folder chain, its parent identity and course
  ownership with the read-only Canvas primitives;
* detects duplicates, conflicting filenames, wrong parent folders, partial
  uploads and already-correct hosted files;
* produces a deterministic PASS/WARN/FAIL preflight and a recovery
  classification that never retries a possibly-completed upload blindly.

What remains owner-gated
------------------------
The live upload scope set (``COURSE_FOLDER_CREATE`` + ``COURSE_FILE_UPLOAD``) is
declared in the frozen Q2W9 ``release_scope`` module and the executor pins the
Q2W9 asset policy for the ``assets`` stage. Uploading *new* assets therefore
needs a re-signed assets activation (owner key) and the pin removed in covered
code. Until that certification exists this module never fabricates a write: it
reports ``ASSET_HOSTING_LIVE_PENDING_CERTIFICATION`` and the plan stays
preflightable.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import week9_live_transport as live
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload

MIME_ALLOWLIST = frozenset({
    "image/png", "image/jpeg", "image/webp", "image/gif", "application/pdf",
})
SAFE_FILENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
COURSE_FILES_ROOT = "Course Files"
#: Assets are hosted in the Homeroom course, which is the only course the
#: frozen Q2W9 asset stage declares. A future activation may widen this set.
HOSTING_COURSE_IDS = frozenset({26429})

ABSENT = "ABSENT"
MATCHING = "MATCHING"
CONFLICT = "CONFLICT"
FOLDER_ABSENT = "FOLDER_ABSENT"
FOLDER_MISMATCH = "FOLDER_MISMATCH"
UNKNOWN = "UNKNOWN"

LIVE_PENDING = "ASSET_HOSTING_LIVE_PENDING_CERTIFICATION"
PENDING_LABEL = "PENDING_CERTIFICATION"


class AssetPlanError(PublishingError):
    def __init__(self, message: str, *, code: str = "ASSET_PLAN_INVALID") -> None:
        super().__init__(message, code=code, status=409)


def _require_hex64(value: Any, label: str) -> str:
    text = str(value or "")
    if not re.fullmatch(r"[a-f0-9]{64}", text):
        raise AssetPlanError(f"{label} must be a 64-character lowercase SHA-256")
    return text


def _safe_relative(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    base = root.resolve()
    if base not in resolved.parents and resolved != base:
        raise AssetPlanError("asset source path escapes the plan directory", code="ASSET_PATH_INVALID")
    return resolved


def _folder_segments(path: str) -> list[str]:
    parts = [part.strip() for part in str(path or "").split("/") if part.strip()]
    if not parts or parts[0].lower() != COURSE_FILES_ROOT.lower():
        raise AssetPlanError(
            f"asset folder path must start at {COURSE_FILES_ROOT!r}: {path!r}",
            code="ASSET_FOLDER_INVALID",
        )
    return parts


def validate_asset(entry: dict[str, Any], *, plan_dir: Path | None = None) -> dict[str, Any]:
    """Validate one declared asset and return a normalized descriptor."""
    if not isinstance(entry, dict):
        raise AssetPlanError("asset entry is malformed", code="ASSET_PLAN_INVALID")
    descriptor_id = str(entry.get("descriptorId") or "")
    if not descriptor_id:
        raise AssetPlanError("asset descriptorId is required", code="ASSET_PLAN_INVALID")
    try:
        course_id = int(entry.get("courseId"))
    except (TypeError, ValueError) as exc:
        raise AssetPlanError(f"{descriptor_id}: courseId is not an integer") from exc
    if course_id not in HOSTING_COURSE_IDS:
        raise AssetPlanError(
            f"{descriptor_id}: course {course_id} is not approved for asset hosting",
            code="ASSET_COURSE_NOT_ALLOWED",
        )
    filename = str(entry.get("filename") or "")
    if not SAFE_FILENAME_RE.fullmatch(filename):
        raise AssetPlanError(f"{descriptor_id}: filename is not safe", code="ASSET_FILENAME_INVALID")
    mime = str(entry.get("mime") or "")
    if mime not in MIME_ALLOWLIST:
        raise AssetPlanError(f"{descriptor_id}: MIME type {mime!r} is not allowed", code="ASSET_MIME_NOT_ALLOWED")
    try:
        size = int(entry.get("size"))
    except (TypeError, ValueError) as exc:
        raise AssetPlanError(f"{descriptor_id}: size is not an integer") from exc
    if size <= 0 or size > 25 * 1024 * 1024:
        raise AssetPlanError(f"{descriptor_id}: size {size} is outside the accepted range", code="ASSET_SIZE_INVALID")
    digest = _require_hex64(entry.get("sha256"), f"{descriptor_id}: sha256")

    folder_path = str(entry.get("folderPath") or "")
    folder_segments = _folder_segments(folder_path)
    parent_path = str(entry.get("parentFolderPath") or "")
    parent_segments = _folder_segments(parent_path)
    if folder_segments[:-1] != parent_segments:
        raise AssetPlanError(
            f"{descriptor_id}: parent folder path is not the parent of folderPath",
            code="ASSET_FOLDER_INVALID",
        )
    if len(folder_segments) < 2:
        raise AssetPlanError(
            f"{descriptor_id}: assets must be hosted inside a week folder, not the course root",
            code="ASSET_FOLDER_INVALID",
        )

    source = entry.get("sourceFile")
    normalized = {
        "descriptorId": descriptor_id,
        "courseId": course_id,
        "filename": filename,
        "mime": mime,
        "size": size,
        "sha256": digest,
        "folderPath": folder_path,
        "parentFolderPath": parent_path,
        "requires": [str(item) for item in (entry.get("requires") or [])],
        "sourceFile": None,
        "sourceSha256": None,
        "sourceSize": None,
    }
    if source and plan_dir is not None:
        path = _safe_relative(plan_dir / str(source), plan_dir)
        if not path.is_file():
            normalized["sourceError"] = "ASSET_SOURCE_MISSING"
            return normalized
        try:
            data = path.read_bytes()
        except OSError:
            normalized["sourceError"] = "ASSET_SOURCE_UNREADABLE"
            return normalized
        normalized.update({
            "sourceFile": str(path),
            "sourceSha256": hashlib.sha256(data).hexdigest(),
            "sourceSize": len(data),
        })
        if normalized["sourceSha256"] != digest:
            normalized["sourceError"] = "ASSET_SOURCE_HASH_MISMATCH"
        elif normalized["sourceSize"] != size:
            normalized["sourceError"] = "ASSET_SOURCE_SIZE_MISMATCH"
    return normalized


def validate_assets(entries: list[dict[str, Any]], *, plan_dir: Path | None = None) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        raise AssetPlanError("assets must be a list", code="ASSET_PLAN_INVALID")
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for entry in entries:
        asset = validate_asset(entry, plan_dir=plan_dir)
        if asset["descriptorId"] in seen:
            raise AssetPlanError(f"duplicate asset descriptor {asset['descriptorId']}", code="ASSET_PLAN_INVALID")
        seen.add(asset["descriptorId"])
        normalized.append(asset)
    return normalized


def asset_manifest_sha256(assets: list[dict[str, Any]]) -> str:
    """Stable fingerprint of the exact approved asset set."""
    return sha_payload([
        {
            "descriptorId": item["descriptorId"],
            "courseId": item["courseId"],
            "filename": item["filename"],
            "mime": item["mime"],
            "size": item["size"],
            "sha256": item["sha256"],
            "folderPath": item["folderPath"],
            "parentFolderPath": item["parentFolderPath"],
        }
        for item in sorted(assets, key=lambda value: value["descriptorId"])
    ])


def _file_name(record: dict[str, Any]) -> str:
    return str(record.get("display_name") or record.get("filename") or "")


def verify_hosted(
    canvas: live.Week9LiveCanvas,
    asset: dict[str, Any],
    *,
    folders: list[dict[str, Any]] | None = None,
    files: list[dict[str, Any]] | None = None,
    verify_bytes: bool = True,
) -> dict[str, Any]:
    """Resolve one asset against live Canvas without writing anything."""
    folder_records = list(folders) if folders is not None else canvas.list_folders(asset["courseId"])
    file_records = list(files) if files is not None else canvas.list_files(asset["courseId"])

    folder_state = canvas.inspect_folder_path(asset["courseId"], asset["folderPath"], folders=folder_records)
    parent_state = canvas.inspect_folder_path(asset["courseId"], asset["parentFolderPath"], folders=folder_records)

    detail: dict[str, Any] = {
        "descriptorId": asset["descriptorId"],
        "courseId": asset["courseId"],
        "filename": asset["filename"],
        "state": UNKNOWN,
        "folderState": folder_state,
        "parentState": parent_state,
        "duplicates": [],
        "reasons": [],
        "file": None,
    }

    if not folder_state["present"]:
        if folder_state.get("errors"):
            # Ambiguous or invalid folder state is a conflict, never "absent".
            detail["state"] = FOLDER_MISMATCH
            detail["reasons"].extend(str(item) for item in folder_state["errors"])
            return detail
        if folder_state.get("duplicateNameArtifacts"):
            # A same-named folder exists at a different path: uploading into a
            # newly created folder would silently split the asset set.
            detail["state"] = FOLDER_MISMATCH
            detail["reasons"].append("DUPLICATE_FOLDER_NAME_ELSEWHERE")
            return detail
        detail["state"] = FOLDER_ABSENT
        return detail
    if not folder_state["ok"]:
        detail["state"] = FOLDER_MISMATCH
        detail["reasons"].append("FOLDER_ANCESTRY_MISMATCH")
        return detail
    try:
        live.Week9LiveCanvas.assert_folder_owned_by_course(folder_state["folder"] or {}, asset["courseId"])
    except live.Week9LiveError as exc:
        detail["state"] = FOLDER_MISMATCH
        detail["reasons"].append(exc.code)
        return detail
    if parent_state["present"] and not parent_state["ok"]:
        detail["state"] = FOLDER_MISMATCH
        detail["reasons"].append("PARENT_ANCESTRY_MISMATCH")
        return detail

    expected_folder = str(folder_state["folderId"])
    matches = [record for record in file_records if _file_name(record) == asset["filename"]]
    in_folder = [record for record in matches if str(record.get("folder_id") or "") == expected_folder]
    detail["duplicates"] = [
        {
            "id": str(record.get("id")),
            "folderId": str(record.get("folder_id") or ""),
            "size": record.get("size"),
        }
        for record in matches
    ]
    # Only duplicates *inside the destination folder* are ambiguous. Canvas
    # permits the same display name in different folders, and normal week-over-
    # week reuse must not become a permanent conflict.
    if len(in_folder) > 1:
        detail["state"] = CONFLICT
        detail["reasons"].append("DUPLICATE_FILENAME")
        return detail
    if not in_folder:
        detail["state"] = ABSENT
        if matches:
            detail["nameUsedElsewhere"] = True
            detail["reasons"].append("SAME_NAME_ELSEWHERE")
        return detail

    record = in_folder[0]
    detail["file"] = {
        "id": str(record.get("id")),
        "folderId": str(record.get("folder_id") or ""),
        "size": record.get("size"),
        "contentType": record.get("content_type") or record.get("mime"),
        "url": live.Week9LiveCanvas.stable_file_url(asset["courseId"], record),
    }
    if str(record.get("folder_id") or "") != expected_folder:
        detail["state"] = CONFLICT
        detail["reasons"].append("FILE_IN_WRONG_FOLDER")
        return detail
    try:
        hosted_size = int(record.get("size"))
    except (TypeError, ValueError):
        detail["state"] = CONFLICT
        detail["reasons"].append("FILE_SIZE_UNKNOWN")
        return detail
    if hosted_size != int(asset["size"]):
        detail["state"] = CONFLICT
        detail["reasons"].append("FILE_SIZE_MISMATCH")
        return detail
    content_type = str(record.get("content_type") or record.get("mime") or "")
    if content_type and content_type != asset["mime"]:
        detail["state"] = CONFLICT
        detail["reasons"].append("FILE_MIME_MISMATCH")
        return detail
    detail["state"] = MATCHING
    if verify_bytes:
        # Metadata alone cannot prove the hosted bytes. Hash the download and
        # compare it to the approved SHA-256; an unverifiable download is a
        # conflict, never a silent pass.
        try:
            digest, downloaded_size = canvas.download_file_sha256(asset["courseId"], str(record.get("id")))
        except live.Week9LiveError as exc:
            detail["state"] = CONFLICT
            detail["reasons"].append(f"FILE_HASH_UNVERIFIABLE:{exc.code}")
            return detail
        detail["verifiedSha256"] = digest
        if digest != asset["sha256"] or int(downloaded_size) != int(asset["size"]):
            detail["state"] = CONFLICT
            detail["reasons"].append("FILE_HASH_MISMATCH")
            return detail
    return detail


def preflight_assets(
    canvas: live.Week9LiveCanvas,
    assets: list[dict[str, Any]],
    *,
    enabled: bool = True,
) -> dict[str, Any]:
    """Read-only asset preflight with a deterministic verdict.

    ``ABSENT`` is a *ready to upload* state, not a conflict. Everything that is
    ambiguous, misplaced, duplicated or mismatched is a conflict and blocks the
    release before any write.
    """
    checks: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    folders: list[dict[str, Any]] | None = None
    files: list[dict[str, Any]] | None = None
    if assets and enabled:
        folders = canvas.list_folders(assets[0]["courseId"])
        files = canvas.list_files(assets[0]["courseId"])
    for asset in assets:
        if asset.get("sourceError"):
            conflicts.append({"descriptorId": asset["descriptorId"], "reason": asset["sourceError"]})
            continue
        if not enabled:
            checks.append({
                "descriptorId": asset["descriptorId"],
                "state": PENDING_LABEL,
                "detail": {"reason": LIVE_PENDING},
            })
            continue
        result = verify_hosted(canvas, asset, folders=folders, files=files)
        checks.append({
            "descriptorId": asset["descriptorId"],
            "state": result["state"],
            "detail": {
                "file": result["file"],
                "reasons": result["reasons"],
                "duplicates": result["duplicates"],
                "folderPath": asset["folderPath"],
            },
        })
        if result["state"] in (CONFLICT, FOLDER_MISMATCH, UNKNOWN):
            conflicts.append({
                "descriptorId": asset["descriptorId"],
                "reason": ",".join(result["reasons"]) or result["state"],
            })
    return {
        "checks": checks,
        "conflicts": conflicts,
        "manifestSha256": asset_manifest_sha256(assets) if assets else None,
        "liveUploadCertified": False,
        "livePendingReason": LIVE_PENDING if assets else None,
        "verdict": "FAIL" if conflicts else ("WARN" if assets else "PASS"),
        "counts": {
            state: sum(1 for item in checks if item["state"] == state)
            for state in (MATCHING, ABSENT, CONFLICT, FOLDER_ABSENT, FOLDER_MISMATCH, PENDING_LABEL)
        },
    }


def reconcile_after_failure(
    canvas: live.Week9LiveCanvas,
    asset: dict[str, Any],
    *,
    write_attempted: bool,
) -> dict[str, Any]:
    """Read back the destination before any retry decision.

    A possibly-completed upload is never retried blindly. The caller must see
    ``SAFE_TO_RETRY`` from a *fresh* readback that proves the file is absent and
    the folder chain is intact.
    """
    state = verify_hosted(canvas, asset)
    if state["state"] == MATCHING:
        outcome = "COMPLETED_VERIFIED"
    elif state["state"] == ABSENT and state["folderState"]["present"]:
        outcome = "SAFE_TO_RETRY"
    elif state["state"] == FOLDER_ABSENT:
        outcome = "FOLDER_MISSING_REPLAY_FROM_FOLDER_STAGE"
    elif state["state"] == CONFLICT:
        outcome = "MANUAL_RECONCILIATION_REQUIRED"
    else:
        outcome = "UNKNOWN_READ_ONLY_RECONCILE_AGAIN"
    return {
        "descriptorId": asset["descriptorId"],
        "writeAttempted": bool(write_attempted),
        "observed": state,
        "recovery": outcome,
        "retryAllowed": outcome == "SAFE_TO_RETRY",
    }


def live_upload_blocker() -> dict[str, Any]:
    """The exact operator-visible reason live asset upload is still gated."""
    return {
        "code": LIVE_PENDING,
        "detail": (
            "Asset upload writes COURSE_FOLDER_CREATE/COURSE_FILE_UPLOAD, whose scope set and "
            "Q2W9 asset policy live in signed, frozen components. Hosting new assets needs a "
            "re-signed assets activation (owner key) and the pin removed from covered code; the "
            "weekly publisher therefore refuses to upload until that certification exists."
        ),
        "operatorAction": (
            "Preflight and preview are fully supported now. To enable live uploads, the owner "
            "signs a new assets activation that covers the declared descriptor set, and a "
            "re-certification mission removes the Q2W9 pin from the covered asset policy."
        ),
    }
