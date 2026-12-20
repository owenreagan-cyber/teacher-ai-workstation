"""Announcement content verification and post-release readback (GET-only)."""
from __future__ import annotations

import hashlib
import html as html_lib
import re
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlsplit

from . import scheduling

KNOWN_CANVAS_ATTRS = ("data-api-endpoint", "data-api-returntype")
_FILE_PATH_RE = re.compile(
    r"^/(?:courses/(?P<course>\d+)/)?files/(?P<file>\d+)(?:/.*)?$"
)
_TRUSTED_CANVAS_HOSTS = {"instructure.com", "localhost", "127.0.0.1"}


def _trusted_canvas_host(host: str | None) -> bool:
    normalized = (host or "").strip().lower().rstrip(".")
    if not normalized:
        return False
    return normalized in _TRUSTED_CANVAS_HOSTS or normalized.endswith(".instructure.com")


def _canonical_file_match(url: str):
    """Return the path regex match only for trusted Canvas origins/forms."""
    if not isinstance(url, str) or not url:
        return None
    parts = urlsplit(url)
    if parts.scheme or parts.netloc:
        if parts.scheme.lower() not in ("http", "https"):
            return None
        if not _trusted_canvas_host(parts.hostname):
            return None
    return _FILE_PATH_RE.match(parts.path)


def normalize_canvas_file_url(url: str, course_id: int | str | None = None) -> str:
    """Canonicalize a trusted Canvas file URL to ``canvas-file://<course>/<file>``.

    Canvas rewrites ``/files/ID/download`` to
    ``/courses/COURSE/files/ID/download`` on readback. Both identify the same
    file. Query strings (including verifiers) are not part of identity.
    Untrusted external hosts and non-canonical paths are returned unchanged so
    they fail semantic comparison instead of being treated as equivalent.
    """
    if not url:
        return ""
    match = _canonical_file_match(url)
    if not match:
        return url
    course = match.group("course") or (str(course_id) if course_id is not None else "")
    return f"canvas-file://{course}/{match.group('file')}"


def extract_file_refs(html: str) -> list[dict[str, Any]]:
    refs = []
    for match in re.finditer(r'(?:href|src)="([^"]+)"', html or ""):
        url = html_lib.unescape(match.group(1))
        file_match = _canonical_file_match(url)
        if file_match:
            refs.append({
                "file_id": file_match.group("file"),
                "course_id": file_match.group("course"),
                "url": url,
            })
    return refs


def semantic_html(html: str, course_id: int | str) -> str:
    """Normalize only known harmless Canvas transformations."""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html or "",
                  flags=re.S | re.I)
    for attr in KNOWN_CANVAS_ATTRS:
        text = re.sub(rf'\s{re.escape(attr)}="[^"]*"', "", text, flags=re.I)

    def _link(match: re.Match) -> str:
        attr, url = match.group(1), html_lib.unescape(match.group(2))
        return f'{attr}="{normalize_canvas_file_url(url, course_id)}"'

    text = re.sub(r'(href|src)="([^"]+)"', _link, text, flags=re.I)
    text = html_lib.unescape(text)
    return re.sub(r">\s+<", "><", re.sub(r"\s+", " ", text)).strip()


def semantic_hash(html: str, course_id: int | str) -> str:
    return hashlib.sha256(semantic_html(html, course_id).encode()).hexdigest()


def compare_announcement_html(
    local_html: str,
    live_html: str,
    *,
    course_id: int,
    required_file_ids: list[str] | None = None,
) -> dict[str, Any]:
    local_sem = semantic_html(local_html, course_id)
    live_sem = semantic_html(live_html, course_id)
    local_refs = extract_file_refs(local_html)
    live_refs = extract_file_refs(live_html)
    local_file_ids = sorted({r["file_id"] for r in local_refs})
    live_file_ids = sorted({r["file_id"] for r in live_refs})
    required = sorted(set(required_file_ids or []))

    reasons = []
    if local_sem != live_sem:
        reasons.append("semantic content drift")
    if local_file_ids != live_file_ids:
        reasons.append("canvas file reference set changed")
    if any(r["course_id"] and str(r["course_id"]) != str(course_id) for r in live_refs):
        reasons.append("canvas file course mismatch")
    if required and not set(required).issubset(set(live_file_ids)):
        reasons.append("required canvas file id missing")

    return {
        "ok": not reasons,
        "reasons": reasons,
        "local_semantic_sha256": hashlib.sha256(local_sem.encode()).hexdigest(),
        "live_semantic_sha256": hashlib.sha256(live_sem.encode()).hexdigest(),
        "local_file_ids": local_file_ids,
        "live_file_ids": live_file_ids,
        "required_file_ids": required,
    }


def build_status_record(
    *,
    course_id: int,
    announcement_id: int | str,
    title: str,
    content_hash: str,
    created_at: str | None,
    intended_delayed_post_at: str | None,
    timezone_name: str = "America/New_York",
    lifecycle_state: str = scheduling.SCHEDULED_PENDING,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "course_id": course_id,
        "announcement_id": announcement_id,
        "title": title,
        "content_hash": content_hash,
        "created_at": created_at,
        "intended_delayed_post_at": intended_delayed_post_at,
        "timezone": timezone_name,
        "last_verified_at": None,
        "lifecycle_state": lifecycle_state,
        "evidence": evidence or {},
        "checks": {
            "scheduled_successfully": lifecycle_state == scheduling.SCHEDULED_PENDING,
            "release_time_elapsed": False,
            "canvas_release_confirmed": lifecycle_state == scheduling.POSTED_VERIFIED,
            "student_visibility_independently_confirmed": False,
            "delivery_independently_verified": False,
        },
    }


def verify_scheduled_announcement(
    record: dict[str, Any],
    *,
    fetch: Callable[[int, int | str], dict[str, Any] | None],
    local_html: str,
    now: datetime | None = None,
    authoritative_release_evidence: dict[str, Any] | None = None,
    required_file_ids: list[str] | None = None,
    resource_probe: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Fresh GET readback and lifecycle decision for one announcement."""
    now = now or datetime.now(timezone.utc)
    live = fetch(int(record["course_id"]), record["announcement_id"])
    exists = live is not None
    title_ok = exists and (live.get("title") or "") == record["title"]
    content = (compare_announcement_html(
        local_html, live.get("message") or "", course_id=int(record["course_id"]),
        required_file_ids=required_file_ids)
        if exists else {"ok": False, "reasons": ["announcement missing"]})

    release = scheduling._parse(record.get("intended_delayed_post_at"))
    release_elapsed = bool(release and now >= release)

    result = scheduling.evaluate_announcement_lifecycle(
        now=now,
        exists=exists,
        published=(live or {}).get("published"),
        delayed_post_at=(live or {}).get("delayed_post_at"),
        posted_at=(live or {}).get("posted_at"),
        created_at=(live or {}).get("created_at"),
        intended_release_at=record.get("intended_delayed_post_at"),
        fresh_readback=True,
        content_matches=bool(title_ok and content["ok"]),
        identity_verified=bool(exists and title_ok),
        authoritative_release_evidence=authoritative_release_evidence,
    )

    state = result["state"]
    if release_elapsed and state in (scheduling.SCHEDULED_PENDING,):
        state = scheduling.RELEASE_TIME_ELAPSED

    record = dict(record)
    record["last_verified_at"] = now.isoformat()
    record["lifecycle_state"] = state
    record["evidence"] = {
        **result["evidence"],
        "title_matches": title_ok,
        "content": content,
        "release_time_elapsed": release_elapsed,
        "resource_probe": resource_probe is not None,
    }
    record["checks"] = {
        "scheduled_successfully": bool(live and (live.get("delayed_post_at") or "") ==
                                      (record.get("intended_delayed_post_at") or "")),
        "release_time_elapsed": release_elapsed,
        "canvas_release_confirmed": state == scheduling.POSTED_VERIFIED,
        "student_visibility_independently_confirmed": state == scheduling.POSTED_VERIFIED,
        "delivery_independently_verified": state == scheduling.POSTED_VERIFIED,
    }
    if resource_probe and content.get("live_file_ids"):
        record["evidence"]["resources_accessible"] = all(
            resource_probe(file_id) for file_id in content["live_file_ids"])
    return record


def command_self_test() -> int:
    local = ('<p><a href="https://canvas.instructure.com/files/6120828/download?verifier=1">'
             'PDF</a></p>')
    live = ('<p><a href="https://canvas.instructure.com/courses/26404/files/6120828/download?verifier=1" '
            'data-api-endpoint="https://canvas.instructure.com/api/v1/courses/26404/files/6120828" '
            'data-api-returntype="File">PDF</a></p>')
    result = compare_announcement_html(local, live, course_id=26404,
                                       required_file_ids=["6120828"])
    assert result["ok"], result
    assert result["local_file_ids"] == ["6120828"]

    bad = compare_announcement_html(local, live.replace("6120828", "9999999"),
                                    course_id=26404)
    assert not bad["ok"]

    other = compare_announcement_html(local, live.replace("courses/26404", "courses/28171"),
                                      course_id=26404)
    assert not other["ok"]

    # External hosts with matching /files/ID paths are not equivalent Canvas URLs.
    for spoof in (
        "https://evil.example/files/6120828/download?verifier=1",
        "https://evil.example/courses/26404/files/6120828/download?verifier=1",
        "https://evil.example/phish/files/6120828",
    ):
        spoofed = f'<p><a href="{spoof}">PDF</a></p>'
        assert not compare_announcement_html(
            local, spoofed, course_id=26404, required_file_ids=["6120828"]
        )["ok"], spoof

    # Relative canonical Canvas paths remain allowed.
    relative = '<p><a href="/files/6120828/download">PDF</a></p>'
    live_relative = '<p><a href="/courses/26404/files/6120828/download">PDF</a></p>'
    assert compare_announcement_html(
        relative, live_relative, course_id=26404, required_file_ids=["6120828"]
    )["ok"]

    print("PASS announcement verification self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
