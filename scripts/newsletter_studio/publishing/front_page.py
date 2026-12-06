"""Independent front-page selection operation (NS3-E, simulation only).

Selecting a course front page is never a side effect of a page-body update. It
has its own scope (``FRONT_PAGE_SELECTION``), its own preflight, its own
approval, its own release record, and its own confirmation phrase.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from scripts.newsletter_studio.publishing import approvals, audit, scopes
from scripts.newsletter_studio.publishing.models import (
    PREFLIGHT_ROOT,
    RELEASE_ROOT,
    PublishingError,
    _now,
    atomic_write,
    durable_exclusive_write,
    load_candidate,
)
from scripts.newsletter_studio.publishing.preflight import lock_path

PREFLIGHT_TTL_MINUTES = 15
DISPLAY_STATUS = {
    "FRONT_PAGE_VERIFIED": "SIMULATED VERIFIED — FRONT PAGE",
    "ALREADY_FRONT_PAGE": "ALREADY FRONT PAGE — NO WRITE",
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


def _check(checks: list[dict[str, Any]], check_id: str, status: str, label: str, detail: str = "") -> None:
    checks.append({"id": check_id, "status": status, "label": label, "detail": detail})


def _acquire_lock(candidate_id: str, scope: str) -> Any:
    path = lock_path(candidate_id, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        durable_exclusive_write(path, {"startedAt": _now()})
    except FileExistsError as exc:
        raise PublishingError("Another release is already in progress for this candidate and scope.", code="RELEASE_IN_PROGRESS", status=409) from exc
    return path


def _release_lock(path: Any) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def front_page_state(transport: Any, course_id: int) -> dict[str, Any]:
    pages = transport.list_pages(course_id)
    front = [page for page in pages if page.get("front_page")]
    if len(front) > 1:
        return {"status": "AMBIGUOUS TARGET", "count": len(front), "pageIds": [str(page.get("page_id") or page.get("id")) for page in front]}
    if not front:
        return {"status": "NONE", "count": 0, "pageId": None, "slug": None}
    page = front[0]
    return {
        "status": "KNOWN",
        "count": 1,
        "pageId": str(page.get("page_id") or page.get("id")),
        "slug": page.get("url"),
        "title": page.get("title"),
    }


def run_front_page_preflight(
    candidate_id: str,
    *,
    transport: Any,
    explicit_request: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    clock = now or datetime.now(timezone.utc)
    candidate, _directory = load_candidate(candidate_id)
    checks: list[dict[str, Any]] = []
    before_writes = dict(getattr(transport, "_write_counts", {}) or {})
    _check(checks, "candidate-frozen", "PASS" if candidate.get("status") == "FROZEN" else "FAIL", "Candidate is frozen", str(candidate.get("status")))
    target = candidate.get("target") or {}
    course_id = target.get("courseId")
    _check(checks, "course-identity", "PASS" if course_id == 26429 else "FAIL", "Homeroom course", str(course_id))
    _check(checks, "explicit-request", "PASS" if explicit_request else "FAIL", "Front-page change is explicit", "requested by the teacher" if explicit_request else "not requested")

    page = None
    try:
        pages = transport.list_pages(course_id)
        matches = [item for item in pages if str(item.get("page_id") or item.get("id")) == str(target.get("pageId"))]
    except Exception as exc:  # noqa: BLE001
        matches = []
        _check(checks, "target-read", "FAIL", "Target page readable", f"{type(exc).__name__}")
    if len(matches) > 1:
        _check(checks, "target-identity", "FAIL", "Exact target page identity", f"{len(matches)} pages matched")
    elif not matches:
        _check(checks, "target-identity", "FAIL", "Exact target page identity", "target page not found")
    else:
        page = matches[0]
        same = page.get("url") == target.get("pageSlug") and page.get("title") == target.get("pageTitle")
        _check(checks, "target-identity", "PASS" if same else "FAIL", "Exact target page identity",
               f"page {page.get('page_id') or page.get('id')} · {page.get('url')}")
        _check(checks, "target-course", "PASS" if page.get("course_id") in (None, course_id) else "FAIL", "Target belongs to the Homeroom course", str(page.get("course_id")))

    state = front_page_state(transport, course_id)
    _check(checks, "current-front-page", "PASS" if state["status"] in ("KNOWN", "NONE") else "FAIL", "Current front page is known",
           state.get("pageId") or "no page is currently the front page")
    already = state.get("pageId") == str(target.get("pageId"))

    approval_state = approvals.validate_operation_approval(
        candidate, scopes.FRONT_PAGE_SELECTION,
        operation=scopes.OPERATION_SET_FRONT_PAGE,
        now=clock,
        target={**target, "currentFrontPageId": state.get("pageId")},
        require_unused_nonce=True,
    )
    _check(checks, "scope-approval", "PASS" if approval_state["valid"] else "FAIL", "FRONT_PAGE_SELECTION approval",
           "; ".join(approval_state["reasons"]) or "valid")
    lock = lock_path(candidate_id, scopes.FRONT_PAGE_SELECTION)
    _check(checks, "concurrency-lock", "FAIL" if lock.exists() else "PASS", "Release concurrency lock", "another release is in progress" if lock.exists() else "clear")

    after_writes = dict(getattr(transport, "_write_counts", {}) or {})
    writes = sum(int(after_writes.get(verb, 0)) - int(before_writes.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
    _check(checks, "preflight-read-only", "PASS" if writes == 0 else "FAIL", "Preflight performed no Canvas write", str(writes))
    ready = not any(item["status"] == "FAIL" for item in checks)
    preflight_id = f"pf-{candidate_id}-{scopes.FRONT_PAGE_SELECTION}-{uuid.uuid4().hex[:8]}"
    report = {
        "schemaVersion": 1,
        "preflightId": preflight_id,
        "candidateId": candidate_id,
        "candidateManifestHash": candidate["manifestHash"],
        "candidateHtmlSha256": candidate["htmlSha256"],
        "contentHash": candidate["contentHash"],
        "week": candidate["week"],
        "scope": scopes.FRONT_PAGE_SELECTION,
        "operation": scopes.OPERATION_SET_FRONT_PAGE,
        "createdAt": clock.isoformat(),
        "expiresAt": (clock + timedelta(minutes=PREFLIGHT_TTL_MINUTES)).isoformat(),
        "ready": ready,
        "checks": checks,
        "failures": [item for item in checks if item["status"] == "FAIL"],
        "warnings": [item for item in checks if item["status"] == "WARN"],
        "target": target,
        "currentFrontPage": state,
        "alreadyFrontPage": already,
        "approvalId": (approval_state.get("approval") or {}).get("approvalId"),
        "approvalValid": approval_state["valid"],
        "canvasWrites": 0,
    }
    path = PREFLIGHT_ROOT / f"{preflight_id}.json"
    atomic_write(path, report)
    report["path"] = str(path)
    audit.record(
        "PREFLIGHT_PASSED" if ready else "PREFLIGHT_FAILED",
        week=candidate["week"], candidate_id=candidate_id, scope=scopes.FRONT_PAGE_SELECTION,
        operation=scopes.OPERATION_SET_FRONT_PAGE, target=target,
        approval_id=report["approvalId"], transport=getattr(transport, "transport", "injected"),
        before_state_sha256=state.get("pageId"), result="PASS" if ready else "FAIL",
        detail=f"front-page preflight {'passed' if ready else 'blocked'}",
    )
    return report


def execute_front_page_release(
    candidate_id: str,
    *,
    preflight_id: str,
    confirmation: str,
    transport: Any,
    now: datetime | None = None,
    live: bool = False,
) -> dict[str, Any]:
    if live:
        raise PublishingError("Live Canvas publication is disabled in NS3-E. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    if getattr(transport, "transport", "") == "live":
        raise PublishingError("Live Canvas transport is not available in this release path. No write was attempted.", code="LIVE_WRITES_DISABLED", status=403)
    audit.require_healthy()
    clock = now or datetime.now(timezone.utc)
    candidate, _directory = load_candidate(candidate_id)
    if (confirmation or "").strip().upper() != f"SET {candidate['week']} FRONT PAGE":
        raise PublishingError(f"Type exactly: SET {candidate['week']} FRONT PAGE", code="CONFIRMATION_REQUIRED", status=409)
    from scripts.newsletter_studio.publishing.preflight import load_preflight, validate_preflight

    preflight = load_preflight(preflight_id)
    reasons = validate_preflight(preflight, candidate, now=clock)
    if reasons:
        raise PublishingError("; ".join(reasons), code="PREFLIGHT_INVALID", status=409)
    if preflight.get("scope") != scopes.FRONT_PAGE_SELECTION:
        raise PublishingError("preflight does not cover front-page selection", code="WRONG_PREFLIGHT_SCOPE", status=409)
    target = preflight.get("target") or candidate.get("target") or {}
    state_before = front_page_state(transport, target["courseId"])
    approval_state = approvals.validate_operation_approval(
        candidate, scopes.FRONT_PAGE_SELECTION,
        operation=scopes.OPERATION_SET_FRONT_PAGE,
        now=clock,
        target={**target, "currentFrontPageId": state_before.get("pageId")},
    )
    if not approval_state["valid"]:
        raise PublishingError("; ".join(approval_state["reasons"]), code="APPROVAL_INVALID", status=409)
    if state_before.get("status") == "AMBIGUOUS TARGET":
        raise PublishingError("Current front page is ambiguous; resolve before any change.", code="FRONT_PAGE_AMBIGUOUS", status=409)

    release_id = f"rel-{candidate_id}-front-page-{uuid.uuid4().hex[:8]}"
    lock = _acquire_lock(candidate_id, scopes.FRONT_PAGE_SELECTION)
    before_writes = dict(getattr(transport, "_write_counts", {}) or {})
    report = {
        "schemaVersion": 1, "releaseId": release_id, "candidateId": candidate_id, "week": candidate["week"],
        "scope": scopes.FRONT_PAGE_SELECTION, "operation": scopes.OPERATION_SET_FRONT_PAGE,
        "startedAt": _now(), "target": target, "preflightId": preflight_id,
        "approvalId": approval_state["approval"]["approvalId"], "writeAttempted": False,
        "readback": None, "status": "FAILED", "displayStatus": DISPLAY_STATUS["FAILED"],
        "errors": [], "canvasWrites": 0, "transport": getattr(transport, "transport", "injected"),
        "beforeFrontPage": state_before,
    }
    try:
        if state_before.get("pageId") == str(target.get("pageId")):
            report["status"] = "ALREADY_FRONT_PAGE"
            report["displayStatus"] = DISPLAY_STATUS["ALREADY_FRONT_PAGE"]
            report["completedAt"] = _now()
            atomic_write(RELEASE_ROOT / candidate["week"] / f"{release_id}.json", report)
            audit.record(
                "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.FRONT_PAGE_SELECTION, operation=scopes.OPERATION_SET_FRONT_PAGE,
                target=target, approval_id=report["approvalId"], transport=report["transport"],
                result="ALREADY_FRONT_PAGE", detail="page was already the front page; no write",
            )
            return report
        approvals.consume_nonce(approval_state["approval"], actor="front-page-release")
        audit.record(
            "OPERATION_ATTEMPTED", week=candidate["week"], candidate_id=candidate_id,
            scope=scopes.FRONT_PAGE_SELECTION, operation=scopes.OPERATION_SET_FRONT_PAGE,
            target=target, approval_id=report["approvalId"], transport=report["transport"],
            before_state_sha256=state_before.get("pageId"), result="ATTEMPTED",
            detail="fake front-page selection",
        )
        report["writeAttempted"] = True
        transport.set_front_page(target["courseId"], target["pageId"])
        after = front_page_state(transport, target["courseId"])
        ok = after.get("pageId") == str(target.get("pageId")) and after.get("count") == 1
        after_writes = dict(getattr(transport, "_write_counts", {}) or {})
        report["canvasWrites"] = sum(int(after_writes.get(verb, 0)) - int(before_writes.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
        report["readback"] = after
        if ok:
            report["status"] = "FRONT_PAGE_VERIFIED"
            report["displayStatus"] = DISPLAY_STATUS["FRONT_PAGE_VERIFIED"]
            audit.record(
                "READBACK_MATCHED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.FRONT_PAGE_SELECTION, operation=scopes.OPERATION_SET_FRONT_PAGE,
                target=target, approval_id=report["approvalId"], transport=report["transport"],
                after_state_sha256=after.get("pageId"), result="MATCHED",
                detail="front-page readback matched the requested page",
            )
        else:
            report["status"] = "PARTIAL_UNKNOWN"
            report["displayStatus"] = DISPLAY_STATUS["PARTIAL_UNKNOWN"]
            report["errors"].append("front-page readback did not match the requested page")
            report["reconciliationRequired"] = True
            audit.record(
                "READBACK_MISMATCHED", week=candidate["week"], candidate_id=candidate_id,
                scope=scopes.FRONT_PAGE_SELECTION, operation=scopes.OPERATION_SET_FRONT_PAGE,
                target=target, approval_id=report["approvalId"], transport=report["transport"],
                after_state_sha256=after.get("pageId"), result="MISMATCH",
                detail="front-page readback mismatch",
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
    if report["status"].endswith("_VERIFIED") and getattr(transport, "transport", "") != "live" and "SIMULATED" not in report["displayStatus"]:
        report["displayStatus"] = f"SIMULATED VERIFIED — {report['displayStatus']}"
    atomic_write(RELEASE_ROOT / candidate["week"] / f"{release_id}.json", report)
    audit.record(
        "RELEASE_FINALIZED", week=candidate["week"], candidate_id=candidate_id,
        scope=scopes.FRONT_PAGE_SELECTION, operation=scopes.OPERATION_SET_FRONT_PAGE,
        target=target, approval_id=report["approvalId"], transport=report["transport"],
        after_state_sha256=(report.get("readback") or {}).get("pageId"),
        result=report["status"], detail=report["displayStatus"],
    )
    return report
