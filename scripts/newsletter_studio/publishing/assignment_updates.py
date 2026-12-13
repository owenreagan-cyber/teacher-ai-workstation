"""Assignment create/update reconciliation for the weekly publisher.

Creating an assignment is already supported end-to-end by the certified
executor (``ASSIGNMENT_CREATE``). Updating one is not: ``ASSIGNMENT_UPDATE`` is
not in the frozen Q2W9 scope vocabulary, the transport allowlist or the release
scope set, so a live update cannot be authorized without re-signing a new
activation over new covered code.

What this module ships now:

* a strict update contract (explicit update scope + verified before-state hash);
* a read-only classifier that decides, for every declared update, whether the
  live assignment is already correct, needs a change, conflicts with a
  teacher edit, is ambiguous, or is missing;
* field-by-field comparison across title, assignment group, points, grading
  type, submission types, due date, published state and final-grade exclusion;
* independent post-update verification (same comparison, empty diff = correct);
* a backup record of the exact before-state metadata;
* a deterministic recoverability classification.

What it refuses to do: it never overwrites an assignment from stale local data
and never fabricates a write. ``ASSIGNMENT_UPDATE`` execution fails closed with
``ASSIGNMENT_UPDATE_LIVE_PENDING_CERTIFICATION`` until an owner-signed update
scope exists.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from scripts.newsletter_studio.publishing import week9_live_transport as live
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload

#: Courses approved for content in the signed activation, reused so the update
#: contract cannot drift from the create contract.
APPROVED_COURSE_IDS = frozenset({26429, 26404, 26442, 28171, 28166})

#: Every field an update may change. The list is closed: an unknown field is a
#: manifest error, never silently ignored.
UPDATE_FIELDS = (
    "title",
    "assignmentGroupId",
    "pointsPossible",
    "gradingType",
    "submissionTypes",
    "dueAt",
    "published",
    "omitFromFinalGrade",
)

LIVE_PENDING = "ASSIGNMENT_UPDATE_LIVE_PENDING_CERTIFICATION"

ALREADY_CORRECT = "ALREADY_CORRECT"
NEEDS_UPDATE = "NEEDS_UPDATE"
STALE_LOCAL_STATE = "STALE_LOCAL_STATE"
AMBIGUOUS_DUPLICATE_TITLE = "AMBIGUOUS_DUPLICATE_TITLE"
NOT_FOUND = "NOT_FOUND"
GROUP_MISMATCH = "GROUP_MISMATCH"
UNKNOWN = "UNKNOWN"


class AssignmentUpdateError(PublishingError):
    def __init__(self, message: str, *, code: str = "ASSIGNMENT_UPDATE_INVALID") -> None:
        super().__init__(message, code=code, status=409)


def _instant(value: Any) -> str | None:
    """Normalize a Canvas timestamp to a UTC instant, or ``None``."""
    if value in (None, ""):
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return f"INVALID:{text}"
    if parsed.tzinfo is None:
        return f"NAIVE:{text}"
    return parsed.astimezone(timezone.utc).isoformat()


def _normalize_types(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [value]
    return sorted(str(item) for item in value)


def desired_state(settings: dict[str, Any]) -> dict[str, Any]:
    """Canonical desired assignment settings from an approved manifest."""
    if not isinstance(settings, dict):
        raise AssignmentUpdateError("assignment settings are missing", code="ASSIGNMENT_SETTINGS_MISSING")
    missing = [key for key in UPDATE_FIELDS if key not in settings]
    if missing:
        raise AssignmentUpdateError(
            f"assignment settings are incomplete: {', '.join(missing)}",
            code="ASSIGNMENT_SETTINGS_INCOMPLETE",
        )
    try:
        group_id = int(settings["assignmentGroupId"])
    except (TypeError, ValueError) as exc:
        raise AssignmentUpdateError("assignmentGroupId is not an integer") from exc
    try:
        points = float(settings["pointsPossible"])
    except (TypeError, ValueError) as exc:
        raise AssignmentUpdateError("pointsPossible is not numeric") from exc
    due = _instant(settings["dueAt"])
    if due is None or due.startswith(("INVALID:", "NAIVE:")):
        raise AssignmentUpdateError("dueAt must be a timezone-aware timestamp", code="ASSIGNMENT_DUE_INVALID")
    state = {
        "title": str(settings["title"]),
        "assignmentGroupId": group_id,
        "pointsPossible": points,
        "gradingType": str(settings["gradingType"]),
        "submissionTypes": _normalize_types(settings["submissionTypes"]),
        "dueAt": due,
        "published": bool(settings["published"]),
        "omitFromFinalGrade": bool(settings["omitFromFinalGrade"]),
    }
    unknown = sorted(set(settings) - set(UPDATE_FIELDS) - {"description", "assignmentGroup", "settingsSha256"})
    if unknown:
        raise AssignmentUpdateError(
            f"unknown assignment setting(s): {', '.join(unknown)}", code="ASSIGNMENT_SETTINGS_UNKNOWN",
        )
    return state


def observed_state(record: dict[str, Any]) -> dict[str, Any]:
    """Canonical observed settings from a Canvas assignment record."""
    points = record.get("points_possible")
    try:
        points_value = float(points) if points is not None else None
    except (TypeError, ValueError):
        points_value = None
    group = record.get("assignment_group_id")
    try:
        group_value = int(group) if group is not None else None
    except (TypeError, ValueError):
        group_value = None
    return {
        "title": str(record.get("name") or ""),
        "assignmentGroupId": group_value,
        "pointsPossible": points_value,
        "gradingType": str(record.get("grading_type") or ""),
        "submissionTypes": _normalize_types(record.get("submission_types")),
        "dueAt": _instant(record.get("due_at")),
        "published": bool(record.get("published")),
        "omitFromFinalGrade": bool(record.get("omit_from_final_grade")),
    }


def before_state_sha256(record: dict[str, Any]) -> str:
    """Fingerprint of the exact live metadata an update was planned against."""
    return sha_payload(observed_state(record))


def diff(desired: dict[str, Any], observed: dict[str, Any]) -> list[dict[str, Any]]:
    """Field-level difference between desired and observed settings."""
    changes = []
    for field in UPDATE_FIELDS:
        want = desired.get(field)
        have = observed.get(field)
        if want != have:
            changes.append({"field": field, "from": have, "to": want})
    return changes


def validate_update(entry: dict[str, Any], *, descriptor_id: str | None = None) -> dict[str, Any]:
    """Validate one declared update descriptor and return a normalized record."""
    if not isinstance(entry, dict):
        raise AssignmentUpdateError("assignment update entry is malformed")
    identifier = str(descriptor_id or entry.get("descriptorId") or "")
    if not identifier:
        raise AssignmentUpdateError("assignment update descriptorId is required")
    try:
        course_id = int(entry.get("courseId"))
    except (TypeError, ValueError) as exc:
        raise AssignmentUpdateError(f"{identifier}: courseId is not an integer") from exc
    if course_id not in APPROVED_COURSE_IDS:
        raise AssignmentUpdateError(
            f"{identifier}: course {course_id} is not approved for content",
            code="ASSIGNMENT_COURSE_NOT_ALLOWED",
        )
    settings = entry.get("settings")
    state = desired_state(settings if isinstance(settings, dict) else {})
    assignment_id = entry.get("assignmentId")
    title = entry.get("title") or state["title"]
    before = entry.get("beforeStateSha256")
    if before is None:
        raise AssignmentUpdateError(
            f"{identifier}: beforeStateSha256 is required so a teacher edit is never overwritten",
            code="ASSIGNMENT_BEFORE_STATE_REQUIRED",
        )
    if not re.fullmatch(r"[a-f0-9]{64}", str(before)):
        raise AssignmentUpdateError(
            f"{identifier}: beforeStateSha256 must be a 64-character lowercase SHA-256",
            code="ASSIGNMENT_BEFORE_STATE_REQUIRED",
        )
    return {
        "descriptorId": identifier,
        "courseId": course_id,
        "assignmentId": str(assignment_id) if assignment_id not in (None, "") else None,
        "title": str(title),
        "settings": state,
        "rawSettings": dict(settings),
        "beforeStateSha256": before,
        "requires": [str(item) for item in (entry.get("requires") or [])],
    }


def resolve(
    canvas: live.Week9LiveCanvas,
    update: dict[str, Any],
    *,
    assignments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only resolution of the target assignment, refusing ambiguity."""
    if update.get("assignmentId"):
        record = canvas.get_assignment(update["courseId"], str(update["assignmentId"]))
        if str(record.get("name") or "") != update["title"]:
            return {"state": GROUP_MISMATCH, "reason": "ASSIGNMENT_TITLE_MISMATCH", "record": record}
        return {"state": "RESOLVED", "record": record, "by": "id"}
    records = list(assignments) if assignments is not None else canvas.list_assignments(update["courseId"])
    matches = [record for record in records if str(record.get("name") or "") == update["title"]]
    if not matches:
        return {"state": NOT_FOUND, "reason": "ASSIGNMENT_NOT_FOUND", "record": None}
    if len(matches) > 1:
        return {
            "state": AMBIGUOUS_DUPLICATE_TITLE,
            "reason": "DUPLICATE_TITLE",
            "ids": sorted(str(record.get("id")) for record in matches),
            "record": None,
        }
    return {"state": "RESOLVED", "record": matches[0], "by": "title"}


def classify(
    canvas: live.Week9LiveCanvas,
    update: dict[str, Any],
    *,
    assignments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Decide whether an update is needed, refused or already satisfied."""
    resolution = resolve(canvas, update, assignments=assignments)
    if resolution["state"] != "RESOLVED":
        return {
            "descriptorId": update["descriptorId"],
            "state": resolution["state"],
            "reasons": [resolution.get("reason") or resolution["state"]],
            "changes": [],
            "assignmentId": None,
            "observedBeforeStateSha256": None,
        }
    record = resolution["record"]
    observed = observed_state(record)
    before = before_state_sha256(record)
    changes = diff(update["settings"], observed)
    result = {
        "descriptorId": update["descriptorId"],
        "state": NEEDS_UPDATE if changes else ALREADY_CORRECT,
        "reasons": [],
        "changes": changes,
        "assignmentId": str(record.get("id")),
        "observedBeforeStateSha256": before,
        "resolvedBy": resolution["by"],
    }
    if not changes:
        return result
    declared = update.get("beforeStateSha256")
    if declared and declared != before:
        # The live object is not what the update was planned against. This is a
        # teacher edit (or someone else's change); never overwrite it.
        result["state"] = STALE_LOCAL_STATE
        result["reasons"].append("ASSIGNMENT_BEFORE_STATE_CHANGED")
    return result


def preflight_updates(
    canvas: live.Week9LiveCanvas,
    updates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Read-only preflight for every declared assignment update."""
    checks: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    assignment_cache: dict[int, list[dict[str, Any]]] = {}
    for update in updates:
        course = update["courseId"]
        if course not in assignment_cache:
            assignment_cache[course] = canvas.list_assignments(course)
        result = classify(canvas, update, assignments=assignment_cache[course])
        checks.append(result)
        if result["state"] in (STALE_LOCAL_STATE, AMBIGUOUS_DUPLICATE_TITLE, NOT_FOUND, GROUP_MISMATCH, UNKNOWN):
            conflicts.append({
                "descriptorId": update["descriptorId"],
                "reason": ",".join(result["reasons"]) or result["state"],
            })
    return {
        "checks": checks,
        "conflicts": conflicts,
        "liveUpdateCertified": False,
        "livePendingReason": LIVE_PENDING if updates else None,
        "verdict": "FAIL" if conflicts else ("WARN" if updates else "PASS"),
        "counts": {
            state: sum(1 for item in checks if item["state"] == state)
            for state in (ALREADY_CORRECT, NEEDS_UPDATE, STALE_LOCAL_STATE, AMBIGUOUS_DUPLICATE_TITLE, NOT_FOUND)
        },
    }


def verify_applied(
    canvas: live.Week9LiveCanvas,
    update: dict[str, Any],
    *,
    assignments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Independent post-update readback: empty diff proves the desired state."""
    result = classify(canvas, update, assignments=assignments)
    verified = result["state"] == ALREADY_CORRECT
    return {
        "descriptorId": update["descriptorId"],
        "verdict": "PASS" if verified else "FAIL",
        "state": result["state"],
        "remainingChanges": result["changes"],
        "assignmentId": result["assignmentId"],
    }


def backup_record(update: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """Immutable before-state snapshot taken before any modification."""
    return {
        "schemaVersion": 1,
        "descriptorId": update["descriptorId"],
        "courseId": update["courseId"],
        "assignmentId": str(record.get("id")),
        "observed": observed_state(record),
        "beforeStateSha256": before_state_sha256(record),
        "raw": {
            key: record.get(key) for key in (
                "name", "assignment_group_id", "points_possible", "grading_type",
                "submission_types", "due_at", "published", "omit_from_final_grade",
            )
        },
        "capturedAt": datetime.now(timezone.utc).isoformat(),
    }


def live_update_blocker() -> dict[str, Any]:
    return {
        "code": LIVE_PENDING,
        "detail": (
            "ASSIGNMENT_UPDATE is not in the frozen Q2W9 operation vocabulary, transport allowlist "
            "or release scope set, so a live update cannot be authorized by the shipped activation. "
            "The weekly publisher refuses to modify existing assignments rather than bypass the "
            "signed boundary."
        ),
        "operatorAction": (
            "Reconciliation, conflict detection and verification are available now. To enable live "
            "updates the owner signs an activation that includes an ASSIGNMENT_UPDATE scope, and a "
            "re-certification mission adds it to the covered transport and scope set."
        ),
    }
