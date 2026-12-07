"""One-use in-process write capability for Newsletter Studio production releases.

The signed capability and Keychain replay authority are consumed by the release
executor. This module carries the resulting one-use authorization into the
canonical writer/client boundary so a direct ``LiveDeployClient.update_page`` or
``Phase22LiveCanvasClient.request`` cannot write with only environment variables
and a Canvas token.

The context is process/thread-local. It is minted only by
``release_authority.consume_signed_authorization(..., arm_write_capability=True)``
after the signed capability and Keychain claim succeed. The trusted writer must
consume the writer phase; the canonical HTTP client then permits exactly one
PAGE_BODY_UPDATE PUT. No other mutation method or path is allowed.
"""
from __future__ import annotations

import secrets
from contextvars import ContextVar
from typing import Any

from scripts.newsletter_studio.publishing.models import PublishingError

OPERATION = "UPDATE_PAGE_BODY"
_CURRENT: ContextVar[dict[str, Any] | None] = ContextVar("newsletter_write_capability", default=None)


class WriteCapabilityError(PublishingError):
    def __init__(self, message: str, *, code: str = "RELEASE_CAPABILITY_REQUIRED") -> None:
        super().__init__(message, code=code, status=403)


def mint(
    record: dict[str, Any],
    *,
    operation: str,
    course_id: int,
    page_id: str,
    page_slug: str,
    before_state_sha256: str,
    binding_sha256: str | None = None,
) -> dict[str, Any]:
    """Arm the one-use write context after a validated, consumed capability."""
    value = {
        "token": secrets.token_hex(32),
        "authorizationId": str(record.get("authorizationId") or ""),
        "operation": str(operation),
        "courseId": int(course_id),
        "pageId": str(page_id),
        "pageSlug": str(page_slug),
        "beforeStateSha256": str(before_state_sha256),
        "bindingSha256": binding_sha256,
        "writerConsumed": False,
        "clientConsumed": False,
    }
    _CURRENT.set(value)
    return value


def current() -> dict[str, Any] | None:
    return _CURRENT.get()


def clear() -> None:
    _CURRENT.set(None)


def _match(value: dict[str, Any], *, course_id: int, page_id: str) -> None:
    if value.get("operation") != OPERATION:
        raise WriteCapabilityError("only PAGE_BODY_UPDATE is permitted", code="OPERATION_NOT_AUTHORIZED")
    if int(value.get("courseId") or 0) != int(course_id):
        raise WriteCapabilityError("write capability is bound to a different course", code="OPERATION_NOT_AUTHORIZED")
    if str(page_id) not in (str(value.get("pageId")), str(value.get("pageSlug"))):
        raise WriteCapabilityError("write capability is bound to a different page", code="OPERATION_NOT_AUTHORIZED")


def require_writer(*, course_id: int, page_id: str, before_state_sha256: str | None = None) -> dict[str, Any]:
    """Consume the writer phase exactly once for the authorized page."""
    value = _CURRENT.get()
    if value is None:
        raise WriteCapabilityError("a consumed signed PAGE_BODY_UPDATE capability is required")
    if value.get("writerConsumed"):
        raise WriteCapabilityError("the write capability was already used by a writer", code="RELEASE_CAPABILITY_CONSUMED")
    _match(value, course_id=course_id, page_id=page_id)
    if before_state_sha256 is not None and str(value.get("beforeStateSha256")) != str(before_state_sha256):
        raise WriteCapabilityError("write capability before-state does not match", code="OPERATION_NOT_AUTHORIZED")
    value["writerConsumed"] = True
    return value


def require_client(*, method: str, path: str) -> dict[str, Any]:
    """Permit exactly one PAGE_BODY_UPDATE PUT after the writer consumed it."""
    upper = str(method or "").upper()
    if upper in ("GET", "HEAD"):
        return {}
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
    page_id = str(value.get("pageId"))
    page_slug = str(value.get("pageSlug"))
    allowed = {
        f"/api/v1/courses/{course_id}/pages/{page_id}",
        f"/api/v1/courses/{course_id}/pages/{page_slug}",
    }
    if str(path) not in allowed:
        raise WriteCapabilityError("write capability does not permit this Canvas path", code="OPERATION_NOT_AUTHORIZED")
    value["clientConsumed"] = True
    return value
