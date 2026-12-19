"""Standalone special-page release for an existing Canvas Front Page body.

This module is the canonical command surface for updating the body of one
existing course Front Page without changing its Front Page designation. It does
not create a second Canvas writer: every mutation is delegated to the same
``Week9LiveRelease`` executor and ``Week9LiveCanvas`` transport used by the
weekly publisher, through the dedicated ``FRONT_PAGE_BODY_UPDATE`` scope.

Safety properties enforced here and in the trusted layers:

* One standalone plan binds exactly one course, page id, slug, title, published
  state, Front Page state, before-state SHA-256 and approved after-state SHA-256.
* One signed activation (stage ``front_page_body``) authorizes only the
  ``FRONT_PAGE_BODY_UPDATE`` scope and the exact descriptor allowlist.
* The plan carries one signed owner approval over the exact plan content and
  the current orchestrator fingerprint.
* The capability is short-lived and single-use through the same replay
  authority (prompt-free Keychain attribute channel in production).
* Before the write the page and the course Front Page endpoint are read
  independently; after the write both are read again and the Front Page
  identity, title, slug, published state, body hash and timestamp are verified.
* A moved Front Page is reported FAIL and is never automatically restored.

The CLI is read-only by default (``--preflight``); ``--execute`` performs the
one authorized body-only write; ``--verify`` is an independent read-only
readback; ``--approve`` is the owner plan-signing ceremony.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from scripts.newsletter_studio.publishing import (
    keychain_claims,
    legacy_paths,
    release_scope as scope_module,
    week9_artifact,
    week9_live_authority as authority,
    week9_live_release as release,
    week9_live_transport as live,
    weekly_plan,
)
from scripts.newsletter_studio.publishing.models import (
    REPO_ROOT,
    PublishingError,
    atomic_write,
    sha_text,
)
from scripts.newsletter_studio.publishing.weekly_runner import activation_file

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
ALREADY_SATISFIED = release.ALREADY_SATISFIED
PENDING = "PENDING"


class FrontPageReleaseError(PublishingError):
    def __init__(self, message: str, *, code: str = "FRONT_PAGE_RELEASE_ERROR") -> None:
        super().__init__(message, code=code, status=409)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _resolved(path: str | Path) -> Path:
    candidate = Path(path).expanduser()
    return candidate if candidate.is_absolute() else (REPO_ROOT / candidate)


def _payload_path(plan_path: Path, entry: dict[str, Any]) -> Path:
    raw = str(entry.get("payloadFile") or "")
    if not raw:
        raise FrontPageReleaseError("descriptor has no payloadFile", code="MANIFEST_INVALID")
    candidate = (plan_path.parent / raw).resolve()
    root = plan_path.parent.resolve()
    if root not in candidate.parents and candidate != root:
        raise FrontPageReleaseError("payload path escapes the plan directory", code="MANIFEST_INVALID")
    if not candidate.is_file():
        raise FrontPageReleaseError(f"payload file is missing: {raw}", code="PAYLOAD_MISSING")
    return candidate


def _read_text_exact(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def build_operations(plan: dict[str, Any], plan_path: str | Path) -> list[release.Operation]:
    """Build the single executable operation from a validated standalone plan."""
    path = Path(plan_path)
    descriptors = plan.get("descriptors")
    if not isinstance(descriptors, list) or len(descriptors) != 1:
        raise FrontPageReleaseError(
            "standalone page release requires exactly one descriptor",
            code="MANIFEST_INVALID",
        )
    entry = descriptors[0]
    if not isinstance(entry, dict):
        raise FrontPageReleaseError("descriptor is malformed", code="MANIFEST_INVALID")
    scope = str(entry.get("scope") or "")
    if scope != live.FRONT_PAGE_BODY_UPDATE:
        raise FrontPageReleaseError(
            f"scope {scope} is not FRONT_PAGE_BODY_UPDATE",
            code="SCOPE_NOT_ALLOWED",
        )
    target = dict(entry.get("target") or {})
    payload = _read_text_exact(_payload_path(path, entry))
    digest = sha_text(payload)
    if digest != str(entry.get("payloadSha256") or ""):
        raise FrontPageReleaseError(
            f"{entry.get('descriptorId')} payload does not match the frozen hash",
            code="PAYLOAD_MISMATCH",
        )
    if digest != str(target.get("afterSha256") or ""):
        raise FrontPageReleaseError(
            f"{entry.get('descriptorId')} payload does not match the approved after-state",
            code="PAYLOAD_MISMATCH",
        )
    try:
        course_id = int(entry.get("courseId"))
    except (TypeError, ValueError) as exc:
        raise FrontPageReleaseError("descriptor course is invalid", code="MANIFEST_INVALID") from exc
    if course_id not in scope_module.FRONT_PAGE_BODY_COURSES:
        raise FrontPageReleaseError(f"course {course_id} is not approved for content", code="COURSE_NOT_ALLOWED")
    return [release.Operation(
        descriptorId=str(entry.get("descriptorId")),
        scope=scope,
        courseId=course_id,
        target=target,
        payload=payload,
        payloadSha256=digest,
        scheduleUtc=None,
        requires=tuple(entry.get("requires") or ()),
    )]


def _page_snapshot(page: dict[str, Any]) -> dict[str, Any]:
    body = str(page.get("body") or "")
    return {
        "pageId": str(page.get("page_id") or page.get("id") or ""),
        "slug": page.get("url"),
        "title": page.get("title"),
        "published": page.get("published"),
        "frontPage": page.get("front_page"),
        "lockedForUser": page.get("locked_for_user"),
        "updatedAt": page.get("updated_at"),
        "bodySha256": sha_text(body),
    }


def assess_front_page_state(
    canvas: live.Week9LiveCanvas,
    op: release.Operation,
) -> dict[str, Any]:
    """Read-only independent check of the exact page and Front Page endpoint."""
    target = op.target
    errors: list[str] = []
    page: dict[str, Any] = {}
    front: dict[str, Any] = {}
    try:
        page = canvas.get_page(op.courseId, str(target["pageId"]))
    except live.Week9LiveError as exc:
        errors.append(f"PAGE_GET_FAILED:{exc.code}")
    try:
        front = canvas.get_front_page(op.courseId)
    except live.Week9LiveError as exc:
        errors.append(f"FRONT_PAGE_GET_FAILED:{exc.code}")
    page_id = str(page.get("page_id") or page.get("id") or "")
    front_id = str(front.get("page_id") or front.get("id") or "")
    body = str(page.get("body") or "")
    body_sha = sha_text(body)
    identity_matches = bool(page) and all([
        page_id == str(target["pageId"]),
        str(page.get("url") or "") == str(target["slug"]),
        str(page.get("title") or "") == str(target["title"]),
        page.get("published") is bool(target.get("published")),
        page.get("front_page") is bool(target.get("frontPage")),
    ])
    front_matches = bool(front) and all([
        front_id == str(target["pageId"]),
        str(front.get("url") or "") == str(target["slug"]),
        str(front.get("title") or "") == str(target["title"]),
        front.get("published") is bool(target.get("published")),
    ])
    locked = page.get("locked_for_user") is True
    if page and not identity_matches:
        errors.append("PAGE_IDENTITY_MISMATCH")
    if page_id and page_id != str(target["pageId"]):
        errors.append("PAGE_ID_MISMATCH")
    if page and page.get("published") is not True:
        errors.append("PAGE_NOT_PUBLISHED")
    if page and page.get("front_page") is not True:
        errors.append("PAGE_NOT_FRONT_PAGE")
    if page and page.get("locked_for_user") is True:
        errors.append("PAGE_LOCKED")
    if front and not front_matches:
        errors.append("FRONT_PAGE_IDENTITY_MISMATCH")
    if front and front_id != str(target["pageId"]):
        errors.append("FRONT_PAGE_MISMATCH")
    exact_after = body_sha == str(target["afterSha256"])
    semantic_after = bool(page) and live.semantic_page_match(body, op.payload)
    matches_after = exact_after or semantic_after
    matches_before = bool(page) and body_sha == str(target["beforeSha256"])
    if page and not matches_before and not matches_after:
        errors.append("PAGE_BODY_CONFLICT")
    if matches_after and not locked and identity_matches and front_matches:
        state = ALREADY_SATISFIED
    elif matches_before and not locked and identity_matches and front_matches:
        state = PENDING
    else:
        state = "CONFLICT"
    # Recompute conflicts from actual state (not just collected codes).
    conflicts: list[dict[str, Any]] = []
    if page and not identity_matches:
        conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_IDENTITY_MISMATCH"})
    elif page and locked:
        conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_LOCKED"})
    elif page and matches_before and not front_matches:
        conflicts.append({"descriptorId": op.descriptorId, "reason": "FRONT_PAGE_BEFORE_STATE_CHANGED"})
    elif page and not matches_before and not matches_after:
        conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_BEFORE_STATE_CHANGED"})
    elif not page or not front:
        conflicts.append({"descriptorId": op.descriptorId, "reason": errors[0] if errors else "PAGE_STATE_UNAVAILABLE"})
    elif state == "CONFLICT":
        conflicts.append({"descriptorId": op.descriptorId, "reason": errors[0] if errors else "FRONT_PAGE_STATE_CONFLICT"})
    return {
        "state": state,
        "identityMatches": identity_matches,
        "frontPageMatchesTarget": front_matches,
        "frontPageId": front_id or None,
        "page": _page_snapshot(page) if page else None,
        "frontPage": {
            "pageId": front_id or None,
            "slug": front.get("url"),
            "title": front.get("title"),
            "published": front.get("published"),
        } if front else None,
        "bodySha256": body_sha if page else None,
        "approvedBeforeSha256": str(target["beforeSha256"]),
        "approvedAfterSha256": str(target["afterSha256"]),
        "bodyMatchesBefore": matches_before,
        "bodyMatchesAfterExact": exact_after,
        "bodyMatchesAfterSemantic": semantic_after,
        "bodyMatchesAfter": matches_after,
        "errors": errors,
        "conflicts": conflicts,
    }


def preflight(
    canvas: live.Week9LiveCanvas,
    op: release.Operation,
    *,
    now: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Read-only preflight of the standalone Front Page release."""
    clock = now or _utc_now
    state = assess_front_page_state(canvas, op)
    return {
        "schemaVersion": 1,
        "scope": op.scope,
        "descriptorId": op.descriptorId,
        "courseId": op.courseId,
        "target": dict(op.target),
        "checks": [{
            "descriptorId": op.descriptorId,
            "scope": op.scope,
            "state": state["state"],
            "detail": {
                "pageId": (state.get("page") or {}).get("pageId"),
                "slug": (state.get("page") or {}).get("slug"),
                "title": (state.get("page") or {}).get("title"),
                "published": (state.get("page") or {}).get("published"),
                "frontPage": (state.get("page") or {}).get("frontPage"),
                "lockedForUser": (state.get("page") or {}).get("lockedForUser"),
                "updatedAt": (state.get("page") or {}).get("updatedAt"),
                "bodySha256": state.get("bodySha256"),
                "frontPageEndpointId": state.get("frontPageId"),
            },
        }],
        "identity": state,
        "conflicts": state["conflicts"],
        "verdict": FAIL if state["conflicts"] else PASS,
        "fetchedAt": clock().isoformat(),
    }


def backup_page(
    out_dir: str | Path,
    op: release.Operation,
    canvas: live.Week9LiveCanvas,
) -> dict[str, Any]:
    """Persist an immutable full-page backup before the write."""
    target = op.target
    page = canvas.get_page(op.courseId, str(target["pageId"]))
    front = canvas.get_front_page(op.courseId)
    page_id = str(page.get("page_id") or page.get("id") or "")
    front_id = str(front.get("page_id") or front.get("id") or "")
    if (
        page_id != str(target["pageId"])
        or front_id != str(target["pageId"])
        or str(page.get("url") or "") != str(target["slug"])
        or str(page.get("title") or "") != str(target["title"])
        or page.get("published") is not bool(target.get("published"))
        or page.get("front_page") is not bool(target.get("frontPage"))
        or str(front.get("url") or "") != str(target["slug"])
        or str(front.get("title") or "") != str(target["title"])
        or front.get("published") is not bool(target.get("published"))
    ):
        raise FrontPageReleaseError(
            "Front Page identity/state changed before backup",
            code="FRONT_PAGE_BEFORE_STATE_MISMATCH",
        )
    if page.get("locked_for_user") is True:
        raise FrontPageReleaseError("front page is locked for editing", code="PAGE_LOCKED")
    body = str(page.get("body") or "")
    body_sha = sha_text(body)
    if body_sha != str(target.get("beforeSha256")):
        raise FrontPageReleaseError(
            "live before-state changed before backup",
            code="BEFORE_STATE_CHANGED",
        )
    root = Path(out_dir) / "backups"
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in op.descriptorId)
    page_path = root / f"page-{safe}-{stamp}.json"
    body_path = root / f"page-{safe}-{stamp}.html"
    if page_path.exists() or body_path.exists():
        raise FrontPageReleaseError("backup path collision", code="BACKUP_FAILED")
    atomic_write(page_path, page)
    atomic_write(body_path, body)
    try:
        os.chmod(page_path, 0o600)
        os.chmod(body_path, 0o600)
    except OSError:
        pass
    recorded = json.loads(page_path.read_text(encoding="utf-8"))
    if sha_text(str(recorded.get("body") or "")) != body_sha:
        raise FrontPageReleaseError("backup verification failed", code="BACKUP_FAILED")
    return {
        "path": str(page_path),
        "bodyPath": str(body_path),
        "bodySha256": body_sha,
        "page": _page_snapshot(page),
        "frontPageId": front_id,
        "frontPage": {
            "pageId": front_id,
            "slug": front.get("url"),
            "title": front.get("title"),
            "published": front.get("published"),
        },
    }


def _execution_document(
    plan: dict[str, Any],
    op: release.Operation,
    artifact_identity: str,
) -> dict[str, Any]:
    return {
        "week": plan["week"],
        "stage": scope_module.FRONT_PAGE_BODY,
        "artifactIdentity": artifact_identity,
        "releaseEpoch": 1,
        "recoveryEvidenceSha256": None,
        "supersedes": [],
        "descriptors": [release.Week9LiveRelease.manifest_entry(op)],
    }


def _serialize(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_execution_manifest(path: Path, raw: bytes) -> Path:
    if path.exists():
        if path.read_bytes() != raw:
            raise FrontPageReleaseError(
                "this release directory already has a different execution manifest",
                code="EPOCH_FROZEN_MANIFEST_CONFLICT",
            )
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if path.read_bytes() != raw:
            raise FrontPageReleaseError(
                "execution manifest was created concurrently with different content",
                code="EPOCH_FROZEN_MANIFEST_CONFLICT",
            )
        return path
    try:
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise FrontPageReleaseError("short execution manifest write", code="EXECUTION_MANIFEST_CORRUPT")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    return path


def _assert_activation_path(plan: dict[str, Any], activation_path: str | Path) -> Path:
    approved = _resolved(str(plan.get("activationPath") or "")).resolve()
    supplied = Path(activation_path).expanduser()
    candidates = []
    if supplied.is_absolute():
        candidates.append(supplied.resolve())
    else:
        candidates.append((Path.cwd() / supplied).resolve())
        candidates.append(_resolved(str(supplied)).resolve())
    if approved not in candidates:
        raise FrontPageReleaseError(
            "activation path does not match the signed plan activationPath",
            code="ACTIVATION_PATH_MISMATCH",
        )
    return approved


def _reconcile_after_error(
    canvas: live.Week9LiveCanvas,
    op: release.Operation,
) -> dict[str, Any]:
    """Read-only reconciliation after an ambiguous or failed write; never retries."""
    try:
        observed = assess_front_page_state(canvas, op)
    except Exception as exc:  # noqa: BLE001
        return {"decision": "UNAVAILABLE", "error": f"{getattr(exc, 'code', type(exc).__name__)}: {exc}"}
    if observed["state"] == ALREADY_SATISFIED and observed["frontPageMatchesTarget"]:
        decision = "VERIFIED_AFTER_READBACK"
    elif observed.get("bodyMatchesBefore") and observed["identityMatches"] and observed["frontPageMatchesTarget"]:
        decision = "NOT_APPLIED"
    elif observed.get("bodyMatchesAfter") and not observed["frontPageMatchesTarget"]:
        decision = "FAILED_FRONT_PAGE_CHANGED"
    else:
        decision = "MISMATCH_OR_UNKNOWN"
    return {"decision": decision, "observed": observed}


def run_release(
    *,
    plan_path: str | Path,
    activation_path: str | Path,
    out_dir: str | Path,
    canvas: live.Week9LiveCanvas | None = None,
    execute: bool = False,
    verify_only: bool = False,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    replay_authority_override: Any | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Preflight, execute, or independently verify one standalone page release."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    clock_fn = clock or _utc_now
    resolved_plan = Path(plan_path)
    plan, resolved_plan = weekly_plan.load_standalone_plan(
        resolved_plan, require_approved=True, public_key_path=public_key_path,
    )
    approved_activation = _assert_activation_path(plan, activation_path)
    with activation_file(approved_activation):
        activation = week9_artifact.assert_activated()
        stage = str(week9_artifact.activation_scope(activation)["stage"])
        if stage != scope_module.FRONT_PAGE_BODY:
            raise FrontPageReleaseError(
                f"selected activation certifies stage {stage}, not {scope_module.FRONT_PAGE_BODY}",
                code="ACTIVATION_STAGE_MISMATCH",
            )
        artifact_identity = str(activation.get("artifactIdentity") or "")
        operations = build_operations(plan, resolved_plan)
        if len(operations) != 1:
            raise FrontPageReleaseError(
                "standalone page release requires exactly one operation",
                code="MANIFEST_INVALID",
            )
        op = operations[0]
        if int(plan["target"]["courseId"]) != op.courseId:
            raise FrontPageReleaseError("plan and descriptor course binding mismatch", code="MANIFEST_INVALID")
        if canvas is None:
            canvas = live.from_env(allowed_scopes=scope_module.STAGE_SCOPES[stage]) if execute else live.from_env_read_only()
        report = preflight(canvas, op, now=clock_fn)
        atomic_write(out / "front-page-preflight.json", report)
        base_result: dict[str, Any] = {
            "verdict": report["verdict"],
            "report": report,
            "packet": None,
            "packetPath": None,
        }
        if verify_only:
            verified = report["verdict"] == PASS and report["identity"]["state"] == ALREADY_SATISFIED
            verification = {
                "verdict": PASS if verified else FAIL,
                "state": report["identity"]["state"],
                "frontPageId": report["identity"].get("frontPageId"),
                "page": report["identity"].get("page"),
                "frontPage": report["identity"].get("frontPage"),
                "bodyMatchesAfterExact": report["identity"].get("bodyMatchesAfterExact"),
                "bodyMatchesAfterSemantic": report["identity"].get("bodyMatchesAfterSemantic"),
                "checkedAt": clock_fn().isoformat(),
            }
            atomic_write(out / "front-page-verification.json", verification)
            return {**base_result, "verdict": verification["verdict"], "verification": verification}
        if report["conflicts"] or report["verdict"] != PASS:
            return base_result
        state = report["identity"]["state"]
        if not execute:
            return base_result
        if state == ALREADY_SATISFIED:
            packet = {
                "schemaVersion": 1,
                "planType": weekly_plan.STANDALONE_PLAN_TYPE,
                "week": plan["week"],
                "stage": stage,
                "scope": op.scope,
                "verdict": WARN,
                "status": ALREADY_SATISFIED,
                "completedAt": clock_fn().isoformat(),
                "artifactIdentity": artifact_identity,
                "activationPath": str(approved_activation),
                "activationIdentity": activation.get("artifactIdentity"),
                "planPath": str(resolved_plan),
                "planSha256": weekly_plan.plan_fingerprint(plan),
                "target": dict(op.target),
                "descriptorId": op.descriptorId,
                "receipts": [],
                "mutationCount": 0,
                "alreadySatisfied": 1,
                "postWriteVerification": verification_record(report),
            }
            atomic_write(out / "front-page-packet.json", packet)
            return {**base_result, "verdict": WARN, "packet": packet, "packetPath": str(out / "front-page-packet.json")}
        document = _execution_document(plan, op, artifact_identity)
        raw = _serialize(document)
        manifest_path = out / "execution-manifest.json"
        manifest_sha = hashlib.sha256(raw).hexdigest()
        grant = scope_module.authorize_release_scope(
            stage=scope_module.FRONT_PAGE_BODY,
            course_ids=[op.courseId],
            allowed_scopes=scope_module.STAGE_SCOPES[scope_module.FRONT_PAGE_BODY],
            descriptor_ids=[op.descriptorId],
            release_manifest_sha256=manifest_sha,
            artifact_identity=artifact_identity,
            now=clock_fn(),
        )
        _write_execution_manifest(manifest_path, raw)
        backup = backup_page(out, op, canvas)
        authority_obj = replay_authority_override or keychain_claims.default_authority()
        legacy_paths.assert_canonical_authority(authority_obj)
        if replay_authority_override is None:
            if getattr(authority_obj, "kind", "") != "macos-keychain-attribute":
                raise FrontPageReleaseError(
                    "a live release requires the prompt-free macOS Keychain claim authority",
                    code="REPLAY_AUTHORITY_REQUIRED",
                )
            status = authority_obj.status()
            if not status.get("available"):
                raise FrontPageReleaseError(
                    "the macOS Keychain replay authority is unavailable",
                    code="REPLAY_AUTHORITY_UNAVAILABLE",
                )
        ledger = release.ReleaseLedger(
            out / "ledger",
            release_id=f"{str(plan['week']).lower()}-front-page-body",
            manifest_sha256=manifest_sha,
            artifact_identity=artifact_identity,
        )
        executor = release.Week9LiveRelease(
            canvas=canvas,
            ledger=ledger,
            release_manifest_path=manifest_path,
            artifact_identity=artifact_identity,
            allowed_scopes=scope_module.STAGE_SCOPES[scope_module.FRONT_PAGE_BODY],
            release_scope=grant,
            private_key_path=private_key_path,
            public_key_path=public_key_path,
            replay_authority=authority_obj,
            clock=clock_fn,
        )
        receipts: list[dict[str, Any]] = []
        reconciliation: dict[str, Any] | None = None
        error_code = None
        error_message = None
        try:
            result = executor.execute(op)
            receipts.append({"descriptorId": op.descriptorId, **result})
        except Exception as exc:  # noqa: BLE001
            error_code = getattr(exc, "code", type(exc).__name__)
            error_message = str(exc)
            reconciliation = _reconcile_after_error(canvas, op)
        ledger_snapshot = ledger.snapshot()
        ledger_entry = ledger_snapshot.get(op.descriptorId) or {}
        write_attempted = bool(ledger_entry.get("writeAttempted"))
        post_report = preflight(canvas, op, now=clock_fn)
        post_verification = verification_record(post_report)
        if error_code is not None:
            observed = (reconciliation or {}).get("observed") or {}
            if error_code == "ALREADY_SATISFIED":
                status = ALREADY_SATISFIED
                verdict = WARN
                mutations = 0
            elif (
                reconciliation
                and reconciliation.get("decision") == "VERIFIED_AFTER_READBACK"
                and write_attempted
            ):
                status = "RECONCILED_VERIFIED"
                verdict = PASS
                mutations = 1
            else:
                status = "FAILED"
                verdict = FAIL
                if observed.get("bodyMatchesAfter"):
                    mutations = 1
                elif write_attempted and not observed.get("bodyMatchesBefore"):
                    mutations = 1
                else:
                    mutations = 0
            packet = {
                "schemaVersion": 1,
                "planType": weekly_plan.STANDALONE_PLAN_TYPE,
                "week": plan["week"],
                "stage": stage,
                "scope": op.scope,
                "verdict": verdict,
                "status": status,
                "completedAt": clock_fn().isoformat(),
                "artifactIdentity": artifact_identity,
                "activationPath": str(approved_activation),
                "activationIdentity": activation.get("artifactIdentity"),
                "planPath": str(resolved_plan),
                "planSha256": weekly_plan.plan_fingerprint(plan),
                "executionManifestSha256": manifest_sha,
                "releaseScope": grant.as_record(),
                "authorizationMode": executor.authorization_mode,
                "target": dict(op.target),
                "descriptorId": op.descriptorId,
                "beforeStateSha256": op.target.get("beforeSha256"),
                "approvedAfterSha256": op.target.get("afterSha256"),
                "backup": backup,
                "receipts": receipts,
                "ledger": ledger_snapshot,
                "postWriteVerification": post_verification,
                "reconciliation": reconciliation,
                "errors": [f"{error_code}: {error_message}"],
                "writeAttempted": write_attempted,
                "mutationCount": mutations,
                "alreadySatisfied": 0,
                "claimAuthority": authority_obj.status() if hasattr(authority_obj, "status") else {},
                "claimAuthorityKind": getattr(authority_obj, "kind", "unknown"),
            }
            atomic_write(out / "front-page-packet.json", packet)
            return {**base_result, "verdict": verdict, "packet": packet, "packetPath": str(out / "front-page-packet.json")}
        verified = post_report["verdict"] == PASS and post_report["identity"]["state"] == ALREADY_SATISFIED
        skipped = any(item.get("skipped") for item in receipts)
        if not verified:
            verdict = FAIL
            status = "READBACK_MISMATCH"
        elif skipped:
            verdict = WARN
            status = "ALREADY_VERIFIED"
        else:
            verdict = PASS
            status = "VERIFIED"
        mutations = sum(
            1 for item in receipts
            if item.get("status") == release.VERIFIED and not item.get("skipped")
        )
        packet = {
            "schemaVersion": 1,
            "planType": weekly_plan.STANDALONE_PLAN_TYPE,
            "week": plan["week"],
            "stage": stage,
            "scope": op.scope,
            "verdict": verdict,
            "status": status,
            "completedAt": clock_fn().isoformat(),
            "artifactIdentity": artifact_identity,
            "activationPath": str(approved_activation),
            "activationIdentity": activation.get("artifactIdentity"),
            "planPath": str(resolved_plan),
            "planSha256": weekly_plan.plan_fingerprint(plan),
            "executionManifestSha256": manifest_sha,
            "releaseScope": grant.as_record(),
            "authorizationMode": executor.authorization_mode,
            "target": dict(op.target),
            "descriptorId": op.descriptorId,
            "beforeStateSha256": op.target.get("beforeSha256"),
            "approvedAfterSha256": op.target.get("afterSha256"),
            "backup": backup,
            "receipts": receipts,
            "ledger": ledger_snapshot,
            "postWriteVerification": post_verification,
            "reconciliation": reconciliation,
            "errors": [],
            "writeAttempted": bool(mutations),
            "mutationCount": mutations,
            "alreadySatisfied": sum(1 for item in receipts if item.get("status") == ALREADY_SATISFIED),
            "claimAuthority": authority_obj.status() if hasattr(authority_obj, "status") else {},
            "claimAuthorityKind": getattr(authority_obj, "kind", "unknown"),
        }
        atomic_write(out / "front-page-packet.json", packet)
        return {**base_result, "verdict": verdict, "packet": packet, "packetPath": str(out / "front-page-packet.json")}


def verification_record(report: dict[str, Any]) -> dict[str, Any]:
    identity = report.get("identity") or {}
    return {
        "verdict": PASS if report.get("verdict") == PASS and identity.get("state") == ALREADY_SATISFIED else FAIL,
        "state": identity.get("state"),
        "page": identity.get("page"),
        "frontPage": identity.get("frontPage"),
        "frontPageId": identity.get("frontPageId"),
        "bodyMatchesAfterExact": identity.get("bodyMatchesAfterExact"),
        "bodyMatchesAfterSemantic": identity.get("bodyMatchesAfterSemantic"),
        "conflicts": report.get("conflicts") or [],
        "fetchedAt": report.get("fetchedAt"),
    }


def _render_summary(payload: dict[str, Any]) -> str:
    packet = payload.get("packet") or {}
    report = payload.get("report") or {}
    lines = [
        f"Verdict: {payload.get('verdict')}",
    ]
    if packet:
        lines.extend([
            f"Status: {packet.get('status')}",
            f"Page ID: {(packet.get('target') or {}).get('pageId')}",
            f"Title: {(packet.get('target') or {}).get('title')}",
            f"Slug: {(packet.get('target') or {}).get('slug')}",
            f"Mutations: {packet.get('mutationCount')}",
            f"Activation: {packet.get('activationPath')}",
            f"Plan: {packet.get('planPath')}",
        ])
    if report:
        lines.append(f"Preflight: {report.get('verdict')}")
    return "\n".join(lines)


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="front_page_release",
        description="Standalone special-page Front Page body publisher (read-only by default).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="read-only preflight (default)")
    mode.add_argument("--execute", action="store_true", help="execute the one authorized body-only update")
    mode.add_argument("--verify", action="store_true", help="independent read-only live verification")
    mode.add_argument("--approve", action="store_true", help="owner ceremony: sign the exact plan content")
    parser.add_argument("--plan", required=True, help="standalone page plan JSON")
    parser.add_argument("--activation", help="signed page-specific activation record")
    parser.add_argument("--out", help="local evidence directory for this release")
    parser.add_argument("--private-key", help="owner signing key path (tests/owner ceremony)")
    parser.add_argument("--public-key", help="pinned public key path (tests)")
    parser.add_argument("--approved-by", help="with --approve: approver name")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)
    if not args.approve and (not args.activation or not args.out):
        parser.error("--activation and --out are required unless --approve is used")
    try:
        if args.approve:
            plan, resolved = weekly_plan.load_standalone_plan(args.plan, for_approval=True)
            approval = weekly_plan.sign_approval(
                plan,
                approved_by=args.approved_by or os.environ.get("USER") or "owner",
                approved_at=_utc_now().isoformat(),
                private_key_path=args.private_key,
                public_key_path=args.public_key,
            )
            plan["status"] = weekly_plan.STATUS_APPROVED
            plan["ownerApproval"] = approval
            reasons = weekly_plan.validate_standalone_plan(
                plan, require_approved=True, public_key_path=args.public_key,
            )
            if reasons:
                raise weekly_plan.WeekPlanError("; ".join(reasons), code="WEEK_PLAN_INVALID")
            atomic_write(resolved, plan)
            payload = {
                "week": plan.get("week"),
                "planPath": str(resolved),
                "status": plan["status"],
                "planSha256": approval["planSha256"],
                "keyId": approval["keyId"],
            }
            print(json.dumps(payload, indent=2, sort_keys=True) if args.json else "\n".join(
                f"{key}: {value}" for key, value in payload.items()
            ))
            return 0
        result = run_release(
            plan_path=args.plan,
            activation_path=args.activation,
            out_dir=args.out,
            execute=bool(args.execute),
            verify_only=bool(args.verify),
            private_key_path=args.private_key,
            public_key_path=args.public_key,
        )
        print(json.dumps(result, indent=2, default=str) if args.json else _render_summary(result))
        return 0 if result["verdict"] in (PASS, WARN) else 1
    except PublishingError as exc:
        print(f"FAIL: {exc} [{exc.code}]")
        return 2


def main(argv: list[str] | None = None) -> int:
    return _cli(argv)


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))
