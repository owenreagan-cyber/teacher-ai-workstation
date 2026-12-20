#!/usr/bin/env bash
set -euo pipefail

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

pass() { PASS_COUNT=$((PASS_COUNT + 1)); printf 'PASS: %s\n' "$1"; }
warn() { WARN_COUNT=$((WARN_COUNT + 1)); printf 'WARN: %s\n' "$1"; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf 'FAIL: %s\n' "$1"; }

echo "Canvas LLM Phase 26 Unified Weekly Production Workstation Status"
echo "-----------------------------------------------------------------"

M=scripts/canvas_llm_phase26/phase26_workstation.py
V=scripts/canvas_llm_phase26/validate_phase26_state.py
A=apps/unified-weekly-production

for f in \
  "$M" \
  "$V" \
  scripts/canvas_llm_phase26/__init__.py \
  scripts/canvas_llm_phase26/models.py \
  scripts/canvas_llm_phase26/storage.py \
  scripts/canvas_llm_phase26/pipeline.py \
  scripts/canvas_llm_phase26/approval.py \
  scripts/canvas_llm_phase26/revisions.py \
  scripts/canvas_llm_phase26/readiness.py \
  scripts/canvas_llm_phase26/export_package.py \
  scripts/canvas_llm_phase26/deployment_manifest.py \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/README.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/architecture.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/workflow.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/state-model.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/approval-model.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/revision-history.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/export-package.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/deployment-manifest-preview.md \
  docs/programs/canvas-llm/phase-26-unified-weekly-production-workstation/implementation-report.md \
  "$A/index.html" \
  "$A/styles.css" \
  "$A/workstation.js" \
  docs/master-build-roadmap.md \
  docs/chief-of-staff-command-index-v1.md \
  tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh \
  scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh \
  bin/chief-of-staff; do
  if [[ -f "$f" ]]; then
    pass "$f exists"
  else
    fail "$f missing"
  fi
done

integration_record="docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md"
if [[ -f "${integration_record}" ]]; then
  pass "${integration_record} exists"
else
  fail "${integration_record} missing"
fi
if grep -Fq -- "INTEGRATED / MERGED" "${integration_record}" 2>/dev/null; then
  pass "PR #507 announcement/assignment integration status: INTEGRATED / MERGED (software only)"
else
  fail "PR #507 announcement/assignment integration status missing"
fi
if grep -Fq -- "ba6445f697077135a9bca53894b74aef34d7381c" "${integration_record}" 2>/dev/null; then
  pass "PR #507 merge commit evidence recorded"
else
  fail "PR #507 merge commit evidence missing"
fi
if grep -Fq -- "50642828078" "${integration_record}" 2>/dev/null && grep -Fq -- "50648664175" "${integration_record}" 2>/dev/null; then
  pass "PR #507 CI evidence recorded"
else
  fail "PR #507 CI evidence missing"
fi
if grep -Fq -- "No real Canvas announcements or assignments were published" "${integration_record}" 2>/dev/null; then
  pass "PR #507 production publishing distinction: NOT PERFORMED"
else
  fail "PR #507 production publishing distinction missing"
fi

T=$(mktemp -d "${TMPDIR:-/tmp}/phase26-status.XXXXXX")
trap 'rm -rf "$T"' EXIT
OUT="$T/phase26-demo.json"
if [[ -n "${PHASE26_LOCAL_ROOT+x}" ]]; then
  export PHASE26_LOCAL_ROOT
elif [[ -n "${TAW_STATE_ROOT+x}" ]]; then
  # Do not shadow the canonical TAW_STATE_ROOT; storage derives the Phase 26 root.
  :
else
  export PHASE26_LOCAL_ROOT="$T/local-root"
fi

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" python3 -m py_compile \
  "$M" \
  "$V" \
  scripts/canvas_llm_phase26/models.py \
  scripts/canvas_llm_phase26/storage.py \
  scripts/canvas_llm_phase26/pipeline.py \
  scripts/canvas_llm_phase26/approval.py \
  scripts/canvas_llm_phase26/revisions.py \
  scripts/canvas_llm_phase26/readiness.py \
  scripts/canvas_llm_phase26/export_package.py \
  scripts/canvas_llm_phase26/deployment_manifest.py >"$T/p26py.txt" 2>&1 && pass "Python syntax passes" || { cat "$T/p26py.txt"; fail "Python syntax fails"; }

python3 "$M" build-demo --week Q1W5 --output "$OUT" >"$T/p26build.txt" 2>&1 && pass "workstation packet builds" || { cat "$T/p26build.txt"; fail "workstation packet build fails"; }
python3 "$V" "$OUT" >"$T/validate.txt" 2>&1 && pass "workstation packet validates" || { cat "$T/validate.txt"; fail "workstation packet validation fails"; }

grep -q '^PASS: due-time.resolved Canvas assignment due-time resolved by owner policy (same-day 11:59 p.m. local)$' "$T/validate.txt" && pass "due-time resolved by owner policy" || fail "due-time resolved PASS missing"
if grep -q '^FAIL: reading-test-14.checkout ' "$T/validate.txt"; then
  fail "Reading Test 14 produced a Checkout failure"
else
  pass "Reading Test 14 produces no Checkout failure"
fi
grep -q '^PASS: manifest.preview Deployment manifest preview is available$' "$T/validate.txt" && pass "deployment manifest preview PASS is present" || fail "deployment manifest preview PASS missing"
grep -q '^FAIL: 0$' "$T/validate.txt" && pass "validator reported zero failures" || fail "validator reported failures"

python3 - "$OUT" <<'PY'
import json
from pathlib import Path

payload = json.loads(Path(__import__('sys').argv[1]).read_text(encoding='utf-8'))
assert payload['schemaVersion'] == 1
assert payload['weekCode'] == 'Q1W5'
assert payload['validation']['failCount'] == 0
assert payload['validation']['warnCount'] == 0
assert len(payload['weekSelection']['weeks']) == 37
assert payload['weekSelection']['quarterWeekCounts'] == {'Q1': 9, 'Q2': 9, 'Q3': 9, 'Q4': 10}
assert not any(item['issueType'] == 'Due-time unresolved' for item in payload['exceptionInbox'])
assert any(item['event'] == 'Reading Test 14' for item in payload['exceptionInbox'])
assert any(item['status'] == 'blocked' for item in payload['deploymentManifestPreview']['operations'])
print('PASS packet shape')
PY

if git ls-files '.local/*' | grep -q .; then
  fail ".local output is tracked by git"
else
  pass ".local output is not tracked by git"
fi

echo
echo "Summary"
echo "-------"
echo "PASS: ${PASS_COUNT}"
echo "WARN: ${WARN_COUNT}"
echo "FAIL: ${FAIL_COUNT}"

[[ "${FAIL_COUNT}" -eq 0 ]]
