"""Manifest-driven weekly teaching-plan contract for the GOLD weekly publisher.

The weekly publisher does not invent curriculum. A week must exist in the
canonical Canvas export calendar (``instructional-weeks-2026-2027.json``), and
every deployment target must come from an owner-authored week plan file:

    .local/newsletter-studio/week-plans/<WEEK>.json

Override the directory with ``NS_WEEK_PLAN_ROOT``.

Plan format (``schemaVersion`` 1) is the frozen Stage C content manifest plus an
approval envelope, so the proven executor path can consume it unchanged:

    {
      "schemaVersion": 1,
      "week": "Q3W1",
      "stage": "content",
      "status": "DRAFT" | "APPROVED",
      "timezone": "America/New_York",
      "weekWindow": {"startUtc": "...", "endUtc": "..."},
      "ownerApproval": {"approvedBy": "...", "approvedAt": "...", "planSha256": "..."},
      "releaseEpoch": 1,
      "recoveryEvidenceSha256": null,
      "supersedes": [],
      "assets": [{"filename": "...", "mime": "image/png", "size": 123,
                  "sha256": "...", "folderPath": "...", "parentFolderPath": "..."}],
      "descriptors": [
        {"descriptorId": "page:Math", "scope": "PAGE_BODY_UPDATE",
         "courseId": 26404, "payloadFile": "payloads/math.html",
         "payloadSha256": "...",
         "target": {"pageId": "798083", "slug": "q3w1-...", "title": "Q3W1 ...",
                    "published": true, "frontPage": false, "beforeSha256": "..."}},
        {"descriptorId": "assignment:math:lesson-61", "scope": "ASSIGNMENT_CREATE",
         "courseId": 26404, "payloadSha256": "...",
         "target": {"title": "...", "assignmentGroupId": 60321,
                    "assignmentGroup": "Math 5", "settingsSha256": "...",
                    "settings": {...}}},
        {"descriptorId": "announcement:create:math", "scope": "ANNOUNCEMENT_CREATE",
         "courseId": 26404, "payloadFile": "payloads/ann-math.txt",
         "payloadSha256": "...",
         "target": {"title": "...", "messageSha256": "...", "published": true},
         "scheduleUtc": "2026-12-15T13:00:00+00:00"},
        {"descriptorId": "frontpage:homeroom", "scope": "FRONT_PAGE_SELECTION",
         "courseId": 26429, "payloadSha256": "...",
         "target": {"pageId": "...", "slug": "...", "title": "...",
                    "previousFrontPageId": "..."}}
      ]
    }

Approval binds the exact future content: ``ownerApproval.planSha256`` must equal
the SHA-256 of the plan with the ``ownerApproval`` object removed. A draft plan
can be preflighted and previewed, but never published.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import release_authority as ed25519
from scripts.newsletter_studio.publishing import release_scope as scope_module
from scripts.newsletter_studio.publishing import week9_live_authority as authority
from scripts.newsletter_studio.publishing import weekly_build
from scripts.newsletter_studio.publishing.models import REPO_ROOT, PublishingError, sha_payload

SCHEMA_VERSION = 1
TIMEZONE = "America/New_York"
WEEK_RE = re.compile(r"Q[1-4]W(?:[1-9]|1[0-2])")
DESCRIPTOR_RE = re.compile(r"[A-Za-z][A-Za-z0-9._:-]{1,80}")
HEX64_RE = re.compile(r"[a-f0-9]{64}")
STANDALONE_PLAN_TYPE = "single-page-update"
STANDALONE_RELEASE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,80}")
PAGE_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
STANDALONE_TARGET_FIELDS = (
    "pageId", "slug", "title", "published", "frontPage", "beforeSha256", "afterSha256",
)

CALENDAR_PATH = REPO_ROOT / "config" / "curriculum" / "canvas" / "instructional-weeks-2026-2027.json"
PLAN_ROOT = Path(os.environ.get("NS_WEEK_PLAN_ROOT") or (REPO_ROOT / ".local" / "newsletter-studio" / "week-plans"))

# Reuse the authority's constants instead of duplicating them, so the plan
# validator and the signed capability surface can never drift apart.
CONTENT_SCOPES = scope_module.CONTENT_SCOPES
APPROVED_COURSE_IDS = authority.APPROVED_COURSE_IDS
APPROVAL_ALGORITHM = "ed25519"
STATUS_DRAFT = "DRAFT"
STATUS_APPROVED = "APPROVED"


class WeekPlanError(PublishingError):
    def __init__(self, message: str, *, code: str = "WEEK_PLAN_INVALID") -> None:
        super().__init__(message, code=code, status=409)


def _calendar() -> dict[str, Any]:
    try:
        document = json.loads(CALENDAR_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WeekPlanError("canonical instructional-week calendar is unreadable", code="CALENDAR_UNAVAILABLE") from exc
    weeks = document.get("weeks")
    if not isinstance(weeks, list) or not weeks:
        raise WeekPlanError("canonical instructional-week calendar is malformed", code="CALENDAR_UNAVAILABLE")
    return document


def week_codes() -> list[str]:
    return [str(item.get("code")) for item in _calendar()["weeks"] if item.get("code")]


def week_record(week: str) -> dict[str, Any]:
    """Return the canonical calendar record for an exact week code.

    A week that is not in the owner-provided Canvas export is refused. This is
    how the publisher avoids inventing school weeks (for example ``Q2W10`` does
    not exist: quarter 2 ends at ``Q2W9``).
    """
    if not WEEK_RE.fullmatch(str(week or "")):
        raise WeekPlanError(f"week code {week!r} is not a valid school-week code", code="WEEK_CODE_INVALID")
    for item in _calendar()["weeks"]:
        if str(item.get("code")) == week:
            return dict(item)
    raise WeekPlanError(
        f"week {week} is not present in the canonical 2026-2027 instructional calendar",
        code="WEEK_NOT_IN_CANONICAL_CALENDAR",
    )


def canonical_slug(week: str) -> str:
    record = week_record(week)
    source = str(record.get("sourcePath") or "")
    slug = Path(source).stem
    if not slug:
        raise WeekPlanError(f"no canonical Canvas slug for {week}", code="WEEK_SLUG_MISSING")
    return slug


def canonical_title(week: str) -> str:
    return str(week_record(week).get("pageTitle") or "")


def plan_path(week: str, *, root: str | Path | None = None) -> Path:
    if not WEEK_RE.fullmatch(str(week or "")):
        raise WeekPlanError(f"week code {week!r} is not valid", code="WEEK_CODE_INVALID")
    base = Path(root) if root else PLAN_ROOT
    return base / f"{week}.json"


def plan_fingerprint(plan: dict[str, Any]) -> str:
    """Fingerprint the deployment content.

    ``status`` and ``ownerApproval`` are excluded: the approval should bind what
    will be deployed, not the draft/approved bookkeeping flag. This is what lets
    an owner preview a draft and then approve and publish it.
    """
    body = {
        key: value for key, value in plan.items()
        if key not in ("ownerApproval", "status")
    }
    return sha_payload(body)


def approval_payload(
    plan: dict[str, Any],
    *,
    approved_by: str,
    approved_at: str,
    orchestrator_sha256: str | None = None,
) -> bytes:
    """Signed approval envelope: content + the orchestrator that will deploy it."""
    body = {
        "week": str(plan.get("week") or ""),
        "planSha256": plan_fingerprint(plan),
        "approvedBy": approved_by,
        "approvedAt": approved_at,
        "orchestratorSha256": orchestrator_sha256 or weekly_build.orchestrator_sha256(),
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_approval(
    plan: dict[str, Any],
    *,
    approved_by: str,
    approved_at: str,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return an ownerApproval envelope signed by the pinned release key."""
    private = Path(private_key_path) if private_key_path else ed25519.PRIVATE_KEY_PATH
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    if not private.exists():
        raise WeekPlanError("the owner release private key is not installed", code="APPROVAL_KEY_MISSING")
    if not public.exists():
        raise WeekPlanError("the pinned release public key is not installed", code="APPROVAL_KEY_MISSING")
    orchestrator = weekly_build.orchestrator_sha256()
    payload = approval_payload(
        plan, approved_by=approved_by, approved_at=approved_at, orchestrator_sha256=orchestrator,
    )
    signature = ed25519._sign(payload, private)
    if ed25519._verify(payload, signature, public):
        raise WeekPlanError("the approval signature does not match the pinned key", code="APPROVAL_KEY_MISMATCH")
    return {
        "approvedBy": approved_by,
        "approvedAt": approved_at,
        "planSha256": plan_fingerprint(plan),
        "orchestratorSha256": orchestrator,
        "signatureAlgorithm": APPROVAL_ALGORITHM,
        "keyId": ed25519._public_key_id(public.read_text(encoding="utf-8")),
        "signature": signature,
    }


def verify_approval(plan: dict[str, Any], *, public_key_path: str | Path | None = None) -> list[str]:
    approval = plan.get("ownerApproval")
    if not isinstance(approval, dict):
        return ["an APPROVED plan requires a signed ownerApproval"]
    public = Path(public_key_path) if public_key_path else ed25519.PUBLIC_KEY_PATH
    if not public.exists():
        return ["the pinned release public key is not installed"]
    reasons: list[str] = []
    if str(approval.get("approvedBy") or "") == "":
        reasons.append("ownerApproval.approvedBy is required")
    if _parse_ts(approval.get("approvedAt")) is None:
        reasons.append("ownerApproval.approvedAt must be timezone-aware")
    if approval.get("signatureAlgorithm") != APPROVAL_ALGORITHM:
        reasons.append("ownerApproval.signatureAlgorithm must be ed25519")
    try:
        expected_key = ed25519._public_key_id(public.read_text(encoding="utf-8"))
    except OSError:
        return ["the pinned release public key is unreadable"]
    if approval.get("keyId") != expected_key:
        reasons.append("ownerApproval.keyId does not match the pinned release key")
    approved_orchestrator = str(approval.get("orchestratorSha256") or "")
    if not HEX64_RE.fullmatch(approved_orchestrator):
        reasons.append("ownerApproval.orchestratorSha256 is missing or malformed")
    elif approved_orchestrator != weekly_build.orchestrator_sha256():
        reasons.append(
            "the orchestrator changed after approval; the owner must re-approve the current code"
        )
    payload = approval_payload(
        plan,
        approved_by=str(approval.get("approvedBy") or ""),
        approved_at=str(approval.get("approvedAt") or ""),
        orchestrator_sha256=approved_orchestrator or None,
    )
    reasons.extend(ed25519._verify(payload, str(approval.get("signature") or ""), public))
    return reasons


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _require_hex64(value: Any, field: str, reasons: list[str]) -> None:
    if not HEX64_RE.fullmatch(str(value or "")):
        reasons.append(f"{field} must be a 64-character lowercase SHA-256")


def validate_standalone_plan(
    plan: dict[str, Any], *,
    require_approved: bool = False,
    public_key_path: str | Path | None = None,
) -> list[str]:
    """Validate one standalone special-page release manifest.

    A standalone page is never represented as a weekly agenda page. It binds
    exactly one approved Front Page body update: exact course, page identity,
    before-state hash, approved after-state hash, one descriptor, one signed
    activation path, and one signed owner approval.
    """
    reasons: list[str] = []
    if not isinstance(plan, dict):
        return ["plan is not a JSON object"]
    if plan.get("planType") != STANDALONE_PLAN_TYPE:
        reasons.append(f"planType must be {STANDALONE_PLAN_TYPE}")
    if plan.get("schemaVersion") != SCHEMA_VERSION:
        reasons.append(f"schemaVersion must be {SCHEMA_VERSION}")
    release_id = str(plan.get("week") or "")
    if not STANDALONE_RELEASE_RE.fullmatch(release_id):
        reasons.append("week/release identifier is invalid")
    if str(plan.get("stage") or "") != scope_module.FRONT_PAGE_BODY:
        reasons.append(f"stage must be {scope_module.FRONT_PAGE_BODY}")
    status = str(plan.get("status") or "")
    if status not in (STATUS_DRAFT, STATUS_APPROVED):
        reasons.append("status must be DRAFT or APPROVED")
    if str(plan.get("timezone") or TIMEZONE) != TIMEZONE:
        reasons.append(f"timezone must be {TIMEZONE}")
    epoch = plan.get("releaseEpoch", 1)
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch != 1:
        reasons.append("standalone page releaseEpoch must be 1")
    if plan.get("recoveryEvidenceSha256") not in (None, ""):
        reasons.append("standalone page release cannot carry recovery evidence")
    if plan.get("supersedes"):
        reasons.append("standalone page release cannot supersede an earlier release")
    if plan.get("assets") not in ([], None):
        reasons.append("standalone page release cannot declare assets")
    if plan.get("assignmentUpdates") not in ([], None):
        reasons.append("standalone page release cannot declare assignment updates")
    activation_path = str(plan.get("activationPath") or "")
    if not activation_path or any(ch.isspace() for ch in activation_path):
        reasons.append("activationPath is required and must not contain whitespace")

    target = plan.get("target")
    if not isinstance(target, dict) or not target:
        reasons.append("target is missing")
        target = {}
    course_id = target.get("courseId")
    if isinstance(course_id, bool) or not isinstance(course_id, int) or course_id not in APPROVED_COURSE_IDS:
        reasons.append(f"target course {course_id!r} is not an approved course")
    if not str(target.get("pageId") or "").isdigit():
        reasons.append("target pageId must be numeric")
    if not PAGE_SLUG_RE.fullmatch(str(target.get("slug") or "")):
        reasons.append("target slug is invalid")
    if not str(target.get("title") or "").strip():
        reasons.append("target title is required")
    if target.get("published") is not True:
        reasons.append("target published must be true")
    if target.get("frontPage") is not True:
        reasons.append("target frontPage must be true")
    _require_hex64(target.get("beforeSha256"), "target.beforeSha256", reasons)
    _require_hex64(target.get("afterSha256"), "target.afterSha256", reasons)

    descriptors = plan.get("descriptors")
    if not isinstance(descriptors, list) or len(descriptors) != 1:
        reasons.append("standalone page release requires exactly one descriptor")
        descriptors = []
    seen: set[str] = set()
    for index, entry in enumerate(descriptors):
        label = f"descriptor[{index}]"
        if not isinstance(entry, dict):
            reasons.append(f"{label} is not an object")
            continue
        descriptor_id = str(entry.get("descriptorId") or "")
        if not DESCRIPTOR_RE.fullmatch(descriptor_id):
            reasons.append(f"{label} descriptorId is invalid")
        if descriptor_id in seen:
            reasons.append(f"{label} repeats descriptorId {descriptor_id}")
        seen.add(descriptor_id)
        scope = str(entry.get("scope") or "")
        if scope != authority.FRONT_PAGE_BODY_UPDATE:
            reasons.append(
                f"{descriptor_id or label} scope must be {authority.FRONT_PAGE_BODY_UPDATE}; "
                "generic PAGE_BODY_UPDATE cannot target a Front Page"
            )
            continue
        entry_course = entry.get("courseId")
        if isinstance(entry_course, bool) or not isinstance(entry_course, int) or entry_course not in APPROVED_COURSE_IDS:
            reasons.append(f"{descriptor_id or label} course {entry_course!r} is not an approved course")
        elif entry_course != course_id:
            reasons.append(f"{descriptor_id or label} course does not match the target course")
        _require_hex64(entry.get("payloadSha256"), f"{descriptor_id or label} payloadSha256", reasons)
        if str(entry.get("payloadSha256") or "") != str(target.get("afterSha256") or ""):
            reasons.append(f"{descriptor_id or label} payloadSha256 must equal target.afterSha256")
        payload_file = str(entry.get("payloadFile") or "")
        if not payload_file or Path(payload_file).is_absolute() or ".." in Path(payload_file).parts:
            reasons.append(f"{descriptor_id or label} payloadFile must be a safe relative path")
        entry_target = entry.get("target")
        if not isinstance(entry_target, dict) or not entry_target:
            reasons.append(f"{descriptor_id or label} target is missing")
            entry_target = {}
        for field in STANDALONE_TARGET_FIELDS:
            if field not in entry_target:
                reasons.append(f"{descriptor_id or label} target is missing {field}")
            elif entry_target.get(field) != target.get(field):
                reasons.append(f"{descriptor_id or label} target.{field} does not match the plan target")
        for reason in authority._validate_target_shape(scope, entry_target):
            reasons.append(f"{descriptor_id or label}: {reason}")
        if str(entry_course) != str(course_id):
            reasons.append(f"{descriptor_id or label} target course binding mismatch")

    approval = plan.get("ownerApproval")
    if status == STATUS_APPROVED:
        if str((approval or {}).get("planSha256") or "") != plan_fingerprint(plan):
            reasons.append(
                "ownerApproval.planSha256 does not match the current plan content; "
                "re-approve after any edit"
            )
        reasons.extend(verify_approval(plan, public_key_path=public_key_path))
    elif require_approved:
        reasons.append("the plan is not APPROVED by the owner")
    return reasons


def validate_plan(plan: dict[str, Any], *, week: str | None = None, require_approved: bool = False) -> list[str]:
    """Return every structural problem. An empty list means the plan is valid."""
    reasons: list[str] = []
    if not isinstance(plan, dict):
        return ["plan is not a JSON object"]
    if plan.get("planType") == STANDALONE_PLAN_TYPE:
        if week is not None:
            reasons.append(
                "a standalone special-page plan cannot be validated or published as a weekly plan; "
                "use front_page_release"
            )
            return reasons
        reasons.extend(validate_standalone_plan(plan, require_approved=require_approved))
        return reasons
    declared_week = str(plan.get("week") or "")
    if week and declared_week != week:
        reasons.append(f"plan week {declared_week!r} does not match the requested week {week!r}")
    if not WEEK_RE.fullmatch(declared_week):
        reasons.append("plan week is not a valid school-week code")
        return reasons
    try:
        record = week_record(declared_week)
        slug = canonical_slug(declared_week)
        title = canonical_title(declared_week)
    except WeekPlanError as exc:
        return [str(exc)]
    if plan.get("schemaVersion") != SCHEMA_VERSION:
        reasons.append(f"schemaVersion must be {SCHEMA_VERSION}")
    if str(plan.get("stage") or "") != "content":
        reasons.append("stage must be 'content'")
    status = str(plan.get("status") or "")
    if status not in (STATUS_DRAFT, STATUS_APPROVED):
        reasons.append("status must be DRAFT or APPROVED")
    if str(plan.get("timezone") or TIMEZONE) != TIMEZONE:
        reasons.append(f"timezone must be {TIMEZONE}")

    window = plan.get("weekWindow")
    if not isinstance(window, dict):
        reasons.append("weekWindow is required")
    else:
        start, end = _parse_ts(window.get("startUtc")), _parse_ts(window.get("endUtc"))
        if start is None or end is None:
            reasons.append("weekWindow must contain timezone-aware startUtc and endUtc")
        elif end <= start:
            reasons.append("weekWindow endUtc must be after startUtc")

    epoch = plan.get("releaseEpoch", 1)
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 1:
        reasons.append("releaseEpoch must be a positive integer")
    if epoch and epoch > 1:
        if not plan.get("supersedes"):
            reasons.append("a later releaseEpoch requires recovery evidence in supersedes")
        _require_hex64(plan.get("recoveryEvidenceSha256"), "recoveryEvidenceSha256", reasons)
        recovery_dir = plan.get("recoveryDir")
        if not recovery_dir:
            reasons.append("a later releaseEpoch requires recoveryDir pointing at the recovery journal")
        elif not (REPO_ROOT / str(recovery_dir)).exists() and not Path(str(recovery_dir)).exists():
            reasons.append(f"recoveryDir does not exist: {recovery_dir}")
    elif plan.get("supersedes"):
        reasons.append("releaseEpoch 1 cannot supersede an earlier recovery")

    descriptors = plan.get("descriptors")
    if not isinstance(descriptors, list) or not descriptors:
        reasons.append("descriptors must be a non-empty list")
        descriptors = []
    seen: set[str] = set()
    sanitized: dict[str, str] = {}
    for index, entry in enumerate(descriptors):
        label = f"descriptor[{index}]"
        if not isinstance(entry, dict):
            reasons.append(f"{label} is not an object")
            continue
        descriptor_id = str(entry.get("descriptorId") or "")
        if not DESCRIPTOR_RE.fullmatch(descriptor_id):
            reasons.append(f"{label} descriptorId is invalid")
        elif descriptor_id in seen:
            reasons.append(f"{label} repeats descriptorId {descriptor_id}")
        else:
            from scripts.newsletter_studio.publishing.replay_authority import SAFE_TOKEN_RE

            key = SAFE_TOKEN_RE.sub("_", descriptor_id)
            if key in sanitized:
                reasons.append(
                    f"{label} descriptorId collides with {sanitized[key]} after Keychain "
                    "account sanitization"
                )
            else:
                sanitized[key] = descriptor_id
        seen.add(descriptor_id)
        scope = str(entry.get("scope") or "")
        if scope not in CONTENT_SCOPES:
            reasons.append(f"{descriptor_id or label} has non-content scope {scope or '<missing>'}")
            continue
        course_id = entry.get("courseId")
        if not isinstance(course_id, int) or course_id not in APPROVED_COURSE_IDS:
            reasons.append(f"{descriptor_id or label} course {course_id!r} is not an approved course")
        target = entry.get("target")
        if not isinstance(target, dict) or not target:
            reasons.append(f"{descriptor_id or label} target is missing")
            target = {}
        _require_hex64(entry.get("payloadSha256"), f"{descriptor_id or label} payloadSha256", reasons)

        if scope == "PAGE_BODY_UPDATE":
            if not str(target.get("pageId") or "").isdigit():
                reasons.append(f"{descriptor_id} pageId must be numeric")
            if str(target.get("slug") or "") != slug:
                reasons.append(
                    f"{descriptor_id} slug must be the canonical {declared_week} slug {slug!r}"
                )
            if str(target.get("title") or "") != title:
                reasons.append(
                    f"{descriptor_id} title must be the canonical {declared_week} title {title!r}"
                )
            if target.get("published") is not True:
                reasons.append(f"{descriptor_id} target must be a published page")
            if target.get("frontPage") is True:
                reasons.append(f"{descriptor_id} cannot update the current front page")
            _require_hex64(target.get("beforeSha256"), f"{descriptor_id} target.beforeSha256", reasons)
            if not entry.get("payloadFile"):
                reasons.append(f"{descriptor_id} needs a payloadFile")
        elif scope == "ASSIGNMENT_CREATE":
            settings = target.get("settings")
            if not isinstance(settings, dict) or not settings:
                reasons.append(f"{descriptor_id} target.settings is required")
            elif str(settings.get("title") or "") != str(target.get("title") or ""):
                reasons.append(f"{descriptor_id} settings title does not match target title")
            if not isinstance(target.get("assignmentGroupId"), int):
                reasons.append(f"{descriptor_id} assignmentGroupId must be an integer")
            _require_hex64(target.get("settingsSha256"), f"{descriptor_id} target.settingsSha256", reasons)
            if isinstance(settings, dict) and target.get("settingsSha256") != sha_payload(settings):
                reasons.append(f"{descriptor_id} settingsSha256 does not match its settings")
            if str(entry.get("payloadSha256") or "") != str(target.get("settingsSha256") or ""):
                reasons.append(f"{descriptor_id} payloadSha256 must equal target.settingsSha256")
            if isinstance(settings, dict):
                for field in ("pointsPossible", "gradingType", "submissionTypes", "dueAt",
                              "published", "omitFromFinalGrade"):
                    if field not in settings:
                        reasons.append(f"{descriptor_id} settings is missing {field}")
                if settings.get("published") is not True:
                    # The transport's readback requires a published assignment, so
                    # an unpublished create is not idempotent.
                    reasons.append(f"{descriptor_id} settings.published must be true")
        elif scope == "ANNOUNCEMENT_CREATE":
            if not entry.get("payloadFile"):
                reasons.append(f"{descriptor_id} needs a payloadFile")
            _require_hex64(target.get("messageSha256"), f"{descriptor_id} target.messageSha256", reasons)
            if str(target.get("messageSha256") or "") != str(entry.get("payloadSha256") or ""):
                reasons.append(f"{descriptor_id} target.messageSha256 does not match the frozen payload")
            if not isinstance(target.get("published"), bool):
                reasons.append(f"{descriptor_id} target.published must be a boolean")
            schedule = entry.get("scheduleUtc") or target.get("scheduleUtc")
            if schedule:
                parsed = _parse_ts(schedule)
                if parsed is None:
                    reasons.append(f"{descriptor_id} scheduleUtc must be a timezone-aware ISO-8601 timestamp")
        elif scope == "ANNOUNCEMENT_UPDATE":
            if not str(target.get("announcementId") or "").isdigit():
                reasons.append(f"{descriptor_id} announcementId must be numeric")
            for field in ("beforeTitle", "beforeMessageSha256", "messageSha256"):
                if field == "beforeMessageSha256" or field == "messageSha256":
                    _require_hex64(target.get(field), f"{descriptor_id} target.{field}", reasons)
                elif not str(target.get(field) or ""):
                    reasons.append(f"{descriptor_id} target.{field} is required")
            if str(target.get("messageSha256") or "") != str(entry.get("payloadSha256") or ""):
                reasons.append(f"{descriptor_id} target.messageSha256 does not match the frozen payload")
            if not entry.get("payloadFile"):
                reasons.append(f"{descriptor_id} needs a payloadFile")
        elif scope == "ANNOUNCEMENT_SCHEDULE":
            if not str(target.get("announcementId") or "").isdigit():
                reasons.append(f"{descriptor_id} announcementId must be numeric")
            if _parse_ts(target.get("scheduleUtc")) is None:
                reasons.append(f"{descriptor_id} target.scheduleUtc must be timezone-aware")
            if entry.get("scheduleUtc") and str(entry.get("scheduleUtc")) != str(target.get("scheduleUtc")):
                reasons.append(f"{descriptor_id} entry scheduleUtc and target.scheduleUtc must match")
            if str(entry.get("payloadSha256") or "") != sha_payload({"descriptorId": descriptor_id}):
                reasons.append(f"{descriptor_id} payloadSha256 must bind the descriptor id")
        elif scope in ("FRONT_PAGE_SELECTION", "FRONT_PAGE_RESTORE"):
            if not str(target.get("pageId") or "").isdigit():
                reasons.append(f"{descriptor_id} pageId must be numeric")
            field = "previousFrontPageId" if scope == "FRONT_PAGE_SELECTION" else "currentFrontPageId"
            if not str(target.get(field) or "").isdigit():
                reasons.append(f"{descriptor_id} target.{field} must be numeric")
            if not str(target.get("slug") or ""):
                reasons.append(f"{descriptor_id} target.slug is required")
            if not str(target.get("title") or ""):
                reasons.append(f"{descriptor_id} target.title is required")
            if str(entry.get("payloadSha256") or "") != sha_payload({"descriptorId": descriptor_id}):
                reasons.append(f"{descriptor_id} payloadSha256 must bind the descriptor id")

        # Reuse the signed-capability target rules so a plan cannot pass local
        # validation and then fail after the epoch is frozen.
        for reason in authority._validate_target_shape(scope, target):
            reasons.append(f"{descriptor_id}: {reason}")

    # Asset hosting and assignment updates are separate declared sections. They
    # are validated structurally here and byte-verified in ``prepare`` where the
    # plan directory (and therefore the source artifacts) is known.
    from scripts.newsletter_studio.publishing import assignment_updates, weekly_assets

    assets = plan.get("assets") or []
    if not isinstance(assets, list):
        reasons.append("assets must be a list")
        assets = []
    else:
        try:
            normalized_assets = weekly_assets.validate_assets(assets, plan_dir=None)
        except PublishingError as exc:
            reasons.append(f"assets: {exc}")
            normalized_assets = []
        for asset in normalized_assets:
            if asset["descriptorId"] in seen:
                reasons.append(f"asset descriptorId {asset['descriptorId']} collides with a content descriptor")
            seen.add(asset["descriptorId"])

    updates = plan.get("assignmentUpdates") or []
    if not isinstance(updates, list):
        reasons.append("assignmentUpdates must be a list")
        updates = []
    else:
        for index, entry in enumerate(updates):
            try:
                update = assignment_updates.validate_update(entry)
            except PublishingError as exc:
                reasons.append(f"assignmentUpdates[{index}]: {exc}")
                continue
            if update["descriptorId"] in seen:
                reasons.append(f"assignmentUpdates[{index}] descriptorId is repeated")
            seen.add(update["descriptorId"])
            if not update["beforeStateSha256"]:
                reasons.append(
                    f"{update['descriptorId']} needs beforeStateSha256 so a teacher edit is never overwritten"
                )

    approval = plan.get("ownerApproval")
    if status == STATUS_APPROVED:
        if str((approval or {}).get("planSha256") or "") != plan_fingerprint(plan):
            reasons.append(
                "ownerApproval.planSha256 does not match the current plan content; "
                "re-approve after any edit"
            )
        reasons.extend(verify_approval(plan))
    elif require_approved:
        reasons.append("the plan is not APPROVED by the owner")
    return reasons


def load_plan(
    week: str,
    *,
    path: str | Path | None = None,
    require_approved: bool = False,
    for_approval: bool = False,
) -> tuple[dict[str, Any], Path]:
    target = Path(path) if path else plan_path(week)
    if not target.exists():
        raise WeekPlanError(
            f"no week plan at {target}; author one (see docs/programs/weekly-publisher-gold-2.md) "
            "before preflighting this week",
            code="WEEK_PLAN_MISSING",
        )
    try:
        plan = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WeekPlanError("week plan is unreadable", code="WEEK_PLAN_UNREADABLE") from exc
    if isinstance(plan, dict) and plan.get("planType") == STANDALONE_PLAN_TYPE:
        raise WeekPlanError(
            "a standalone special-page plan must use front_page_release, not the weekly publisher",
            code="WEEK_PLAN_INVALID",
        )
    if for_approval:
        # Re-approval must work after content edits, which necessarily make the
        # previous approval stale. Validate the content without the envelope.
        probe = {key: value for key, value in plan.items() if key != "ownerApproval"}
        probe["status"] = STATUS_DRAFT
        reasons = validate_plan(probe, week=week)
    else:
        reasons = validate_plan(plan, week=week, require_approved=require_approved)
    if reasons:
        raise WeekPlanError("; ".join(reasons), code="WEEK_PLAN_INVALID")
    return plan, target


def load_standalone_plan(
    path: str | Path,
    *,
    require_approved: bool = False,
    for_approval: bool = False,
    public_key_path: str | Path | None = None,
) -> tuple[dict[str, Any], Path]:
    """Load and validate a standalone special-page release plan."""
    target = Path(path)
    if not target.exists():
        raise WeekPlanError(
            f"no standalone page plan at {target}",
            code="WEEK_PLAN_MISSING",
        )
    try:
        plan = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WeekPlanError("standalone page plan is unreadable", code="WEEK_PLAN_UNREADABLE") from exc
    if not isinstance(plan, dict):
        raise WeekPlanError("standalone page plan is malformed", code="WEEK_PLAN_INVALID")
    if for_approval:
        probe = {key: value for key, value in plan.items() if key != "ownerApproval"}
        probe["status"] = STATUS_DRAFT
        reasons = validate_standalone_plan(probe)
    else:
        reasons = validate_standalone_plan(
            plan, require_approved=require_approved, public_key_path=public_key_path,
        )
    if reasons:
        raise WeekPlanError("; ".join(reasons), code="WEEK_PLAN_INVALID")
    return plan, target


def skeleton(week: str) -> dict[str, Any]:
    """A DRAFT plan skeleton derived only from the canonical calendar.

    Contains no curriculum content: descriptors and assets are empty until the
    owner authors them. Dates are limited to the canonical week title.
    """
    record = week_record(week)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "week": week,
        "stage": "content",
        "status": STATUS_DRAFT,
        "timezone": TIMEZONE,
        "canonicalTitle": record.get("pageTitle"),
        "canonicalSlug": canonical_slug(week),
        "canonicalSubtitle": record.get("displaySubtitle"),
        "weekWindow": {"startUtc": None, "endUtc": None},
        "releaseEpoch": 1,
        "recoveryEvidenceSha256": None,
        "supersedes": [],
        "assets": [],
        "assignmentUpdates": [],
        "descriptors": [],
    }
