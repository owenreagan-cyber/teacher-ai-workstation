"""Read-only Canvas target verification for NS3-E.

This module can only issue GET-style calls. It wraps the existing authorized
GET-only client in a guard that refuses every mutation method, records
provenance, and never labels a saved fixture as live-verified.

Status vocabulary (exact, reused by the UI and status scripts):

    COURSE VERIFIED
    PAGE VERIFIED
    FRONT PAGE VERIFIED
    ANNOUNCEMENT TARGET VERIFIED
    SOURCE UNAVAILABLE
    TARGET MISMATCH
    AMBIGUOUS TARGET

``liveVerified`` is true only when the evidence came from an authorized Canvas
read in this session. A fixture run can be useful and green, but it is reported
as ``evidence: "fixture"`` and ``liveVerified: false``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from scripts.newsletter_studio.publishing import targets
from scripts.newsletter_studio.publishing.models import (
    PUBLISH_ROOT,
    PublishingError,
    _now,
    atomic_write,
    sha_text,
)

VERIFICATION_ROOT = PUBLISH_ROOT / "verification"

STATUS_COURSE_VERIFIED = "COURSE VERIFIED"
STATUS_PAGE_VERIFIED = "PAGE VERIFIED"
STATUS_FRONT_PAGE_VERIFIED = "FRONT PAGE VERIFIED"
STATUS_ANNOUNCEMENT_VERIFIED = "ANNOUNCEMENT TARGET VERIFIED"
STATUS_SOURCE_UNAVAILABLE = "SOURCE UNAVAILABLE"
STATUS_TARGET_MISMATCH = "TARGET MISMATCH"
STATUS_AMBIGUOUS_TARGET = "AMBIGUOUS TARGET"

MUTATION_METHODS = (
    "update_page", "set_front_page", "create_announcement", "update_announcement",
    "create_assignment", "update_assignment", "delete_page", "request", "post",
    "put", "patch", "delete",
)
READ_METHODS = (
    "get_course", "find_page", "list_pages", "get_page", "list_announcements",
    "get_announcement", "list_active_announcements", "list_assignments",
    "list_assignment_groups", "get_course_strict", "find_page_strict",
    "list_pages_strict",
)


class ReadOnlyViolation(PublishingError):
    def __init__(self, method: str) -> None:
        super().__init__(
            f"read-only verification refused mutation method {method}",
            code="READ_ONLY_VIOLATION",
            status=403,
        )


class ReadOnlyCanvasView:
    """Narrow GET-only facade over an existing Canvas client."""

    def __init__(self, client: Any) -> None:
        object.__setattr__(self, "_client", client)
        object.__setattr__(self, "_issued", [])

    def __getattr__(self, name: str) -> Any:
        if name in MUTATION_METHODS:
            raise ReadOnlyViolation(name)
        if name not in READ_METHODS:
            raise ReadOnlyViolation(name)
        self._issued.append(name)
        return getattr(self._client, name)

    def issued(self) -> list[str]:
        return list(self._issued)


def _write_counts(client: Any) -> dict[str, int]:
    counts = getattr(client, "_write_counts", None)
    return dict(counts) if isinstance(counts, dict) else {}


def _check(checks: list[dict[str, Any]], check_id: str, status: str, label: str, detail: str = "") -> None:
    checks.append({"id": check_id, "status": status, "label": label, "detail": detail})


def _read(view: ReadOnlyCanvasView, strict_name: str, soft_name: str, *args: Any) -> Any:
    """Use the strict GET variant when available so a failure never reads as absent."""
    client = view._client  # noqa: SLF001 - deliberate narrow access in this adapter
    if hasattr(client, strict_name):
        return getattr(view, strict_name)(*args)
    return getattr(view, soft_name)(*args)


def _announcement_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "title": item.get("title"),
        "published": item.get("published"),
        "delayedPostAt": item.get("delayed_post_at"),
        "postedAt": item.get("posted_at"),
        "messageSha256": sha_text(item.get("message") or ""),
    }


def verify_target(
    week: str,
    *,
    client: Any | None = None,
    announcement_title: str | None = None,
    evidence: str | None = None,
    now: datetime | None = None,
    cache: bool = True,
) -> dict[str, Any]:
    """Build a read-only verification report for one week's Canvas target."""
    clock = now or datetime.now(timezone.utc)
    slug = targets.expected_page_slug(week)
    checks: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "schemaVersion": 1,
        "week": week,
        "verifiedAt": clock.isoformat(),
        "expectedSlug": slug,
        # Evidence must be declared explicitly. A client alone never proves a
        # live Canvas read; an injected fake is fixture evidence by default.
        "evidence": evidence or ("fixture" if client is not None else "none"),
        "liveVerified": False,
        "redacted": True,
        "checks": checks,
        "course": {"status": STATUS_SOURCE_UNAVAILABLE},
        "page": {"status": STATUS_SOURCE_UNAVAILABLE},
        "frontPage": {"status": STATUS_SOURCE_UNAVAILABLE},
        "announcement": {"status": STATUS_SOURCE_UNAVAILABLE},
        "targetStatus": STATUS_SOURCE_UNAVAILABLE,
        "canvasWrites": 0,
        "sourceClient": type(client).__name__ if client is not None else None,
        "detail": "",
    }
    if evidence is not None and evidence not in ("live", "fixture", "none"):
        report["evidence"] = "none"
        report["detail"] = f"unrecognised evidence class: {evidence}"
        _check(checks, "source", "FAIL", "Read-only Canvas source", report["detail"])
        return _finalize(report, cache=False, client=None)
    if client is None:
        report["detail"] = "No authorized read-only Canvas client is available in this session."
        _check(checks, "source", "NOT_RUN", "Read-only Canvas source", report["detail"])
        return _finalize(report, cache=cache, client=None)

    view = ReadOnlyCanvasView(client)
    before = _write_counts(client)
    is_live = bool(report["evidence"] == "live")
    try:
        course_id = targets.HOMEROOM_COURSE_ID
        course = _read(view, "get_course_strict", "get_course", course_id)
        if not isinstance(course, dict):
            raise RuntimeError("course GET returned no object")
        course_ok = int(course.get("id") or 0) == course_id
        report["course"] = {
            "status": STATUS_COURSE_VERIFIED if course_ok else STATUS_TARGET_MISMATCH,
            "courseId": course.get("id"),
            "courseName": course.get("name"),
            "workflowState": course.get("workflow_state"),
        }
        _check(checks, "course-identity", "PASS" if course_ok else "FAIL", "Homeroom course identity",
               f"{course.get('name')} · state {course.get('workflow_state')}")

        found = _read(view, "find_page_strict", "find_page", course_id, slug)
        pages = _read(view, "list_pages_strict", "list_pages", course_id)
        matches = [page for page in pages if page.get("url") == slug]
        if found is None and not matches:
            report["page"] = {"status": STATUS_TARGET_MISMATCH, "detail": "No page matches the canonical weekly slug."}
            _check(checks, "page-identity", "FAIL", "Weekly page identity", "no page matched the canonical slug")
        elif len(matches) > 1:
            report["page"] = {"status": STATUS_AMBIGUOUS_TARGET, "matches": len(matches)}
            _check(checks, "page-identity", "FAIL", "Weekly page identity", f"{len(matches)} pages share the canonical slug")
        else:
            # The page index omits the body; the direct page GET carries it. Use
            # the direct object when it is the same page the index matched, so a
            # content fingerprint is never an empty-string hash.
            page = matches[0] if matches else found
            if isinstance(found, dict) and matches:
                found_id = str(found.get("page_id") or found.get("id") or "")
                match_id = str(matches[0].get("page_id") or matches[0].get("id") or "")
                if found_id and found_id == match_id and found.get("url") == slug:
                    page = found
            page_id = str(page.get("page_id") or page.get("id"))
            body = page.get("body") or ""
            report["page"] = {
                "status": STATUS_PAGE_VERIFIED,
                "pageId": page_id,
                "pageSlug": page.get("url") or slug,
                "pageTitle": page.get("title"),
                "published": page.get("published"),
                "hideFromStudents": page.get("hide_from_students"),
                "updatedAt": page.get("updated_at"),
                "publishAt": page.get("publish_at"),
                "bodySha256": sha_text(body),
                "bodyLength": len(body),
                "bodyPresent": bool(body),
            }
            _check(checks, "page-identity", "PASS", "Weekly page identity",
                   f"page {page_id} · published {page.get('published')} · title {page.get('title')}")
            _check(checks, "page-content", "PASS" if body else "WARN", "Current page content fingerprint",
                   str(report["page"]["bodySha256"])[:16])

        front_pages = [page for page in pages if page.get("front_page")]
        if len(front_pages) > 1:
            report["frontPage"] = {"status": STATUS_AMBIGUOUS_TARGET, "matches": len(front_pages)}
            _check(checks, "front-page", "FAIL", "Current front page", f"{len(front_pages)} pages report front_page")
        else:
            current = front_pages[0] if front_pages else None
            pages_truncated = len(pages) >= 100
            report["frontPage"] = {
                "status": STATUS_FRONT_PAGE_VERIFIED,
                "frontPageKnown": not pages_truncated,
                "pagesTruncated": pages_truncated,
                "frontPageSet": current is not None,
                "currentFrontPageId": str((current or {}).get("page_id") or (current or {}).get("id") or "") or None,
                "currentFrontPageSlug": (current or {}).get("url"),
                "targetIsFrontPage": bool(current and report["page"].get("pageId") == str(current.get("page_id") or current.get("id"))),
            }
            _check(checks, "front-page", "PASS" if not pages_truncated else "WARN", "Current front page",
                   (report["frontPage"]["currentFrontPageId"] or "no page is set as the front page")
                   + (" (page index hit the 100-item read limit; front-page state is not proven)" if pages_truncated else ""))

        try:
            live_announcements = view.list_announcements(course_id)
        except Exception as exc:  # noqa: BLE001
            report["announcement"] = {"status": STATUS_SOURCE_UNAVAILABLE, "detail": f"announcement lookup failed ({type(exc).__name__})"}
            _check(checks, "announcements", "WARN", "Announcement read", report["announcement"]["detail"])
        else:
            summaries = [_announcement_summary(item) for item in live_announcements if item.get("course_id") in (None, course_id)]
            same_title = [item for item in summaries if announcement_title and (item.get("title") or "") == announcement_title]
            if len(same_title) > 1:
                status = STATUS_AMBIGUOUS_TARGET
            else:
                status = STATUS_ANNOUNCEMENT_VERIFIED
            report["announcement"] = {
                "status": status,
                "liveCount": len(summaries),
                "sameTitleCount": len(same_title),
                "requestedTitle": announcement_title,
                "matches": same_title[:10],
            }
            _check(checks, "announcements", "PASS" if status == STATUS_ANNOUNCEMENT_VERIFIED else "FAIL",
                   "Announcement duplicate metadata", f"{len(same_title)} same-title announcement(s) of {len(summaries)} total")
    except Exception as exc:  # noqa: BLE001
        report["detail"] = f"Read-only Canvas verification failed ({type(exc).__name__})."
        _check(checks, "source", "FAIL", "Read-only Canvas source", report["detail"])
        report["targetStatus"] = STATUS_SOURCE_UNAVAILABLE
        report["liveVerified"] = False
        return _finalize(report, cache=cache, client=client)

    writes = sum(int(_write_counts(client).get(verb, 0)) - int(before.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
    report["canvasWrites"] = writes
    _check(checks, "read-only", "PASS" if writes == 0 else "FAIL", "Verification performed no Canvas write", str(writes))
    report["liveVerified"] = bool(
        is_live
        and writes == 0
        and report["page"].get("status") == STATUS_PAGE_VERIFIED
        and report["page"].get("bodyPresent") is True
    )
    report["requests"] = view.issued()
    return _finalize(report, cache=cache, client=client)


def _finalize(report: dict[str, Any], *, cache: bool, client: Any | None) -> dict[str, Any]:
    page_status = (report.get("page") or {}).get("status")
    course_status = (report.get("course") or {}).get("status")
    announcement_status = (report.get("announcement") or {}).get("status")
    if page_status == STATUS_AMBIGUOUS_TARGET or announcement_status == STATUS_AMBIGUOUS_TARGET:
        report["targetStatus"] = STATUS_AMBIGUOUS_TARGET
    elif page_status == STATUS_TARGET_MISMATCH or course_status == STATUS_TARGET_MISMATCH:
        report["targetStatus"] = STATUS_TARGET_MISMATCH
    elif page_status == STATUS_PAGE_VERIFIED and course_status == STATUS_COURSE_VERIFIED:
        report["targetStatus"] = STATUS_PAGE_VERIFIED
    else:
        report["targetStatus"] = STATUS_SOURCE_UNAVAILABLE
    if not report.get("detail"):
        report["detail"] = (
            f"{report['targetStatus']} from {report['evidence']} evidence"
            if report["targetStatus"] != STATUS_SOURCE_UNAVAILABLE
            else "Verified against a local read-only source; live Canvas identity is not proven."
        )
    report["verificationClass"] = "LIVE" if report.get("liveVerified") else ("FIXTURE" if report["evidence"] == "fixture" else "LOCAL")
    if cache and client is not None and report.get("evidence") in ("live", "fixture"):
        VERIFICATION_ROOT.mkdir(parents=True, exist_ok=True)
        atomic_write(VERIFICATION_ROOT / f"{_safe_week(report['week'])}.json", report)
    return report


def _safe_week(week: str) -> str:
    import re

    value = str(week or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9-]{1,32}", value):
        raise PublishingError("invalid week code for verification cache", code="BAD_WEEK", status=400)
    return value


def load_cached(week: str) -> dict[str, Any] | None:
    import json

    path = VERIFICATION_ROOT / f"{_safe_week(week)}.json"
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def open_live_readonly_client() -> tuple[Any | None, str]:
    """Open the existing authorized GET-only Canvas client.

    This is the only place NS3-E touches the credential loader, and callers must
    opt in explicitly. Failure is reported as SOURCE UNAVAILABLE, never retried
    with invented credentials.
    """
    try:
        from scripts.canvas_llm_intake.canvas_readonly import CanvasReadOnly
    except Exception as exc:  # noqa: BLE001
        return None, f"read-only client import failed ({type(exc).__name__})"
    try:
        return CanvasReadOnly.from_env(), ""
    except Exception as exc:  # noqa: BLE001
        return None, f"authorized read-only credentials are unavailable ({type(exc).__name__})"


def verification_summary(week: str, *, live: bool = False) -> dict[str, Any]:
    """Report the latest verification without performing a network call by default."""
    cached = load_cached(week)
    if cached:
        cached = dict(cached)
        cached["servedFromCache"] = True
        return cached
    report = verify_target(week, client=None, evidence="none")
    report["servedFromCache"] = False
    return report


def _cli(argv: list[str]) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Read-only Canvas target verification (NS3-E)")
    parser.add_argument("--week", default="Q2W9")
    parser.add_argument("--live", action="store_true", help="use the existing authorized GET-only Canvas connection")
    parser.add_argument("--announcement-title", default=None)
    args = parser.parse_args(argv)
    if args.live:
        client, error = open_live_readonly_client()
        if client is None:
            print(json.dumps({"week": args.week, "evidence": "live", "targetStatus": STATUS_SOURCE_UNAVAILABLE, "liveVerified": False, "detail": error}, indent=2))
            return 1
        report = verify_target(args.week, client=client, evidence="live", announcement_title=args.announcement_title)
    else:
        report = verification_summary(args.week)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("targetStatus") != STATUS_SOURCE_UNAVAILABLE else 1


if __name__ == "__main__":  # pragma: no cover
    import sys

    raise SystemExit(_cli(sys.argv[1:]))


# --------------------------------------------------------------------------- NS3-F target contract


CONTRACT_ROOT = VERIFICATION_ROOT / "contracts"
CONTRACT_SCHEMA = 1

CONTRACT_STATUS_VERIFIED = "VERIFIED_TARGET"
CONTRACT_STATUS_BLOCKED = "BLOCKED"


def build_target_contract(
    report: dict[str, Any],
    *,
    expected_operation: str = "UPDATE_PAGE_BODY",
) -> dict[str, Any]:
    """Bind a live verification report into one narrow target contract.

    The contract is the only object a verified freeze should use. It records the
    exact course, page, front-page state, content fingerprint, verification time,
    provenance, and the operation the evidence supports.
    """
    blockers: list[str] = []
    course = report.get("course") or {}
    page = report.get("page") or {}
    front = report.get("frontPage") or {}
    if report.get("evidence") != "live" or report.get("liveVerified") is not True:
        blockers.append("target identity was not verified from live read-only Canvas evidence")
    if course.get("status") != STATUS_COURSE_VERIFIED:
        blockers.append("Homeroom course identity is not verified")
    if page.get("status") != STATUS_PAGE_VERIFIED:
        blockers.append("weekly page identity is not verified")
    if not page.get("pageId") or not page.get("pageSlug"):
        blockers.append("page id or slug is missing")
    if page.get("bodyPresent") is not True:
        blockers.append("current page body fingerprint is missing")
    if front.get("status") != STATUS_FRONT_PAGE_VERIFIED:
        blockers.append("current front page is not verified")
    if front.get("status") == STATUS_FRONT_PAGE_VERIFIED and front.get("frontPageKnown") is not True:
        blockers.append("current front page state is unknown (page index was truncated)")
    contract_body = {
        "schemaVersion": CONTRACT_SCHEMA,
        "week": report.get("week"),
        "courseId": course.get("courseId"),
        "courseName": course.get("courseName"),
        "courseWorkflowState": course.get("workflowState"),
        "courseIdentitySource": "config/curriculum/canvas-course-mappings.json#currentProduction.homeroom",
        "pageId": page.get("pageId"),
        "pageSlug": page.get("pageSlug"),
        "pageTitle": page.get("pageTitle"),
        "published": page.get("published"),
        "hideFromStudents": page.get("hideFromStudents"),
        "pageUpdatedAt": page.get("updatedAt"),
        "bodySha256": page.get("bodySha256"),
        "bodyLength": page.get("bodyLength"),
        "frontPage": bool(front.get("targetIsFrontPage")),
        "frontPageKnown": bool(front.get("frontPageKnown")),
        "currentFrontPageId": front.get("currentFrontPageId"),
        "currentFrontPageSlug": front.get("currentFrontPageSlug"),
        "frontPageSelectionRequired": not bool(front.get("targetIsFrontPage")),
        "verifiedAt": report.get("verifiedAt"),
        "evidence": report.get("evidence"),
        "liveVerified": bool(report.get("liveVerified")),
        "provenance": "authorized read-only Canvas GET; zero writes",
        "expectedOperation": expected_operation,
        "status": CONTRACT_STATUS_BLOCKED if blockers else CONTRACT_STATUS_VERIFIED,
        "blockers": blockers,
    }
    contract_body["contractFingerprint"] = sha_text(
        "|".join(str(contract_body.get(key)) for key in (
            "week", "courseId", "pageId", "pageSlug", "pageTitle", "bodySha256",
            "frontPage", "currentFrontPageId", "verifiedAt",
        ))
    )
    contract_body["contractId"] = f"tc-{report.get('week', '').lower()}-{contract_body['contractFingerprint'][:12]}"
    return contract_body


def verify_contract(
    contract: dict[str, Any],
    *,
    client: Any,
    now: datetime | None = None,
    cache: bool = False,
) -> dict[str, Any]:
    """Re-read the live target and prove the contract is still current.

    Any identity, front-page, published, or content change invalidates the
    contract. The check is GET-only and reports its own write count.
    """
    clock = now or datetime.now(timezone.utc)
    reasons: list[str] = []
    if contract.get("status") != CONTRACT_STATUS_VERIFIED:
        return {"valid": False, "reasons": ["contract is not in VERIFIED_TARGET state"], "observed": {}}
    view = ReadOnlyCanvasView(client)
    before = _write_counts(client)
    observed: dict[str, Any] = {}
    try:
        course_id = int(contract.get("courseId") or 0)
        course = _read(view, "get_course_strict", "get_course", course_id)
        if not isinstance(course, dict) or int(course.get("id") or 0) != course_id:
            reasons.append("course identity changed")
        found = _read(view, "find_page_strict", "find_page", course_id, str(contract.get("pageSlug") or ""))
        if not isinstance(found, dict):
            reasons.append("target page is no longer readable")
        else:
            observed = {
                "pageId": str(found.get("page_id") or found.get("id") or ""),
                "pageSlug": found.get("url"),
                "pageTitle": found.get("title"),
                "published": found.get("published"),
                "bodySha256": sha_text(found.get("body") or ""),
                "frontPage": bool(found.get("front_page")),
            }
            if observed["pageId"] != str(contract.get("pageId")):
                reasons.append("page id changed")
            if observed["pageSlug"] != contract.get("pageSlug"):
                reasons.append("page slug changed")
            if observed["pageTitle"] != contract.get("pageTitle"):
                reasons.append("page title changed")
            if observed["published"] != contract.get("published"):
                reasons.append("published state changed")
            if observed["bodySha256"] != contract.get("bodySha256"):
                reasons.append("page body changed after verification")
            if observed["frontPage"] is not bool(contract.get("frontPage")):
                reasons.append("front-page membership changed after verification")
        pages = _read(view, "list_pages_strict", "list_pages", course_id)
        current_front = [page for page in pages if page.get("front_page")]
        if len(current_front) > 1:
            reasons.append("current front page is ambiguous")
        else:
            front_id = str((current_front[0] if current_front else {}).get("page_id") or "") or None
            if front_id != contract.get("currentFrontPageId"):
                reasons.append("the current front page changed after verification")
    except Exception as exc:  # noqa: BLE001
        reasons.append(f"live re-verification failed ({type(exc).__name__})")
    writes = sum(int(_write_counts(client).get(verb, 0)) - int(before.get(verb, 0)) for verb in ("POST", "PUT", "PATCH", "DELETE"))
    if writes:
        reasons.append(f"re-verification performed {writes} Canvas write(s)")
    result = {
        "valid": not reasons,
        "reasons": reasons,
        "observed": observed,
        "checkedAt": clock.isoformat(),
        "canvasWrites": writes,
        "contractId": contract.get("contractId"),
    }
    if cache and result["valid"]:
        CONTRACT_ROOT.mkdir(parents=True, exist_ok=True)
        atomic_write(CONTRACT_ROOT / f"{_safe_week(str(contract.get('week')))}.json", contract)
    return result


def load_contract(week: str) -> dict[str, Any] | None:
    import json

    path = CONTRACT_ROOT / f"{_safe_week(week)}.json"
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def save_contract(contract: dict[str, Any]) -> Path:
    CONTRACT_ROOT.mkdir(parents=True, exist_ok=True)
    path = CONTRACT_ROOT / f"{_safe_week(str(contract.get('week')))}.json"
    atomic_write(path, contract)
    return path
