"""GOLD weekly publisher: one owner-readable pipeline for a school week.

Default behaviour is read-only. ``--preflight``, ``--preview``, ``--status`` and
``--verify`` never write to Canvas. Only ``--publish`` can write, and only when
every gate passes:

1. The week exists in the canonical 2026-2027 calendar (no invented weeks).
2. The week plan is valid and the owner approval fingerprint matches the exact
   current plan content (no invented curriculum).
3. A signed activation record authorizes exactly these descriptors, courses and
   scopes against the pinned owner public key.
4. Read-only preflight finds no conflicts (no duplicate/ambiguous objects, no
   changed before-state, no moved front page).
5. Backups of every mutable object are written before the first mutation.
6. Each operation is bound to a short-lived Ed25519 capability and consumed
   through the prompt-free Keychain claim authority.

The pipeline reuses the proven executor primitives (``Week9LiveRelease``,
``ReleaseLedger``, ``Week9LiveCanvas``) so idempotency, in-doubt handling and
signed-capability verification are the same code that produced the Q2W9 GOLD
release. It does not modify any Q2W9-covered module.

Stages:
    A  asset hosting            (gated: see ASSET_STAGE_NOTE)
    B  content finalisation     (local freeze of payloads + manifest)
    C  Canvas publication       (pages, assignments, announcements, front page)
    V  independent live verification
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from scripts.newsletter_studio.publishing import keychain_claims
from scripts.newsletter_studio.publishing import legacy_paths
from scripts.newsletter_studio.publishing import assignment_updates
from scripts.newsletter_studio.publishing import release_scope as scope_module
from scripts.newsletter_studio.publishing import week9_artifact
from scripts.newsletter_studio.publishing import week9_content_runner as content_runner
from scripts.newsletter_studio.publishing import week9_live_release as release
from scripts.newsletter_studio.publishing import week9_live_authority as authority_module
from scripts.newsletter_studio.publishing import week9_live_transport as live
from scripts.newsletter_studio.publishing import week9_recovery as recovery
from scripts.newsletter_studio.publishing import weekly_assets
from scripts.newsletter_studio.publishing import weekly_build
from scripts.newsletter_studio.publishing import weekly_plan
from scripts.newsletter_studio.publishing.models import (
    REPO_ROOT,
    PublishingError,
    atomic_write,
    atomic_write_text,
    durable_exclusive_write,
    sha_payload,
    sha_text,
)

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
ALREADY_SATISFIED = "ALREADY_SATISFIED"
PENDING = "PENDING"

SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
WEEKLY_ROOT = Path(os.environ.get("NS_WEEKLY_ROOT") or (REPO_ROOT / ".local" / "newsletter-studio" / "publishing" / "weekly"))

#: Only one publish in this process times capability issuance at a time. A
#: second concurrent publisher reports zeroes rather than nesting wrappers, so a
#: stray wrapper can never be left on the authority module.
_INSTRUMENT_LOCK = threading.Lock()

#: Generic asset hosting is not enabled in GOLD 2.0. The shipped Stage A policy
#: in ``week9_stage_a.py`` is pinned to the five Q2W9 illustrations and is part
#: of the Q2W9 signed activation; generalising it changes covered files and
#: therefore requires a new owner-signed activation. Until that certification
#: exists, a plan that declares assets fails closed instead of silently skipping.
ASSET_STAGE_NOTE = (
    "Canvas-hosted illustrations need an owner-certified assets stage. The shipped "
    "Stage A policy is pinned to the five Q2W9 assets and is covered by the Q2W9 "
    "signed activation, so GOLD 2.0 refuses to host new assets rather than weaken "
    "that boundary. See docs/programs/weekly-publisher-gold-2.md."
)


class WeeklyReleaseError(PublishingError):
    def __init__(self, message: str, *, code: str = "WEEKLY_RELEASE_ERROR") -> None:
        super().__init__(message, code=code, status=409)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _safe(value: str) -> str:
    return SAFE_NAME_RE.sub("_", value).strip("._") or "item"


from scripts.newsletter_studio.publishing.weekly_build import orchestrator_sha256  # noqa: E402


def _read_text_exact(path: Path) -> str:
    """Read text without newline translation so hashes match the bytes."""
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def week_root(week: str) -> Path:
    return WEEKLY_ROOT / week.lower()


def epoch_dir(week: str, epoch: int = 1) -> Path:
    if epoch < 1:
        raise WeeklyReleaseError("release epoch must be positive", code="RELEASE_EPOCH_INVALID")
    return week_root(week) / f"epoch-{epoch}"


def existing_epochs(week: str) -> list[int]:
    root = week_root(week)
    if not root.exists():
        return []
    values = []
    for path in root.glob("epoch-*"):
        try:
            values.append(int(path.name.split("-", 1)[1]))
        except (IndexError, ValueError):
            continue
    return sorted(values)


def default_out_dir(week: str, epoch: int, *, scratch: bool) -> Path:
    """Preflight/preview use scratch evidence; publish/verify use the epoch."""
    return week_root(week) / ("preview" if scratch else f"epoch-{epoch}")


# ---------------------------------------------------------------------------
# activation selection
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def activation_file(path: str | Path | None) -> Iterator[None]:
    """Temporarily point the signed-activation loader at a specific record.

    The record is still signature-verified against the pinned owner public key
    and sealed by ``week9_artifact.assert_activated``; only the file selection is
    overridden. This lets a week-specific activation live beside its evidence
    without editing Q2W9-covered code.
    """
    if not path:
        yield
        return
    target = Path(path).expanduser()
    original = week9_artifact.ACTIVATION_PATH
    week9_artifact.ACTIVATION_PATH = target
    try:
        yield
    finally:
        week9_artifact.ACTIVATION_PATH = original


def activation_identity() -> str:
    return str(week9_artifact.assert_activated().get("artifactIdentity") or "")


# ---------------------------------------------------------------------------
# Stage B: freeze payloads into an immutable epoch manifest
# ---------------------------------------------------------------------------
def _descriptor_payload_path(entry: dict[str, Any]) -> str | None:
    raw = entry.get("payloadFile")
    return str(raw) if raw else None


def _copy_payloads(plan: dict[str, Any], plan_path: Path, out_dir: Path) -> list[dict[str, Any]]:
    payload_dir = out_dir / "payloads"
    payload_dir.mkdir(parents=True, exist_ok=True)
    frozen: list[dict[str, Any]] = []
    for entry in plan["descriptors"]:
        copied = dict(entry)
        argv_payload = _descriptor_payload_path(entry)
        if argv_payload:
            source = (plan_path.parent / argv_payload).resolve()
            root = plan_path.parent.resolve()
            if root not in source.parents and source != root:
                raise WeeklyReleaseError(
                    f"{entry.get('descriptorId')} payload escapes the plan directory", code="PAYLOAD_PATH_INVALID",
                )
            if not source.is_file():
                raise WeeklyReleaseError(
                    f"{entry.get('descriptorId')} payload is missing: {argv_payload}", code="PAYLOAD_MISSING",
                )
            data = source.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != str(entry.get("payloadSha256") or ""):
                raise WeeklyReleaseError(
                    f"{entry.get('descriptorId')} payload does not match its frozen hash", code="PAYLOAD_MISMATCH",
                )
            suffix = source.suffix or ".txt"
            name = f"{_safe(str(entry.get('descriptorId')))}-{digest[:12]}{suffix}"
            (payload_dir / name).write_bytes(data)
            copied["payloadFile"] = f"payloads/{name}"
        frozen.append(copied)
    return frozen


def freeze_plan(
    plan: dict[str, Any],
    plan_path: Path,
    out_dir: Path,
    *,
    epoch: int = 1,
    scratch: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Write the frozen manifest for this run. Idempotent for publish.

    ``scratch=True`` is used by preflight/preview so exploring a draft never
    locks a release epoch. ``scratch=False`` writes the immutable epoch record:
    a different plan in the same epoch is refused **before** any payload is
    copied, so prior epoch evidence is never overwritten.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    plan_sha = weekly_plan.plan_fingerprint(plan)
    release_epoch = int(plan.get("releaseEpoch") or epoch)
    if release_epoch != int(epoch):
        raise WeeklyReleaseError(
            f"plan releaseEpoch {release_epoch} does not match --epoch {epoch}",
            code="RELEASE_EPOCH_MISMATCH",
        )
    target = out_dir / "frozen-content.json"
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WeeklyReleaseError("frozen manifest is unreadable", code="FROZEN_MANIFEST_CORRUPT") from exc
        same = (
            str(existing.get("week")) == str(plan["week"])
            and str(existing.get("planSha256")) == plan_sha
            and int(existing.get("releaseEpoch") or 0) == release_epoch
        )
        if same:
            return target, existing
        if not scratch:
            raise WeeklyReleaseError(
                "this release epoch is already frozen with different content; "
                "use a new epoch for any change",
                code="EPOCH_FROZEN_MANIFEST_CONFLICT",
            )

    frozen_descriptors = _copy_payloads(plan, plan_path, out_dir)
    manifest = {
        "schemaVersion": 1,
        "week": plan["week"],
        "stage": "content",
        "status": "FROZEN",
        "createdAt": _utc_now().isoformat(),
        "releaseEpoch": release_epoch,
        "recoveryEvidenceSha256": plan.get("recoveryEvidenceSha256"),
        "recoveryDir": plan.get("recoveryDir"),
        "supersedes": list(plan.get("supersedes") or []),
        "timezone": weekly_plan.TIMEZONE,
        "weekWindow": plan.get("weekWindow"),
        "planSha256": plan_sha,
        "frozenFromPlan": plan_path.name,
        "descriptors": frozen_descriptors,
    }
    if scratch:
        atomic_write(target, manifest)
    else:
        try:
            durable_exclusive_write(target, manifest)
        except FileExistsError:
            # Another process won the freeze concurrently; accept it only when
            # it froze exactly the same content.
            try:
                existing = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise WeeklyReleaseError("frozen manifest is unreadable", code="FROZEN_MANIFEST_CORRUPT") from exc
            if (str(existing.get("week")) != str(plan["week"])
                    or str(existing.get("planSha256")) != plan_sha
                    or int(existing.get("releaseEpoch") or 0) != release_epoch):
                raise WeeklyReleaseError(
                    "this release epoch was frozen concurrently with different content",
                    code="EPOCH_FROZEN_MANIFEST_CONFLICT",
                )
    return target, json.loads(target.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# operations
# ---------------------------------------------------------------------------
def build_operations(manifest_path: Path, manifest: dict[str, Any]) -> tuple[list[release.Operation], dict[str, Any]]:
    """Build executable operations for every content scope.

    Extends the shipped content builder with announcement update/schedule and
    front-page restore. Past or naive announcement schedules are *blocked*, never
    silently posted.
    """
    operations: list[release.Operation] = []
    blocked: list[dict[str, Any]] = []
    seen: set[str] = set()
    now = _utc_now()
    for entry in manifest.get("descriptors") or []:
        if not isinstance(entry, dict):
            raise WeeklyReleaseError("descriptor is malformed", code="MANIFEST_INVALID")
        descriptor_id = str(entry.get("descriptorId") or "")
        scope = str(entry.get("scope") or "")
        if not descriptor_id or descriptor_id in seen:
            raise WeeklyReleaseError("descriptor id is missing or repeated", code="MANIFEST_INVALID")
        seen.add(descriptor_id)
        if scope not in weekly_plan.CONTENT_SCOPES:
            raise WeeklyReleaseError(f"{scope} is not a content-stage scope", code="SCOPE_NOT_ALLOWED")
        try:
            course_id = int(entry.get("courseId"))
        except (TypeError, ValueError) as exc:
            raise WeeklyReleaseError("descriptor course is invalid", code="MANIFEST_INVALID") from exc
        if course_id not in weekly_plan.APPROVED_COURSE_IDS:
            raise WeeklyReleaseError(f"course {course_id} is not approved for content", code="COURSE_NOT_ALLOWED")
        target = dict(entry.get("target") or {})

        payload: Any = None
        if scope in ("PAGE_BODY_UPDATE", "ANNOUNCEMENT_CREATE", "ANNOUNCEMENT_UPDATE"):
            path = (manifest_path.parent / str(entry.get("payloadFile") or "")).resolve()
            root = manifest_path.parent.resolve()
            if root not in path.parents and path != root:
                raise WeeklyReleaseError(f"{descriptor_id} payload escapes the frozen directory", code="MANIFEST_INVALID")
            if not path.is_file():
                raise WeeklyReleaseError(f"{descriptor_id} payload is missing", code="PAYLOAD_MISSING")
            payload = _read_text_exact(path)
            digest = sha_text(payload)
        elif scope == "ASSIGNMENT_CREATE":
            settings = target.get("settings")
            if not isinstance(settings, dict):
                raise WeeklyReleaseError(f"{descriptor_id} assignment settings are missing", code="MANIFEST_INVALID")
            payload = str(settings.get("description") or "")
            digest = sha_payload(settings)
        else:
            payload = None
            digest = sha_payload({"descriptorId": descriptor_id})

        frozen_digest = str(entry.get("payloadSha256") or "")
        if digest != frozen_digest:
            raise WeeklyReleaseError(f"{descriptor_id} payload does not match the frozen hash", code="PAYLOAD_MISMATCH")

        schedule_utc = entry.get("scheduleUtc") or target.get("scheduleUtc")
        if scope in ("ANNOUNCEMENT_CREATE", "ANNOUNCEMENT_SCHEDULE") and schedule_utc:
            when = _parse_ts(schedule_utc)
            if when is None:
                blocked.append({"descriptorId": descriptor_id, "reason": "SCHEDULE_INVALID"})
                continue
            if when <= now:
                blocked.append({
                    "descriptorId": descriptor_id,
                    "reason": "SCHEDULE_IN_PAST",
                    "scheduleUtc": schedule_utc,
                })
                continue

        operations.append(release.Operation(
            descriptorId=descriptor_id,
            scope=scope,
            courseId=course_id,
            target=target,
            payload=payload,
            payloadSha256=digest,
            scheduleUtc=schedule_utc,
            requires=tuple(entry.get("requires") or ()),
        ))
    return release.order_operations(operations), {
        "blocked": blocked,
        "frozenDescriptorCount": len(manifest.get("descriptors") or []),
    }


# ---------------------------------------------------------------------------
# read-only preflight
# ---------------------------------------------------------------------------
def _schedule_state(op: release.Operation, record: dict[str, Any] | None, now: datetime) -> str:
    scheduled = op.scheduleUtc
    posted = (record or {}).get("posted_at")
    if scheduled:
        when = _parse_ts(scheduled)
        if when is None:
            return "SCHEDULE_INVALID"
        if when > now:
            return "SCHEDULED_PENDING" if not posted else "POSTED_EARLY"
        return "POSTED" if posted else "MISSED_SCHEDULE"
    if (record or {}).get("posted_at"):
        return "POSTED"
    return "PUBLISH_NOW"


def weekly_preflight(
    canvas: live.Week9LiveCanvas,
    operations: list[release.Operation],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    clock = now or _utc_now()
    checks: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    schedule: list[dict[str, Any]] = []
    for op in operations:
        target = op.target
        state = PENDING
        detail: dict[str, Any] = {}
        try:
            if op.scope == live.PAGE_BODY_UPDATE:
                page = canvas.get_page(op.courseId, str(target["pageId"]))
                body = str(page.get("body") or "")
                detail = {
                    "pageId": str(page.get("page_id") or target["pageId"]),
                    "slug": page.get("url"),
                    "title": page.get("title"),
                    "published": page.get("published"),
                    "bodySha256": sha_text(body),
                }
                if (str(page.get("url")) != str(target.get("slug"))
                        or str(page.get("title")) != str(target.get("title"))
                        or page.get("published") is not bool(target.get("published"))):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_IDENTITY_MISMATCH"})
                    continue
                if sha_text(body) == op.payloadSha256 or live.semantic_page_match(body, op.payload):
                    state = ALREADY_SATISFIED
                elif target.get("beforeSha256") and sha_text(body) != str(target["beforeSha256"]):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "PAGE_BEFORE_STATE_CHANGED"})
                    continue
            elif op.scope == live.ASSIGNMENT_CREATE:
                matches = [a for a in canvas.list_assignments(op.courseId) if str(a.get("name")) == str(target["title"])]
                if len(matches) > 1:
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "ASSIGNMENT_AMBIGUOUS"})
                    continue
                if matches:
                    settings = target.get("settings") or {}
                    if live.Week9LiveCanvas._assignment_matches(
                        matches[0], settings, str(settings.get("description") or ""),
                    ):
                        state = ALREADY_SATISFIED
                    else:
                        conflicts.append({"descriptorId": op.descriptorId, "reason": "ASSIGNMENT_CONFLICT"})
                    detail = {"assignmentId": str(matches[0].get("id"))}
            elif op.scope == live.ANNOUNCEMENT_CREATE:
                matches = [a for a in canvas.list_announcements(op.courseId) if str(a.get("title")) == str(target["title"])]
                if len(matches) > 1:
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "ANNOUNCEMENT_AMBIGUOUS"})
                    continue
                current = matches[0] if matches else None
                if current:
                    if ((sha_text(str(current.get("message") or "")) == op.payloadSha256
                         or live.semantic_page_match(current.get("message"), op.payload))
                            and live._same_instant(current.get("delayed_post_at"), op.scheduleUtc)
                            and current.get("published") is bool(target.get("published"))):
                        state = ALREADY_SATISFIED
                    else:
                        conflicts.append({"descriptorId": op.descriptorId, "reason": "ANNOUNCEMENT_CONFLICT"})
                    detail = {"announcementId": str(current.get("id"))}
                schedule.append({
                    "descriptorId": op.descriptorId,
                    "state": _schedule_state(op, current, clock),
                    "scheduleUtc": op.scheduleUtc,
                })
            elif op.scope == live.ANNOUNCEMENT_UPDATE:
                current = canvas.get_announcement(op.courseId, str(target["announcementId"]))
                detail = {"announcementId": str(current.get("id")), "title": current.get("title")}
                if str(current.get("title")) == str(target.get("title")) and sha_text(str(current.get("message") or "")) == op.payloadSha256:
                    state = ALREADY_SATISFIED
                elif (str(current.get("title")) != str(target.get("beforeTitle"))
                        or sha_text(str(current.get("message") or "")) != str(target.get("beforeMessageSha256"))):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "ANNOUNCEMENT_BEFORE_STATE_CHANGED"})
                    continue
            elif op.scope == live.ANNOUNCEMENT_SCHEDULE:
                current = canvas.get_announcement(op.courseId, str(target["announcementId"]))
                detail = {"announcementId": str(current.get("id"))}
                if live._same_instant(current.get("delayed_post_at"), op.target.get("scheduleUtc")):
                    state = ALREADY_SATISFIED
                elif target.get("beforeSchedule") and not live._same_instant(
                    current.get("delayed_post_at"), target.get("beforeSchedule"),
                ):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "ANNOUNCEMENT_BEFORE_SCHEDULE_CHANGED"})
                    continue
                schedule.append({
                    "descriptorId": op.descriptorId,
                    "state": _schedule_state(op, current, clock),
                    "scheduleUtc": op.scheduleUtc,
                })
            elif op.scope == live.FRONT_PAGE_SELECTION:
                current = canvas.get_front_page(op.courseId)
                current_id = str(current.get("page_id") or current.get("id") or "")
                detail = {"currentFrontPageId": current_id}
                if current_id == str(target["pageId"]):
                    state = ALREADY_SATISFIED
                elif current_id != str(target.get("previousFrontPageId")):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "FRONT_PAGE_BEFORE_STATE_CHANGED"})
                    continue
            elif op.scope == live.FRONT_PAGE_RESTORE:
                current = canvas.get_front_page(op.courseId)
                current_id = str(current.get("page_id") or current.get("id") or "")
                detail = {"currentFrontPageId": current_id}
                if current_id == str(target["pageId"]):
                    state = ALREADY_SATISFIED
                elif current_id != str(target.get("currentFrontPageId")):
                    conflicts.append({"descriptorId": op.descriptorId, "reason": "FRONT_PAGE_BEFORE_STATE_CHANGED"})
                    continue
            else:
                conflicts.append({"descriptorId": op.descriptorId, "reason": "SCOPE_NOT_PREFLIGHTABLE"})
                continue
        except live.Week9LiveError as exc:
            conflicts.append({"descriptorId": op.descriptorId, "reason": exc.code})
            continue
        checks.append({
            "descriptorId": op.descriptorId, "scope": op.scope,
            "courseId": op.courseId, "state": state, "detail": detail,
        })
    return {
        "checks": checks,
        "conflicts": conflicts,
        "schedule": schedule,
        "verdict": FAIL if conflicts else PASS,
        "fetchedAt": clock.isoformat(),
    }


# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------
@dataclass
class WeeklyRun:
    week: str
    plan: dict[str, Any]
    plan_path: Path
    epoch: int
    out_dir: Path
    manifest_path: Path
    manifest: dict[str, Any]
    operations: list[release.Operation]
    plan_meta: dict[str, Any]
    assets: list[dict[str, Any]] = field(default_factory=list)
    updates: list[dict[str, Any]] = field(default_factory=list)
    asset_errors: list[str] = field(default_factory=list)
    update_errors: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    preflight: dict[str, Any] = field(default_factory=dict)


def backup_announcements(run: WeeklyRun, canvas: live.Week9LiveCanvas) -> dict[str, Any]:
    """Append-only snapshot of every announcement this run can mutate."""
    root = run.out_dir / "backups" / "announcements"
    index: dict[str, Any] = {}
    stamp = _utc_now().strftime("%Y%m%dT%H%M%S%fZ")
    for op in run.operations:
        if op.scope not in (live.ANNOUNCEMENT_UPDATE, live.ANNOUNCEMENT_SCHEDULE):
            continue
        current = canvas.get_announcement(op.courseId, str(op.target["announcementId"]))
        message = str(current.get("message") or "")
        snapshot = {
            "schemaVersion": 1,
            "descriptorId": op.descriptorId,
            "courseId": op.courseId,
            "announcementId": str(current.get("id")),
            "title": current.get("title"),
            "message": message,
            "messageSha256": sha_text(message),
            "delayedPostAt": current.get("delayed_post_at"),
            "postedAt": current.get("posted_at"),
            "published": current.get("published"),
            "capturedAt": _utc_now().isoformat(),
        }
        # Timestamped file: a second publish never overwrites the original
        # pre-mutation snapshot.
        path = root / f"{_safe(op.descriptorId)}-{stamp}.json"
        atomic_write(path, snapshot)
        index.setdefault(op.descriptorId, {"snapshots": []})["snapshots"].append({
            "path": str(path),
            "messageSha256": snapshot["messageSha256"],
            "delayedPostAt": snapshot["delayedPostAt"],
            "capturedAt": snapshot["capturedAt"],
        })
    if index:
        atomic_write(root / f"index-{stamp}.json", index)
    return index


def backup_front_pages(run: WeeklyRun, canvas: live.Week9LiveCanvas) -> dict[str, Any]:
    """Snapshot the current Front Page before a restore changes it."""
    root = run.out_dir / "backups" / "frontPages"
    index: dict[str, Any] = {}
    stamp = _utc_now().strftime("%Y%m%dT%H%M%S%fZ")
    for op in run.operations:
        if op.scope != live.FRONT_PAGE_RESTORE:
            continue
        current = canvas.get_front_page(op.courseId)
        current_id = str(current.get("page_id") or current.get("id") or "")
        snapshot = {
            "schemaVersion": 1,
            "descriptorId": op.descriptorId,
            "courseId": op.courseId,
            "frontPageId": current_id,
            "frontPageSlug": current.get("url"),
            "frontPageTitle": current.get("title"),
            "capturedAt": _utc_now().isoformat(),
        }
        path = root / f"{_safe(op.descriptorId)}-{stamp}.json"
        atomic_write(path, snapshot)
        index[op.descriptorId] = {"path": str(path), "frontPageId": current_id}
    return index


def prepare(
    week: str,
    *,
    plan_path: str | Path | None = None,
    epoch: int = 1,
    require_approved: bool = False,
    out_dir: str | Path | None = None,
    scratch: bool = False,
) -> WeeklyRun:
    started = time.monotonic()
    plan, resolved_plan_path = weekly_plan.load_plan(week, path=plan_path, require_approved=require_approved)
    out = Path(out_dir) if out_dir else default_out_dir(week, epoch, scratch=scratch)
    manifest_path, manifest = freeze_plan(plan, resolved_plan_path, out, epoch=epoch, scratch=scratch)
    operations, plan_meta = build_operations(manifest_path, manifest)

    assets: list[dict[str, Any]] = []
    asset_errors: list[str] = []
    for entry in plan.get("assets") or []:
        try:
            assets.append(weekly_assets.validate_asset(entry, plan_dir=resolved_plan_path.parent))
        except PublishingError as exc:
            asset_errors.append(f"{getattr(exc, 'code', 'ASSET_PLAN_INVALID')}: {exc}")

    updates: list[dict[str, Any]] = []
    update_errors: list[str] = []
    for entry in plan.get("assignmentUpdates") or []:
        try:
            updates.append(assignment_updates.validate_update(entry))
        except PublishingError as exc:
            update_errors.append(f"{getattr(exc, 'code', 'ASSIGNMENT_UPDATE_INVALID')}: {exc}")

    run = WeeklyRun(
        week=week, plan=plan, plan_path=resolved_plan_path, epoch=epoch, out_dir=out,
        manifest_path=manifest_path, manifest=manifest, operations=operations, plan_meta=plan_meta,
        assets=assets, updates=updates, asset_errors=asset_errors, update_errors=update_errors,
    )
    run.timings["prepare"] = round(time.monotonic() - started, 3)
    return run


def preflight_run(run: WeeklyRun, canvas: live.Week9LiveCanvas, *, now: datetime | None = None) -> dict[str, Any]:
    started = time.monotonic()
    report = weekly_preflight(canvas, run.operations, now=now)

    asset_started = time.monotonic()
    asset_report = weekly_assets.preflight_assets(canvas, run.assets, enabled=bool(run.assets))
    run.timings["assetPreflight"] = round(time.monotonic() - asset_started, 3)

    update_started = time.monotonic()
    update_report = assignment_updates.preflight_updates(canvas, run.updates)
    run.timings["assignmentPreflight"] = round(time.monotonic() - update_started, 3)

    report.update({
        "week": run.week,
        "releaseEpoch": run.epoch,
        "manifestPath": str(run.manifest_path),
        "manifestSha256": hashlib.sha256(run.manifest_path.read_bytes()).hexdigest(),
        "blocked": run.plan_meta["blocked"],
        "frozenDescriptorCount": run.plan_meta["frozenDescriptorCount"],
        "executableDescriptorCount": len(run.operations),
        "planSha256": run.manifest.get("planSha256"),
        "assets": asset_report,
        "assignmentUpdates": update_report,
    })
    if asset_report["conflicts"]:
        report["conflicts"].extend(
            {"descriptorId": item["descriptorId"], "reason": f"ASSET_{item['reason']}"}
            for item in asset_report["conflicts"]
        )
    if update_report["conflicts"]:
        report["conflicts"].extend(
            {"descriptorId": item["descriptorId"], "reason": item["reason"]}
            for item in update_report["conflicts"]
        )
    if run.asset_errors or run.update_errors:
        report["conflicts"].extend(
            {"descriptorId": "plan", "reason": "PLAN_SECTION_INVALID"}
        )
    report["verdict"] = FAIL if report["conflicts"] else report["verdict"]
    if report["blocked"]:
        report["verdict"] = FAIL if report["conflicts"] else WARN
    atomic_write(run.out_dir / "weekly-preflight.json", report)
    run.preflight = report
    run.timings["preflight"] = round(time.monotonic() - started, 3)
    return report


def render_preview(run: WeeklyRun, report: dict[str, Any]) -> str:
    lines = [
        f"# Weekly release preview — {run.week}",
        "",
        f"- Plan: `{run.plan_path}`",
        f"- Plan fingerprint: `{report.get('planSha256')}`",
        f"- Release epoch: {run.epoch}",
        f"- Frozen manifest: `{run.manifest_path}`",
        f"- Plan status: {run.plan.get('status')}",
        f"- Executable operations: {len(run.operations)}",
        f"- Blocked operations: {len(report.get('blocked') or [])}",
        f"- Conflicts: {len(report.get('conflicts') or [])}",
        f"- Verdict: **{report.get('verdict')}**",
        "",
        "## Operations",
        "",
        "| Descriptor | Scope | Course | Live state |",
        "| --- | --- | --- | --- |",
    ]
    for check in report.get("checks") or []:
        lines.append(
            f"| `{check['descriptorId']}` | {check['scope']} | {check.get('courseId')} | {check['state']} |"
        )
    for item in report.get("blocked") or []:
        lines.append(f"| `{item['descriptorId']}` | blocked | | {item['reason']} |")
    for item in report.get("conflicts") or []:
        lines.append(f"| `{item['descriptorId']}` | conflict | | {item['reason']} |")
    schedule = report.get("schedule") or []
    if schedule:
        lines += ["", "## Scheduling", "", "| Descriptor | State | Schedule (UTC) |", "| --- | --- | --- |"]
        for item in schedule:
            lines.append(f"| `{item['descriptorId']}` | {item['state']} | {item.get('scheduleUtc') or '—'} |")
        lines += [
            "",
            "`SCHEDULED_PENDING` means the announcement is scheduled for the future and has "
            "**not** been delivered. `MISSED_SCHEDULE` means the scheduled time has passed "
            "without a posted announcement; it is blocked and never posted automatically.",
        ]
    if report.get("conflicts") or report.get("blocked"):
        lines += ["", "## Blocking detail", ""]
        for item in (report.get("conflicts") or []) + (report.get("blocked") or []):
            lines.append(f"- `{item['descriptorId']}`: {item['reason']}")
    return "\n".join(lines) + "\n"


def preview_run(run: WeeklyRun, canvas: live.Week9LiveCanvas, *, now: datetime | None = None) -> dict[str, Any]:
    report = preflight_run(run, canvas, now=now)
    started = time.monotonic()
    backups = content_runner.backup_pages(canvas, run.operations, run.out_dir)
    announcement_backups = backup_announcements(run, canvas)
    front_page_backups = backup_front_pages(run, canvas)
    report["backups"] = backups
    report["announcementBackups"] = announcement_backups
    report["frontPageBackups"] = front_page_backups
    atomic_write(run.out_dir / "weekly-preflight.json", report)
    text = render_preview(run, report)
    atomic_write_text(run.out_dir / "preview.md", text)
    atomic_write(run.out_dir / "release-summary.json", {
        "schemaVersion": 1,
        "week": run.week,
        "releaseEpoch": run.epoch,
        "verdict": report["verdict"],
        "planStatus": run.plan.get("status"),
        "planSha256": report.get("planSha256"),
        "operations": len(run.operations),
        "blocked": report.get("blocked") or [],
        "conflicts": report.get("conflicts") or [],
        "schedule": report.get("schedule") or [],
        "backups": backups,
    })
    run.timings["preview"] = round(time.monotonic() - started, 3)
    return {"verdict": report["verdict"], "report": report, "preview": text}


def _execution_document(run: WeeklyRun, *, artifact_identity: str) -> dict[str, Any]:
    return {
        "week": run.week,
        "stage": scope_module.CONTENT,
        "artifactIdentity": artifact_identity,
        "releaseEpoch": run.epoch,
        "recoveryEvidenceSha256": run.manifest.get("recoveryEvidenceSha256"),
        "supersedes": list(run.manifest.get("supersedes") or []),
        "descriptors": [release.Week9LiveRelease.manifest_entry(op) for op in run.operations],
    }


def _serialize(document: dict[str, Any]) -> bytes:
    """Byte-exact form used by ``atomic_write``, so the hash is stable."""
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_execution_manifest(run: WeeklyRun, document: dict[str, Any], raw: bytes) -> Path:
    """Create the execution manifest exactly once, after authorization passed."""
    path = run.out_dir / "execution-manifest.json"
    if path.exists():
        if path.read_bytes() != raw:
            raise WeeklyReleaseError(
                "this epoch already has a different execution manifest; use a new epoch",
                code="EPOCH_FROZEN_MANIFEST_CONFLICT",
            )
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if path.read_bytes() != raw:
            raise WeeklyReleaseError(
                "this epoch was given a different execution manifest concurrently",
                code="EPOCH_FROZEN_MANIFEST_CONFLICT",
            )
        return path
    try:
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise WeeklyReleaseError("short execution manifest write", code="EXECUTION_MANIFEST_CORRUPT")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    if path.read_bytes() != raw:
        raise WeeklyReleaseError("execution manifest verification failed", code="EXECUTION_MANIFEST_CORRUPT")
    return path


def publish_run(
    run: WeeklyRun,
    canvas: live.Week9LiveCanvas,
    *,
    claim_authority: Any | None = None,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    allow_partial: bool = False,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    if str(run.plan.get("status")) != weekly_plan.STATUS_APPROVED:
        raise WeeklyReleaseError(
            "the owner has not approved this plan; preflight and preview are allowed, publish is not",
            code="OWNER_APPROVAL_REQUIRED",
        )
    approval_reasons = weekly_plan.verify_approval(run.plan)
    if approval_reasons:
        raise WeeklyReleaseError("; ".join(approval_reasons), code="OWNER_APPROVAL_INVALID")

    # Fail on a wrong-stage activation before writing any local evidence.
    activation = week9_artifact.assert_activated()
    activation_stage = week9_artifact.activation_scope(activation)["stage"]
    if activation_stage != scope_module.CONTENT:
        raise WeeklyReleaseError(
            f"the selected activation certifies the {activation_stage} stage, not content; "
            "prepare a signed content activation for this week",
            code="ACTIVATION_STAGE_MISMATCH",
        )
    artifact_identity = str(activation.get("artifactIdentity") or "")

    if run.plan_meta["blocked"] and not allow_partial:
        raise WeeklyReleaseError(
            "the plan contains blocked operations; an explicit partial-release decision is required",
            code="PARTIAL_RELEASE_BLOCKED",
        )
    publish_started = time.monotonic()
    started = time.monotonic()
    # Always re-run preflight immediately before a write; never trust a report
    # captured earlier in the process (time-of-check/time-of-use).
    report = preflight_run(run, canvas, now=now)
    if report["conflicts"]:
        raise WeeklyReleaseError(
            "preflight found conflicts; refusing to write: "
            + "; ".join(f"{item['descriptorId']}:{item['reason']}" for item in report["conflicts"]),
            code="PREFLIGHT_CONFLICT",
        )
    if run.asset_errors or run.update_errors:
        raise WeeklyReleaseError(
            "the plan declares an invalid asset or assignment-update section: "
            + "; ".join(run.asset_errors + run.update_errors),
            code="PLAN_SECTION_INVALID",
        )
    # Live asset upload and live assignment update are not in the certified
    # operation vocabulary. Publishing is allowed when the declared assets are
    # already hosted and every declared update is already correct; anything that
    # would require a new write scope fails closed before the first mutation.
    asset_writes = [
        item for item in (report.get("assets") or {}).get("checks") or []
        if item.get("state") in (weekly_assets.ABSENT, weekly_assets.FOLDER_ABSENT, weekly_assets.PENDING_LABEL)
    ]
    if asset_writes:
        blocker = weekly_assets.live_upload_blocker()
        raise WeeklyReleaseError(
            f"{blocker['code']}: {len(asset_writes)} asset(s) must be uploaded before publication. "
            + blocker["detail"],
            code=weekly_assets.LIVE_PENDING,
        )
    update_writes = [
        item for item in (report.get("assignmentUpdates") or {}).get("checks") or []
        if item.get("state") == assignment_updates.NEEDS_UPDATE
    ]
    if update_writes:
        blocker = assignment_updates.live_update_blocker()
        raise WeeklyReleaseError(
            f"{blocker['code']}: {len(update_writes)} assignment(s) need an update. " + blocker["detail"],
            code=assignment_updates.LIVE_PENDING,
        )
    # A schedule can cross "now" between prepare and publish. Decide again here
    # rather than failing halfway through the release.
    missed = {
        item["descriptorId"] for item in report.get("schedule") or []
        if item["state"] in ("MISSED_SCHEDULE", "SCHEDULE_INVALID")
    }
    if missed:
        if not allow_partial:
            raise WeeklyReleaseError(
                "an announcement schedule closed before the write window: "
                + ", ".join(sorted(missed)),
                code="SCHEDULE_WINDOW_CLOSED",
            )
        run.operations = [op for op in run.operations if op.descriptorId not in missed]
        run.plan_meta["blocked"].extend({
            "descriptorId": descriptor, "reason": "SCHEDULE_CLOSED_DURING_PUBLISH",
        } for descriptor in sorted(missed))

    backups = content_runner.backup_pages(canvas, run.operations, run.out_dir)
    announcement_backups = backup_announcements(run, canvas)
    front_page_backups = backup_front_pages(run, canvas)
    run.timings["backup"] = round(time.monotonic() - started, 3)

    clock_fn = clock or _utc_now
    recovery_validation = content_runner.validate_recovery_evidence(canvas, {
        "releaseEpoch": run.epoch,
        "supersedes": run.manifest.get("supersedes") or [],
        "recoveryEvidenceSha256": run.manifest.get("recoveryEvidenceSha256"),
        "recoveryDir": run.manifest.get("recoveryDir"),
    }, run.operations)

    # Resolve and validate the claim authority before any epoch file is
    # created, so a misconfigured caller cannot leave a poisoned manifest.
    authority = claim_authority or keychain_claims.default_authority()
    legacy_paths.assert_canonical_authority(authority)

    # Authorize the exact bytes first; only then create the manifest file. A
    # rejected release therefore cannot poison the epoch.
    document = _execution_document(run, artifact_identity=artifact_identity)
    raw = _serialize(document)
    manifest_sha = hashlib.sha256(raw).hexdigest()
    token = recovery._seal_release_recovery(
        manifest_sha256=manifest_sha,
        release_epoch=run.epoch,
        stage=scope_module.CONTENT,
        supersedes=list(run.manifest.get("supersedes") or []),
        validated=int(recovery_validation.get("validated") or 0),
        ledger_roots=list(recovery_validation.get("ledgerRoots") or []),
    )
    grant = scope_module.authorize_release_scope(
        stage=scope_module.CONTENT,
        course_ids=sorted({op.courseId for op in run.operations}),
        allowed_scopes=scope_module.CONTENT_SCOPES,
        descriptor_ids=[op.descriptorId for op in run.operations],
        release_manifest_sha256=manifest_sha,
        artifact_identity=artifact_identity,
        now=clock_fn(),
    )
    execution_manifest = _write_execution_manifest(run, document, raw)
    ledger = release.ReleaseLedger(
        run.out_dir / "ledger",
        release_id=f"{run.week.lower()}-content",
        manifest_sha256=manifest_sha,
        artifact_identity=artifact_identity,
    )
    executor = release.Week9LiveRelease(
        canvas=canvas,
        ledger=ledger,
        release_manifest_path=execution_manifest,
        artifact_identity=artifact_identity,
        allowed_scopes=scope_module.CONTENT_SCOPES,
        release_scope=grant,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
        replay_authority=authority,
        clock=clock_fn,
        recovery_validation=token,
    )
    execution_started = time.monotonic()
    receipts: list[dict[str, Any]] = []
    operation_timings: list[dict[str, Any]] = []
    instrumentation = {"capabilityIssuanceSeconds": 0.0, "capabilityIssuanceCount": 0}
    original_issue = authority_module.issue_scoped_capability
    instrumenting = _INSTRUMENT_LOCK.acquire(blocking=False)

    def timed_issue(*args: Any, **kwargs: Any) -> Any:
        started = time.monotonic()
        try:
            return original_issue(*args, **kwargs)
        finally:
            instrumentation["capabilityIssuanceSeconds"] += time.monotonic() - started
            instrumentation["capabilityIssuanceCount"] += 1

    # Time capability issuance without editing the signed executor: the
    # authority module is the single call site the executor uses.
    if instrumenting:
        authority_module.issue_scoped_capability = timed_issue
    try:
        for op in run.operations:
            op_started = time.monotonic()
            try:
                result = executor.execute(op)
            except Exception as exc:  # noqa: BLE001 - checkpoint then propagate
                checkpoint = {
                    "schemaVersion": 1,
                    "week": run.week,
                    "releaseEpoch": run.epoch,
                    "stoppedAt": clock_fn().isoformat(),
                    "failedDescriptor": op.descriptorId,
                    "errorCode": getattr(exc, "code", type(exc).__name__),
                    "receipts": receipts,
                    "ledger": ledger.snapshot(),
                    "activationDescriptorSet": sorted(op.descriptorId for op in run.operations),
                    "recovery": {
                        "next": "python3 -m scripts.newsletter_studio.publishing.weekly_runner "
                                f"--week {run.week} --epoch {run.epoch} --reconcile-unknown",
                    },
                }
                atomic_write(run.out_dir / "recovery-checkpoint.json", checkpoint)
                raise
            operation_timings.append({
                "descriptorId": op.descriptorId,
                "scope": op.scope,
                "seconds": round(time.monotonic() - op_started, 4),
                "status": result.get("status"),
            })
            receipts.append({"descriptorId": op.descriptorId, **result})
    finally:
        if instrumenting:
            authority_module.issue_scoped_capability = original_issue
            _INSTRUMENT_LOCK.release()
    instrumentation["measured"] = instrumenting
    run.timings["execute"] = round(time.monotonic() - execution_started, 3)
    instrumentation["capabilityIssuanceSeconds"] = round(instrumentation["capabilityIssuanceSeconds"], 4)

    # Independent post-write readback in the same command.
    post_started = time.monotonic()
    post = weekly_preflight(canvas, run.operations, now=clock_fn())
    run.timings["postWriteVerification"] = round(time.monotonic() - post_started, 3)
    post_missing = [
        check["descriptorId"] for check in post["checks"] if check["state"] != ALREADY_SATISFIED
    ]
    if post["conflicts"] or post_missing:
        verdict = FAIL
    elif run.plan_meta["blocked"] or any(
        item.get("status") == release.ALREADY_SATISFIED for item in receipts
    ):
        verdict = WARN
    else:
        verdict = PASS
    packet = {
        "schemaVersion": 1,
        "week": run.week,
        "stage": scope_module.CONTENT,
        "verdict": verdict,
        "completedAt": clock_fn().isoformat(),
        "releaseEpoch": run.epoch,
        "artifactIdentity": artifact_identity,
        "planSha256": run.manifest.get("planSha256"),
        "manifestPath": str(run.manifest_path),
        "executionManifestSha256": manifest_sha,
        "activationDescriptorSet": sorted(op.descriptorId for op in run.operations),
        "releaseScope": grant.as_record(),
        "authorizationMode": executor.authorization_mode,
        "backups": backups,
        "announcementBackups": announcement_backups,
        "frontPageBackups": front_page_backups,
        "blocked": run.plan_meta["blocked"],
        "receipts": receipts,
        "ledger": ledger.snapshot(),
        "recoveryValidation": recovery_validation,
        "postWriteVerification": {
            "verdict": post["verdict"], "conflicts": post["conflicts"],
            "notApplied": post_missing,
        },
        "claimAuthority": authority.status(),
        "claimAuthorityKind": getattr(authority, "kind", "unknown"),
        "claimAuthorityTestOnly": getattr(authority, "kind", "") not in legacy_paths.ALLOWED_AUTHORITY_KINDS,
        "claimAuthoritySecretReads": getattr(authority, "secret_reads", 0),
        "claimAuthorityInvocations": getattr(authority, "invocations", 0),
        "claimAuthorityAttributeReads": {
            "coreFoundation": getattr(authority, "attribute_reads_cf", 0),
            "securityCli": getattr(authority, "attribute_reads_cli", 0),
            "legacyService": getattr(authority, "legacy_reads", 0),
        },
        "assets": {
            "declared": len(run.assets),
            "manifestSha256": weekly_assets.asset_manifest_sha256(run.assets) if run.assets else None,
            "preflight": report.get("assets"),
        },
        "assignmentUpdates": {
            "declared": len(run.updates),
            "preflight": report.get("assignmentUpdates"),
        },
        "orchestratorCertified": bool(
            (run.plan.get("ownerApproval") or {}).get("orchestratorSha256") == orchestrator_sha256()
        ),
        "orchestratorSha256": orchestrator_sha256(),
        "orchestratorBinding": "signed-plan-approval",
        "mutationCount": sum(
            1 for item in receipts
            if item.get("status") == release.VERIFIED and not item.get("skipped")
        ),
        "alreadySatisfied": sum(
            1 for item in receipts
            if item.get("status") == release.ALREADY_SATISFIED
            or (item.get("status") == release.VERIFIED and item.get("skipped"))
        ),
        "timings": dict(run.timings),
        "instrumentation": {
            **instrumentation,
            "operationCount": len(run.operations),
            "operationTimings": operation_timings,
            "keychainCliInvocations": getattr(authority, "invocations", 0),
            "keychainAttributeReadsCf": getattr(authority, "attribute_reads_cf", 0),
            "keychainLegacyReads": getattr(authority, "legacy_reads", 0),
            "secretReads": getattr(authority, "secret_reads", 0),
            "canvasMutations": sum(
                1 for item in receipts
                if item.get("status") == release.VERIFIED and not item.get("skipped")
            ),
            "canvasReads": "counted by the transport HTTP layer, not the orchestrator",
        },
        "overallSeconds": round(time.monotonic() - publish_started, 3),
    }
    atomic_write(run.out_dir / "gold-packet.json", packet)
    return {"verdict": verdict, "packet": packet, "report": report}


def verify_run(
    run: WeeklyRun,
    canvas: live.Week9LiveCanvas,
    *,
    expect_published: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Independent read-only verification of live Canvas state."""
    started = time.monotonic()
    report = weekly_preflight(canvas, run.operations, now=now)
    asset_report = weekly_assets.preflight_assets(canvas, run.assets, enabled=bool(run.assets))
    update_report = assignment_updates.preflight_updates(canvas, run.updates)
    verified, missing = [], []
    for check in report["checks"]:
        if check["state"] == ALREADY_SATISFIED:
            verified.append(check["descriptorId"])
        else:
            missing.append(check["descriptorId"])
    asset_missing = [
        item["descriptorId"] for item in asset_report["checks"] if item["state"] != weekly_assets.MATCHING
    ]
    update_pending = [
        item["descriptorId"] for item in update_report["checks"]
        if item["state"] != assignment_updates.ALREADY_CORRECT
    ]
    if report["conflicts"] or asset_report["conflicts"] or update_report["conflicts"]:
        verdict = FAIL
    elif expect_published and (missing or asset_missing or update_pending):
        verdict = FAIL
    elif missing or asset_missing or update_pending or run.plan_meta["blocked"]:
        verdict = WARN
    else:
        verdict = PASS
    result = {
        "schemaVersion": 1,
        "week": run.week,
        "releaseEpoch": run.epoch,
        "verdict": verdict,
        "verified": verified,
        "notApplied": missing,
        "conflicts": report["conflicts"] + asset_report["conflicts"] + update_report["conflicts"],
        "blocked": run.plan_meta["blocked"],
        "schedule": report["schedule"],
        "assets": {
            "declared": len(run.assets),
            "verified": [
                item["descriptorId"] for item in asset_report["checks"]
                if item["state"] == weekly_assets.MATCHING
            ],
            "notHosted": asset_missing,
        },
        "assignmentUpdates": {
            "declared": len(run.updates),
            "alreadyCorrect": [
                item["descriptorId"] for item in update_report["checks"]
                if item["state"] == assignment_updates.ALREADY_CORRECT
            ],
            "pending": update_pending,
        },
        "checkedAt": (now or _utc_now()).isoformat(),
    }
    atomic_write(run.out_dir / "verification.json", result)
    run.timings["verify"] = round(time.monotonic() - started, 3)
    return result


def reconcile_unknown(run: WeeklyRun) -> dict[str, Any]:
    """Report every UNKNOWN ledger entry; never retries automatically."""
    ledger_snapshot = {}
    ledger_path = run.out_dir / "ledger" / "ledger.json"
    if ledger_path.exists():
        try:
            ledger_snapshot = json.loads(ledger_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            ledger_snapshot = {}
    unknown = [
        descriptor for descriptor, entry in (ledger_snapshot.get("entries") or {}).items()
        if str((entry or {}).get("status") or "") == release.UNKNOWN
    ]
    return {
        "week": run.week,
        "releaseEpoch": run.epoch,
        "unknown": unknown,
        "next": (
            "python3 -m scripts.newsletter_studio.publishing.weekly_runner "
            f"--week {run.week} --epoch {run.epoch} --verify"
        ),
        "detail": (
            "UNKNOWN operations are never retried automatically. Inspect live Canvas with --verify, "
            "record the outcome, and use a later epoch with sealed recovery evidence if a re-apply is needed."
        ),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="weekly_runner",
        description="GOLD weekly Canvas publisher (read-only by default).",
    )
    parser.add_argument("--week", required=True, help="school week code from the canonical calendar, e.g. Q3W1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare", action="store_true",
                      help="read-only: validate the week plan, activation and claim authority (alias of --preflight)")
    mode.add_argument("--preflight", action="store_true", help="read-only preflight (default)")
    mode.add_argument("--preview", action="store_true", help="preflight + backups + owner-readable preview")
    mode.add_argument("--publish", action="store_true", help="execute an owner-approved plan through every gate")
    mode.add_argument("--verify", action="store_true", help="independent read-only verification of live state")
    mode.add_argument("--gold", action="store_true", help="print the GOLD certification for this week's epoch")
    mode.add_argument("--status", action="store_true", help="report plan, activation and claim-authority status")
    mode.add_argument(
        "--approve", action="store_true",
        help="owner ceremony: sign the exact plan content with the release key and mark it APPROVED",
    )
    mode.add_argument("--reconcile-unknown", action="store_true", help="report in-doubt operations without retrying")
    mode.add_argument("--legacy-status", action="store_true",
                      help="report which frozen Q2W9 paths remain quarantined and which publisher is canonical")
    parser.add_argument("--plan", help="path to the week plan (default .local/newsletter-studio/week-plans/<WEEK>.json)")
    parser.add_argument("--epoch", type=int, default=1, help="release epoch (default 1)")
    parser.add_argument("--out", help="evidence directory (default .local/.../weekly/<week>/epoch-<n>)")
    parser.add_argument("--activation", help="path to a week-specific signed activation record")
    parser.add_argument(
        "--public-key",
        help="tests only: sign/verify capabilities with this key. The transport still verifies "
             "against the pinned key, so a non-pinned key cannot perform a live write.",
    )
    parser.add_argument("--private-key", help="tests/owner ceremony: signing key for capabilities")
    parser.add_argument(
        "--approved-by",
        help="with --approve: who is approving (defaults to the current user)",
    )
    parser.add_argument("--allow-past-partial", action="store_true",
                        help="publish the non-blocked operations when a schedule is past")
    parser.add_argument("--expect-published", action="store_true", help="with --verify, treat not-applied as failure")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)
    if args.prepare:
        # Explicit, documented alias of the read-only preflight path.
        args.preflight = True

    week = args.week
    try:
        weekly_plan.week_record(week)
    except PublishingError as exc:
        print(f"FAIL: {exc} [{exc.code}]", file=sys.stderr)
        return 2

    if args.legacy_status:
        payload = legacy_paths.status()
        print(json.dumps(payload, indent=2) if args.json else "\n".join([
            "Canonical publisher: " + payload["canonicalPublisher"],
            "Canonical claim authority: " + payload["canonicalAuthority"],
            f"Quarantined frozen modules: {len(payload['quarantinedModules'])}",
            f"Quarantined legacy call sites: {payload['quarantinedLegacyCallSites']}",
            f"Verdict: {payload['verdict']}",
        ]))
        return 0 if payload["verdict"] == PASS else 1

    if args.gold:
        epoch = epoch_dir(week, args.epoch)
        packet_path = epoch / "gold-packet.json"
        verification_path = epoch / "verification.json"
        if not packet_path.exists():
            print(f"FAIL: no GOLD packet for {week} epoch {args.epoch} at {packet_path}", file=sys.stderr)
            return 2
        try:
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"FAIL: GOLD packet is unreadable [{type(exc).__name__}]", file=sys.stderr)
            return 2
        verification = {}
        if verification_path.exists():
            try:
                verification = json.loads(verification_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                verification = {}
        # Bind the report to the frozen execution manifest so a hand-written
        # packet cannot claim GOLD for a different release.
        execution_path = epoch / "execution-manifest.json"
        expected_manifest_sha = str(packet.get("executionManifestSha256") or "")
        if execution_path.exists():
            actual_manifest_sha = hashlib.sha256(execution_path.read_bytes()).hexdigest()
            execution_verified = bool(expected_manifest_sha) and actual_manifest_sha == expected_manifest_sha
        else:
            actual_manifest_sha = ""
            execution_verified = False
        payload = {
            "week": week,
            "releaseEpoch": args.epoch,
            "packetPath": str(packet_path),
            "executionManifestVerified": execution_verified,
            "executionManifestSha256": actual_manifest_sha,
            "verdict": packet.get("verdict"),
            "mutationCount": packet.get("mutationCount"),
            "alreadySatisfied": packet.get("alreadySatisfied"),
            "claimAuthorityKind": packet.get("claimAuthorityKind"),
            "claimAuthoritySecretReads": packet.get("claimAuthoritySecretReads"),
            "orchestratorCertified": packet.get("orchestratorCertified"),
            "postWriteVerification": packet.get("postWriteVerification"),
            "verificationVerdict": verification.get("verdict"),
            "timings": packet.get("timings"),
            "productionValidated": False,
            "productionNote": (
                "Engineering certification only. Production Gold requires an approved, bounded "
                "live verification against the real login Keychain and real Canvas."
            ),
        }
        print(json.dumps(payload, indent=2) if args.json else _render_gold(payload))
        certified = packet.get("verdict") in (PASS, WARN) and execution_verified
        return 0 if certified else 1

    if args.status:
        plan_file = Path(args.plan) if args.plan else weekly_plan.plan_path(week)
        with activation_file(args.activation):
            try:
                identity = activation_identity()
                activation_state = "SIGNED_AND_VERIFIED"
                stage = str(week9_artifact.activation_scope(week9_artifact.assert_activated())["stage"])
                allowed = sorted(week9_artifact.activation_scope(week9_artifact.assert_activated())["descriptorIds"])
            except Exception as exc:  # noqa: BLE001
                identity, activation_state = "", f"NOT_CERTIFIED: {getattr(exc, 'code', type(exc).__name__)}"
                stage, allowed = "", []
        plan_descriptors: list[str] = []
        plan_error = ""
        approved_orchestrator = ""
        plan: dict[str, Any] = {}
        try:
            plan, _ = weekly_plan.load_plan(week, path=plan_file)
            plan_descriptors = sorted(entry["descriptorId"] for entry in plan["descriptors"])
            approved_orchestrator = str((plan.get("ownerApproval") or {}).get("orchestratorSha256") or "")
        except weekly_plan.WeekPlanError as exc:
            plan_error = f"{exc.code}: {exc}"
        payload = {
            "week": week,
            "canonicalTitle": weekly_plan.canonical_title(week),
            "canonicalSlug": weekly_plan.canonical_slug(week),
            "planPath": str(plan_file),
            "planPresent": plan_file.exists(),
            "planError": plan_error,
            "planDescriptors": plan_descriptors,
            "planAssets": len((plan.get("assets") or [])),
            "planAssignmentUpdates": len((plan.get("assignmentUpdates") or [])),
            "epochs": existing_epochs(week),
            "artifactIdentity": identity,
            "activation": activation_state,
            "activationStage": stage,
            "activationDescriptors": allowed,
            "activationCoversPlan": bool(plan_descriptors) and plan_descriptors == allowed,
            "orchestratorCertified": approved_orchestrator == orchestrator_sha256(),
            "orchestratorSha256": orchestrator_sha256(),
            "orchestratorApprovedSha256": approved_orchestrator,
            "orchestratorBinding": "signed-plan-approval",
            "claimAuthority": (keychain_claims.default_authority().status()),
            "legacyPaths": legacy_paths.status(),
            "assetHosting": {
                "liveUploadCertified": False,
                "blocker": weekly_assets.LIVE_PENDING,
            },
            "assignmentUpdates": {
                "liveUpdateCertified": False,
                "blocker": assignment_updates.LIVE_PENDING,
            },
        }
        print(json.dumps(payload, indent=2) if args.json else _render_status(payload))
        return 0

    if args.approve:
        try:
            plan, resolved = weekly_plan.load_plan(week, path=args.plan, for_approval=True)
            approval = weekly_plan.sign_approval(
                plan,
                approved_by=args.approved_by or os.environ.get("USER") or "owner",
                approved_at=_utc_now().isoformat(),
                private_key_path=args.private_key,
                public_key_path=args.public_key,
            )
            plan["status"] = weekly_plan.STATUS_APPROVED
            plan["ownerApproval"] = approval
            reasons = weekly_plan.validate_plan(plan, week=week, require_approved=True)
            if reasons:
                raise weekly_plan.WeekPlanError("; ".join(reasons), code="WEEK_PLAN_INVALID")
            atomic_write(resolved, plan)
            print(json.dumps({
                "week": week,
                "planPath": str(resolved),
                "status": plan["status"],
                "planSha256": approval["planSha256"],
                "keyId": approval["keyId"],
            }, indent=2) if args.json else (
                f"APPROVED {week}\nplan: {resolved}\nplanSha256: {approval['planSha256']}\n"
                f"keyId: {approval['keyId']}"
            ))
            return 0
        except PublishingError as exc:
            print(f"FAIL: {exc} [{exc.code}]", file=sys.stderr)
            return 2

    try:
        with activation_file(args.activation):
            if args.reconcile_unknown:
                run = prepare(week, plan_path=args.plan, epoch=args.epoch, out_dir=args.out)
                result = reconcile_unknown(run)
                print(json.dumps(result, indent=2) if args.json else _render_reconcile(result))
                return 0

            if args.publish:
                run = prepare(week, plan_path=args.plan, epoch=args.epoch, require_approved=True, out_dir=args.out)
                canvas = live.Week9LiveCanvas.from_env()
                result = publish_run(
                    run, canvas,
                    private_key_path=args.private_key,
                    public_key_path=args.public_key,
                    allow_partial=args.allow_past_partial,
                )
                print(json.dumps(result["packet"], indent=2) if args.json else _render_publish(result))
                return 0 if result["verdict"] in (PASS, WARN) else 1

            scratch_mode = not (args.verify or args.reconcile_unknown)
            run = prepare(week, plan_path=args.plan, epoch=args.epoch, out_dir=args.out, scratch=scratch_mode)
            canvas = live.Week9LiveCanvas.from_env_read_only()
            if args.verify:
                result = verify_run(run, canvas, expect_published=args.expect_published)
                print(json.dumps(result, indent=2) if args.json else _render_verify(result))
                return 0 if result["verdict"] in (PASS, WARN) else 1
            if args.preview:
                result = preview_run(run, canvas)
                print(json.dumps(result["report"], indent=2) if args.json else result["preview"])
                return 0 if result["verdict"] in (PASS, WARN) else 1
            report = preflight_run(run, canvas)
            print(json.dumps(report, indent=2) if args.json else _render_preflight(report, run))
            return 0 if report["verdict"] in (PASS, WARN) else 1
    except PublishingError as exc:
        print(f"FAIL: {exc} [{exc.code}]", file=sys.stderr)
        if getattr(exc, "code", "") == "ASSET_STAGE_REQUIRES_OWNER_CERTIFICATION":
            print(ASSET_STAGE_NOTE, file=sys.stderr)
        return 2
    except live.Week9LiveError as exc:
        print(f"FAIL: live Canvas error [{exc.code}]: {exc}", file=sys.stderr)
        return 2


def _render_status(payload: dict[str, Any]) -> str:
    authority = payload["claimAuthority"]
    legacy = payload.get("legacyPaths") or {}
    return "\n".join([
        f"Week: {payload['week']}",
        f"Canonical title: {payload['canonicalTitle']}",
        f"Canonical slug: {payload['canonicalSlug']}",
        f"Plan: {payload['planPath']} (present={payload['planPresent']})",
        f"Plan descriptors: {len(payload.get('planDescriptors') or [])}  "
        f"assets: {payload.get('planAssets', 0)}  assignment updates: {payload.get('planAssignmentUpdates', 0)}",
        f"Existing epochs: {payload['epochs'] or 'none'}",
        f"Activation: {payload['activation']} stage={payload.get('activationStage') or '-'}",
        f"Activation descriptors: {len(payload.get('activationDescriptors') or [])} "
        f"coversPlan={payload.get('activationCoversPlan')}",
        f"Orchestrator bound by signed approval: {payload['orchestratorCertified']} "
        f"sha256={payload['orchestratorSha256'][:16]}",
        f"Claim authority: {authority['kind']} available={authority['available']} "
        f"secretReads={authority.get('secretDataReadsInNormalPath')} "
        f"channel={authority.get('attributeReadChannel')}",
        f"Legacy paths quarantined: {len(legacy.get('quarantinedModules') or [])} "
        f"(call sites {legacy.get('quarantinedLegacyCallSites', 0)}) verdict={legacy.get('verdict')}",
        f"Live asset upload: {'certified' if payload['assetHosting']['liveUploadCertified'] else 'pending certification'}",
        f"Live assignment update: {'certified' if payload['assignmentUpdates']['liveUpdateCertified'] else 'pending certification'}",
    ])


def _render_gold(payload: dict[str, Any]) -> str:
    lines = [
        f"Week: {payload['week']}  epoch: {payload['releaseEpoch']}",
        f"Packet: {payload['packetPath']}",
        f"Release verdict: {payload['verdict']}",
        f"Mutations applied: {payload['mutationCount']}  already satisfied: {payload['alreadySatisfied']}",
        f"Execution manifest verified: {payload.get('executionManifestVerified')}",
        f"Post-write verification: {(payload.get('postWriteVerification') or {}).get('verdict')}",
        f"Claim authority: {payload['claimAuthorityKind']} "
        f"secret reads: {payload['claimAuthoritySecretReads']}",
        f"Orchestrator certified: {payload['orchestratorCertified']}",
        f"Independent verification: {payload.get('verificationVerdict') or 'not run'}",
        "",
        "Engineering verdict: " + (
            "GOLD" if payload['verdict'] in ("PASS", "WARN") and payload.get("executionManifestVerified")
            else "NOT GOLD"
        ),
        "Production verdict: PENDING — " + payload["productionNote"],
    ]
    timings = payload.get("timings") or {}
    if timings:
        lines += ["", "Timings (seconds):"]
        lines += [f"  {key:<20} {value}" for key, value in sorted(timings.items())]
    return "\n".join(lines)


def _render_preflight(report: dict[str, Any], run: WeeklyRun) -> str:
    lines = [
        f"Week: {run.week}  epoch: {run.epoch}  plan: {run.plan.get('status')}",
        f"Executable: {report['executableDescriptorCount']}  blocked: {len(report['blocked'])}  "
        f"conflicts: {len(report['conflicts'])}",
        f"Verdict: {report['verdict']}",
    ]
    for check in report["checks"]:
        lines.append(f"  {check['state']:<18} {check['descriptorId']}")
    for item in report["blocked"]:
        lines.append(f"  {'BLOCKED':<18} {item['descriptorId']} ({item['reason']})")
    for item in report["conflicts"]:
        lines.append(f"  {'CONFLICT':<18} {item['descriptorId']} ({item['reason']})")
    for item in report.get("schedule") or []:
        lines.append(f"  schedule           {item['descriptorId']}: {item['state']} {item.get('scheduleUtc') or ''}")
    return "\n".join(lines)


def _render_publish(result: dict[str, Any]) -> str:
    packet = result["packet"]
    lines = [
        f"Week: {packet['week']}  epoch: {packet['releaseEpoch']}",
        f"Verdict: {packet['verdict']}",
        f"Mutations: {packet['mutationCount']}  already satisfied: {packet['alreadySatisfied']}",
        f"Claim authority secret reads: {packet['claimAuthoritySecretReads']}",
        f"Ledger entries: {len((packet.get('ledger') or {}).get('entries') or {})}",
    ]
    for item in packet["receipts"]:
        lines.append(f"  {item['status']:<18} {item['descriptorId']}")
    return "\n".join(lines)


def _render_verify(result: dict[str, Any]) -> str:
    lines = [f"Week: {result['week']}  epoch: {result['releaseEpoch']}  verdict: {result['verdict']}"]
    lines.append(f"Verified: {len(result['verified'])}  not applied: {len(result['notApplied'])}")
    for descriptor in result["verified"]:
        lines.append(f"  VERIFIED           {descriptor}")
    for descriptor in result["notApplied"]:
        lines.append(f"  NOT_APPLIED        {descriptor}")
    for item in result["conflicts"]:
        lines.append(f"  CONFLICT           {item['descriptorId']} ({item['reason']})")
    return "\n".join(lines)


def _render_reconcile(result: dict[str, Any]) -> str:
    if not result["unknown"]:
        return f"Week: {result['week']}  no UNKNOWN operations"
    lines = [f"Week: {result['week']}  UNKNOWN operations (no automatic retry):"]
    lines += [f"  {descriptor}" for descriptor in result["unknown"]]
    lines.append(result["detail"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    return _cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
