#!/usr/bin/env bash
# Regression tests for the owner-approved ASAP weekly-announcement policy.
set -euo pipefail

echo "Running ASAP scheduling policy tests..."
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile scripts/canvas_llm_phase3/announcement_scheduling.py
python3 scripts/canvas_llm_phase3/announcement_scheduling.py

python3 - <<'PY'
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path('.').resolve()))
from scripts.canvas_llm_phase3 import announcement_scheduling as sched

TZ = ZoneInfo("America/New_York")
SPEC = json.loads(Path(
    'docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.json'
).read_text())
MD = Path('docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.md').read_text()

def at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)

cases = [
    (at(2026, 11, 14, 7, 59), sched.TODAY_0800, "2026-11-14T08:00:00"),
    (at(2026, 11, 14, 8, 0), sched.IMMEDIATE, "2026-11-14T08:00:00"),
    (at(2026, 11, 14, 10, 0), sched.IMMEDIATE, "2026-11-14T10:00:00"),
    (at(2026, 11, 14, 19, 59), sched.IMMEDIATE, "2026-11-14T19:59:00"),
    (at(2026, 11, 14, 20, 0), sched.NEXT_DAY_0800, "2026-11-15T08:00:00"),
    (at(2026, 11, 14, 22, 0), sched.NEXT_DAY_0800, "2026-11-15T08:00:00"),
    (at(2026, 11, 16, 7, 59), sched.TODAY_0800, "2026-11-16T08:00:00"),
    (at(2026, 11, 16, 8, 0), sched.IMMEDIATE, "2026-11-16T08:00:00"),
    (at(2026, 11, 16, 20, 0), sched.NEXT_DAY_0800, "2026-11-17T08:00:00"),
    (at(2026, 11, 15, 6, 0), sched.TODAY_0800, "2026-11-15T08:00:00"),
    (at(2026, 11, 15, 21, 0), sched.NEXT_DAY_0800, "2026-11-16T08:00:00"),
]
for now, action, prefix in cases:
    result = sched.resolve_asap_delivery(now)
    assert result["action"] == action, (now, result)
    assert result["scheduled_for"].startswith(prefix), (now, result["scheduled_for"])
    assert result["execution_requires_deployment_authorization"] is True
    assert result["recompute_at_deployment"] is True

# Assessment reminders are separate and remain at 4:00 PM.
for day in (date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 21)):
    reminder = sched.assessment_reminder_time(day)
    assert reminder.hour == 16 and reminder.minute == 0
    assert reminder.date() == day

# JSON policy and boundaries.
policy = SPEC["weeklyUpdate"]["missedDeadlinePolicy"]
assert policy["authority"] == "OWNER_APPROVED_POLICY"
assert policy["timezone"] == "America/New_York"
assert policy["boundaries"]["08:00-19:59:59"]["action"] == "PUBLISH_IMMEDIATELY"
assert policy["boundaries"]["before-08:00"]["action"] == "SCHEDULE_TODAY_08_00"
assert policy["boundaries"]["20:00-or-later"]["action"] == "SCHEDULE_NEXT_DAY_08_00"
assert policy["executionRequiresDeploymentAuthorization"] is True
assert "Homeroom newsletter announcement" in policy["appliesTo"]
assert "Math assessment reminder" in policy["doesNotApplyTo"]
assert len(policy["examples"]) == 6
assert SPEC["assessmentSchedulingPolicy"]["asapPolicyApplies"] is False
assert SPEC["assessmentSchedulingPolicy"]["reminderTime"] == "16:00 America/New_York"

# Markdown/JSON synchronization.
for phrase in (
    "### 6.1 Missed Friday deadline — ASAP delivery (OWNER_APPROVED_POLICY)",
    "08:00 through 19:59:59",
    "PUBLISH_IMMEDIATELY",
    "SCHEDULE_TODAY_08_00",
    "SCHEDULE_NEXT_DAY_08_00",
    "Saturday 10:00 PM → Sunday 8:00 AM",
    "Sunday 9:00 PM → Monday 8:00 AM",
):
    assert phrase in MD, phrase

# Q2W6 package intent (local staging when present, committed offline fixture otherwise).
out = Path('.local/canvas-llm/q2w6-deployment-preview')
if not (out / "scheduling/schedule-proposals.json").exists():
    out = Path('tests/fixtures/canvas-llm/q2w6-deployment-preview')
schedule = json.loads((out / "scheduling/schedule-proposals.json").read_text())
assert len(schedule["weekly_asap_intents"]) == 4
for item in schedule["weekly_asap_intents"]:
    assert item["mode"] == "ASAP_AFTER_MISSED_FRIDAY_DEADLINE"
    assert item["recompute_at_deployment"] is True
    assert item["execution_requires_deployment_authorization"] is True
    assert item["action"] in (sched.IMMEDIATE, sched.TODAY_0800, sched.NEXT_DAY_0800)
assert not any("replacement" in x["object"].lower() for x in schedule["owner_decision_required"])
assert any(x["target"].startswith("2026-11-16T16:00") for x in schedule["proposed_not_scheduled"])
assert any(x["target"].startswith("2026-11-17T16:00") for x in schedule["proposed_not_scheduled"])

unresolved = json.loads((out / "unresolved.json").read_text())
assert len(unresolved["owner_decisions_required"]) == 2
assert all("reminder" in x["object"].lower() for x in unresolved["owner_decisions_required"])

manifest = json.loads((out / "manifest.json").read_text())
weekly = [a for a in manifest["announcements"]
          if a["family"] in {"weekly_update", "homeroom_newsletter"}]
assert len(weekly) == 4
assert all(a["scheduling"]["mode"] == "ASAP_AFTER_MISSED_FRIDAY_DEADLINE" for a in weekly)
assert all(a["scheduling"]["execution_requires_deployment_authorization"] is True for a in weekly)
assert len({a["intended_title"] for a in manifest["announcements"]}) == 8

print("PASS ASAP boundary cases (weekday + weekend)")
print("PASS assessment reminders retain 16:00 policy")
print("PASS deployment authorization mandatory")
print("PASS Markdown/JSON synchronization")
print("PASS Q2W6 ASAP intents")
PY

echo "PASS ASAP scheduling policy tests complete"
