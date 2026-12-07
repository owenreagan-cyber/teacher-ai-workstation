"""One-use in-process write capability for Newsletter Studio production releases.

The signed capability and Keychain replay authority are consumed by the release
executor. This module carries the resulting one-use authorization into the
canonical writer/client boundary so a direct ``LiveDeployClient.update_page`` or
``Phase22LiveCanvasClient.request`` cannot write with only environment variables
and a Canvas token.

Minting is token-gated and intentionally not part of the public API. The
context is process/thread-local, opaque to callers, and permits exactly one
PAGE_BODY_UPDATE PUT to the exact authorized page, with only ``wiki_page[body]``
and the authorized ``wiki_page[published]`` value.
"""
from __future__ import annotations

import hashlib
import secrets
from contextvars import ContextVar
from typing import Any

from scripts.newsletter_studio.publishing.models import PublishingError

OPERATION = "UPDATE_PAGE_BODY"
_MINT_TOKEN = object()
_CURRENT: ContextVar[dict[str, Any] | None] = ContextVar("newsletter_write_capability", default=None)


class WriteCapabilityError(PublishingError):
    def __init__(self, message: str, *, code: str = "RELEASE_CAPABILITY_REQUIRED") -> None:
        super().__init__(message, code=code, status=403)


def _mint(
    record: dict[str, Any],
    *,
    operation: str,
    course_id: int,
    page_id: str,
    page_slug: str,
    before_state_sha256: str,
    expected_published: bool,
    expected_front_page: bool,
    html_sha256: str = "",
    binding_sha256: str | None = None,
    _token: Any = None,
) -> bool:
    """Private mint hook. Only release_authority may call this."""
    if _token is not _MINT_TOKEN:
        raise WriteCapabilityError("write capability minting is not available", code="RELEASE_CAPABILITY_REQUIRED")
    if not str(html_sha256 or ""):
        raise WriteCapabilityError("write capability requires the signed candidate HTML hash", code="RELEASE_CAPABILITY_REQUIRED")
    value = {
        "token": secrets.token_hex(32),
        "authorizationId": str(record.get("authorizationId") or ""),
        "operation": str(operation),
        "courseId": int(course_id),
        "pageId": str(page_id),
        "pageSlug": str(page_slug),
        "beforeStateSha256": str(before_state_sha256),
        "htmlSha256": str(html_sha256),
        "expectedPublished": bool(expected_published),
        "expectedFrontPage": bool(expected_front_page),
        "bindingSha256": binding_sha256,
        "writerConsumed": False,
        "clientConsumed": False,
    }
    _CURRENT.set(value)
    return True


def is_armed() -> bool:
    return _CURRENT.get() is not None


def current_snapshot() -> dict[str, Any] | None:
    """Return a copy for diagnostics; never the mutable internal context."""
    value = _CURRENT.get()
    return dict(value) if value else None


def clear() -> None:
    _CURRENT.set(None)


def _match(value: dict[str, Any], *, course_id: int, page_id: str) -> None:
    if value.get("operation") != OPERATION:
        raise WriteCapabilityError("only PAGE_BODY_UPDATE is permitted", code="OPERATION_NOT_AUTHORIZED")
    if int(value.get("courseId") or 0) != int(course_id):
        raise WriteCapabilityError("write capability is bound to a different course", code="OPERATION_NOT_AUTHORIZED")
    if str(page_id) not in (str(value.get("pageId")), str(value.get("pageSlug"))):
        raise WriteCapabilityError("write capability is bound to a different page", code="OPERATION_NOT_AUTHORIZED")


def require_writer(
    *,
    course_id: int,
    page_id: str,
    before_state_sha256: str | None = None,
    expected_published: bool | None = None,
    expected_front_page: bool | None = None,
) -> bool:
    """Consume the writer phase exactly once for the authorized page."""
    value = _CURRENT.get()
    if value is None:
        raise WriteCapabilityError("a consumed signed PAGE_BODY_UPDATE capability is required")
    if value.get("writerConsumed"):
        raise WriteCapabilityError("the write capability was already used by a writer", code="RELEASE_CAPABILITY_CONSUMED")
    _match(value, course_id=course_id, page_id=page_id)
    expected_before_state = str(value.get("beforeStateSha256") or "")
    if not expected_before_state or str(before_state_sha256 or "") != expected_before_state:
        raise WriteCapabilityError("write capability before-state does not match", code="OPERATION_NOT_AUTHORIZED")
    if expected_published is not None and bool(value.get("expectedPublished")) is not bool(expected_published):
        raise WriteCapabilityError("write capability published state does not match", code="OPERATION_NOT_AUTHORIZED")
    if expected_front_page is not None and bool(value.get("expectedFrontPage")) is not bool(expected_front_page):
        raise WriteCapabilityError("write capability front-page state does not match", code="OPERATION_NOT_AUTHORIZED")
    value["writerConsumed"] = True
    return True


def require_client(*, method: str, path: str, data: dict[str, Any] | None = None) -> bool:
    """Permit exactly one body-only PAGE_BODY_UPDATE PUT after the writer phase."""
    upper = str(method or "").upper()
    if upper in ("GET", "HEAD"):
        return True
    value = _CURRENT.get()
    if value is None:
        raise WriteCapabilityError("a consumed signed PAGE_BODY_UPDATE capability is required")
    if not value.get("writerConsumed"):
        raise WriteCapabilityError("the trusted writer must consume the write capability first", code="RELEASE_CAPABILITY_REQUIRED")
    if value.get("clientConsumed"):
        raise WriteCapabilityError("the write capability was already used by the client", code="RELEASE_CAPABILITY_CONSUMED")
    if upper != "PUT":
        raise WriteCapabilityError("only PAGE_BODY_UPDATE PUT is permitted", code="OPERATION_NOT_AUTHORIZED")
    course_id = int(value.get("courseId") or 0)
    page_id = str(value.get("pageId") or "")
    page_slug = str(value.get("pageSlug") or "")
    # Canvas resolves a bare path segment as a page slug. A numeric Canvas page
    # id must use the explicit page_id:<id> form, or the PUT can target a
    # different page whose slug happens to be that number.
    allowed_paths = set()
    if page_slug:
        allowed_paths.add(f"/api/v1/courses/{course_id}/pages/{page_slug}")
    if page_id.isdigit():
        allowed_paths.add(f"/api/v1/courses/{course_id}/pages/page_id:{page_id}")
    if str(path) not in allowed_paths:
        raise WriteCapabilityError("write capability does not permit this Canvas path", code="OPERATION_NOT_AUTHORIZED")
    fields = dict(data or {})
    if "wiki_page[body]" not in fields:
        raise WriteCapabilityError("page update must include the body", code="OPERATION_NOT_AUTHORIZED")
    expected_html = str(value.get("htmlSha256") or "")
    if not expected_html:
        raise WriteCapabilityError("write capability has no candidate content binding", code="RELEASE_CAPABILITY_REQUIRED")
    body_sha = hashlib.sha256(str(fields["wiki_page[body]"]).encode("utf-8")).hexdigest()
    if body_sha != expected_html:
        raise WriteCapabilityError("page update body does not match the signed candidate", code="OPERATION_NOT_AUTHORIZED")
    for key in fields:
        if key not in ("wiki_page[body]", "wiki_page[published]"):
            raise WriteCapabilityError(f"page update field is not permitted: {key}", code="OPERATION_NOT_AUTHORIZED")
    if "wiki_page[published]" in fields:
        wanted = "true" if bool(value.get("expectedPublished")) else "false"
        if str(fields["wiki_page[published]"]).lower() != wanted:
            raise WriteCapabilityError("page update would change the published state", code="OPERATION_NOT_AUTHORIZED")
    if bool(value.get("expectedFrontPage")):
        raise WriteCapabilityError("PAGE_BODY_UPDATE cannot authorize a front page", code="OPERATION_NOT_AUTHORIZED")
    value["clientConsumed"] = True
    return True
