"""Single-write production release executor for PAGE_BODY_UPDATE (NS3-K).

The executor enforces the signed owner capability, exact target/before-state,
backup-before-write, one write, readback, and audit. It never changes the front
page, published state, title, slug, announcements, assignments, or another
course.

The real live writer is unavailable in this build. Tests exercise the executor
with a fake writer; the trusted live writer constructor is gated by
``BUILD_SUPPORTS_LIVE_WRITES`` and refuses fake clients.
"""
from __future__ import annotations

import json
import os
import re
import stat
import uuid
import weakref
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio import integrity
from scripts.newsletter_studio.publishing import approvals, audit, models, release_authority, scopes
from scripts.newsletter_studio.publishing.models import PUBLISH_ROOT, PublishingError, _now, atomic_write, durable_exclusive_write, load_candidate, sha_text
from scripts.newsletter_studio.publishing import keychain_claims
from scripts.newsletter_studio.publishing import replay_authority as replay_authority_module
from scripts.newsletter_studio.publishing import transport as transport_boundary
from scripts.newsletter_studio.publishing import write_capability
from scripts.newsletter_studio.publishing.transport import LiveTransportUnavailable, OperationNotAuthorized

PRODUCTION_ROOT = PUBLISH_ROOT / "production-releases"
LIVE_STATUS = "LIVE_PUBLISHED_VERIFIED"
PARTIAL_STATUS = "PARTIAL_UNKNOWN"
FAILED_STATUS = "FAILED"


class ProductionReleaseError(PublishingError):
    def __init__(self, message: str, *, code: str = "PRODUCTION_RELEASE_BLOCKED") -> None:
        super().__init__(message, code=code, status=409)


class WriteNotSent(ProductionReleaseError):
    """Raised by a writer that can prove no request reached Canvas."""

    def __init__(self, message: str = "write was not transmitted") -> None:
        super().__init__(message, code="WRITE_NOT_SENT")


class BeforeStateChanged(ProductionReleaseError):
    """Raised when the page changed between verification and transmission."""

    def __init__(self, message: str = "page changed before transmission") -> None:
        super().__init__(message, code="BEFORE_STATE_CHANGED")


def _canvas_page_ref(page_id: str) -> str:
    """Return the Canvas-safe page reference for a GET/PUT path segment.

    Canvas treats a bare segment as a page slug. Numeric Canvas page ids must
    use the explicit ``page_id:<id>`` form (the same convention as
    ``LiveDeployClient.set_front_page``), otherwise the request can resolve to
    a different page whose slug happens to be that number.
    """
    value = str(page_id)
    return f"page_id:{value}" if value.isdigit() else value


_LIVE_WRITER_TOKEN = object()
_TRUSTED_LIVE_WRITERS: "weakref.WeakSet[TrustedLivePageBodyWriter]" = weakref.WeakSet()


class TrustedLivePageBodyWriter:
    """The only real writer intended for a future activated release.

    Construction fails in this build and requires a private module token plus
    the exact canonical ``LiveDeployClient`` type. The class intentionally has no
    front-page, announcement, page-create, page-delete, assignment, or rollback
    methods. Use :func:`build_trusted_live_writer` in a future activation build.
    """

    transport = "live"

    def __init__(self, client: Any, *, _token: Any = None) -> None:
        if not transport_boundary.BUILD_SUPPORTS_LIVE_WRITES:
            raise LiveTransportUnavailable(
                "Live page-body transport is not activated in this build. No write was attempted.",
                code="LIVE_WRITES_DISABLED",
            )
        if _token is not _LIVE_WRITER_TOKEN:
            raise OperationNotAuthorized("trusted live writer requires the module construction token")
        # A self-declared transport string is not proof. Require the exact
        # canonical live adapter type (not a subclass) so an injected fake cannot
        # become the live writer in a future activated build.
        from scripts.canvas_llm_deploy.client import LiveDeployClient

        if type(client) is not LiveDeployClient or getattr(client, "transport", "") != "live":
            raise OperationNotAuthorized("trusted live writer requires the canonical LiveDeployClient")
        self._client = client
        _TRUSTED_LIVE_WRITERS.add(self)

    def get_page(self, course_id: int, page_id: str) -> dict[str, Any]:
        # The GET is scoped by course on the Canvas API. Do not invent a
        # course_id field that Canvas did not return; the executor treats a
        # missing field as "scoped by request" and records that it was absent.
        return dict(self._client.get_page(int(course_id), _canvas_page_ref(page_id)))

    def update_page_body(
        self,
        course_id: int,
        page_id: str,
        body: str,
        *,
        expected_before_sha256: str | None = None,
        expected_published: bool | None = None,
        expected_front_page: bool | None = None,
    ) -> dict[str, Any]:
        # Re-read immediately before consuming the capability so a page change
        # in the window between verification and write aborts without consuming
        # the one-use grant. An aborted write must not unlock the client PUT.
        if expected_published is None:
            # Never guess. A live body write must preserve a verified state.
            raise BeforeStateChanged("published expectation is required for a live write")
        current = self.get_page(course_id, page_id)
        if not expected_before_sha256 or sha_text(current.get("body") or "") != expected_before_sha256:
            raise BeforeStateChanged("page body changed before transmission")
        if bool(current.get("published")) is not bool(expected_published):
            raise BeforeStateChanged("published state changed before transmission")
        if expected_front_page is not None and bool(current.get("front_page")) is not bool(expected_front_page):
            raise BeforeStateChanged("front-page state changed before transmission")
        write_capability.require_writer(
            course_id=int(course_id),
            page_id=str(page_id),
            before_state_sha256=expected_before_sha256,
            expected_published=expected_published,
            expected_front_page=expected_front_page,
        )
        # Body only. Preserve the verified published state explicitly; never send
        # front_page, title, slug, or any other field.
        return self._client.update_page(
            int(course_id), _canvas_page_ref(page_id), body=body, published=bool(expected_published),
        )


def build_trusted_live_writer(client: Any) -> TrustedLivePageBodyWriter:
    """Construct the writer through the module-private token."""
    return TrustedLivePageBodyWriter(client, _token=_LIVE_WRITER_TOKEN)


def is_trusted_live_writer(writer: Any) -> bool:
    """True only for the exact gated class in an activated build.

    A duck-typed object, a subclass, or an ``object.__new__`` instance is not
    trusted even if it declares ``transport = "live"``.
    """
    return (
        type(writer) is TrustedLivePageBodyWriter
        and writer in _TRUSTED_LIVE_WRITERS
        and bool(transport_boundary.BUILD_SUPPORTS_LIVE_WRITES)
    )


def _safe_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "")).strip("._")
    if not cleaned:
        raise ProductionReleaseError("invalid release path component", code="BAD_PATH_COMPONENT")
    return cleaned


def _production_root(override: str | Path | None = None) -> Path:
    return Path(override).expanduser() if override else PRODUCTION_ROOT


def _lock_path(root: Path, authorization_id: str) -> Path:
    return root / "locks" / f"{authorization_id}.lock"


def _acquire_lock(root: Path, authorization_id: str) -> Path:
    path = _lock_path(root, authorization_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {"startedAt": _now()})
    except FileExistsError as exc:
        raise ProductionReleaseError("another release is already in progress", code="RELEASE_IN_PROGRESS") from exc
    return path


def _release_lock(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _claim_path(root: Path, candidate_id: str) -> Path:
    return root / "claims" / f"{_safe_component(candidate_id)}.json"


def _acquire_claim(root: Path, candidate_id: str, authorization_id: str) -> Path:
    path = _claim_path(root, candidate_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {"authorizationId": authorization_id, "startedAt": _now()})
    except FileExistsError as exc:
        raise ProductionReleaseError(
            "another production release claim already exists for this candidate",
            code="RELEASE_ALREADY_EXISTS",
        ) from exc
    return path


def _release_claim(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _existing_release(root: Path, candidate_id: str) -> dict[str, Any] | None:
    claim = _claim_path(root, candidate_id)
    if claim.exists():
        try:
            return json.loads(claim.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"authorizationId": "unknown", "status": "IN_PROGRESS"}
    directory = root / "releases"
    if not directory.exists():
        return None
    for path in sorted(directory.glob("*/rel-auth-*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("candidateId") == candidate_id and data.get("status") in (LIVE_STATUS, PARTIAL_STATUS, "SIMULATED_VERIFIED"):
            return data
    return None


def _course_id_matches(page: dict[str, Any], target: dict[str, Any]) -> bool:
    returned = page.get("course_id")
    if returned in (None, ""):
        # Canvas page payloads often omit course_id; the GET itself was scoped
        # by course, so the request path is the binding.
        return True
    return int(returned) == int(target["courseId"])


def _page_checks(page: dict[str, Any], *, candidate: dict[str, Any], target: dict[str, Any], before_sha: str, body_sha: str | None = None) -> dict[str, bool]:
    body = page.get("body") or ""
    return {
        "courseId": _course_id_matches(page, target),
        "pageId": str(page.get("page_id") or page.get("id")) == str(target["pageId"]),
        "title": page.get("title") == target["pageTitle"],
        "slug": page.get("url") == target["pageSlug"],
        "published": bool(page.get("published")) is bool(target.get("published")),
        "frontPage": bool(page.get("front_page")) is bool(target.get("frontPage")),
        "beforeState": sha_text(body) == before_sha if body_sha is None else True,
        "body": sha_text(body) == body_sha if body_sha is not None else True,
    }


def semantic_body_match(candidate_html: str, readback_html: str) -> bool:
    """Approved Canvas normalization comparison: visible text, links, order."""
    left = integrity.fingerprint(candidate_html)
    right = integrity.fingerprint(readback_html)
    return (
        left["contentHash"] == right["contentHash"]
        and left["sections"] == right["sections"]
        and left["linkCount"] == right["linkCount"]
    )


def _backup_page(root: Path, authorization_id: str, page: dict[str, Any]) -> dict[str, Any]:
    directory = root / "backups"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{authorization_id}.json"
        atomic_write(path, page)
        os.chmod(path, 0o600)
    except OSError as exc:
        raise ProductionReleaseError("backup could not be written", code="BACKUP_FAILED") from exc
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        actual_sha = sha_text(data.get("body") or "")
        size = path.stat().st_size
    except (OSError, json.JSONDecodeError) as exc:
        raise ProductionReleaseError("backup could not be verified", code="BACKUP_FAILED") from exc
    expected_sha = sha_text(page.get("body") or "")
    if not data or actual_sha != expected_sha or size <= 0:
        raise ProductionReleaseError("backup hash/size verification failed", code="BACKUP_FAILED")
    return {"path": str(path), "bodySha256": actual_sha, "size": size}


def _prompt_free_replay_authority() -> Any:
    """The only live replay authority: the prompt-free claim channel.

    Kept as a module function so a test can inject a synthetic authority and
    prove that a non-production authority is refused for a live release.
    """
    return keychain_claims.default_authority()


def execute_page_body_release(
    authorization: dict[str, Any],
    *,
    writer: Any,
    candidate_id: str,
    target: dict[str, Any],
    before_state_sha256: str,
) -> dict[str, Any]:
    """Execute exactly one authorized PAGE_BODY_UPDATE through ``writer``.

    ``writer`` must provide ``get_page`` and ``update_page_body``. The real
    ``TrustedLivePageBodyWriter`` is unavailable in this build; tests inject a
    fake writer and never reach Canvas.
    """
    clock = datetime.now(timezone.utc)
    root = _production_root()
    candidate, directory = load_candidate(candidate_id)
    reasons = release_authority.validate_signed_authorization(
        authorization, candidate_id=candidate_id, target=target,
        before_state_sha256=before_state_sha256, now=clock,
    )
    if reasons:
        raise ProductionReleaseError("; ".join(reasons), code="RELEASE_NOT_AUTHORIZED")
    if authorization.get("operation") != scopes.OPERATION_UPDATE_PAGE_BODY:
        raise ProductionReleaseError("only PAGE_BODY_UPDATE is executable", code="UNSUPPORTED_OPERATION")
    if getattr(writer, "transport", "") == "live" and not is_trusted_live_writer(writer):
        raise ProductionReleaseError(
            "live transport is not available in this build; no write was attempted",
            code="LIVE_WRITES_DISABLED",
        )
    live_writer = is_trusted_live_writer(writer)
    if live_writer:
        # The prompt-free claim authority is the only supported live replay
        # registry. The frozen Q2W9 authority reads claim state with
        # ``security find-generic-password -w``, which is the recurring macOS
        # Keychain authorization dialog; it is never selected here.
        authority = _prompt_free_replay_authority()
        if getattr(authority, "kind", "") != "macos-keychain-attribute":
            raise ProductionReleaseError(
                "a live release requires the prompt-free macOS Keychain claim authority",
                code="REPLAY_AUTHORITY_REQUIRED",
            )
    else:
        authority = replay_authority_module.FileReplayAuthority(root / "replay-authority-simulated")
    audit.require_healthy()
    existing = _existing_release(root, candidate_id)
    if existing:
        raise ProductionReleaseError(
            f"a production release already exists for this candidate: {existing.get('authorizationId')}",
            code="RELEASE_ALREADY_EXISTS",
        )
    authorization_id = str(authorization["authorizationId"])
    if not release_authority.AUTHORIZATION_ID_RE.fullmatch(authorization_id):
        raise ProductionReleaseError("invalid release authorization id", code="BAD_AUTHORIZATION_ID")
    lock = _acquire_lock(root, authorization_id)
    try:
        claim = _acquire_claim(root, candidate_id, authorization_id)
    except Exception:
        _release_lock(lock)
        raise
    try:
        html = (directory / "newsletter.html").read_text(encoding="utf-8")
    except OSError as exc:
        _release_claim(claim)
        _release_lock(lock)
        raise ProductionReleaseError("candidate HTML is unavailable", code="CANDIDATE_TAMPERED") from exc
    if sha_text(html) != candidate["htmlSha256"]:
        _release_claim(claim)
        _release_lock(lock)
        raise ProductionReleaseError("candidate HTML changed before release", code="CANDIDATE_TAMPERED")
    report: dict[str, Any] = {
        "schemaVersion": 1, "releaseId": authorization_id, "authorizationId": authorization_id,
        "candidateId": candidate_id, "week": candidate["week"], "scope": scopes.PAGE_BODY_UPDATE,
        "operation": scopes.OPERATION_UPDATE_PAGE_BODY, "startedAt": _now(), "target": target,
        "approvalId": authorization.get("approvalId"), "beforeStateSha256": before_state_sha256,
        "expectedAfterStateSha256": candidate["htmlSha256"], "transport": getattr(writer, "transport", "injected"),
        "writeAttempted": False, "canvasWrites": 0, "status": FAILED_STATUS,
        "displayStatus": "FAILED", "backup": None, "readback": None, "errors": [],
        "replayAuthority": None, "replayBindingSha256": None,
    }
    is_live_writer = is_trusted_live_writer(writer)
    success_status = LIVE_STATUS if is_live_writer else "SIMULATED_VERIFIED"
    success_display = "LIVE PUBLISHED — VERIFIED" if is_live_writer else "SIMULATED VERIFIED — READBACK VERIFIED"
    partial_display = "PARTIAL / UNKNOWN" if is_live_writer else "SIMULATED PARTIAL / UNKNOWN"
    report["simulated"] = not is_live_writer
    wrote = False
    consumed_here = False
    claim_token: str | None = None
    try:
        current = writer.get_page(int(target["courseId"]), str(target["pageId"]))
        checks = _page_checks(current, candidate=candidate, target=target, before_sha=before_state_sha256)
        if not all(checks.values()):
            raise ProductionReleaseError(f"live page does not match the authorized before-state: {checks}", code="BEFORE_STATE_MISMATCH")
        report["backup"] = _backup_page(root, authorization_id, current)
        audit.record(
            "BACKUP_CREATED", week=candidate["week"], candidate_id=candidate_id, scope=scopes.PAGE_BODY_UPDATE,
            operation=scopes.OPERATION_UPDATE_PAGE_BODY, target=target, approval_id=report["approvalId"],
            before_state_sha256=before_state_sha256, transport=report["transport"], result="VERIFIED",
            detail="production backup verified before write",
        )
        replay_result = release_authority._consume_signed_authorization(
            authorization, replay_authority=authority,
        )
        consumed_here = True
        claim_token = replay_result.get("claimToken")
        report["replayAuthority"] = replay_result.get("authority")
        report["replayBindingSha256"] = replay_result.get("bindingSha256")
        approval = approvals.load_approval(candidate_id, scopes.PAGE_BODY_UPDATE)
        if not approval:
            raise ProductionReleaseError("the underlying owner approval is missing", code="APPROVAL_MISSING")
        approvals.consume_nonce(approval, actor="production-release")
        write_capability._mint(
            authorization,
            operation=str(authorization.get("operation") or ""),
            course_id=int(target["courseId"]),
            page_id=str(target["pageId"]),
            page_slug=str(target.get("pageSlug")),
            before_state_sha256=before_state_sha256,
            html_sha256=candidate["htmlSha256"],
            expected_published=bool(target.get("published")),
            expected_front_page=bool(target.get("frontPage")),
            binding_sha256=replay_result.get("bindingSha256"),
            _token=write_capability._MINT_TOKEN,
        )
        report["writeAttempted"] = True
        audit.record(
            "OPERATION_ATTEMPTED", week=candidate["week"], candidate_id=candidate_id, scope=scopes.PAGE_BODY_UPDATE,
            operation=scopes.OPERATION_UPDATE_PAGE_BODY, target=target, approval_id=report["approvalId"],
            before_state_sha256=before_state_sha256, transport=report["transport"], result="ATTEMPTED",
            detail="single authorized page-body write",
        )
        wrote = True
        report["possibleCanvasWrites"] = 1
        writer.update_page_body(
            int(target["courseId"]), str(target["pageId"]), html,
            expected_before_sha256=before_state_sha256,
            expected_published=bool(target.get("published")),
            expected_front_page=bool(target.get("frontPage")),
        )
        report["canvasWrites"] = 1
        after = writer.get_page(int(target["courseId"]), str(target["pageId"]))
        readback_body = after.get("body") or ""
        checks = _page_checks(after, candidate=candidate, target=target, before_sha=before_state_sha256)
        checks.pop("beforeState", None)
        checks.pop("body", None)
        exact = sha_text(readback_body) == candidate["htmlSha256"]
        semantic = semantic_body_match(html, readback_body)
        checks["bodyExact"] = exact
        checks["semanticBody"] = semantic
        report["readback"] = {
            "checks": checks, "pageId": after.get("page_id") or after.get("id"),
            "bodySha256": sha_text(readback_body), "exact": exact,
            "semantic": semantic, "canvasNormalized": bool(semantic and not exact),
            "courseIdReturned": after.get("course_id") not in (None, ""),
        }
        identity_ok = all(value for key, value in checks.items() if key not in ("bodyExact", "semanticBody"))
        if identity_ok and (checks["bodyExact"] or checks["semanticBody"]):
            report["status"] = success_status
            report["displayStatus"] = success_display
            audit.record(
                "READBACK_MATCHED", week=candidate["week"], candidate_id=candidate_id, scope=scopes.PAGE_BODY_UPDATE,
                operation=scopes.OPERATION_UPDATE_PAGE_BODY, target=target, approval_id=report["approvalId"],
                after_state_sha256=report["readback"]["bodySha256"], transport=report["transport"], result="MATCHED",
                detail="live readback matched the frozen candidate",
            )
        else:
            report["status"] = PARTIAL_STATUS
            report["displayStatus"] = partial_display
            report["errors"].append(f"readback mismatch: {checks}")
            report["reconciliationRequired"] = True
            audit.record(
                "READBACK_MISMATCHED", week=candidate["week"], candidate_id=candidate_id, scope=scopes.PAGE_BODY_UPDATE,
                operation=scopes.OPERATION_UPDATE_PAGE_BODY, target=target, approval_id=report["approvalId"],
                after_state_sha256=report["readback"]["bodySha256"], transport=report["transport"], result="MISMATCH",
                detail=f"readback mismatch: {checks}",
            )
    except Exception as exc:  # noqa: BLE001
        replay_result = getattr(exc, "replay_result", None)
        if isinstance(replay_result, dict):
            consumed_here = True
            claim_token = replay_result.get("claimToken")
            report["replayAuthority"] = replay_result.get("authority")
            report["replayBindingSha256"] = replay_result.get("bindingSha256")
        if isinstance(exc, (WriteNotSent, BeforeStateChanged)):
            wrote = False
        report["status"] = PARTIAL_STATUS if wrote else FAILED_STATUS
        report["displayStatus"] = partial_display if wrote else "FAILED"
        report["errors"].append(f"{getattr(exc, 'code', type(exc).__name__)}: {exc}")
        report["reconciliationRequired"] = wrote
        if wrote:
            try:
                after = writer.get_page(int(target["courseId"]), str(target["pageId"]))
                report["readback"] = {
                    "checks": _page_checks(after, candidate=candidate, target=target, before_sha=before_state_sha256, body_sha=candidate["htmlSha256"]),
                    "bodySha256": sha_text(after.get("body") or ""),
                }
            except Exception:  # noqa: BLE001
                report["readback"] = None
    finally:
        write_capability.clear()
        report["completedAt"] = _now()
        no_write = report.get("simulated") or (report["status"] == FAILED_STATUS and not wrote)
        if no_write:
            # The local claim is this attempt's own file and is always safe to
            # clear after a proven no-write, including a pre-consume failure.
            _release_claim(claim)
        if no_write and consumed_here and claim_token:
            # Only the attempt that actually consumed the authority may release
            # the Keychain candidate claim. An ambiguous write or a restored
            # .local retry that never consumed keeps the Keychain claim.
            try:
                report["replayClaimReleased"] = bool(release_authority.release_replay_claim(
                    authorization, replay_authority=authority, claim_token=claim_token,
                ))
            except Exception as exc:  # noqa: BLE001
                report["replayClaimReleaseError"] = f"{getattr(exc, 'code', type(exc).__name__)}: {exc}"
        report_path = root / "releases" / _safe_component(candidate["week"]) / f"{authorization_id}.json"
        try:
            atomic_write(report_path, report)
            report["path"] = str(report_path)
            audit.record(
                "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id, scope=scopes.PAGE_BODY_UPDATE,
                operation=scopes.OPERATION_UPDATE_PAGE_BODY, target=target, approval_id=report["approvalId"],
                after_state_sha256=(report.get("readback") or {}).get("bodySha256"),
                transport=report["transport"], result=report["status"], detail=report["displayStatus"],
            )
        except Exception as exc:  # noqa: BLE001
            # Keep the claim and lock marker: an uncertain result must not be
            # retried automatically, even if the report could not be written.
            report["reportWriteFailed"] = True
            report["errors"].append(f"REPORT_WRITE_FAILED: {type(exc).__name__}: {exc}")
        _release_lock(lock)
    return report


def reconcile_production_release(
    release_id: str,
    *,
    writer: Any,
    production_root: str | Path | None = None,
) -> dict[str, Any]:
    """Read-only reconciliation for an uncertain production outcome."""
    root = _production_root(production_root)
    path = None
    for candidate in (root / "releases").glob("*/rel-auth-*.json"):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("releaseId") == release_id:
            path, report = candidate, data
            break
    if path is None:
        raise ProductionReleaseError("production release not found", code="RELEASE_NOT_FOUND")
    candidate, directory = load_candidate(report["candidateId"])
    target = report["target"]
    candidate_html = (directory / "newsletter.html").read_text(encoding="utf-8")
    html_sha = sha_text(candidate_html)
    page = writer.get_page(int(target["courseId"]), str(target["pageId"]))
    body = page.get("body") or ""
    checks = _page_checks(page, candidate=candidate, target=target, before_sha=report["beforeStateSha256"])
    checks.pop("beforeState", None)
    checks.pop("body", None)
    checks["bodyExact"] = sha_text(body) == html_sha
    checks["semanticBody"] = semantic_body_match(candidate_html, body)
    report.setdefault("reconciliations", []).append({"at": _now(), "checks": checks, "bodySha256": sha_text(body)})
    identity_ok = all(value for key, value in checks.items() if key not in ("bodyExact", "semanticBody"))
    is_live_writer = is_trusted_live_writer(writer)
    if identity_ok and (checks["bodyExact"] or checks["semanticBody"]):
        report["status"] = LIVE_STATUS if is_live_writer else "SIMULATED_VERIFIED"
        report["displayStatus"] = "LIVE PUBLISHED — VERIFIED" if is_live_writer else "SIMULATED VERIFIED — READBACK VERIFIED"
        report["reconciliationRequired"] = False
    elif sha_text(page.get("body") or "") == report["beforeStateSha256"]:
        report["status"] = FAILED_STATUS
        report["displayStatus"] = "FAILED — NO LIVE CHANGE"
        report["reconciliationRequired"] = False
    else:
        report["status"] = PARTIAL_STATUS
        report["displayStatus"] = "PARTIAL / UNKNOWN" if is_live_writer else "SIMULATED PARTIAL / UNKNOWN"
        report["reconciliationRequired"] = True
    atomic_write(path, report)
    audit.record(
        "RECONCILIATION_COMPLETED", week=report.get("week"), candidate_id=report.get("candidateId"),
        scope=scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY, target=target,
        after_state_sha256=sha_text(page.get("body") or ""), transport=getattr(writer, "transport", "injected"),
        result=report["status"], detail="production read-only reconciliation",
    )
    return report


def production_release_report(production_root: str | Path | None = None) -> dict[str, Any]:
    root = _production_root(production_root)
    records = []
    if (root / "releases").exists():
        for path in sorted((root / "releases").glob("*/rel-auth-*.json"), reverse=True):
            try:
                records.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
    return {
        "liveWritesEnabled": False,
        "buildSupportsLiveWrites": transport_boundary.BUILD_SUPPORTS_LIVE_WRITES,
        "releases": records,
        "status": "PRODUCTION-CAPABLE / NOT ACTIVATED",
    }
