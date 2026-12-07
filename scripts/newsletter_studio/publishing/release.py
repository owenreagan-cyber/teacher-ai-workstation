"""Controlled fake-transport release and recovery preparation (NS3-D)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.canvas_llm_deploy.client import FakeDeployClient
from scripts.newsletter_studio.publishing import announcements, approvals, audit, scopes
from scripts.newsletter_studio.publishing.models import RECOVERY_ROOT, RELEASE_ROOT, PublishingError, _now, atomic_write, durable_exclusive_write, load_candidate, sha_text
from scripts.newsletter_studio.publishing.preflight import load_preflight, lock_path, validate_preflight

def simulated_display(status: str, display: str, transport: Any) -> str:
    """Prefix a verified simulation so it can never read as a live publication."""
    if status.endswith("_VERIFIED") and getattr(transport, "transport", "") != "live" and "SIMULATED" not in display:
        return f"SIMULATED VERIFIED — {display}"
    return display


DISPLAY_STATUS = {
    "PUBLISHED_VERIFIED": "PUBLISHED — READBACK VERIFIED",
    "SCHEDULED_VERIFIED": "SCHEDULED — READBACK VERIFIED",
    "ALREADY_EXISTS": "ALREADY EXISTS — NO WRITE",
    "PARTIAL_UNKNOWN": "PARTIAL / UNKNOWN",
    "FAILED": "FAILED",
}


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _release_path(week: str, release_id: str) -> Path:
    return RELEASE_ROOT / week / f"{release_id}.json"


def _acquire_lock(candidate_id: str, scope: str) -> Path:
    path = lock_path(candidate_id, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {"startedAt": _now()})
    except FileExistsError as exc:
        raise PublishingError("Another release is already in progress for this candidate and scope.", code="RELEASE_IN_PROGRESS", status=409) from exc
    return path


def _release_lock(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _latest_release(candidate_id: str, scope: str) -> dict[str, Any] | None:
    """Find the latest release for a candidate and canonical scope.

    Legacy NS3-D records store ``scope`` as ``page``/``announcement``; NS3-E
    records also store ``canonicalScope``. Both aliases must match so a legacy
    release cannot be replayed through the canonical scope (or the reverse).
    """
    if not RELEASE_ROOT.exists():
        return None
    try:
        wanted = scopes.normalize_scope(scope)
    except PublishingError:
        wanted = str(scope)
    matches = []
    for path in RELEASE_ROOT.glob("*/rel-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("candidateId") != candidate_id:
            continue
        record_scope = data.get("canonicalScope") or data.get("scope")
        try:
            record_scope = scopes.normalize_scope(record_scope)
        except PublishingError:
            record_scope = str(record_scope)
        if record_scope == wanted:
            matches.append(data)
    matches.sort(key=lambda item: str(item.get("startedAt") or ""), reverse=True)
    return matches[0] if matches else None


def sandbox_transport(candidate: dict[str, Any], *, body: str | None = None) -> FakeDeployClient:
    """Build a fake Canvas for a dry run.

    ``body`` defaults to the recorded pre-write baseline (the state a preflight
    or release should start from). Reconciliation passes the released candidate
    body so it audits the observed post-write state rather than the baseline.
    """
    target = candidate.get("target") or {}
    course_id = int(target.get("courseId") or 26429)
    page_id = str(target.get("pageId") or "")
    if not page_id:
        raise PublishingError("Cannot dry-run: candidate target page is unresolved.", code="TARGET_UNRESOLVED", status=409)
    transport = FakeDeployClient(courses={course_id: {"id": course_id, "name": "Homeroom", "workflow_state": "available"}})
    baseline = body or ""
    if body is None:
        baseline_path = RECOVERY_ROOT.parent / "candidates" / candidate["candidateId"] / "baseline.html"
        if baseline_path.exists():
            baseline = baseline_path.read_text(encoding="utf-8")
    transport.pages[(course_id, target.get("pageSlug"))] = {
        "page_id": page_id, "url": target.get("pageSlug"), "course_id": course_id,
        "title": target.get("pageTitle"), "body": baseline,
        "published": bool(target.get("published", True)), "front_page": bool(target.get("frontPage")),
    }
    return transport


def _page_readback(transport: Any, candidate: dict[str, Any], *, before_counts: dict[str, int]) -> tuple[bool, str, dict[str, Any]]:
    target = candidate.get("target") or {}
    page = transport.get_page(target["courseId"], target["pageId"])
    after_counts = getattr(transport, "_write_counts", {})
    body = page.get("body") or ""
    checks = {
        "pageId": str(page.get("page_id") or page.get("id")) == str(target.get("pageId")),
        "title": page.get("title") == target.get("pageTitle"),
        "slug": page.get("url") == target.get("pageSlug"),
        "published": bool(page.get("published")) is True,
        "bodySha256": sha_text(body) == candidate["htmlSha256"],
    }
    writes = {verb: int(after_counts.get(verb, 0)) - int(before_counts.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE")}
    return all(checks.values()), "" if all(checks.values()) else json.dumps(checks), {"checks": checks, "pageId": page.get("page_id") or page.get("id"), "bodySha256": sha_text(body), "writes": writes}


def execute_page_release(candidate_id: str, *, preflight_id: str, confirmation: str, transport: Any | None = None, now: datetime | None = None, live: bool = False, scope: str = "page") -> dict[str, Any]:
    if live:
        raise PublishingError("Live Canvas publication is disabled in NS3-D development mode. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    audit.require_healthy()
    clock = now or datetime.now(timezone.utc)
    candidate, directory = load_candidate(candidate_id)
    if (confirmation or "").strip().upper() != f"PUBLISH {candidate['week']} PAGE":
        raise PublishingError(f"Type exactly: PUBLISH {candidate['week']} PAGE", code="CONFIRMATION_REQUIRED", status=409)
    canonical_scope = scopes.normalize_scope(scope)
    preflight = load_preflight(preflight_id)
    reasons = validate_preflight(preflight, candidate, now=clock)
    if reasons:
        raise PublishingError("; ".join(reasons), code="PREFLIGHT_INVALID", status=409)
    if scopes.normalize_scope(preflight.get("scope") or scope) != canonical_scope:
        raise PublishingError("preflight does not cover this operation", code="WRONG_PREFLIGHT_SCOPE", status=409)
    target = preflight.get("target") or candidate.get("target") or {}
    if scope in scopes.SCOPE_DEFINITIONS:
        approval_state = approvals.validate_operation_approval(
            candidate, canonical_scope, operation=scopes.OPERATION_UPDATE_PAGE_BODY, now=clock, target=target,
        )
    else:
        approval_state = approvals.validate_approval(candidate, "page", now=clock, current_target=target)
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    existing = _latest_release(candidate_id, scope)
    if existing and existing.get("status") in ("PUBLISHED_VERIFIED", "PARTIAL_UNKNOWN", "FAILED"):
        raise PublishingError("A release already exists for this candidate/scope. Inspect its history before retrying.", code="RELEASE_ALREADY_EXISTS", status=409)
    if transport is None:
        transport = sandbox_transport(candidate)
    if getattr(transport, "transport", "") == "live":
        raise PublishingError("Live Canvas transport is not available in this release path. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    release_id = f"rel-{candidate_id}-page-{uuid.uuid4().hex[:8]}"
    lock = _acquire_lock(candidate_id, canonical_scope)
    before_counts = dict(getattr(transport, "_write_counts", {}) or {})
    report = {
        "schemaVersion": 1, "releaseId": release_id, "candidateId": candidate_id, "week": candidate["week"],
        "scope": scope, "canonicalScope": canonical_scope, "operation": scopes.OPERATION_UPDATE_PAGE_BODY, "startedAt": _now(), "target": target,
        "approvalId": approval_state["approval"]["approvalId"], "preflightId": preflight_id,
        "preflightReady": preflight.get("ready"), "backup": None, "writeAttempted": False,
        "readback": None, "status": "FAILED", "displayStatus": DISPLAY_STATUS["FAILED"],
        "errors": [], "canvasWrites": 0, "transport": getattr(transport, "transport", "injected"),
    }
    try:
        current = transport.get_page(target["courseId"], target["pageId"])
        live_id = str(current.get("page_id") or current.get("id"))
        if live_id != str(target.get("pageId")) or current.get("url") != target.get("pageSlug") or current.get("title") != target.get("pageTitle"):
            raise PublishingError("Live page identity changed after preflight; no write was attempted.", code="LIVE_TARGET_CHANGED", status=409)
        body = current.get("body") or ""
        baseline_expected = (candidate.get("target") or {}).get("baselineBodySha256")
        if baseline_expected and sha_text(body) != baseline_expected:
            raise PublishingError("Live page changed after approval; re-freeze and re-approve.", code="LIVE_BASELINE_CHANGED", status=409)
        backup = {
            "courseId": target["courseId"], "pageId": target["pageId"], "slug": target["pageSlug"],
            "title": current.get("title"), "body": body, "bodySha256": sha_text(body),
            "published": bool(current.get("published", True)),
            "frontPage": bool(current.get("front_page", False)),
            "retrievedAt": _now(),
        }
        backup_path = RELEASE_ROOT / "backups" / f"{release_id}.json"
        atomic_write(backup_path, backup)
        report["backup"] = {"path": str(backup_path), "bodySha256": backup["bodySha256"]}
        html = (directory / "newsletter.html").read_text(encoding="utf-8")
        approvals.consume_nonce(approval_state["approval"], actor="page-release")
        report["writeAttempted"] = True
        audit.record(
            "OPERATION_ATTEMPTED", week=candidate["week"], candidate_id=candidate_id,
            scope=scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY,
            target=target, approval_id=report["approvalId"], transport=report["transport"],
            before_state_sha256=backup["bodySha256"], result="ATTEMPTED",
            detail="fake page-body release",
        )
        transport.update_page(target["courseId"], target["pageId"], body=html, published=True, front_page=False)
        report["canvasWrites"] += 1
        ok, detail, readback = _page_readback(transport, candidate, before_counts=before_counts)
        report["readback"] = readback
        report["canvasWrites"] = sum(readback["writes"].values())
        if not ok:
            report["status"] = "PARTIAL_UNKNOWN"
            report["displayStatus"] = DISPLAY_STATUS["PARTIAL_UNKNOWN"]
            report["errors"].append(f"readback mismatch: {detail}")
            report["reconciliationRequired"] = True
            audit.record(
                "READBACK_MISMATCHED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                target=target, approval_id=report["approvalId"], transport=report["transport"],
                before_state_sha256=backup["bodySha256"], after_state_sha256=readback.get("bodySha256"),
                result="MISMATCH", detail=detail[:2000],
            )
        else:
            report["status"] = "PUBLISHED_VERIFIED"
            report["displayStatus"] = DISPLAY_STATUS["PUBLISHED_VERIFIED"]
            audit.record(
                "READBACK_MATCHED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                target=target, approval_id=report["approvalId"], transport=report["transport"],
                before_state_sha256=backup["bodySha256"], after_state_sha256=readback.get("bodySha256"),
                result="MATCHED", detail="page-body readback matched the frozen candidate",
            )
        report["completedAt"] = _now()
    except PublishingError as exc:
        report["status"] = "FAILED" if not report["writeAttempted"] else "PARTIAL_UNKNOWN"
        report["displayStatus"] = DISPLAY_STATUS[report["status"]]
        report["errors"].append(f"{exc.code}: {exc}")
        report["completedAt"] = _now()
        report["reconciliationRequired"] = report["writeAttempted"]
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAILED" if not report["writeAttempted"] else "PARTIAL_UNKNOWN"
        report["displayStatus"] = DISPLAY_STATUS[report["status"]]
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        report["completedAt"] = _now()
        report["reconciliationRequired"] = report["writeAttempted"]
    finally:
        _release_lock(lock)
    report["displayStatus"] = simulated_display(report["status"], report["displayStatus"], transport)
    atomic_write(_release_path(candidate["week"], release_id), report)
    audit.record(
        "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id,
        scope=scopes.PAGE_BODY_UPDATE, operation=scopes.OPERATION_UPDATE_PAGE_BODY,
        target=target, approval_id=report["approvalId"], transport=report["transport"],
        after_state_sha256=(report.get("readback") or {}).get("bodySha256"),
        result=report["status"], detail=report["displayStatus"],
    )
    return report


def execute_announcement_release(candidate_id: str, *, preflight_id: str, confirmation: str, transport: Any | None = None, now: datetime | None = None, live: bool = False, strict_schedule_scope: bool = False, scope: str = "announcement") -> dict[str, Any]:
    if live:
        raise PublishingError("Live Canvas publication is disabled in NS3-D development mode. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    audit.require_healthy()
    clock = now or datetime.now(timezone.utc)
    candidate, directory = load_candidate(candidate_id)
    if (confirmation or "").strip().upper() != f"PUBLISH {candidate['week']} ANNOUNCEMENT":
        raise PublishingError(f"Type exactly: PUBLISH {candidate['week']} ANNOUNCEMENT", code="CONFIRMATION_REQUIRED", status=409)
    draft = announcements.load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    canonical_scope = scopes.normalize_scope(scope)
    preflight = load_preflight(preflight_id)
    reasons = validate_preflight(preflight, candidate, now=clock)
    if reasons:
        raise PublishingError("; ".join(reasons), code="PREFLIGHT_INVALID", status=409)
    if scopes.normalize_scope(preflight.get("scope") or scope) != canonical_scope:
        raise PublishingError("preflight does not cover this operation", code="WRONG_PREFLIGHT_SCOPE", status=409)
    if scope in scopes.SCOPE_DEFINITIONS:
        approval_state = approvals.validate_operation_approval(
            candidate, canonical_scope, operation=scopes.OPERATION_CREATE_ANNOUNCEMENT, now=clock, announcement=draft,
        )
    else:
        approval_state = approvals.validate_approval(candidate, "announcement", now=clock, current_announcement=draft)
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    if strict_schedule_scope and draft.get("scheduledUtc"):
        schedule_state = approvals.validate_operation_approval(
            candidate, scopes.ANNOUNCEMENT_SCHEDULE,
            operation=scopes.OPERATION_SCHEDULE_ANNOUNCEMENT,
            now=clock, announcement=draft,
        )
        if not schedule_state["valid"]:
            raise PublishingError(
                "scheduled delivery requires a separate ANNOUNCEMENT_SCHEDULE approval: " + "; ".join(schedule_state["reasons"]),
                code="APPROVAL_INVALID", status=409,
            )
    existing = _latest_release(candidate_id, scope)
    if existing:
        raise PublishingError("A release already exists for this candidate/scope. Inspect its history before retrying.", code="RELEASE_ALREADY_EXISTS", status=409)
    if transport is None:
        transport = sandbox_transport(candidate)
    if getattr(transport, "transport", "") == "live":
        raise PublishingError("Live Canvas transport is not available in this release path. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    classification = announcements.classify(candidate_id, transport=transport)
    state = classification["classification"]
    lock = _acquire_lock(candidate_id, canonical_scope)
    release_id = f"rel-{candidate_id}-announcement-{uuid.uuid4().hex[:8]}"
    report = {
        "schemaVersion": 1, "releaseId": release_id, "candidateId": candidate_id, "week": candidate["week"],
        "scope": scope, "canonicalScope": canonical_scope, "operation": scopes.OPERATION_CREATE_ANNOUNCEMENT, "startedAt": _now(),
        "target": {"courseId": draft.get("courseId")}, "approvalId": approval_state["approval"]["approvalId"],
        "preflightId": preflight_id, "preflightReady": preflight.get("ready"),
        "announcement": {"title": draft["title"], "scheduledUtc": draft.get("scheduledUtc"), "scheduledLocal": draft.get("scheduledLocal"), "duplicateClassification": state},
        "writeAttempted": False, "readback": None, "status": "FAILED",
        "displayStatus": DISPLAY_STATUS["FAILED"], "errors": [], "canvasWrites": 0,
        "transport": getattr(transport, "transport", "injected"),
    }
    try:
        if state == "EXACT_MATCH" or (state == "TITLE_CHANGED_BODY" and draft.get("policy") == "reuse_existing"):
            report["status"] = "ALREADY_EXISTS"
            report["displayStatus"] = DISPLAY_STATUS["ALREADY_EXISTS"]
            report["announcement"]["reuseExisting"] = state == "TITLE_CHANGED_BODY"
            report["completedAt"] = _now()
            atomic_write(_release_path(candidate["week"], release_id), report)
            audit.record(
                "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id,
                scope=canonical_scope, operation=scopes.OPERATION_CREATE_ANNOUNCEMENT,
                target=report["target"], approval_id=report["approvalId"],
                transport=report["transport"], result="ALREADY_EXISTS",
                detail="existing announcement reused; no write",
            )
            _release_lock(lock)
            return report
        if state in ("AMBIGUOUS", "SOURCE_UNAVAILABLE"):
            raise PublishingError(classification["detail"], code="ANNOUNCEMENT_DUPLICATE_BLOCKED", status=409)
        if state == "TITLE_CHANGED_BODY":
            raise PublishingError("Same-title announcement differs; approve the reuse policy explicitly.", code="ANNOUNCEMENT_DUPLICATE_BLOCKED", status=409)
        approvals.consume_nonce(approval_state["approval"], actor="announcement-release")
        report["writeAttempted"] = True
        created = transport.create_announcement(draft["courseId"], title=draft["title"], message=draft["messageHtml"], published=True, delayed_post_at=draft.get("scheduledUtc"))
        report["canvasWrites"] += 1
        readback = transport.get_announcement(draft["courseId"], str(created.get("id")))
        content_ok = readback.get("title") == draft["title"] and (readback.get("message") or "") == draft["messageHtml"] and int(readback.get("course_id")) == int(draft["courseId"])
        scheduled = bool(draft.get("scheduledUtc"))
        from scripts.canvas_llm_intake import scheduling as sched
        from scripts.canvas_llm_rollover import rollover
        in_feed = rollover._announcement_in_active_feed(transport, draft["courseId"], created.get("id"), counts={"GET": 0})
        state_class = sched.classify_announcement(delayed_post_at=readback.get("delayed_post_at"), posted_at=readback.get("posted_at"), published=readback.get("published"), in_active_feed=bool(in_feed), now=clock)
        schedule_ok = state_class == sched.HELD_SCHEDULED if scheduled else state_class == sched.POSTED
        report["readback"] = {"announcementId": created.get("id"), "title": readback.get("title"), "state": state_class, "contentOk": content_ok, "scheduleOk": schedule_ok}
        if content_ok and schedule_ok:
            report["status"] = "SCHEDULED_VERIFIED" if scheduled else "PUBLISHED_VERIFIED"
            report["displayStatus"] = DISPLAY_STATUS[report["status"]]
        else:
            report["status"] = "PARTIAL_UNKNOWN"
            report["displayStatus"] = DISPLAY_STATUS["PARTIAL_UNKNOWN"]
            report["errors"].append("announcement readback mismatch")
            report["reconciliationRequired"] = True
        report["completedAt"] = _now()
    except PublishingError as exc:
        report["status"] = "FAILED" if not report["writeAttempted"] else "PARTIAL_UNKNOWN"
        report["displayStatus"] = DISPLAY_STATUS[report["status"]]
        report["errors"].append(f"{exc.code}: {exc}")
        report["completedAt"] = _now()
        report["reconciliationRequired"] = report["writeAttempted"]
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAILED" if not report["writeAttempted"] else "PARTIAL_UNKNOWN"
        report["displayStatus"] = DISPLAY_STATUS[report["status"]]
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        report["completedAt"] = _now()
        report["reconciliationRequired"] = report["writeAttempted"]
    _release_lock(lock)
    report["displayStatus"] = simulated_display(report["status"], report["displayStatus"], transport)
    atomic_write(_release_path(candidate["week"], release_id), report)
    return report


def reconcile(release_id: str, *, transport: Any) -> dict[str, Any]:
    record = None
    path = None
    for candidate in RELEASE_ROOT.glob("*/rel-*.json"):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("releaseId") == release_id:
            record, path = data, candidate
            break
    if not record or not path:
        raise PublishingError("release record not found", code="RELEASE_NOT_FOUND", status=404)
    candidate, directory = load_candidate(record["candidateId"])
    record_scope = scopes.normalize_scope(record.get("canonicalScope") or record.get("scope"))
    if record_scope != scopes.PAGE_BODY_UPDATE:
        raise PublishingError("reconciliation is implemented for page-body releases", code="RECONCILIATION_SCOPE")
    try:
        page = transport.get_page(record["target"]["courseId"], record["target"]["pageId"])
        body = page.get("body") or ""
        matching = sha_text(body) == candidate["htmlSha256"]
        record.setdefault("reconciliations", []).append({"at": _now(), "pageId": page.get("page_id") or page.get("id"), "bodySha256": sha_text(body), "matchesCandidate": matching})
        record["status"] = "PUBLISHED_VERIFIED" if matching else "FAILED"
        record["displayStatus"] = DISPLAY_STATUS[record["status"]]
        record["reconciliationRequired"] = False
        atomic_write(path, record)
        return record
    except Exception as exc:  # noqa: BLE001
        record.setdefault("reconciliations", []).append({"at": _now(), "error": type(exc).__name__})
        atomic_write(path, record)
        return record


def prepare_recovery(candidate_id: str, *, release_id: str) -> dict[str, Any]:
    candidate, _directory = load_candidate(candidate_id)
    path = _release_path(candidate["week"], release_id)
    if not path.exists():
        raise PublishingError("release record not found", code="RELEASE_NOT_FOUND", status=404)
    release = json.loads(path.read_text(encoding="utf-8"))
    backup = release.get("backup") or {}
    if not backup.get("path") or not Path(backup["path"]).exists():
        raise PublishingError("before-state backup is missing; recovery cannot be prepared", code="BACKUP_MISSING", status=409)
    data = json.loads(Path(backup["path"]).read_text(encoding="utf-8"))
    plan = {
        "schemaVersion": 1, "recoveryId": f"rec-{release_id}", "candidateId": candidate_id,
        "releaseId": release_id, "week": candidate["week"], "operation": "RESTORE_PAGE",
        "target": release.get("target"), "backupPath": backup["path"],
        "restoreBodySha256": data.get("bodySha256"), "restoreTitle": data.get("title"),
        "liveWriteAuthorized": False, "status": "PREPARED_NOT_AUTHORIZED", "preparedAt": _now(),
    }
    path_out = RECOVERY_ROOT / release_id / "recovery-plan.json"
    atomic_write(path_out, plan)
    plan["path"] = str(path_out)
    return plan


def history(week: str) -> list[dict[str, Any]]:
    if not RELEASE_ROOT.exists():
        return []
    records = []
    for path in RELEASE_ROOT.glob(f"{week}/rel-*.json"):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    records.sort(key=lambda item: str(item.get("startedAt") or ""), reverse=True)
    return records


# --------------------------------------------------------------------------- NS3-E operation releases


UPDATE_DISPLAY_STATUS = {
    "UPDATED_VERIFIED": "ANNOUNCEMENT UPDATED — READBACK VERIFIED",
    "SCHEDULED_VERIFIED": "SIMULATED VERIFIED — ANNOUNCEMENT SCHEDULED",
    "ALREADY_EXISTS": "ALREADY EXISTS — NO WRITE",
    "PARTIAL_UNKNOWN": "PARTIAL / UNKNOWN",
    "FAILED": "FAILED",
}

def _release_by_id(release_id: str) -> tuple[dict[str, Any], Path]:
    for path in RELEASE_ROOT.glob("*/rel-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("releaseId") == release_id:
            return data, path
    raise PublishingError("release record not found", code="RELEASE_NOT_FOUND", status=404)


def execute_announcement_operation_release(
    candidate_id: str,
    *,
    scope: str,
    preflight_id: str,
    confirmation: str,
    transport: Any,
    now: datetime | None = None,
    live: bool = False,
) -> dict[str, Any]:
    """Edit or reschedule exactly one existing announcement (fake transport)."""
    if live:
        raise PublishingError("Live Canvas publication is disabled in NS3-E. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    if getattr(transport, "transport", "") == "live":
        raise PublishingError("Live Canvas transport is not available in this release path. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    audit.require_healthy()
    canonical = scopes.normalize_scope(scope)
    if canonical == scopes.ANNOUNCEMENT_UPDATE:
        operation = scopes.OPERATION_UPDATE_ANNOUNCEMENT
        expected_phrase = None
    elif canonical == scopes.ANNOUNCEMENT_SCHEDULE:
        operation = scopes.OPERATION_SCHEDULE_ANNOUNCEMENT
        expected_phrase = None
    else:
        raise PublishingError(f"{canonical} is not an announcement operation scope", code="BAD_SCOPE", status=400)
    clock = now or datetime.now(timezone.utc)
    candidate, _directory = load_candidate(candidate_id)
    phrase = f"UPDATE {candidate['week']} ANNOUNCEMENT" if canonical == scopes.ANNOUNCEMENT_UPDATE else f"RESCHEDULE {candidate['week']} ANNOUNCEMENT"
    if (confirmation or "").strip().upper() != phrase:
        raise PublishingError(f"Type exactly: {phrase}", code="CONFIRMATION_REQUIRED", status=409)
    draft = announcements.load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    preflight_record = load_preflight(preflight_id)
    reasons = validate_preflight(preflight_record, candidate, now=clock)
    if reasons:
        raise PublishingError("; ".join(reasons), code="PREFLIGHT_INVALID", status=409)
    if preflight_record.get("scope") != canonical:
        raise PublishingError("preflight does not cover this operation", code="WRONG_PREFLIGHT_SCOPE", status=409)

    resolution = announcements.reconcile(candidate_id, transport=transport)
    if resolution["classification"] == "EXACT_MATCH":
        # Reloading the screen must not create or rewrite anything.
        report = {
            "schemaVersion": 1, "releaseId": f"rel-{candidate_id}-{canonical.lower()}-{uuid.uuid4().hex[:8]}",
            "candidateId": candidate_id, "week": candidate["week"], "scope": canonical,
            "operation": operation, "startedAt": _now(), "target": candidate.get("target"),
            "preflightId": preflight_id, "approvalId": None, "writeAttempted": False,
            "readback": None, "status": "ALREADY_EXISTS", "displayStatus": UPDATE_DISPLAY_STATUS["ALREADY_EXISTS"],
            "errors": [], "canvasWrites": 0, "transport": getattr(transport, "transport", "injected"),
            "resolution": resolution, "completedAt": _now(),
        }
        atomic_write(_release_path(candidate["week"], report["releaseId"]), report)
        return report
    allowed_classification = "SCHEDULE_CHANGED" if canonical == scopes.ANNOUNCEMENT_SCHEDULE else "TITLE_CHANGED_BODY"
    if resolution["classification"] != allowed_classification:
        raise PublishingError(resolution["detail"], code="ANNOUNCEMENT_IDENTITY_BLOCKED", status=409)
    if str(draft.get("existingAnnouncementId")) != str(resolution.get("existingAnnouncementId")):
        raise PublishingError("the announcement draft is bound to a different announcement", code="ANNOUNCEMENT_TARGET_REQUIRED", status=409)

    approval_state = approvals.validate_operation_approval(
        candidate, canonical, operation=operation, now=clock, announcement=draft,
    )
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    existing = _latest_release(candidate_id, canonical)
    if existing and existing.get("status") not in ("ALREADY_EXISTS",):
        raise PublishingError("A release already exists for this candidate/scope. Inspect its history before retrying.", code="RELEASE_ALREADY_EXISTS", status=409)

    release_id = f"rel-{candidate_id}-{canonical.lower()}-{uuid.uuid4().hex[:8]}"
    lock = _acquire_lock(candidate_id, canonical)
    before_counts = dict(getattr(transport, "_write_counts", {}) or {})
    report = {
        "schemaVersion": 1, "releaseId": release_id, "candidateId": candidate_id, "week": candidate["week"],
        "scope": canonical, "operation": operation, "startedAt": _now(),
        "target": {"courseId": draft.get("courseId"), "announcementId": resolution["existingAnnouncementId"]},
        "approvalId": approval_state["approval"]["approvalId"], "preflightId": preflight_id,
        "announcement": {
            "title": draft["title"], "scheduledUtc": draft.get("scheduledUtc"),
            "scheduledLocal": draft.get("scheduledLocal"), "existingAnnouncementId": resolution["existingAnnouncementId"],
        },
        "writeAttempted": False, "readback": None, "status": "FAILED",
        "displayStatus": UPDATE_DISPLAY_STATUS["FAILED"], "errors": [], "canvasWrites": 0,
        "transport": getattr(transport, "transport", "injected"),
    }
    try:
        current = transport.get_announcement(draft["courseId"], str(resolution["existingAnnouncementId"]))
        before_sha = sha_text(current.get("message") or "")
        if draft.get("beforeMessageSha256") and before_sha != draft["beforeMessageSha256"]:
            raise PublishingError("the live announcement changed after approval; re-review before editing.", code="ANNOUNCEMENT_CHANGED", status=409)
        backup = {
            "courseId": draft["courseId"], "announcementId": resolution["existingAnnouncementId"],
            "title": current.get("title"), "message": current.get("message") or "",
            "messageSha256": before_sha, "delayedPostAt": current.get("delayed_post_at"),
            "retrievedAt": _now(),
        }
        backup_path = RELEASE_ROOT / "backups" / f"{release_id}.json"
        atomic_write(backup_path, backup)
        report["backup"] = {"path": str(backup_path), "messageSha256": before_sha}
        audit.record(
            "BACKUP_CREATED", week=candidate["week"], candidate_id=candidate_id, scope=canonical,
            operation=operation, target=report["target"], approval_id=report["approvalId"],
            before_state_sha256=before_sha, transport=report["transport"], result="BACKED_UP",
            detail="announcement before-state captured",
        )
        approvals.consume_nonce(approval_state["approval"], actor="announcement-operation")
        report["writeAttempted"] = True
        audit.record(
            "OPERATION_ATTEMPTED", week=candidate["week"], candidate_id=candidate_id, scope=canonical,
            operation=operation, target=report["target"], approval_id=report["approvalId"],
            before_state_sha256=before_sha, transport=report["transport"], result="ATTEMPTED",
            detail="fake announcement edit",
        )
        transport.update_announcement(
            draft["courseId"], str(resolution["existingAnnouncementId"]),
            title=draft["title"], message=draft["messageHtml"], published=True,
            delayed_post_at=draft.get("scheduledUtc"),
        )
        after_counts = dict(getattr(transport, "_write_counts", {}) or {})
        report["canvasWrites"] = sum(int(after_counts.get(verb, 0)) - int(before_counts.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
        readback = transport.get_announcement(draft["courseId"], str(resolution["existingAnnouncementId"]))
        content_ok = (readback.get("message") or "") == draft["messageHtml"] and readback.get("title") == draft["title"]
        schedule_ok = (
            draft.get("scheduledUtc") is None
            or str(readback.get("delayed_post_at") or "") == str(draft.get("scheduledUtc") or "")
        )
        report["readback"] = {
            "announcementId": readback.get("id"), "title": readback.get("title"),
            "messageSha256": sha_text(readback.get("message") or ""),
            "delayedPostAt": readback.get("delayed_post_at"),
            "contentOk": content_ok, "scheduleOk": schedule_ok,
        }
        if content_ok and schedule_ok:
            report["status"] = "SCHEDULED_VERIFIED" if canonical == scopes.ANNOUNCEMENT_SCHEDULE else "UPDATED_VERIFIED"
            report["displayStatus"] = UPDATE_DISPLAY_STATUS[report["status"]]
            audit.record(
                "READBACK_MATCHED", week=candidate["week"], candidate_id=candidate_id, scope=canonical,
                operation=operation, target=report["target"], approval_id=report["approvalId"],
                after_state_sha256=report["readback"]["messageSha256"], transport=report["transport"],
                result="MATCHED", detail="announcement readback matched the approved draft",
            )
        else:
            report["status"] = "PARTIAL_UNKNOWN"
            report["displayStatus"] = UPDATE_DISPLAY_STATUS["PARTIAL_UNKNOWN"]
            report["errors"].append("announcement readback did not match the approved draft")
            report["reconciliationRequired"] = True
            audit.record(
                "READBACK_MISMATCHED", week=candidate["week"], candidate_id=candidate_id, scope=canonical,
                operation=operation, target=report["target"], approval_id=report["approvalId"],
                after_state_sha256=report["readback"]["messageSha256"], transport=report["transport"],
                result="MISMATCH", detail="announcement readback mismatch",
            )
        report["completedAt"] = _now()
    except PublishingError as exc:
        report["status"] = "FAILED" if not report["writeAttempted"] else "PARTIAL_UNKNOWN"
        report["displayStatus"] = UPDATE_DISPLAY_STATUS[report["status"]]
        report["errors"].append(f"{exc.code}: {exc}")
        report["completedAt"] = _now()
        report["reconciliationRequired"] = report["writeAttempted"]
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAILED" if not report["writeAttempted"] else "PARTIAL_UNKNOWN"
        report["displayStatus"] = UPDATE_DISPLAY_STATUS[report["status"]]
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        report["completedAt"] = _now()
        report["reconciliationRequired"] = report["writeAttempted"]
    finally:
        _release_lock(lock)
    report["displayStatus"] = simulated_display(report["status"], report["displayStatus"], transport)
    atomic_write(_release_path(candidate["week"], release_id), report)
    audit.record(
        "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id, scope=canonical,
        operation=operation, target=report["target"], approval_id=report["approvalId"],
        after_state_sha256=(report.get("readback") or {}).get("messageSha256"),
        transport=report["transport"], result=report["status"], detail=report["displayStatus"],
    )
    return report


def evaluate_release_state(release_id: str, *, transport: Any, persist: bool = True) -> dict[str, Any]:
    """Classify a release's live state without writing anything.

    Returns one of ``RECOVERED_VERIFIED``, ``FAILED``, ``PARTIAL``, or
    ``UNKNOWN`` plus the evidence that produced the classification.
    """
    record, path = _release_by_id(release_id)
    candidate, _directory = load_candidate(record["candidateId"])
    scope = record.get("scope")
    evidence: dict[str, Any] = {}
    try:
        if scope == scopes.PAGE_BODY_UPDATE or scope == "page":
            page = transport.get_page(record["target"]["courseId"], record["target"]["pageId"])
            body = page.get("body") or ""
            current = sha_text(body)
            expected_after = candidate["htmlSha256"]
            backup = (record.get("backup") or {})
            before = backup.get("bodySha256")
            evidence = {"pageId": page.get("page_id") or page.get("id"), "bodySha256": current}
            if current == expected_after:
                status = "RECOVERED_VERIFIED"
                detail = "live page matches the frozen candidate"
            elif before and current == before:
                status = "FAILED"
                detail = "live page still matches the pre-release backup"
            else:
                status = "PARTIAL"
                detail = "live page matches neither the candidate nor the backup"
        elif scope in (scopes.ANNOUNCEMENT_CREATE, scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE) or scope == "announcement":
            announcement_id = (record.get("readback") or {}).get("announcementId") or (record.get("target") or {}).get("announcementId")
            if not announcement_id:
                return {"releaseId": release_id, "status": "UNKNOWN", "detail": "no announcement id is recorded", "evidence": {}}
            live = transport.get_announcement(record["target"]["courseId"], str(announcement_id))
            evidence = {"announcementId": live.get("id"), "messageSha256": sha_text(live.get("message") or ""), "title": live.get("title")}
            draft = announcements.load(record["candidateId"])
            if draft and (live.get("message") or "") == draft.get("messageHtml"):
                status = "RECOVERED_VERIFIED"
                detail = "live announcement matches the approved draft"
            else:
                status = "PARTIAL"
                detail = "live announcement does not match the approved draft"
        else:
            return {"releaseId": release_id, "status": "UNKNOWN", "detail": f"scope {scope} has no reconciliation rule", "evidence": {}}
    except Exception as exc:  # noqa: BLE001
        return {"releaseId": release_id, "status": "UNKNOWN", "detail": f"live state could not be verified ({type(exc).__name__})", "evidence": {}}

    if persist:
        record.setdefault("reconciliations", []).append({
            "at": _now(), "status": status, "detail": detail, "evidence": evidence,
        })
        atomic_write(path, record)
        audit.record(
            "RECONCILIATION_COMPLETED", week=record.get("week"), candidate_id=record.get("candidateId"),
            scope=record.get("scope"), operation=record.get("operation"), target=record.get("target"),
            after_state_sha256=evidence.get("bodySha256") or evidence.get("messageSha256"),
            transport=getattr(transport, "transport", "injected"), result=status, detail=detail,
        )
    return {"releaseId": release_id, "status": status, "detail": detail, "evidence": evidence}


def simulate_rollback(
    candidate_id: str,
    *,
    release_id: str,
    approval: dict[str, Any],
    transport: Any,
    confirmation: str,
    now: datetime | None = None,
    live: bool = False,
) -> dict[str, Any]:
    """Fake rollback from a verified backup. Never runs live in NS3-E."""
    if live:
        raise PublishingError("Live rollback is disabled in NS3-E. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    if getattr(transport, "transport", "") == "live":
        raise PublishingError("Live Canvas transport is not available in this release path. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    audit.require_healthy()
    clock = now or datetime.now(timezone.utc)
    candidate, _directory = load_candidate(candidate_id)
    phrase = f"ROLLBACK {candidate['week']} PAGE"
    if (confirmation or "").strip().upper() != phrase:
        raise PublishingError(f"Type exactly: {phrase}", code="CONFIRMATION_REQUIRED", status=409)
    record, path = _release_by_id(release_id)
    if record.get("candidateId") != candidate_id:
        raise PublishingError("release belongs to a different candidate", code="RELEASE_CANDIDATE_MISMATCH", status=409)
    backup_ref = (record.get("backup") or {}).get("path")
    if not backup_ref or not Path(backup_ref).exists():
        raise PublishingError("before-state backup is missing; rollback refused", code="BACKUP_MISSING", status=409)
    backup = json.loads(Path(backup_ref).read_text(encoding="utf-8"))
    actual_sha = sha_text(backup.get("body") or "")
    if actual_sha != backup.get("bodySha256") or actual_sha != record["backup"].get("bodySha256"):
        raise PublishingError("backup hash mismatch; rollback refused", code="BACKUP_TAMPERED", status=409)
    approval_state = approvals.validate_operation_approval(
        candidate, scopes.ROLLBACK_EXECUTE, operation=scopes.OPERATION_RESTORE_PAGE,
        now=clock, approval=approval, before_state_sha256=actual_sha,
    )
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    if str(approval.get("releaseId")) != str(release_id):
        raise PublishingError("rollback approval is bound to a different release", code="APPROVAL_INVALID", status=409)
    state = evaluate_release_state(release_id, transport=transport, persist=False)
    live_page_id = (state.get("evidence") or {}).get("pageId")
    if live_page_id is not None and str(live_page_id) != str((record.get("target") or {}).get("pageId")):
        raise PublishingError("the live page identity changed; rollback refused", code="RECOVERY_TARGET_CHANGED", status=409)
    if state["status"] == "UNKNOWN":
        raise PublishingError("current live state cannot be verified; automatic rollback refused", code="RECOVERY_STATE_UNKNOWN", status=409)
    if state["status"] == "PARTIAL":
        raise PublishingError("another change was detected on the page; manual review is required", code="RECOVERY_CONFLICT", status=409)
    if state["status"] == "FAILED":
        raise PublishingError("the release never took effect; there is nothing to roll back", code="RECOVERY_NOT_REQUIRED", status=409)
    target = record.get("target") or {}
    lock = _acquire_lock(candidate_id, scopes.ROLLBACK_EXECUTE)
    report = {
        "schemaVersion": 1, "rollbackId": f"rb-{release_id}-{uuid.uuid4().hex[:8]}", "releaseId": release_id,
        "candidateId": candidate_id, "week": candidate["week"],
        "scope": scopes.ROLLBACK_EXECUTE, "operation": scopes.OPERATION_RESTORE_PAGE,
        "startedAt": _now(), "target": target, "backupSha256": actual_sha,
        "status": "FAILED", "writeAttempted": False, "canvasWrites": 0,
        "transport": getattr(transport, "transport", "injected"), "errors": [],
    }
    try:
        approvals.consume_nonce(approval, actor="rollback")
        audit.record(
            "RECONCILIATION_STARTED", week=candidate["week"], candidate_id=candidate_id,
            scope=scopes.ROLLBACK_EXECUTE, operation=scopes.OPERATION_RESTORE_PAGE, target=target,
            approval_id=approval.get("approvalId"), before_state_sha256=actual_sha,
            transport=report["transport"], result="STARTED", detail="fake rollback from verified backup",
        )
        before_counts = dict(getattr(transport, "_write_counts", {}) or {})
        report["writeAttempted"] = True
        restore_published = bool(backup.get("published", True))
        restore_front_page = bool(backup.get("frontPage", False))
        transport.update_page(
            target["courseId"], target["pageId"], body=backup.get("body") or "",
            published=restore_published, front_page=restore_front_page,
        )
        after_counts = dict(getattr(transport, "_write_counts", {}) or {})
        report["canvasWrites"] = sum(int(after_counts.get(verb, 0)) - int(before_counts.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
        page = transport.get_page(target["courseId"], target["pageId"])
        restored = sha_text(page.get("body") or "")
        published_ok = bool(page.get("published")) is restore_published
        front_page_ok = bool(page.get("front_page")) is restore_front_page
        report["readback"] = {
            "bodySha256": restored, "matchesBackup": restored == actual_sha,
            "published": page.get("published"), "publishedRestored": published_ok,
            "frontPage": page.get("front_page"), "frontPageRestored": front_page_ok,
        }
        if restored == actual_sha and published_ok and front_page_ok:
            report["status"] = "RECOVERED_VERIFIED"
            audit.record(
                "READBACK_MATCHED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.ROLLBACK_EXECUTE, operation=scopes.OPERATION_RESTORE_PAGE, target=target,
                approval_id=approval.get("approvalId"), after_state_sha256=restored,
                transport=report["transport"], result="MATCHED", detail="rollback readback matched the backup",
            )
        else:
            report["status"] = "PARTIAL_UNKNOWN"
            report["errors"].append("rollback readback did not match the backup or the recorded page state")
            audit.record(
                "READBACK_MISMATCHED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.ROLLBACK_EXECUTE, operation=scopes.OPERATION_RESTORE_PAGE, target=target,
                approval_id=approval.get("approvalId"), after_state_sha256=restored,
                transport=report["transport"], result="MISMATCH", detail="rollback readback mismatch",
            )
    except Exception as exc:  # noqa: BLE001
        report["status"] = "PARTIAL_UNKNOWN" if report["writeAttempted"] else "FAILED"
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    finally:
        _release_lock(lock)
    report["completedAt"] = _now()
    report["displayStatus"] = {
        "RECOVERED_VERIFIED": "RECOVERED VERIFIED",
        "PARTIAL_UNKNOWN": "PARTIAL / UNKNOWN",
        "FAILED": "FAILED",
    }.get(report["status"], report["status"])
    atomic_write(RECOVERY_ROOT / release_id / f"rollback-{report['rollbackId']}.json", report)
    record.setdefault("rollbacks", []).append({"rollbackId": report["rollbackId"], "at": report["completedAt"], "status": report["status"]})
    atomic_write(path, record)
    audit.record(
        "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id,
        scope=scopes.ROLLBACK_EXECUTE, operation=scopes.OPERATION_RESTORE_PAGE, target=target,
        approval_id=approval.get("approvalId"), after_state_sha256=(report.get("readback") or {}).get("bodySha256"),
        transport=report["transport"], result=report["status"], detail="rollback finalized",
    )
    return report
