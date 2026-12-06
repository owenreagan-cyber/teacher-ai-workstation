"""Controlled fake-transport release and recovery preparation (NS3-D)."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.canvas_llm_deploy.client import FakeDeployClient
from scripts.newsletter_studio.publishing import announcements, approvals
from scripts.newsletter_studio.publishing.models import RECOVERY_ROOT, RELEASE_ROOT, PublishingError, _now, atomic_write, load_candidate, sha_text
from scripts.newsletter_studio.publishing.preflight import load_preflight, lock_path, validate_preflight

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
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise PublishingError("Another release is already in progress for this candidate and scope.", code="RELEASE_IN_PROGRESS", status=409) from exc
    os.write(fd, _now().encode("utf-8"))
    os.close(fd)
    return path


def _release_lock(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _latest_release(candidate_id: str, scope: str) -> dict[str, Any] | None:
    if not RELEASE_ROOT.exists():
        return None
    matches = []
    for path in RELEASE_ROOT.glob("*/rel-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("candidateId") == candidate_id and data.get("scope") == scope:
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


def execute_page_release(candidate_id: str, *, preflight_id: str, confirmation: str, transport: Any | None = None, now: datetime | None = None, live: bool = False) -> dict[str, Any]:
    if live:
        raise PublishingError("Live Canvas publication is disabled in NS3-D development mode. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    clock = now or datetime.now(timezone.utc)
    candidate, directory = load_candidate(candidate_id)
    if (confirmation or "").strip().upper() != f"PUBLISH {candidate['week']} PAGE":
        raise PublishingError(f"Type exactly: PUBLISH {candidate['week']} PAGE", code="CONFIRMATION_REQUIRED", status=409)
    preflight = load_preflight(preflight_id)
    reasons = validate_preflight(preflight, candidate, now=clock)
    if reasons:
        raise PublishingError("; ".join(reasons), code="PREFLIGHT_INVALID", status=409)
    target = preflight.get("target") or candidate.get("target") or {}
    approval_state = approvals.validate_approval(candidate, "page", now=clock, current_target=target)
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    existing = _latest_release(candidate_id, "page")
    if existing and existing.get("status") in ("PUBLISHED_VERIFIED", "PARTIAL_UNKNOWN", "FAILED"):
        raise PublishingError("A release already exists for this candidate/scope. Inspect its history before retrying.", code="RELEASE_ALREADY_EXISTS", status=409)
    if transport is None:
        transport = sandbox_transport(candidate)
    release_id = f"rel-{candidate_id}-page-{uuid.uuid4().hex[:8]}"
    lock = _acquire_lock(candidate_id, "page")
    before_counts = dict(getattr(transport, "_write_counts", {}) or {})
    report = {
        "schemaVersion": 1, "releaseId": release_id, "candidateId": candidate_id, "week": candidate["week"],
        "scope": "page", "operation": "UPDATE_PAGE", "startedAt": _now(), "target": target,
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
            "title": current.get("title"), "body": body, "bodySha256": sha_text(body), "retrievedAt": _now(),
        }
        backup_path = RELEASE_ROOT / "backups" / f"{release_id}.json"
        atomic_write(backup_path, backup)
        report["backup"] = {"path": str(backup_path), "bodySha256": backup["bodySha256"]}
        html = (directory / "newsletter.html").read_text(encoding="utf-8")
        report["writeAttempted"] = True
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
        else:
            report["status"] = "PUBLISHED_VERIFIED"
            report["displayStatus"] = DISPLAY_STATUS["PUBLISHED_VERIFIED"]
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
    atomic_write(_release_path(candidate["week"], release_id), report)
    return report


def execute_announcement_release(candidate_id: str, *, preflight_id: str, confirmation: str, transport: Any | None = None, now: datetime | None = None, live: bool = False) -> dict[str, Any]:
    if live:
        raise PublishingError("Live Canvas publication is disabled in NS3-D development mode. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    clock = now or datetime.now(timezone.utc)
    candidate, directory = load_candidate(candidate_id)
    if (confirmation or "").strip().upper() != f"PUBLISH {candidate['week']} ANNOUNCEMENT":
        raise PublishingError(f"Type exactly: PUBLISH {candidate['week']} ANNOUNCEMENT", code="CONFIRMATION_REQUIRED", status=409)
    draft = announcements.load(candidate_id)
    if not draft:
        raise PublishingError("announcement draft not found", code="ANNOUNCEMENT_NOT_FOUND", status=404)
    preflight = load_preflight(preflight_id)
    reasons = validate_preflight(preflight, candidate, now=clock)
    if reasons:
        raise PublishingError("; ".join(reasons), code="PREFLIGHT_INVALID", status=409)
    approval_state = approvals.validate_approval(candidate, "announcement", now=clock, current_announcement=draft)
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    existing = _latest_release(candidate_id, "announcement")
    if existing:
        raise PublishingError("A release already exists for this candidate/scope. Inspect its history before retrying.", code="RELEASE_ALREADY_EXISTS", status=409)
    if transport is None:
        transport = sandbox_transport(candidate)
    classification = announcements.classify(candidate_id, transport=transport)
    state = classification["classification"]
    lock = _acquire_lock(candidate_id, "announcement")
    release_id = f"rel-{candidate_id}-announcement-{uuid.uuid4().hex[:8]}"
    report = {
        "schemaVersion": 1, "releaseId": release_id, "candidateId": candidate_id, "week": candidate["week"],
        "scope": "announcement", "operation": "CREATE_ANNOUNCEMENT", "startedAt": _now(),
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
            _release_lock(lock)
            return report
        if state in ("AMBIGUOUS", "SOURCE_UNAVAILABLE"):
            raise PublishingError(classification["detail"], code="ANNOUNCEMENT_DUPLICATE_BLOCKED", status=409)
        if state == "TITLE_CHANGED_BODY":
            raise PublishingError("Same-title announcement differs; approve the reuse policy explicitly.", code="ANNOUNCEMENT_DUPLICATE_BLOCKED", status=409)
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
    if record.get("scope") != "page":
        raise PublishingError("reconciliation is implemented for page releases", code="RECONCILIATION_SCOPE")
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
