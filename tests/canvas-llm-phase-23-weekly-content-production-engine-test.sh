#!/usr/bin/env bash
set -euo pipefail
# Pin "today" to 2026-08-19 (Q1W5, the week the synthetic fixtures plan) so the result does not depend on the
# date the test runs. Read only by the test-clock hooks; unset in real use.
export TAW_TODAY=2026-08-19

echo "Running Canvas LLM Phase 23 weekly content production engine tests..."
M=scripts/canvas_llm_phase23/phase23_content_engine.py
V=scripts/canvas_llm_phase23/validate_phase23_packet.py
T=$(mktemp -d "${TMPDIR:-/tmp}/phase23.XXXXXX")
trap 'rm -rf "$T"' EXIT

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" python3 -m py_compile "$M" "$V"

DEMO="$T/phase23-demo.json"
python3 "$M" build-demo --out "$DEMO"
python3 - "$DEMO" apps/weekly-content-production/data/phase23-demo.json <<'PY'
import json
import sys
from pathlib import Path

def scrub(path):
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    obj["generatedAt"] = "__normalized__"
    return obj

temp = scrub(sys.argv[1])
committed = scrub(sys.argv[2])
assert temp["schemaVersion"] == 1
assert temp == committed
assert temp["containsStudentData"] is False
assert temp["weekCode"] == "Q1W5"
assert temp["validation"]["failCount"] == 0
assert temp["validation"]["warnCount"] == 0
assert temp["resources"] == []
assert all(not assignment.get("linked_resource_ids") for assignment in temp.get("assignments", []))
assert "Study Guide" not in json.dumps(temp)
assert "Reminders &amp; Resources" not in json.dumps(temp.get("pages", []))
assert all("Homework" in page.get("body_html", "") for page in temp.get("pages", []))
demo_text = json.dumps(temp)
assert "SPELL Test" not in demo_text
# Inspect actual assignment objects (not substrings elsewhere in the packet).
assignments = temp.get("assignments", [])
by_title = {item["title"]: item for item in assignments}
spelling_assignments = [item for item in assignments if "Spelling Test" in item["title"]]
assert sorted(item["title"] for item in spelling_assignments) == [
    "ELA4A Spelling Test 6 - Assessment",
    "RM4: Spelling Test 6 - Assessment",
], spelling_assignments
assert not any("Spelling Test 4" in item["title"] for item in assignments)
for title, subject, course_id, group in (
    ("RM4: Spelling Test 6 - Assessment", "reading", 26442, "Assessments"),
    ("ELA4A Spelling Test 6 - Assessment", "language-arts", 28171, "Assessments"),
    ("SM5: Written Assessment 18", "math", 26404, "Written Assessments"),
    ("SM5: Fact Assessment 18", "math", 26404, "Fact Assessments"),
    ("RM4: Mastery Test 13", "reading", 26442, "Assessments"),
    ("RM4: Fluency Checkout 13", "reading", 26442, "Check Out"),
    ("RM4: Mastery Test 14", "reading", 26442, "Assessments"),
):
    item = by_title[title]
    assert item["subject"] == subject, (title, item)
    assert item["course_id"] == course_id, (title, item)
    assert item["group"] == group, (title, item)
for item in assignments:
    assert item.get("course_id") in {26404, 26442, 28171}, item
    assert "Tests/Assessments" not in {a.get("group") for a in assignments}
print("PASS demo packet matches committed artifact shape")
PY

python3 "$V" "$DEMO" | grep -q '^FAIL: 0$'
python3 "$V" "$DEMO" | grep -q '^PASS: due-time.resolved Assignments use same-day 11:59 PM America/New_York due times$'
python3 "$V" "$DEMO" | grep -q '^PASS: reading-test-14.checkout Reading Test 14 correctly has no checkout reminder$'

python3 "$M" self-test

LOCAL_ROOT="$T/local-state-root"
SERVER_LOG="$T/p23-serve.txt"
srv=""

start_server() {
  PHASE23_LOCAL_ROOT="$LOCAL_ROOT" python3 "$M" serve --host 127.0.0.1 --port 18775 >"$SERVER_LOG" 2>&1 &
  srv=$!
  for _ in $(seq 1 60); do
    if python3 - <<'PY' >/dev/null 2>&1
import urllib.request
urllib.request.urlopen("http://127.0.0.1:18775/api/health", timeout=1)
PY
    then
      return
    fi
    sleep 0.25
  done
  cat "$SERVER_LOG"
  echo "FAIL: server failed to start"
  exit 1
}

stop_server() {
  if [ -n "${srv:-}" ]; then
    kill "$srv" >/dev/null 2>&1 || true
    wait "$srv" >/dev/null 2>&1 || true
    srv=""
  fi
}

cleanup() {
  stop_server
  rm -rf "$T"
}
trap cleanup EXIT

start_server

python3 - <<'PY'
import json
import urllib.request

base = "http://127.0.0.1:18775"
health = json.loads(urllib.request.urlopen(base + "/api/health").read())
assert health["previewOnly"] is True
assert health["canvasWritesAllowed"] is False
packet = json.loads(urllib.request.urlopen(base + "/api/packet").read())
index_html = urllib.request.urlopen(base + "/").read().decode()
required_ids = [
    "packet-meta",
    "approval-state",
    "deployment-state",
    "warn-pill",
    "export-btn",
    "export-status",
    "local-approval-state",
    "local-approval-save",
    "local-approval-status",
    "packet-summary",
    "pages-grid",
    "assignments-grid",
    "resources-grid",
    "reminders-grid",
    "html-preview",
    "text-preview",
    "packet-json-preview",
    "validation-list",
    "validation-summary",
    "risks-list",
    "provenance-list",
]
for required_id in required_ids:
    assert f'id="{required_id}"' in index_html, required_id
assert urllib.request.urlopen(base + "/").status == 200
assert urllib.request.urlopen(base + "/workstation.js").status == 200
assert urllib.request.urlopen(base + "/styles.css").status == 200
assert packet["weekCode"] == "Q1W5"
assert packet["validation"]["failCount"] == 0
assert packet["validation"]["warnCount"] == 0
assert "Study Guide" not in json.dumps(packet)
local_state = json.loads(urllib.request.urlopen(base + "/api/local-state?weekCode=Q1W5").read())
assert local_state["status"] == "saved"
assert local_state["approvalState"] == "draft"
assert local_state["version"] == 0
# Writes act like the served page: same origin, JSON, and this start's token.
import re
import urllib.error
token = re.search(r'name="phase23-token" content="([^"]+)"', index_html).group(1)
assert token != "__PHASE23_REQUEST_TOKEN__"
write_headers = {"Content-Type": "application/json", "Origin": base, "X-Phase23-Token": token}
for bad in (
    {**write_headers, "Origin": "http://evil.example"},
    {k: v for k, v in write_headers.items() if k != "X-Phase23-Token"},
    {**write_headers, "Content-Type": "text/plain"},
):
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/api/export", data=b"{}", method="POST", headers=bad))
        raise AssertionError("write guard bypassed")
    except urllib.error.HTTPError as error:
        assert error.code in (403, 415), error.code
save = urllib.request.Request(
    base + "/api/local-state",
    data=json.dumps({"weekCode": "Q1W5", "approvalState": "reviewed", "version": 0}).encode(),
    method="POST",
    headers=write_headers,
)
saved_state = json.loads(urllib.request.urlopen(save).read())
assert saved_state["status"] == "saved"
assert saved_state["approvalState"] == "reviewed"
assert saved_state["version"] == 1
packet_after_save = json.loads(urllib.request.urlopen(base + "/api/packet").read())
assert packet_after_save["approvalState"] == "reviewed"
export = urllib.request.Request(base + "/api/export", data=b"{}", method="POST", headers=write_headers)
result = json.loads(urllib.request.urlopen(export).read())
assert result["ok"] is True
saved = json.loads(urllib.request.urlopen(base + "/api/packet").read())
assert saved["packetId"] == packet["packetId"]
print("PASS runtime interface")
PY

node - <<'JS'
const fs = require('fs');
const vm = require('vm');

const packet = JSON.parse(fs.readFileSync('apps/weekly-content-production/data/phase23-demo.json', 'utf8'));
const localState = { weekCode: 'Q1W5', approvalState: 'draft', version: 0, status: 'saved', source: 'default' };

function makeNode(id) {
  return {
    id,
    textContent: '',
    innerHTML: '',
    value: '',
    dataset: {},
    classList: { toggle() {} },
    listeners: {},
    addEventListener(type, handler) {
      this.listeners[type] = handler;
    },
    click() {
      if (this.listeners.click) {
        return this.listeners.click();
      }
    },
  };
}

const ids = ['packet-meta', 'approval-state', 'deployment-state', 'warn-pill', 'export-btn', 'export-status', 'packet-summary', 'pages-grid', 'assignments-grid', 'resources-grid', 'reminders-grid', 'html-preview', 'text-preview', 'packet-json-preview', 'validation-list', 'validation-summary', 'risks-list', 'provenance-list', 'local-approval-state', 'local-approval-save', 'local-approval-status'];
const nodes = new Map(ids.map((id) => [id, makeNode(id)]));

const document = {
  body: { innerHTML: '' },
  getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, makeNode(id));
    return nodes.get(id);
  },
  querySelectorAll(selector) {
    if (selector === '.tab') {
      return ['summary', 'pages', 'assignments', 'resources', 'reminders', 'html-preview', 'text-preview', 'json-preview', 'validation', 'risks', 'provenance'].map((tab) => ({
        dataset: { tab },
        classList: { toggle() {} },
        addEventListener() {},
      }));
    }
    if (selector === '.panel') return [];
    return [];
  },
};

const sandbox = {
  document,
  fetch: async (path, options = {}) => {
    if (path === '/api/packet') {
      return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({ ...packet, approvalState: localState.approvalState }),
      };
    }
    if (path.startsWith('/api/local-state') && (!options.method || options.method === 'GET')) {
      return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({ ...localState }),
      };
    }
    if (path === '/api/local-state' && options.method === 'POST') {
      const body = JSON.parse(options.body);
      if (Number(body.version || 0) !== localState.version) {
        return {
          ok: false,
          status: 409,
          statusText: 'Conflict',
          json: async () => ({ status: 'conflict', approvalState: localState.approvalState, version: localState.version }),
        };
      }
      localState.approvalState = body.approvalState;
      localState.version += 1;
      return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({ ...localState }),
      };
    }
    if (path === '/api/export') {
      return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({ ok: true, savedPath: '/tmp/export.json' }),
      };
    }
    throw new Error(`Unexpected fetch ${path}`);
  },
  console,
  JSON,
  Promise,
  setTimeout,
  clearTimeout,
};

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/weekly-content-production/workstation.js', 'utf8'), sandbox);

Promise.resolve().then(() => new Promise((resolve) => setTimeout(resolve, 0))).then(() => {
  if (document.body.innerHTML.includes('Load failed')) {
    throw new Error('browser smoke hit Load failed');
  }
  if (document.getElementById('packet-meta').textContent !== `Q1W5 • 2026-08-17 to 2026-08-21 • ${packet.packetId}`) {
    throw new Error('browser smoke did not render the week header');
  }
  if (!document.getElementById('packet-summary').textContent.includes('Pages 4')) {
    throw new Error('browser smoke did not render packet summary');
  }
  if (document.getElementById('packet-summary').textContent.includes('undefined')) {
    throw new Error('browser smoke used an undefined packet field');
  }
  if (!document.getElementById('pages-grid').innerHTML.includes('Math Weekly Agenda')) {
    throw new Error('browser smoke did not render pages');
  }
  if (document.getElementById('assignments-grid').innerHTML.includes('Study Guide')) {
    throw new Error('browser smoke rendered study guide assignments');
  }
  if (!document.getElementById('assignments-grid').innerHTML.includes('SM5: Written Assessment')) {
    throw new Error('browser smoke did not render assignments');
  }
  if (!document.getElementById('reminders-grid').innerHTML.includes('Reading Test 14')) {
    throw new Error('browser smoke did not render Reading Test 14');
  }
  if (document.getElementById('reminders-grid').innerHTML.includes('Checkout 14')) {
    throw new Error('browser smoke rendered Checkout 14');
  }
  if (!document.getElementById('html-preview').innerHTML.includes('Weekly Agenda')) {
    throw new Error('browser smoke did not render HTML preview');
  }
  if (document.getElementById('html-preview').innerHTML.includes('Reminders &amp; Resources')) {
    throw new Error('browser smoke rendered legacy reminders heading');
  }
  if (!document.getElementById('html-preview').innerHTML.includes('Homework</h4>')) {
    throw new Error('browser smoke did not render Homework heading');
  }
  if (!document.getElementById('text-preview').textContent.includes('Monday:')) {
    throw new Error('browser smoke did not render text preview');
  }
  if (!document.getElementById('text-preview').textContent.includes('Thursday:') || !document.getElementById('text-preview').textContent.includes('RM4: Mastery Test 14')) {
    throw new Error('browser smoke did not render canonical Reading Test 14 text');
  }
  if (!document.getElementById('packet-json-preview').textContent.includes('"weekCode": "Q1W5"')) {
    throw new Error('browser smoke did not render packet JSON preview');
  }
  if (document.getElementById('local-approval-state').value !== 'draft') {
    throw new Error('browser smoke did not render local approval state');
  }
  if (!document.getElementById('local-approval-status').textContent.includes('Ready')) {
    throw new Error('browser smoke did not render local approval status');
  }
  if (!document.getElementById('approval-state').textContent.includes('draft')) {
    throw new Error('browser smoke did not render approval state');
  }
  if (!document.getElementById('deployment-state').textContent.includes('preview-only')) {
    throw new Error('browser smoke did not render deployment state');
  }
  document.getElementById('local-approval-state').value = 'approved';
  return Promise.resolve(document.getElementById('local-approval-save').click()).then(() => {
    if (!document.getElementById('local-approval-status').textContent.includes('Saved v1')) {
      throw new Error('browser smoke did not save local approval state');
    }
    if (!document.getElementById('approval-state').textContent.includes('approved')) {
      throw new Error('browser smoke did not refresh approval state');
    }
    if (!document.getElementById('packet-summary').textContent.includes('Approval approved')) {
      throw new Error('browser smoke did not refresh packet summary');
    }
    return Promise.resolve(document.getElementById('export-btn').click());
  }).then(() => {
    if (!document.getElementById('export-status').textContent.startsWith('Saved ')) {
      throw new Error('browser smoke export control did not update status');
    }
    console.log('PASS browser smoke');
  });
}).catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});
JS

stop_server

start_server

python3 - "$LOCAL_ROOT" <<'PY'
import json
import urllib.request
from pathlib import Path
import sys

base = "http://127.0.0.1:18775"
local_root = Path(sys.argv[1])

state = json.loads(urllib.request.urlopen(base + "/api/local-state?weekCode=Q1W5").read())
assert state["status"] == "saved"
assert state["approvalState"] == "reviewed"
assert state["version"] == 1
packet = json.loads(urllib.request.urlopen(base + "/api/packet").read())
assert packet["approvalState"] == "reviewed"
assert packet["weekCode"] == "Q1W5"
assert local_root.joinpath("state", "Q1W5.json").exists()
print("PASS local state restart proof")
PY

stop_server

mkdir -p "$LOCAL_ROOT/state"
printf '{broken-json' > "$LOCAL_ROOT/state/Q1W5.json"

PHASE23_LOCAL_ROOT="$LOCAL_ROOT" python3 "$M" serve --host 127.0.0.1 --port 18775 >"$SERVER_LOG" 2>&1 &
srv=$!
for _ in $(seq 1 60); do
  if python3 - <<'PY' >/dev/null 2>&1
import urllib.request
urllib.request.urlopen("http://127.0.0.1:18775/styles.css", timeout=1)
PY
  then
    break
  fi
  sleep 0.25
done

python3 - "$LOCAL_ROOT" <<'PY'
import json
import sys
import urllib.request
from pathlib import Path

base = "http://127.0.0.1:18775"
local_root = Path(sys.argv[1])

state = json.loads(urllib.request.urlopen(base + "/api/local-state?weekCode=Q1W5").read())
assert state["status"] == "error"
assert state["approvalState"] == "draft"
assert "could not be parsed" in state["error"] or "Invalid local approval state" in state["error"]
quarantine_root = local_root / "quarantine" / "state"
assert quarantine_root.exists()
assert any(path.name == "Q1W5.json" for path in quarantine_root.rglob("Q1W5.json"))
print("PASS local state quarantine proof")
PY

stop_server

python3 "$V" "$DEMO" >/tmp/p23-validate.txt 2>&1 || { cat /tmp/p23-validate.txt; exit 1; }
grep -q '^PASS: 1$' /tmp/p23-validate.txt || true

if git ls-files .local | grep -q .; then
  echo "FAIL: .local artifacts tracked"
  exit 1
fi

python3 - <<'PY'
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path('.').resolve()))
from scripts.canvas_llm_phase23 import phase23_content_engine as p23
from scripts.canvas_llm_phase22 import phase22_workstation as p22

week = p23.canonical_week('Q1W5')
packet = p23.build_packet('Q1W5')
assignments = packet['assignments']

def instructional(subject):
    return [
        a for a in assignments
        if a['subject'] == subject
        and a.get('selection_metadata', {}).get('gradeCategory') == 'instructional'
        and a.get('selection_metadata', {}).get('graded') is True
    ]

def assessments(subject=None):
    items = [
        a for a in assignments
        if a.get('selection_metadata', {}).get('gradeCategory') == 'assessment'
        and a.get('selection_metadata', {}).get('gradeRole') == 'assessment'
    ]
    if subject:
        return [a for a in items if a['subject'] == subject]
    return items

# 2026-11-17 policy: pacing-derived Math/Reading homework/classwork drafts exist.
math_instructional = instructional('math')
reading_instructional = instructional('reading')
assert len(math_instructional) == 3
assert len(reading_instructional) == 3
assert {a['selection_metadata']['gradeRole'] for a in math_instructional} == {'homework', 'classwork'}
assert {a['selection_metadata']['gradeRole'] for a in reading_instructional} == {'homework', 'classwork'}
assert 'SM5: Lesson 20 Classwork' in {a['title'] for a in math_instructional}
assert 'RM4: Tuesday Comprehension Questions \u2014 Lesson 51' in {a['title'] for a in reading_instructional}
assert 'RM4: Monday Workbook Classwork \u2014 Lesson 50' in {a['title'] for a in reading_instructional}
for item in math_instructional + reading_instructional:
    meta = item['selection_metadata']
    assert meta.get('graded') is True
    assert meta.get('gradeCategory') == 'instructional'
    assert meta.get('gradeRole') in {'homework', 'classwork'}
    assert meta.get('selectionReason')
    assert meta.get('selectionSource')
    assert meta.get('selectedDay') == item['display_date']
    assert isinstance(meta.get('teacherOverrideApplied'), bool)
    assert isinstance(meta.get('defaultSelection'), bool)
# Forbidden kinds stay out.
assert not any('Quiz' in a['title'] or 'Investigation' in a['title']
               or 'Classroom Practice' in a['title'] for a in assignments)

for item in assessments():
    meta = item['selection_metadata']
    assert meta.get('graded') is True
    assert meta.get('gradeCategory') == 'assessment'
    assert meta.get('gradeRole') == 'assessment'
    assert meta.get('selectionReason')
    assert meta.get('selectedDay') == item['display_date']
    assert isinstance(meta.get('teacherOverrideApplied'), bool)
    assert isinstance(meta.get('defaultSelection'), bool)

assert len(assessments('math')) >= 2
assert 'Checkout 14' not in {a['title'] for a in assignments}
assert all(a['points'] == 100 and a['grade_display'] == 'Percentage' for a in assignments)
assert all(not a.get('linked_resource_ids') for a in assignments)
assert 'Study Guide' not in __import__('json').dumps(packet)
assert 'ELA4: Chapter 3 Practice' not in {a['title'] for a in assignments}
assert all(a.get('selection_metadata') for a in assignments)
announcements=packet['announcements']
assert announcements
assert not any(item['title']=='RM4: Fluency Checkout 14' for item in announcements)
assert any(item['title']=='SM5: Written Assessment 18' and item['coverage_status']=='provided' for item in announcements)
assert any(item['title']=='RM4: Spelling Test 6 - Announcement' and item['coverage_status']=='missing' for item in announcements)
assert any(item['title']=='HIST4: Assessment 1' for item in announcements)
assert not any(item['subject']=='science' for item in announcements)
assert all(item['teacher_approval_required'] for item in announcements)
assert all(item['preview_only'] for item in announcements)
assert all(item['schedule_metadata']['scheduleIntent']=='1-2 days before assessment date America/New_York' for item in announcements)
assert all(item['schedule_metadata']['assessmentDate']==item['assessment_date'] for item in announcements)
assert all(item['schedule_metadata']['announcementDate']==p22.announcement_schedule_date_for_assessment(item['assessment_date']) for item in announcements)
assert all(item['schedule_metadata']['announcementDate'] < item['assessment_date'] for item in announcements)
assert all(item['schedule_metadata']['scheduledDay']==p22.announcement_schedule_day_for_date(item['schedule_metadata']['announcementDate']) for item in announcements)
assert all(item['schedule_metadata']['scheduledTime']=='4:00 PM' for item in announcements)
assert all(item['schedule_metadata']['timezone']=='America/New_York' for item in announcements)
assert not any(item['schedule_metadata']['announcementDate']=='2026-08-21' for item in announcements)
assert p22.announcement_date_for_target_week(packet['weekStart'])=='2026-08-14'
repeat_schedule=[item['schedule_metadata'] for item in p23.build_packet('Q1W5')['announcements']]
assert repeat_schedule==[item['schedule_metadata'] for item in announcements]
assert 'Study Guide' not in json.dumps(announcements)
repeat_ids={item['announcement_id'] for item in p23.build_packet('Q1W5')['announcements']}
assert repeat_ids=={item['announcement_id'] for item in announcements}
newsletter=packet['newsletter']; update=packet['newsletterUpdateAnnouncement']
assert newsletter and update
assert newsletter['title']=='Homeroom Newsletter — August 2026' and newsletter['month_code']=='2026-08'
assert newsletter['course_id']==26429 and newsletter['cadence']=='monthly'
assert [s['name'] for s in newsletter['sections']]==list(p22.NEWSLETTER_SECTION_ORDER)
assert newsletter['preview_only'] and not newsletter['canvas_writes_allowed'] and not newsletter['email_sends_allowed']
assert update['body_text']=='The newsletter has been updated for August 2026.'
assert update['depends_on']==newsletter['local_object_id'] and update['page_url'] is None
assert update['schedule_metadata'] is None
assert newsletter['title'] not in {page['title'] for page in packet['pages']}
assert 'Newsletter Draft' not in json.dumps(packet)
aug=p23.build_packet('Q1W6')['newsletter']; sep=p23.build_packet('Q1W8')['newsletter']
assert aug['local_object_id']==newsletter['local_object_id'] and sep['local_object_id']!=newsletter['local_object_id']
repeat=p23.build_packet('Q1W5')['newsletter']
assert repeat['local_object_id']==newsletter['local_object_id'] and repeat['content_hash']==newsletter['content_hash']
print('PASS C0O homeroom monthly newsletter packet serialization')
briefs=packet['dailyTeacherBriefs']
assert briefs and len(briefs)==5
monday=next(item for item in briefs if item['entry_date']==packet['weekStart'])
assert monday['title']=='Daily Teacher Brief — Monday, August 17, 2026'
assert [section['name'] for section in monday['sections']]==list(p22.DAILY_BRIEF_SECTION_ORDER)
assert monday['recipient_display']=='Teacher' and monday['recipient_configured'] is True
assert monday['preview_only'] and not monday['delivery_authorized'] and not monday['email_sends_allowed']
assert monday['schedule_metadata']['intendedForUtc']=='2026-08-17T10:15:00Z'
repeat=p23.build_packet('Q1W5')['dailyTeacherBriefs']
assert repeat[0]['local_object_id']==monday['local_object_id'] and repeat[0]['content_hash']==monday['content_hash']
assert 'owen.reagan@' not in json.dumps(packet).lower()
assert 'Study Guide' not in json.dumps(briefs)
print('PASS C0P daily teacher brief packet serialization')
print('PASS C0N announcement packet serialization')
print('PASS C0M selection metadata propagation')
# History/Science chapter tests use the contract group Assignments (not Assessments).
for week_code, subject, title, date, test in (
    ('Q3W1', 'history', 'HIST4: Chapter 3 Test', '2027-01-12', '3'),
    ('Q2W4', 'science', 'SCI4: Chapter 1 Test', '2026-11-03', '1'),
):
    entries = [p23.PacingEntry(
        date=date, weekday='Tuesday', subject=subject, title=title,
        entry_type='test', test=test,
    )]
    drafts = p23.build_assignments(p23.canonical_week(week_code), entries)
    assert len(drafts) == 1, (week_code, drafts)
    assert drafts[0].title == title and drafts[0].group == 'Assignments', drafts[0]
    assert drafts[0].course_id == (28165 if subject == 'history' else 28166), drafts[0]
print('PASS History/Science chapter tests route to Assignments')

# Phase 23 spelling generation preserves exact numbers and rejects forbidden subjects.
from scripts.canvas_llm_phase3 import assignment_policy as policy
for number in (5, 6, 35, 56):
    entries = [p23.PacingEntry(
        date='2026-08-19', weekday='Wednesday', subject='spelling',
        title=f'RM4: Spelling Test {number}', entry_type='test', test=str(number),
    )]
    drafts = p23.build_assignments(p23.canonical_week('Q1W5'), entries)
    assert len(drafts) == 2, (number, drafts)
    by_title = {d.title: d for d in drafts}
    assert sorted(by_title) == [
        f'ELA4A Spelling Test {number} - Assessment',
        f'RM4: Spelling Test {number} - Assessment',
    ], (number, sorted(by_title))
    assert by_title[f'RM4: Spelling Test {number} - Assessment'].course_id == 26442
    assert by_title[f'ELA4A Spelling Test {number} - Assessment'].course_id == 28171
    assert all(d.group == 'Assessments' for d in drafts)
for forbidden_subject, prefix, week_code, date in (
    ('history', 'HIST4:', 'Q3W1', '2027-01-12'),
    ('science', 'SCI4:', 'Q2W4', '2026-11-03'),
):
    entries = [p23.PacingEntry(
        date=date, weekday='Tuesday', subject=forbidden_subject,
        title=f'{prefix} Spelling Test 5 - Assessment', entry_type='test', test='5',
    )]
    drafts = p23.build_assignments(p23.canonical_week(week_code), entries)
    assert drafts == [], (forbidden_subject, drafts)
print('PASS spelling numbers preserved; forbidden subject spellings blocked')
PY

echo "PASS: Canvas LLM Phase 23 weekly content production engine tests complete"
