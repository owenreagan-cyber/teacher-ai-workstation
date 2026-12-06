"""Read-only Canvas target resolution for NS3-D (no writes)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing.models import PublishingError, REPO_ROOT, sha_text

HOMEROOM_COURSE_ID = 26429
OUTBOX_ROOT = Path(os.environ.get("NEWSLETTER_STUDIO_OUTBOX") or (REPO_ROOT / ".local" / "canvas" / "outbox"))
DEPLOY_ROOT = Path(os.environ.get("NEWSLETTER_STUDIO_DEPLOYMENTS") or (REPO_ROOT / ".local" / "canvas" / "deployments"))


def _course_identity() -> dict[str, Any]:
    return {"courseId": HOMEROOM_COURSE_ID, "courseName": "Homeroom", "subjectId": "homeroom", "canonicalPrefix": "NEWSLETTER"}


def expected_page_slug(week: str) -> str:
    from scripts.canvas_llm_intake import intake
    slug = intake._slug_for(week)
    if not slug:
        raise PublishingError(f"no canonical Canvas slug for {week}", code="TARGET_SLUG_MISSING")
    return slug


def _baseline_paths(week: str) -> list[Path]:
    lower = week.lower()
    paths = [OUTBOX_ROOT / lower / "baseline" / "Homeroom.json", DEPLOY_ROOT / lower / "before" / "Homeroom.json"]
    if (OUTBOX_ROOT / lower).exists():
        paths.extend(sorted((OUTBOX_ROOT / lower).glob("*/baseline/Homeroom.json")))
    return paths


def _baseline_target(path: Path, *, slug: str) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    page_url = data.get("url")
    if page_url and page_url != slug:
        return None
    page_id = data.get("page_id") or data.get("id")
    if page_id is None:
        return None
    body = data.get("body") or ""
    return {
        "course": _course_identity(), "courseId": HOMEROOM_COURSE_ID,
        "pageId": str(page_id), "pageSlug": page_url or slug, "pageTitle": data.get("title"),
        "published": data.get("published"), "frontPage": bool(data.get("front_page")),
        "evidenceSource": str(path), "liveVerified": False,
        "status": "LOCAL_READ_ONLY_BASELINE", "baselineBodySha256": sha_text(body),
        "detail": "Read-only local baseline; live identity has not been confirmed in this session.",
    }


def resolve_target(week: str, *, client: Any | None = None) -> dict[str, Any]:
    slug = expected_page_slug(week)
    if client is not None:
        try:
            found = client.find_page(HOMEROOM_COURSE_ID, slug)
            pages = client.list_pages(HOMEROOM_COURSE_ID)
        except Exception as exc:  # noqa: BLE001
            return {"course": _course_identity(), "courseId": HOMEROOM_COURSE_ID, "pageId": None,
                    "pageSlug": slug, "status": "SOURCE_UNAVAILABLE", "liveVerified": False,
                    "detail": f"read-only Canvas lookup failed ({type(exc).__name__})"}
        matches = [page for page in pages if page.get("url") == slug or (found and page.get("page_id") == found.get("page_id"))]
        if found is None:
            return {"course": _course_identity(), "courseId": HOMEROOM_COURSE_ID, "pageId": None,
                    "pageSlug": slug, "status": "TARGET_MISSING", "liveVerified": False,
                    "detail": "No existing weekly Homeroom page matched the canonical slug."}
        if len(matches) > 1:
            return {"course": _course_identity(), "courseId": HOMEROOM_COURSE_ID, "pageId": None,
                    "pageSlug": slug, "status": "TARGET_DUPLICATE", "liveVerified": False,
                    "detail": f"{len(matches)} pages matched the weekly target."}
        page = found
        body = page.get("body") or ""
        return {"course": _course_identity(), "courseId": HOMEROOM_COURSE_ID,
                "pageId": str(page.get("page_id") or page.get("id")), "pageSlug": page.get("url") or slug,
                "pageTitle": page.get("title"), "published": page.get("published"),
                "frontPage": bool(page.get("front_page")), "evidenceSource": "read-only-canvas-get",
                "liveVerified": True, "status": "LIVE_VERIFIED", "baselineBodySha256": sha_text(body),
                "detail": "Existing weekly page resolved by read-only GET."}
    for path in _baseline_paths(week):
        target = _baseline_target(path, slug=slug)
        if target:
            return target
    return {"course": _course_identity(), "courseId": HOMEROOM_COURSE_ID, "pageId": None,
            "pageSlug": slug, "status": "TARGET_UNRESOLVED", "liveVerified": False,
            "detail": "No read-only Canvas client and no matching local baseline; target identity cannot be proven."}


def validate_target(target: dict[str, Any], *, week: str) -> dict[str, Any]:
    slug = expected_page_slug(week)
    issues = []
    if target.get("courseId") != HOMEROOM_COURSE_ID:
        issues.append("course is not the Homeroom course 26429")
    if target.get("pageId") is None:
        issues.append("existing page identity is not resolved")
    if target.get("pageSlug") != slug:
        issues.append("page slug differs from the canonical weekly target")
    if target.get("frontPage") is True:
        issues.append("front-page targets require a separate explicitly approved front-page operation")
    return {"valid": not issues, "issues": issues, "slug": slug}
