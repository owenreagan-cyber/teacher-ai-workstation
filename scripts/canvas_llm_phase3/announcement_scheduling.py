#!/usr/bin/env python3
"""Canonical announcement scheduling policy (OWNER_APPROVED_POLICY).

Weekly agenda and Homeroom newsletter announcements normally publish Friday
at 4:00 PM America/New_York. When that deadline is missed, delivery uses the
ASAP rule below. Assessment first notices and reminders keep their separate
noon/4:00 PM policy and are not governed by this module's ASAP path.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TIMEZONE = "America/New_York"
ASAP_START = time(8, 0)
ASAP_END = time(20, 0)
ASSESSMENT_REMINDER_TIME = time(16, 0)
AUTHORITY = "OWNER_APPROVED_POLICY"

IMMEDIATE = "PUBLISH_IMMEDIATELY"
TODAY_0800 = "SCHEDULE_TODAY_08_00"
NEXT_DAY_0800 = "SCHEDULE_NEXT_DAY_08_00"


def _local(now: datetime) -> datetime:
    tz = ZoneInfo(TIMEZONE)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def resolve_asap_delivery(now: datetime) -> dict:
    """Resolve the ASAP weekly-announcement delivery decision.

    The caller must pass the actual local deployment-preparation time.
    Execution always requires explicit deployment authorization.
    """
    local = _local(now)
    current = local.time()
    if ASAP_START <= current < ASAP_END:
        action = IMMEDIATE
        scheduled_for = local
        detail = "current local time is within 08:00–19:59:59; publish immediately after deployment authorization"
    elif current < ASAP_START:
        action = TODAY_0800
        scheduled_for = datetime.combine(local.date(), ASAP_START, tzinfo=local.tzinfo)
        detail = "current local time is before 08:00; schedule for 08:00 the same day"
    else:
        action = NEXT_DAY_0800
        scheduled_for = datetime.combine(local.date() + timedelta(days=1),
                                        ASAP_START, tzinfo=local.tzinfo)
        detail = "current local time is 20:00 or later; schedule for 08:00 the following day"
    return {
        "authority": AUTHORITY,
        "mode": "ASAP_AFTER_MISSED_FRIDAY_DEADLINE",
        "timezone": TIMEZONE,
        "evaluated_at": local.isoformat(),
        "action": action,
        "scheduled_for": scheduled_for.isoformat(),
        "immediate": action == IMMEDIATE,
        "detail": detail,
        "recompute_at_deployment": True,
        "execution_requires_deployment_authorization": True,
    }


def assessment_reminder_time(day: date) -> datetime:
    """Assessment reminders retain the separate 4:00 PM policy (not ASAP)."""
    return datetime.combine(day, ASSESSMENT_REMINDER_TIME, tzinfo=ZoneInfo(TIMEZONE))


def command_self_test() -> int:
    tz = ZoneInfo(TIMEZONE)

    def at(y, m, d, hh, mm):
        return datetime(y, m, d, hh, mm, tzinfo=tz)

    assert resolve_asap_delivery(at(2026, 11, 14, 7, 59))["action"] == TODAY_0800
    assert resolve_asap_delivery(at(2026, 11, 14, 8, 0))["action"] == IMMEDIATE
    assert resolve_asap_delivery(at(2026, 11, 14, 10, 0))["action"] == IMMEDIATE
    assert resolve_asap_delivery(at(2026, 11, 14, 19, 59))["action"] == IMMEDIATE
    assert resolve_asap_delivery(at(2026, 11, 14, 20, 0))["action"] == NEXT_DAY_0800
    assert resolve_asap_delivery(at(2026, 11, 14, 22, 0))["action"] == NEXT_DAY_0800

    r = resolve_asap_delivery(at(2026, 11, 14, 22, 0))
    assert r["scheduled_for"].startswith("2026-11-15T08:00:00")
    r = resolve_asap_delivery(at(2026, 11, 15, 6, 0))
    assert r["action"] == TODAY_0800 and r["scheduled_for"].startswith("2026-11-15T08:00:00")
    r = resolve_asap_delivery(at(2026, 11, 16, 20, 0))
    assert r["action"] == NEXT_DAY_0800 and r["scheduled_for"].startswith("2026-11-17T08:00:00")

    for r in (resolve_asap_delivery(at(2026, 11, 14, 10, 0)),
              resolve_asap_delivery(at(2026, 11, 14, 7, 0)),
              resolve_asap_delivery(at(2026, 11, 14, 21, 0))):
        assert r["execution_requires_deployment_authorization"] is True

    reminder = assessment_reminder_time(date(2026, 11, 16))
    assert reminder.hour == 16 and reminder.minute == 0
    assert reminder.tzinfo is not None

    print("PASS ASAP scheduling self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
