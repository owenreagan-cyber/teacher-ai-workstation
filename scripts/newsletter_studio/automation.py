"""Local weekly preparation automation for Newsletter Studio (NS3-E).

Automation here means preparation only. It may read local sources, run the same
validators the studio runs, and write a readiness summary. It may not approve
content, grant release authority, publish, announce, or roll back anything.

Runs are idempotent: the report for a week is a single file, and it is only
rewritten when the underlying inputs change. Re-checking a week does not create
duplicate drafts or duplicate reports.

Scheduling is opt-in. ``enable_schedule`` records intent locally; nothing is
installed and no background daemon is started by this module.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio import calendar as calendar_intel
from scripts.newsletter_studio.publishing import audit, approvals as pub_approvals, models as pub_models
from scripts.newsletter_studio.publishing import scopes as pub_scopes

AUTOMATION_ROOT = pub_models.STUDIO_HOME / "automation"
WEEK_ROOT = AUTOMATION_ROOT / "weeks"
SCHEDULE_FILE = AUTOMATION_ROOT / "schedule.json"

AUTOMATION_CAPABILITIES = (
    "prepare local drafts",
    "refresh local source evidence",
    "run validations",
    "create readiness reports",
    "surface warnings",
)
AUTOMATION_PROHIBITIONS = (
    "approve content for the teacher",
    "grant live publication authorization",
    "publish pages",
    "send announcements",
    "execute rollbacks",
    "modify protected permanent policies",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _atomic(path: Path, payload: dict[str, Any]) -> None:
    pub_models.atomic_write(path, payload)


def upcoming_week(today: date | None = None) -> dict[str, Any] | None:
    day = today or date.today()
    weeks = calendar_intel.load_instructional_weeks()
    for record in weeks:
        start = date.fromisoformat(record["start"])
        end = date.fromisoformat(record["end"])
        if start <= day <= end:
            return record
    for record in weeks:
        if date.fromisoformat(record["start"]) > day:
            return record
    return None


def _verification_summary(week: str) -> dict[str, Any]:
    try:
        from scripts.newsletter_studio.publishing import verification

        return verification.verification_summary(week)
    except Exception as exc:  # noqa: BLE001
        return {"targetStatus": "SOURCE UNAVAILABLE", "liveVerified": False, "detail": f"{type(exc).__name__}"}


def _approval_state(code: str, candidate: dict[str, Any] | None) -> dict[str, Any]:
    if not candidate:
        return {"invalidated": [], "valid": []}
    invalidated: list[dict[str, Any]] = []
    valid: list[dict[str, Any]] = []
    for scope in pub_scopes.all_scopes():
        record = pub_approvals.load_approval(candidate["candidateId"], scope)
        if not record:
            continue
        current = pub_approvals.validate_operation_approval(
            candidate, scope, operation=pub_scopes.definition(scope)["operation"],
            target=candidate.get("target"),
        )
        entry = {
            "scope": scope,
            "approvalId": record.get("approvalId"),
            "expiresAt": record.get("expiresAt"),
            "reasons": current["reasons"],
        }
        (valid if current["valid"] else invalidated).append(entry)
    return {"invalidated": invalidated, "valid": valid}


def build_report(week: str, *, today: date | None = None) -> dict[str, Any]:
    """Compute the readiness report without writing it."""
    from scripts.newsletter_studio import service

    record = service.find_week(week)
    code = record["code"]
    day = today or date.today()
    calendar_status = calendar_intel.source_status()
    week_ctx: dict[str, Any] = {}
    if calendar_status.get("status") == "AVAILABLE":
        cal = calendar_intel.load_calendar()
        week_ctx = calendar_intel.week_context(cal, {
            "start": record["start"], "end": record["end"],
        })
    else:
        week_ctx = {"instructionalDays": [], "trackOut": None, "source": "unavailable"}

    instructional_days = len(week_ctx.get("instructionalDays") or [])
    track_out = week_ctx.get("trackOut")
    non_instructional = instructional_days == 0
    state = service.state(code)
    summary = state.get("summary") or {}
    draft = state.get("draft") or {}
    preparation = state.get("preparation") or {}
    candidate = pub_models.list_candidates(code)
    latest = candidate[-1] if candidate else None
    approval_info = _approval_state(code, latest)

    checks: list[dict[str, Any]] = []

    def check(check_id: str, status: str, label: str, detail: str = "") -> None:
        checks.append({"id": check_id, "status": status, "label": label, "detail": detail})

    check("calendar-source", "PASS" if calendar_status.get("status") == "AVAILABLE" else "WARN",
          "Canonical school calendar", calendar_status.get("status", ""))
    check("instructional-week", "PASS" if instructional_days else "WARN",
          "Instructional days in this week", f"{instructional_days} day(s)")
    if track_out:
        check("track-out", "WARN", "Track-out boundary", "This week overlaps a track-out period.")
    week_entry = next((item for item in state.get("weeks") or [] if item.get("code") == code), None)
    has_saved_draft = bool(week_entry and week_entry.get("hasDraft"))
    if state.get("corruption"):
        draft_detail, draft_status = "corrupt draft", "WARN"
    elif has_saved_draft:
        draft_detail, draft_status = "saved studio draft", "PASS"
    elif state.get("draft"):
        draft_detail, draft_status = "no saved studio draft; seeded from the canonical plan", "WARN"
    else:
        draft_detail, draft_status = "no saved draft", "WARN"
    check("draft-state", draft_status, "Saved draft", draft_detail)
    validation = summary.get("validationResult")
    check("required-sections", "PASS" if validation == "PASS" else "WARN",
          "Required sections and validation", str(validation))
    missing = summary.get("sections", {}).get("missing") if isinstance(summary.get("sections"), dict) else None
    if missing:
        check("missing-sections", "WARN", "Missing content", ", ".join(missing))
    check("family-links", "PASS" if summary.get("quickLinks") == 11 else "WARN",
          "Family Quick Links", f"{summary.get('quickLinks', 0)}/11")
    prep_readiness = preparation.get("readiness")
    check(
        "editorial-verification",
        "PASS" if prep_readiness == "PASS" else ("FAIL" if prep_readiness == "FAIL" else "WARN"),
        "Editorial verification",
        str(prep_readiness or preparation.get("error") or "not run"),
    )
    check("theme", "PASS" if draft.get("theme") else "WARN", "Selected theme",
          str((draft.get("theme") or {}).get("id") if isinstance(draft.get("theme"), dict) else draft.get("theme")))
    print_cert = (latest or {}).get("printCertification") or {}
    check("print-readiness", "PASS" if print_cert.get("status") == "PASS" else "WARN",
          "Print candidate readiness", str(print_cert.get("status") or "NOT_RUN"))
    check("approvals", "FAIL" if approval_info["invalidated"] else "PASS", "Approval validity",
          f"{len(approval_info['valid'])} valid, {len(approval_info['invalidated'])} invalidated")
    verification = _verification_summary(code)
    check("canvas-target", "PASS" if verification.get("liveVerified") else "WARN",
          "Read-only Canvas target", str(verification.get("targetStatus") or "SOURCE UNAVAILABLE"))

    failing = [item for item in checks if item["status"] == "FAIL"]
    warnings = [item for item in checks if item["status"] == "WARN"]
    if non_instructional:
        readiness = "NOT_REQUIRED"
        next_action = "No newsletter is required for this week; confirm the school calendar."
    elif failing:
        readiness = "BLOCKED"
        next_action = f"Resolve {len(failing)} blocking item(s): " + ", ".join(item["label"] for item in failing)
    elif warnings:
        readiness = "NEEDS_ATTENTION"
        next_action = "Review: " + ", ".join(item["label"] for item in warnings[:4])
    else:
        readiness = "READY_FOR_REVIEW"
        next_action = "Open Newsletter Studio and review the draft; approval remains a teacher action."

    fingerprint_payload = {
        "week": code,
        "checks": checks,
        "readiness": readiness,
        "nextTeacherAction": next_action,
        "verification": {k: verification.get(k) for k in ("targetStatus", "liveVerified", "evidence")},
        "candidateId": (latest or {}).get("candidateId"),
        "revision": (latest or {}).get("revision"),
    }
    return {
        "schemaVersion": 1,
        "week": code,
        "weekStart": record["start"],
        "weekEnd": record["end"],
        "generatedFor": day.isoformat(),
        "readiness": readiness,
        "nextTeacherAction": next_action,
        "checks": checks,
        "warnings": warnings,
        "blocking": failing,
        "instructionalDays": week_ctx.get("instructionalDays") or [],
        "trackOut": track_out,
        "candidate": {"candidateId": (latest or {}).get("candidateId"), "revision": (latest or {}).get("revision")},
        "approvals": approval_info,
        "targetVerification": verification,
        "liveWritesEnabled": False,
        "mode": "SIMULATION / LIVE DISABLED",
        "automation": {
            "capabilities": list(AUTOMATION_CAPABILITIES),
            "prohibitions": list(AUTOMATION_PROHIBITIONS),
        },
        "fingerprint": pub_models.sha_payload(fingerprint_payload),
    }


def prepare_week(week: str | None = None, *, today: date | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Build and idempotently persist one week's readiness report."""
    if not week:
        record = upcoming_week(today)
        if not record:
            return {"week": None, "readiness": "NO_WEEK", "detail": "No upcoming instructional week is defined."}
        week = record["code"]
    report = build_report(week, today=today)
    path = WEEK_ROOT / f"{report['week'].lower()}.json"
    existing = _read(path)
    report["runId"] = f"prep-{report['week'].lower()}-{report['fingerprint'][:12]}"
    if existing and existing.get("fingerprint") == report["fingerprint"]:
        existing = dict(existing)
        existing["fileWritten"] = False
        existing["reused"] = True
        return existing
    report["preparedAt"] = (now or datetime.now(timezone.utc)).isoformat()
    report["fileWritten"] = True
    report["reused"] = False
    _atomic(path, report)
    report["path"] = str(path)
    audit.record(
        "AUTOMATION_RUN",
        week=report["week"],
        candidate_id=(report.get("candidate") or {}).get("candidateId"),
        result=report["readiness"],
        detail=report["nextTeacherAction"][:2000],
        metadata={"fingerprint": report["fingerprint"], "runId": report["runId"]},
    )
    return report


def schedule_state() -> dict[str, Any]:
    record = _read(SCHEDULE_FILE) or {}
    return {
        "enabled": bool(record.get("enabled")),
        "weeksAhead": int(record.get("weeksAhead") or 1),
        "updatedAt": record.get("updatedAt"),
        "mechanism": "local scheduler integration (manual or launchd); this module never installs a service",
        "disable": "python3 -m scripts.newsletter_studio.automation --disable",
    }


def enable_schedule(*, weeks_ahead: int = 1, actor: str = "teacher") -> dict[str, Any]:
    record = {
        "schemaVersion": 1, "enabled": True, "weeksAhead": int(weeks_ahead),
        "enabledBy": actor, "updatedAt": _now(),
        "scope": "preparation only — no publication authority",
    }
    _atomic(SCHEDULE_FILE, record)
    return schedule_state()


def disable_schedule(*, actor: str = "teacher") -> dict[str, Any]:
    record = _read(SCHEDULE_FILE) or {}
    record.update({"schemaVersion": 1, "enabled": False, "disabledBy": actor, "updatedAt": _now()})
    _atomic(SCHEDULE_FILE, record)
    return schedule_state()


def run_scheduled() -> dict[str, Any]:
    """One scheduler tick. Does nothing unless the teacher opted in."""
    state = schedule_state()
    if not state["enabled"]:
        return {"ran": False, "reason": "automation schedule is disabled", "state": state}
    report = prepare_week()
    return {"ran": True, "report": report, "state": state}


def automation_status() -> dict[str, Any]:
    weeks = []
    if WEEK_ROOT.exists():
        for path in sorted(WEEK_ROOT.glob("*.json")):
            record = _read(path)
            if not record:
                continue
            weeks.append({
                "week": record.get("week"), "readiness": record.get("readiness"),
                "preparedAt": record.get("preparedAt"), "fingerprint": record.get("fingerprint"),
                "nextTeacherAction": record.get("nextTeacherAction"),
            })
    return {
        "schedule": schedule_state(),
        "weeks": weeks,
        "liveWritesEnabled": False,
        "capabilities": list(AUTOMATION_CAPABILITIES),
        "prohibitions": list(AUTOMATION_PROHIBITIONS),
    }


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Newsletter Studio weekly preparation automation (local only)")
    parser.add_argument("--week", default=None)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--enable", action="store_true")
    parser.add_argument("--disable", action="store_true")
    parser.add_argument("--run-scheduled", action="store_true")
    args = parser.parse_args(argv)
    if args.enable:
        print(json.dumps(enable_schedule(), indent=2))
        return 0
    if args.disable:
        print(json.dumps(disable_schedule(), indent=2))
        return 0
    if args.status:
        print(json.dumps(automation_status(), indent=2))
        return 0
    if args.run_scheduled:
        print(json.dumps(run_scheduled(), indent=2))
        return 0
    report = prepare_week(args.week)
    print(json.dumps(report, indent=2))
    return 0 if report.get("readiness") in ("READY_FOR_REVIEW", "NEEDS_ATTENTION", "NOT_REQUIRED") else 1


if __name__ == "__main__":  # pragma: no cover
    import sys

    raise SystemExit(_cli(sys.argv[1:]))
