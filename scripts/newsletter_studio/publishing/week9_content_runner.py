"""Guarded live Stage C (content) release runner for the Q2W9 frozen plan.

The runner is deliberately manifest-driven. It accepts one frozen JSON manifest
whose descriptors name the exact pages, assignments, announcements and Front
Pages approved for the release. It never invents a target, title, date or body.

Safety properties enforced here, not by operator discipline:

* Only the content stage scopes and courses are accepted.
* Page bodies are backed up before any live mutation.
* A past or malformed announcement schedule is marked ``BLOCKED`` and removed
  from the executable set. It is never posted immediately and no new date is
  generated.
* Existing assignments/announcements are reconciled read-only first. A conflict
  is refused, never overwritten or duplicated.
* Front Page changes require the frozen before-state.
* Every write still goes through the signed capability, replay authority and
  independent readback in :mod:`week9_live_release`.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from scripts.newsletter_studio.publishing import (
    release_scope as scope_module,
    week9_live_release as release,
    week9_live_transport as live,
    week9_recovery as recovery,
)
from scripts.newsletter_studio.publishing.models import (
    PublishingError,
    atomic_write,
    atomic_write_text,
    sha_payload,
    sha_text,
)

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
SAFE_DESCRIPTOR_RE = re.compile(r"[^A-Za-z0-9._-]+")


class ContentReleaseError(PublishingError):
    def __init__(self, message: str, *, code: str = "CONTENT_RELEASE_ERROR") -> None:
        super().__init__(message, code=code, status=409)


def _utc_iso(value: datetime | None = None) -> str:
    return (value or datetime.now(timezone.utc)).isoformat()


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _safe_name(value: str) -> str:
    return SAFE_DESCRIPTOR_RE.sub("_", str(value)).strip("._") or "entry"


def load_manifest(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContentReleaseError("frozen content manifest is unreadable", code="MANIFEST_UNREADABLE") from exc
    if not isinstance(document, dict):
        raise ContentReleaseError("frozen content manifest is malformed", code="MANIFEST_INVALID")
    descriptors = document.get("descriptors")
    if not isinstance(descriptors, list) or not descriptors:
        raise ContentReleaseError("frozen content manifest has no descriptors", code="MANIFEST_INVALID")
    if "releaseEpoch" in document:
        try:
            epoch = int(document.get("releaseEpoch"))
        except (TypeError, ValueError) as exc:
            raise ContentReleaseError("release epoch is invalid", code="RELEASE_EPOCH_INVALID") from exc
        if epoch < 1:
            raise ContentReleaseError("release epoch must be positive", code="RELEASE_EPOCH_INVALID")
    supersedes = document.get("supersedes")
    if supersedes is not None and not isinstance(supersedes, list):
        raise ContentReleaseError("recovery evidence is malformed", code="RECOVERY_EVIDENCE_INVALID")
    return document


def _payload_path(manifest_path: Path, entry: dict[str, Any]) -> Path:
    raw = entry.get("payloadFile")
    if not raw:
        raise ContentReleaseError(
            f"{entry.get('descriptorId')} has no payloadFile", code="MANIFEST_INVALID",
        )
    candidate = (manifest_path.parent / str(raw)).resolve()
    root = manifest_path.parent.resolve()
    if root not in candidate.parents and candidate != root:
        raise ContentReleaseError("payload path escapes the frozen manifest directory", code="MANIFEST_INVALID")
    if not candidate.is_file():
        raise ContentReleaseError(f"payload file is missing: {raw}", code="PAYLOAD_MISSING")
    return candidate


def _entry_payload(manifest_path: Path, entry: dict[str, Any]) -> Any:
    scope = str(entry.get("scope") or "")
    target = dict(entry.get("target") or {})
    if scope == live.PAGE_BODY_UPDATE:
        return _payload_path(manifest_path, entry).read_text(encoding="utf-8")
    if scope == live.COURSE_FILE_UPLOAD:
        return _payload_path(manifest_path, entry).read_bytes()
    if scope == live.ANNOUNCEMENT_CREATE:
        return _payload_path(manifest_path, entry).read_text(encoding="utf-8")
    if scope == live.ASSIGNMENT_CREATE:
        settings = target.get("settings")
        if not isinstance(settings, dict):
            raise ContentReleaseError("assignment settings are missing", code="MANIFEST_INVALID")
        return str(settings.get("description") or "")
    if scope == live.FRONT_PAGE_SELECTION:
        return None
    raise ContentReleaseError(f"scope {scope} is not part of the content stage", code="SCOPE_NOT_ALLOWED")


def _payload_hash(scope: str, payload: Any, entry: dict[str, Any]) -> str:
    if scope == live.PAGE_BODY_UPDATE:
        return sha_text(str(payload))
    if scope == live.ASSIGNMENT_CREATE:
        return sha_payload(dict((entry.get("target") or {}).get("settings") or {}))
    if scope == live.ANNOUNCEMENT_CREATE:
        return sha_text(str(payload))
    if scope == live.FRONT_PAGE_SELECTION:
        return sha_payload({"descriptorId": str(entry.get("descriptorId") or "")})
    raise ContentReleaseError(f"scope {scope} has no content payload hash", code="SCOPE_NOT_ALLOWED")


def build_operations(manifest_path: str | Path, manifest: dict[str, Any]) -> tuple[list[release.Operation], dict[str, Any]]:
    """Validate the frozen manifest and build the exact executable operations."""
    path = Path(manifest_path)
    operations: list[release.Operation] = []
    blocked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in manifest["descriptors"]:
        if not isinstance(entry, dict):
            raise ContentReleaseError("descriptor is malformed", code="MANIFEST_INVALID")
        descriptor_id = str(entry.get("descriptorId") or "")
        scope = str(entry.get("scope") or "")
        if not descriptor_id or descriptor_id in seen:
            raise ContentReleaseError("descriptor id is missing or repeated", code="MANIFEST_INVALID")
        seen.add(descriptor_id)
        if scope not in scope_module.CONTENT_SCOPES:
            raise ContentReleaseError(f"{scope} is not a content-stage scope", code="SCOPE_NOT_ALLOWED")
        try:
            course_id = int(entry.get("courseId"))
        except (TypeError, ValueError) as exc:
            raise ContentReleaseError("descriptor course is invalid", code="MANIFEST_INVALID") from exc
        if course_id not in scope_module.CONTENT_COURSES:
            raise ContentReleaseError(f"course {course_id} is not approved for content", code="COURSE_NOT_ALLOWED")
        target = dict(entry.get("target") or {})
        if scope == live.PAGE_BODY_UPDATE:
            before = str(target.get("beforeSha256") or "")
            if not re.fullmatch(r"[a-f0-9]{64}", before):
                raise ContentReleaseError(
                    f"{descriptor_id} has no frozen before-state hash",
                    code="MANIFEST_INVALID",
                )
        payload = _entry_payload(path, entry)
        digest = _payload_hash(scope, payload, entry)
        frozen_digest = str(entry.get("payloadSha256") or target.get("payloadSha256") or "")
        if digest != frozen_digest:
            raise ContentReleaseError(
                f"{descriptor_id} payload does not match the frozen hash",
                code="PAYLOAD_MISMATCH",
            )
        schedule_utc = entry.get("scheduleUtc") or target.get("scheduleUtc")
        if scope == live.ANNOUNCEMENT_CREATE and schedule_utc:
            when = _parse_ts(schedule_utc)
            if when is None:
                blocked.append({"descriptorId": descriptor_id, "reason": "SCHEDULE_INVALID"})
                continue
            if when <= datetime.now(timezone.utc):
                blocked.append({
                    "descriptorId": descriptor_id,
                    "reason": "SCHEDULE_IN_PAST",
                    "scheduleUtc": schedule_utc,
                })
                continue
        operations.append(release.Operation(
            descriptorId=descriptor_id,
            scope=scope,
            courseId=course_id,
            target=target,
            payload=payload,
            payloadSha256=digest,
            scheduleUtc=schedule_utc,
            requires=tuple(entry.get("requires") or ()),
        ))
    return release.order_operations(operations), {
        "blocked": blocked,
        "frozenDescriptorCount": len(manifest["descriptors"]),
    }


def _content_target_for_operation(op: release.Operation) -> dict[str, Any]:
    target = op.target
    if op.scope == live.PAGE_BODY_UPDATE:
        return {
            "kind": "page",
            "pageId": str(target["pageId"]),
            "payload": op.payload,
            "payloadSha256": op.payloadSha256,
            "beforeSha256": str(target["beforeSha256"]),
            "title": str(target["title"]),
            "slug": str(target["slug"]),
        }
    if op.scope == live.ASSIGNMENT_CREATE:
        settings = dict(target.get("settings") or {})
        description = str(settings.get("description") or "")
        return {
            "kind": "assignment",
            "title": str(target["title"]),
            "settings": settings,
            "description": description,
            "settingsSha256": sha_payload(settings),
            "descriptionSha256": sha_text(description),
        }
    if op.scope == live.ANNOUNCEMENT_CREATE:
        return {
            "kind": "announcement",
            "title": str(target["title"]),
            "message": str(op.payload),
            "messageSha256": op.payloadSha256,
            "scheduleUtc": op.scheduleUtc,
            "published": bool(target.get("published")),
        }
    if op.scope == live.FRONT_PAGE_SELECTION:
        return {
            "kind": "front_page",
            "pageId": str(target["pageId"]),
            "previousFrontPageId": str(target["previousFrontPageId"]),
        }
    raise ContentReleaseError(
        f"{op.descriptorId} has no content recovery target", code="RECOVERY_EVIDENCE_INVALID",
    )


def _content_intended_path(op: release.Operation) -> str:
    if op.scope == live.PAGE_BODY_UPDATE:
        return f"page:{op.target['pageId']}"
    if op.scope == live.ASSIGNMENT_CREATE:
        return f"assignment:{op.target['title']}"
    if op.scope == live.ANNOUNCEMENT_CREATE:
        return f"announcement:{op.target['title']}"
    if op.scope == live.FRONT_PAGE_SELECTION:
        return f"front_page:{op.courseId}"
    raise ContentReleaseError(
        f"{op.descriptorId} has no content recovery target", code="RECOVERY_EVIDENCE_INVALID",
    )


def validate_recovery_evidence(
    canvas: live.Week9LiveCanvas,
    manifest: dict[str, Any],
    operations: list[release.Operation],
) -> dict[str, Any]:
    """Independently re-validate every later-epoch recovery before any write.

    The frozen manifest is not trusted on its own. Each superseded UNKNOWN must
    have a matching append-only recovery record for that exact ledger, the
    record must still match live Canvas state, and every UNKNOWN in the listed
    ledgers must be covered. This closes the manifest-only epoch bypass.
    """
    try:
        epoch = int(manifest.get("releaseEpoch") or 1)
    except (TypeError, ValueError) as exc:
        raise ContentReleaseError("release epoch is invalid", code="RELEASE_EPOCH_INVALID") from exc
    if epoch <= 1:
        return {"validated": 0, "ledgerRoots": []}
    supersedes = manifest.get("supersedes")
    if not isinstance(supersedes, list) or not supersedes:
        raise ContentReleaseError(
            "a later content epoch requires validated recovery evidence",
            code="RECOVERY_EVIDENCE_REQUIRED",
        )
    recovery_dir = str(manifest.get("recoveryDir") or "")
    if not recovery_dir:
        raise ContentReleaseError(
            "a later content epoch requires the recovery journal directory",
            code="RECOVERY_EVIDENCE_REQUIRED",
        )
    expected = recovery.recovery_evidence_sha256(supersedes)
    if str(manifest.get("recoveryEvidenceSha256") or "") != expected:
        raise ContentReleaseError(
            "content recovery evidence does not match the frozen manifest",
            code="RECOVERY_EVIDENCE_MISMATCH",
        )
    by_id = {op.descriptorId: op for op in operations}
    covered: set[tuple[str, str]] = set()
    ledger_roots: set[str] = set()
    for entry in supersedes:
        if not isinstance(entry, dict):
            raise ContentReleaseError("recovery evidence entry is malformed", code="RECOVERY_EVIDENCE_INVALID")
        descriptor = str(entry.get("descriptorId") or "")
        op = by_id.get(descriptor)
        if op is None:
            raise ContentReleaseError(
                f"{descriptor} is not an executable operation in this manifest",
                code="RECOVERY_EVIDENCE_INVALID",
            )
        ledger_root = str(entry.get("ledgerRoot") or "")
        if not ledger_root:
            raise ContentReleaseError(
                f"{descriptor} has no recovery ledger root", code="RECOVERY_EVIDENCE_INVALID",
            )
        ledger_roots.add(ledger_root)
        approved = recovery.assert_recovery_allows_proceed(
            canvas,
            descriptor_id=descriptor,
            course_id=op.courseId,
            intended_path=_content_intended_path(op),
            expected_root_id=None,
            ledger_root=ledger_root,
            out_dir=recovery_dir,
            content_target=_content_target_for_operation(op),
        )
        for approved_key, entry_key in (
            ("reportSha256", "recoveryReportSha256"),
            ("decision", "recoveryDecision"),
            ("originalLedgerSha256", "originalLedgerSha256"),
            ("revalidatedStateSha256", "revalidatedStateSha256"),
        ):
            if str(approved.get(approved_key) or "") != str(entry.get(entry_key) or ""):
                raise ContentReleaseError(
                    f"{descriptor} recovery evidence does not match the revalidated record ({entry_key})",
                    code="RECOVERY_EVIDENCE_MISMATCH",
                )
        covered.add((ledger_root, descriptor))
    for ledger_root in sorted(ledger_roots):
        evidence = recovery.ledger_evidence(ledger_root)
        for recorded in evidence["entries"].values():
            if not isinstance(recorded, dict):
                continue
            status = str(recorded.get("status") or "")
            if status == release.FAILED_CLAIM_HELD or (
                status == release.FAILED and bool(recorded.get("writeAttempted"))
            ):
                raise ContentReleaseError(
                    "a prior content epoch may still hold a replay claim or an ambiguous write",
                    code="RECOVERY_CLAIM_HELD",
                )
        for unknown in evidence.get("unknownDescriptors") or []:
            if (ledger_root, str(unknown)) not in covered:
                raise ContentReleaseError(
                    f"{unknown} is UNKNOWN in {ledger_root} but is not covered by recovery evidence",
                    code="RECOVERY_EVIDENCE_INCOMPLETE",
                )
    return {"validated": len(supersedes), "ledgerRoots": sorted(ledger_roots)}


def preflight(canvas: live.Week9LiveCanvas, operations: list[release.Operation]) -> dict[str, Any]:
    """Read-only reconciliation of every executable operation."""
    checks: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for op in operations:
        target = op.target
        state = "PENDING"
        detail: dict[str, Any] = {}
        try:
            if op.scope == live.PAGE_BODY_UPDATE:
                page = canvas.get_page(op.courseId, str(target["pageId"]))
                body = str(page.get("body") or "")
                detail = {
                    "pageId": str(page.get("page_id") or target["pageId"]),
                    "slug": page.get("url"),
                    "title": page.get("title"),
                    "published": page.get("published"),
                    "frontPage": page.get("front_page"),
                    "lockedForUser": page.get("locked_for_user"),
                    "bodySha256": sha_text(body),
                }
                if str(page.get("url")) != str(target.get("slug")) or \
                        str(page.get("title")) != str(target.get("title")) or \
                        page.get("published") is not bool(target.get("published")):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_IDENTITY_MISMATCH"})
                    continue
                if sha_text(body) == op.payloadSha256 or live.semantic_page_match(body, op.payload):
                    state = release.ALREADY_SATISFIED
                else:
                    if bool(page.get("front_page")) is not bool(target.get("frontPage")):
                        conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_FRONT_PAGE_MISMATCH"})
                        continue
                    frozen_before = target.get("beforeSha256")
                    if frozen_before and sha_text(body) != str(frozen_before):
                        conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_BEFORE_STATE_CHANGED"})
                        continue
            elif op.scope == live.ASSIGNMENT_CREATE:
                matches = [a for a in canvas.list_assignments(op.courseId) if str(a.get("name")) == str(target["title"])]
                if len(matches) > 1:
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "ASSIGNMENT_AMBIGUOUS"})
                    continue
                if matches:
                    settings = target.get("settings") or {}
                    if live.Week9LiveCanvas._assignment_matches(
                        matches[0], settings, str(settings.get("description") or ""),
                    ):
                        state = release.ALREADY_SATISFIED
                    else:
                        conflicts.append({"descriptorId": op.descriptorId, "reason": "ASSIGNMENT_CONFLICT"})
                    detail = {"assignmentId": str(matches[0].get("id"))}
            elif op.scope == live.ANNOUNCEMENT_CREATE:
                matches = [a for a in canvas.list_announcements(op.courseId) if str(a.get("title")) == str(target["title"])]
                if len(matches) > 1:
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "ANNOUNCEMENT_AMBIGUOUS"})
                    continue
                if matches:
                    current = matches[0]
                    if (
                        (sha_text(str(current.get("message") or "")) == op.payloadSha256
                         or live.semantic_page_match(current.get("message"), op.payload))
                        and live._same_instant(current.get("delayed_post_at"), op.scheduleUtc)
                        and current.get("published") is bool(target.get("published"))
                    ):
                        state = release.ALREADY_SATISFIED
                    else:
                        conflicts.append({"descriptorId": op.descriptorId, "reason": "ANNOUNCEMENT_CONFLICT"})
                    detail = {"announcementId": str(current.get("id"))}
            elif op.scope == live.FRONT_PAGE_SELECTION:
                current = canvas.get_front_page(op.courseId)
                current_id = str(current.get("page_id") or current.get("id") or "")
                detail = {"currentFrontPageId": current_id}
                if current_id == str(target["pageId"]):
                    state = release.ALREADY_SATISFIED
                elif current_id != str(target.get("previousFrontPageId")):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "FRONT_PAGE_BEFORE_STATE_CHANGED"})
            else:
                conflicts.append({"descriptorId": op.descriptorId, "reason": "SCOPE_NOT_PREFLIGHTABLE"})
                continue
        except live.Week9LiveError as exc:
            conflicts.append({"descriptorId": op.descriptorId, "reason": exc.code})
            continue
        checks.append({"descriptorId": op.descriptorId, "scope": op.scope, "state": state, "detail": detail})
    return {
        "checks": checks,
        "conflicts": conflicts,
        "verdict": FAIL if conflicts else PASS,
    }


def backup_pages(canvas: live.Week9LiveCanvas, operations: list[release.Operation], out_dir: str | Path) -> dict[str, Any]:
    root = Path(out_dir) / "backups"
    root.mkdir(parents=True, exist_ok=True)
    index_path = root / "index.json"
    existing: dict[str, Any] = {"pages": {}, "frontPages": {}}
    if index_path.exists():
        try:
            loaded = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing["pages"] = dict(loaded.get("pages") or {})
                existing["frontPages"] = dict(loaded.get("frontPages") or {})
        except (OSError, json.JSONDecodeError):
            existing = {"pages": {}, "frontPages": {}}
    index: dict[str, Any] = {"pages": dict(existing["pages"]), "frontPages": dict(existing["frontPages"])}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    for op in operations:
        if op.scope == live.PAGE_BODY_UPDATE:
            page = canvas.get_page(op.courseId, str(op.target["pageId"]))
            body = str(page.get("body") or "")
            body_sha = sha_text(body)
            name = _safe_name(op.descriptorId)
            record = dict(index["pages"].get(op.descriptorId) or {})
            history = list(record.get("history") or [])
            if not record:
                history = []
            latest = str(record.get("latestBodySha256") or record.get("bodySha256") or "")
            if not record or latest != body_sha:
                candidate = root / f"page-{name}-{stamp}.html"
                counter = 1
                while candidate.exists():
                    counter += 1
                    candidate = root / f"page-{name}-{stamp}-{counter}.html"
                atomic_write_text(candidate, body)
                entry = {
                    "at": datetime.now(timezone.utc).isoformat(),
                    "bodySha256": body_sha,
                    "backupFile": candidate.name,
                }
                history.append(entry)
                if not record:
                    record = {
                        "courseId": op.courseId,
                        "pageId": str(page.get("page_id") or op.target["pageId"]),
                        "slug": page.get("url"),
                        "title": page.get("title"),
                        "published": page.get("published"),
                        "frontPage": page.get("front_page"),
                        "bodySha256": body_sha,
                        "backupFile": candidate.name,
                    }
            record["history"] = history
            record["latestBodySha256"] = body_sha
            index["pages"][op.descriptorId] = record
        elif op.scope == live.FRONT_PAGE_SELECTION:
            current = canvas.get_front_page(op.courseId)
            current_id = str(current.get("page_id") or current.get("id") or "")
            key = str(op.courseId)
            record = dict(index["frontPages"].get(key) or {})
            history = list(record.get("history") or [])
            if not record:
                record = {
                    "pageId": current_id,
                    "slug": current.get("url"),
                    "title": current.get("title"),
                }
            if not history or history[-1].get("pageId") != current_id:
                history.append({
                    "at": datetime.now(timezone.utc).isoformat(),
                    "pageId": current_id,
                    "slug": current.get("url"),
                    "title": current.get("title"),
                })
            record["history"] = history
            record["latestPageId"] = current_id
            index["frontPages"][key] = record
    atomic_write(index_path, index)
    return index


def run_content_release(
    *,
    canvas: live.Week9LiveCanvas,
    manifest_path: str | Path,
    artifact_identity: str,
    out_dir: str | Path,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    replay_authority_override: Any | None = None,
    clock: Callable[[], datetime] | None = None,
    execute: bool = False,
    allow_partial: bool = False,
) -> dict[str, Any]:
    """Preflight (and optionally execute) the frozen content manifest."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    clock = clock or (lambda: datetime.now(timezone.utc))
    manifest_file = Path(manifest_path)
    manifest = load_manifest(manifest_file)
    operations, plan = build_operations(manifest_file, manifest)
    recovery_validation = validate_recovery_evidence(canvas, manifest, operations)
    if execute and plan["blocked"] and not allow_partial:
        raise ContentReleaseError(
            "the frozen plan contains blocked operations; an explicit partial-release "
            "decision is required before any live content mutation",
            code="PARTIAL_RELEASE_BLOCKED",
        )
    report = preflight(canvas, operations)
    report.update({
        "fetchedAt": _utc_iso(clock()),
        "manifestPath": str(manifest_file),
        "manifestSha256": hashlib.sha256(manifest_file.read_bytes()).hexdigest(),
        "blocked": plan["blocked"],
        "frozenDescriptorCount": plan["frozenDescriptorCount"],
        "executableDescriptorCount": len(operations),
        "recoveryValidation": recovery_validation,
    })
    atomic_write(out / "content-preflight.json", report)
    if report["conflicts"]:
        report["verdict"] = FAIL
        return {"verdict": FAIL, "report": report, "packetPath": None}
    backups = backup_pages(canvas, operations, out)
    report["backups"] = backups
    if not execute:
        report["verdict"] = WARN if plan["blocked"] else PASS
        atomic_write(out / "content-preflight.json", report)
        return {"verdict": report["verdict"], "report": report, "packetPath": None}

    # Build the execution manifest from the canonical descriptor entries. The
    # frozen file may carry extra payload metadata, but the executor only trusts
    # the canonical fields and the signed release scope.
    execution_manifest = out / "content-execution-manifest.json"
    atomic_write(execution_manifest, {
        "week": "Q2W9",
        "stage": scope_module.CONTENT,
        "artifactIdentity": artifact_identity,
        "releaseEpoch": int(manifest.get("releaseEpoch") or 1),
        "recoveryEvidenceSha256": manifest.get("recoveryEvidenceSha256"),
        "supersedes": list(manifest.get("supersedes") or []),
        "descriptors": [release.Week9LiveRelease.manifest_entry(op) for op in operations],
    })
    manifest_sha = hashlib.sha256(execution_manifest.read_bytes()).hexdigest()
    recovery_token = recovery._seal_release_recovery(
        manifest_sha256=manifest_sha,
        release_epoch=int(manifest.get("releaseEpoch") or 1),
        stage=scope_module.CONTENT,
        supersedes=list(manifest.get("supersedes") or []),
        validated=int(recovery_validation.get("validated") or 0),
        ledger_roots=list(recovery_validation.get("ledgerRoots") or []),
    )
    grant = scope_module.authorize_release_scope(
        stage=scope_module.CONTENT,
        course_ids=sorted({op.courseId for op in operations}),
        allowed_scopes=scope_module.CONTENT_SCOPES,
        descriptor_ids=[op.descriptorId for op in operations],
        release_manifest_sha256=manifest_sha,
        artifact_identity=artifact_identity,
        now=clock(),
    )
    ledger = release.ReleaseLedger(
        out / "ledger-content",
        release_id="q2w9-content",
        manifest_sha256=manifest_sha,
        artifact_identity=artifact_identity,
    )
    executor = release.Week9LiveRelease(
        canvas=canvas,
        ledger=ledger,
        release_manifest_path=execution_manifest,
        artifact_identity=artifact_identity,
        allowed_scopes=scope_module.CONTENT_SCOPES,
        release_scope=grant,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
        replay_authority=replay_authority_override,
        clock=clock,
        recovery_validation=recovery_token,
    )
    receipts: list[dict[str, Any]] = []
    for op in operations:
        result = executor.execute(op)
        receipts.append({"descriptorId": op.descriptorId, **result})
    statuses = [str(item.get("status") or "") for item in receipts]
    if any(status not in (release.VERIFIED, release.ALREADY_SATISFIED) for status in statuses):
        verdict = FAIL
    elif plan["blocked"] or any(status == release.ALREADY_SATISFIED for status in statuses):
        verdict = WARN
    else:
        verdict = PASS
    packet = {
        "schemaVersion": 1,
        "stage": scope_module.CONTENT,
        "verdict": verdict,
        "completedAt": _utc_iso(clock()),
        "artifactIdentity": artifact_identity,
        "manifestPath": str(manifest_file),
        "manifestSha256": report["manifestSha256"],
        "executionManifestSha256": manifest_sha,
        "releaseScope": grant.as_record(),
        "authorizationMode": executor.authorization_mode,
        "backups": backups,
        "blocked": plan["blocked"],
        "receipts": receipts,
        "ledger": ledger.snapshot(),
        "mutationCount": sum(
            1 for item in receipts
            if item.get("status") == release.VERIFIED and not item.get("skipped")
        ),
        "alreadySatisfied": sum(
            1 for item in receipts
            if item.get("status") == release.ALREADY_SATISFIED
            or (item.get("status") == release.VERIFIED and item.get("skipped"))
        ),
    }
    atomic_write(out / "content-packet.json", packet)
    return {"verdict": verdict, "report": report, "packet": packet, "packetPath": str(out / "content-packet.json")}


def _cli(argv: list[str] | None = None) -> int:
    import argparse

    from scripts.newsletter_studio.publishing import week9_artifact

    parser = argparse.ArgumentParser(description="NS3-V.3 guarded Q2W9 Stage C content release")
    parser.add_argument("--manifest", required=True, help="frozen content manifest JSON")
    parser.add_argument("--out", required=True, help="local evidence directory")
    parser.add_argument("--stage", choices=("preflight", "content"), default="preflight")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument(
        "--allow-partial", action="store_true",
        help="explicitly allow executing the safe subset when a frozen operation is blocked",
    )
    args = parser.parse_args(argv)
    manifest = load_manifest(args.manifest)
    if args.stage == "preflight" or not args.execute:
        canvas = live.from_env_read_only()
        artifact = str(manifest.get("artifactIdentity") or "preflight-only")
        result = run_content_release(
            canvas=canvas, manifest_path=args.manifest, artifact_identity=artifact,
            out_dir=args.out, execute=False,
        )
        print(json.dumps({"stage": "preflight", **result}, indent=2))
        return 0 if result["verdict"] in (PASS, WARN) else 1
    activation = week9_artifact.assert_activated()
    artifact = str(activation.get("artifactIdentity") or "")
    if str(manifest.get("artifactIdentity") or artifact) != artifact:
        raise ContentReleaseError(
            "frozen content manifest is not bound to the certified artifact",
            code="ARTIFACT_IDENTITY_MISMATCH",
        )
    canvas = live.from_env(allowed_scopes=scope_module.CONTENT_SCOPES)
    result = run_content_release(
        canvas=canvas, manifest_path=args.manifest, artifact_identity=artifact,
        out_dir=args.out, execute=True, allow_partial=args.allow_partial,
    )
    print(json.dumps({
        "stage": "content",
        "verdict": result["verdict"],
        "packet": result.get("packetPath"),
        "mutationCount": (result.get("packet") or {}).get("mutationCount"),
        "alreadySatisfied": (result.get("packet") or {}).get("alreadySatisfied"),
        "blocked": (result.get("packet") or {}).get("blocked"),
    }, indent=2))
    return 0 if result["verdict"] in (PASS, WARN) else 1


def main(argv: list[str] | None = None) -> int:
    return _cli(argv)


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))
