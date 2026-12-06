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
    "list_assignment_groups",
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
        course = view.get_course(course_id)
        course_ok = int(course.get("id") or 0) == course_id
        report["course"] = {
            "status": STATUS_COURSE_VERIFIED if course_ok else STATUS_TARGET_MISMATCH,
            "courseId": course.get("id"),
            "courseName": course.get("name"),
            "workflowState": course.get("workflow_state"),
        }
        _check(checks, "course-identity", "PASS" if course_ok else "FAIL", "Homeroom course identity",
               f"{course.get('name')} · state {course.get('workflow_state')}")

        found = view.find_page(course_id, slug)
        pages = view.list_pages(course_id)
        matches = [page for page in pages if page.get("url") == slug]
        if found is None and not matches:
            report["page"] = {"status": STATUS_TARGET_MISMATCH, "detail": "No page matches the canonical weekly slug."}
            _check(checks, "page-identity", "FAIL", "Weekly page identity", "no page matched the canonical slug")
        elif len(matches) > 1:
            report["page"] = {"status": STATUS_AMBIGUOUS_TARGET, "matches": len(matches)}
            _check(checks, "page-identity", "FAIL", "Weekly page identity", f"{len(matches)} pages share the canonical slug")
        else:
            page = matches[0] if matches else found
            page_id = str(page.get("page_id") or page.get("id"))
            body = page.get("body") or ""
            report["page"] = {
                "status": STATUS_PAGE_VERIFIED,
                "pageId": page_id,
                "pageSlug": page.get("url") or slug,
                "pageTitle": page.get("title"),
                "published": page.get("published"),
                "bodySha256": sha_text(body),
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
            report["frontPage"] = {
                "status": STATUS_FRONT_PAGE_VERIFIED,
                "frontPageKnown": True,
                "frontPageSet": current is not None,
                "currentFrontPageId": str((current or {}).get("page_id") or (current or {}).get("id") or "") or None,
                "currentFrontPageSlug": (current or {}).get("url"),
                "targetIsFrontPage": bool(current and report["page"].get("pageId") == str(current.get("page_id") or current.get("id"))),
            }
            _check(checks, "front-page", "PASS", "Current front page",
                   report["frontPage"]["currentFrontPageId"] or "no page is set as the front page")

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
    report["liveVerified"] = bool(is_live and writes == 0 and report["page"].get("status") == STATUS_PAGE_VERIFIED)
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
