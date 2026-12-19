"""Operation-specific approval scopes for NS3-E.

NS3-D approved a whole "page" or "announcement" release. NS3-E splits that
authority into explicit, non-interchangeable operations so an approval to
change a page body can never select a front page, and an approval to create an
announcement can never update or schedule an existing one.

The legacy NS3-D scope names (``page``, ``announcement``, ``rollback``) remain
accepted so existing candidate records, preflights, and tests keep working. Each
legacy scope normalizes to exactly one canonical scope; it never widens.
"""
from __future__ import annotations

from typing import Any

from scripts.newsletter_studio.publishing.models import PublishingError

PAGE_BODY_UPDATE = "PAGE_BODY_UPDATE"
FRONT_PAGE_BODY_UPDATE = "FRONT_PAGE_BODY_UPDATE"
FRONT_PAGE_SELECTION = "FRONT_PAGE_SELECTION"
ANNOUNCEMENT_CREATE = "ANNOUNCEMENT_CREATE"
ANNOUNCEMENT_UPDATE = "ANNOUNCEMENT_UPDATE"
ANNOUNCEMENT_SCHEDULE = "ANNOUNCEMENT_SCHEDULE"
ROLLBACK_EXECUTE = "ROLLBACK_EXECUTE"

OPERATION_UPDATE_PAGE_BODY = "UPDATE_PAGE_BODY"
OPERATION_UPDATE_FRONT_PAGE_BODY = "UPDATE_FRONT_PAGE_BODY"
OPERATION_SET_FRONT_PAGE = "SET_FRONT_PAGE"
OPERATION_CREATE_ANNOUNCEMENT = "CREATE_ANNOUNCEMENT"
OPERATION_UPDATE_ANNOUNCEMENT = "UPDATE_ANNOUNCEMENT"
OPERATION_SCHEDULE_ANNOUNCEMENT = "SCHEDULE_ANNOUNCEMENT"
OPERATION_RESTORE_PAGE = "RESTORE_PAGE"

SCOPE_DEFINITIONS: dict[str, dict[str, Any]] = {
    PAGE_BODY_UPDATE: {
        "operation": OPERATION_UPDATE_PAGE_BODY,
        "capability": "page_body",
        "label": "Update the existing weekly page body",
        "legacyScope": "page",
        "ttlMinutes": 8 * 60,
        "targetBound": True,
    },
    FRONT_PAGE_BODY_UPDATE: {
        "operation": OPERATION_UPDATE_FRONT_PAGE_BODY,
        "capability": "front_page_body",
        "label": "Update the body of the existing course Front Page without changing its Front Page designation",
        "legacyScope": None,
        "ttlMinutes": 60,
        "targetBound": True,
    },
    FRONT_PAGE_SELECTION: {
        "operation": OPERATION_SET_FRONT_PAGE,
        "capability": "front_page",
        "label": "Select the course front page",
        "legacyScope": None,
        "ttlMinutes": 60,
        "targetBound": True,
    },
    ANNOUNCEMENT_CREATE: {
        "operation": OPERATION_CREATE_ANNOUNCEMENT,
        "capability": "announcement_create",
        "label": "Create one new Homeroom announcement",
        "legacyScope": "announcement",
        "ttlMinutes": 8 * 60,
        "targetBound": False,
    },
    ANNOUNCEMENT_UPDATE: {
        "operation": OPERATION_UPDATE_ANNOUNCEMENT,
        "capability": "announcement_update",
        "label": "Update an existing Homeroom announcement",
        "legacyScope": None,
        "ttlMinutes": 60,
        "targetBound": False,
    },
    ANNOUNCEMENT_SCHEDULE: {
        "operation": OPERATION_SCHEDULE_ANNOUNCEMENT,
        "capability": "announcement_schedule",
        "label": "Change an announcement delivery schedule",
        "legacyScope": None,
        "ttlMinutes": 60,
        "targetBound": False,
    },
    ROLLBACK_EXECUTE: {
        "operation": OPERATION_RESTORE_PAGE,
        "capability": "rollback",
        "label": "Restore a page from a verified before-state backup",
        "legacyScope": "rollback",
        "ttlMinutes": 30,
        "targetBound": True,
    },
}

# Legacy NS3-D scope names. Kept for stored approvals and existing callers.
LEGACY_SCOPES = {
    "page": PAGE_BODY_UPDATE,
    "announcement": ANNOUNCEMENT_CREATE,
    "rollback": ROLLBACK_EXECUTE,
}

# Operation aliases used by NS3-D records and release reports.
OPERATION_ALIASES = {
    "UPDATE_PAGE": OPERATION_UPDATE_PAGE_BODY,
    "UPDATE": OPERATION_UPDATE_PAGE_BODY,
    "UPDATE_FRONT_PAGE_BODY": OPERATION_UPDATE_FRONT_PAGE_BODY,
    "SET_FRONT_PAGE": OPERATION_SET_FRONT_PAGE,
    "CREATE_ANNOUNCEMENT": OPERATION_CREATE_ANNOUNCEMENT,
    "UPDATE_ANNOUNCEMENT": OPERATION_UPDATE_ANNOUNCEMENT,
    "SCHEDULE_ANNOUNCEMENT": OPERATION_SCHEDULE_ANNOUNCEMENT,
    "RESTORE_PAGE": OPERATION_RESTORE_PAGE,
}


def normalize_scope(scope: str | None) -> str:
    """Return the canonical scope for a stored or requested scope value."""
    value = str(scope or "").strip()
    if value in SCOPE_DEFINITIONS:
        return value
    canonical = LEGACY_SCOPES.get(value.lower())
    if canonical:
        return canonical
    raise PublishingError(f"unknown approval scope: {scope}", code="UNKNOWN_SCOPE", status=400)


def canonical_operation(operation: str | None) -> str:
    value = str(operation or "").strip().upper()
    return OPERATION_ALIASES.get(value, value)


def definition(scope: str | None) -> dict[str, Any]:
    canonical = normalize_scope(scope)
    return dict(SCOPE_DEFINITIONS[canonical], scope=canonical)


def scope_for_operation(operation: str | None) -> str:
    wanted = canonical_operation(operation)
    for scope, record in SCOPE_DEFINITIONS.items():
        if record["operation"] == wanted:
            return scope
    raise PublishingError(f"unknown publishing operation: {operation}", code="UNKNOWN_OPERATION", status=400)


def assert_operation(scope: str | None, operation: str | None) -> str:
    """Fail closed unless ``operation`` is the operation ``scope`` authorizes.

    A scope authorizes exactly one operation. There is no fallback and no
    "related operation" allowance, which is what prevents a page-body approval
    from selecting a front page or a create approval from editing an existing
    announcement.
    """
    canonical = normalize_scope(scope)
    wanted = canonical_operation(operation)
    expected = SCOPE_DEFINITIONS[canonical]["operation"]
    if wanted != expected:
        raise PublishingError(
            f"{canonical} does not authorize {wanted or 'an unspecified operation'} "
            f"(it authorizes {expected})",
            code="WRONG_OPERATION_SCOPE",
            status=409,
        )
    return wanted


def legacy_scope_for(scope: str | None) -> str | None:
    return SCOPE_DEFINITIONS[normalize_scope(scope)]["legacyScope"]


def all_scopes() -> list[str]:
    return list(SCOPE_DEFINITIONS)


def describe() -> list[dict[str, Any]]:
    return [definition(scope) for scope in all_scopes()]


def assert_scope_binding(*, scope: str, operation: str, record: dict[str, Any]) -> None:
    """Verify a stored approval record is internally consistent with its scope."""
    canonical = normalize_scope(scope)
    assert_operation(canonical, operation)
    if record.get("scope") not in (canonical, SCOPE_DEFINITIONS[canonical]["legacyScope"]):
        raise PublishingError("approval record scope does not match the requested scope", code="WRONG_OPERATION_SCOPE", status=409)
    record_operation = canonical_operation(record.get("operation"))
    if record_operation != SCOPE_DEFINITIONS[canonical]["operation"]:
        raise PublishingError("approval record operation does not match the requested operation", code="WRONG_OPERATION_SCOPE", status=409)
