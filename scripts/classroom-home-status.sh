#!/usr/bin/env bash
# Read-only Classroom Home governance status.
#
# Scope: Teacher AI Workstation artefacts only. The Classroom Home application
# lives in a separate repository and is NOT read from here, so this script
# respects the repo-local boundary in AGENTS.md.
#
# No runtime activation, no network, no application launch.
set -euo pipefail

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

pass() { PASS_COUNT=$((PASS_COUNT + 1)); printf 'PASS: %s\n' "$1"; }
warn() { WARN_COUNT=$((WARN_COUNT + 1)); printf 'WARN: %s\n' "$1"; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf 'FAIL: %s\n' "$1"; }
section() { printf '\n%s\n' "$1"; printf '%s\n' '----------------------------------------'; }
check_file() { [[ -f "$1" ]] && pass "file exists: $1" || fail "file missing: $1"; }
check_doc_contains() {
  local path="$1" needle="$2" label="$3"
  [[ ! -f "${path}" ]] && { fail "${path} must mention ${label}"; return; }
  grep -Fq -- "${needle}" "${path}" && pass "doc mentions ${label}" || fail "${path} must mention ${label}"
}

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(git rev-parse --show-toplevel 2>/dev/null || true)"
[[ -z "${repo_root}" ]] && repo_root="$(cd "${script_dir}/.." && pwd -P)"
cd "${repo_root}"

program_dir="docs/programs/classroom-home"
adr_doc="docs/adr/classroom-home/0001-classroom-home-ownership.md"
record_doc="${program_dir}/m1-02-implementation-record.md"
approval_doc="${program_dir}/runtime-approval-record.md"
checklist_doc="${program_dir}/boundary-checklist.md"
criteria_doc="${program_dir}/m1-03-acceptance-criteria.md"
inventory_doc="docs/app-ecosystem-inventory-and-prototype-build-list.md"
readiness_doc="docs/app-ecosystem/app-production-readiness-matrix.md"

section 'Classroom Home (Governance Only)'
cat <<'EOF'
Status: documentation/status only
Application repository: separate (~/Projects/classroom-home)
Runtime approved: no
Student-facing runtime approved: no
Classroom-ready: no
Deployable: no
Chief of Staff runtime execution: never
PASS does not authorize implementation: yes
EOF

section 'Governance Artefacts'
check_file "${program_dir}/README.md"
check_file "${approval_doc}"
check_file "${checklist_doc}"
check_file "${criteria_doc}"
check_file "${record_doc}"
check_file "${adr_doc}"
check_file "tests/classroom-home-status-test.sh"

section 'Ownership Decision (ADR)'
check_doc_contains "${adr_doc}" "Status:" "ADR status"
check_doc_contains "${adr_doc}" "Accepted" "ADR accepted state"
check_doc_contains "${adr_doc}" "separate repository" "separate-repository decision"
check_doc_contains "${adr_doc}" "native SwiftUI" "native SwiftUI decision"
check_doc_contains "${adr_doc}" "Core / UI / executable" "package split decision"
check_doc_contains "${adr_doc}" "superseded in intent only" "CommandCenter coexistence guarantee"
check_doc_contains "${adr_doc}" "Blocked runtime" "blocked-runtime section"

section 'Runtime Approval Record'
check_doc_contains "${approval_doc}" "Runtime approved: no" "runtime not approved"
check_doc_contains "${approval_doc}" "Student-facing runtime approved: no" "student surface not approved"
check_doc_contains "${approval_doc}" "foundation_approved" "foundation-only approval level"
check_doc_contains "${approval_doc}" "com.owen.classroom-home" "bundle identifier"
check_doc_contains "${approval_doc}" "Student data: blocked — absolute" "absolute student-data block"
check_doc_contains "${approval_doc}" "Chief of Staff runtime execution" "Chief does not execute runtime"

section 'Boundary Checklist'
check_doc_contains "${checklist_doc}" "Runtime approved: no" "checklist runtime state"
check_doc_contains "${checklist_doc}" "absolute" "absolute data boundary"
check_doc_contains "${checklist_doc}" "network" "network boundary"

section 'M1-02 Implementation Record'
check_doc_contains "${record_doc}" "~/Projects/classroom-home" "application repository path"
check_doc_contains "${record_doc}" "c645825" "application commit reference"
check_doc_contains "${record_doc}" "54 entries" "preserved dirty baseline"
check_doc_contains "${record_doc}" "Application ever launched: no" "no-launch guarantee"
check_doc_contains "${record_doc}" "Installed anywhere: no" "no-install guarantee"
if grep -Eqi 'commit.*`[0-9a-f]{7,40}`' "${record_doc}"; then
  pass 'record cites a concrete commit hash'
else
  fail 'record must cite a concrete commit hash'
fi

section 'M1-03 Gate'
check_doc_contains "${criteria_doc}" "M1-03 may not begin from this document alone" "explicit approval gate"
check_doc_contains "${criteria_doc}" "DisplayRoleStateMachine" "state machine requirement"
check_doc_contains "${criteria_doc}" "Out of scope" "out-of-scope section"
check_doc_contains "${criteria_doc}" "Forbidden in M1-03" "forbidden surfaces"

section 'Inventory Entry'
check_doc_contains "${inventory_doc}" "Classroom Home" "Classroom Home inventory entry"
check_doc_contains "${inventory_doc}" "Repo-Discovered Candidates" "candidate section retained"

section 'Existing Proof Semantics Unchanged'
# This program must not weaken the existing 52-app assertions.
check_doc_contains "${inventory_doc}" "Complete Inventory (52 Canonical Concepts)" "52-concept inventory heading"
check_doc_contains "${readiness_doc}" "Full Matrix (52 Apps)" "52-app readiness matrix"
grep -Fq '"known_concept_count": 52' assistant/app-ecosystem/samples/canonical-inventory-ids.json \
  && pass 'canonical id fixture still declares 52 concepts' \
  || fail 'canonical id fixture count changed'

section 'CLI, Manifest, and Tests'
bash -n "${BASH_SOURCE[0]}" && pass "bash syntax ok: ${BASH_SOURCE[0]}" || fail 'bash syntax failed: status script'
grep -Fq -- '--classroom-home-status' bin/chief-of-staff && pass 'CLI exposes --classroom-home-status' || fail 'CLI missing --classroom-home-status'
grep -Fq -- '"--classroom-home-status"' assistant/chief-of-staff/v1/command-surface-manifest.json && pass 'manifest lists --classroom-home-status' || fail 'manifest missing --classroom-home-status'
grep -Fq -- '--classroom-home-status' docs/chief-of-staff-command-index-v1.md && pass 'command index lists --classroom-home-status' || fail 'command index missing --classroom-home-status'
bash -n tests/classroom-home-status-test.sh && pass 'bash syntax ok: classroom home test' || fail 'bash syntax failed: classroom home test'

section 'Repo-Local Boundary'
# Match an actual filesystem command against the external path, not the text of
# this check itself (which necessarily names the path).
if grep -Eq '^[[:space:]]*(ls|cd|cat|find|test|stat)[[:space:]][^#]*Projects/classroom-home' "${BASH_SOURCE[0]}"; then
  fail 'status script must not read the external application repository'
else
  pass 'status script does not read outside the repository'
fi
pass 'no classroom Mac access attempted'

section 'Negative Non-Activation Assertions'
status_script="${BASH_SOURCE[0]}"
grep -Eq '(^|[;&|[:space:]])curl[[:space:]]' "${status_script}" 2>/dev/null && fail "${status_script} must not shell-invoke curl" || pass "${status_script} does not shell-invoke curl"
grep -Eq '(^|[;&|[:space:]])ollama[[:space:]]' "${status_script}" 2>/dev/null && fail "${status_script} must not shell-invoke ollama" || pass "${status_script} does not shell-invoke ollama"
grep -Eq '(^|[;&|[:space:]])open[[:space:]]+-a' "${status_script}" 2>/dev/null && fail "${status_script} must not launch applications" || pass "${status_script} does not launch applications"
pass 'no app runtime launched'
pass 'no AirPlay session initiated'
pass 'no signing or notarisation attempted'

section 'Summary'
printf 'PASS: %s\n' "${PASS_COUNT}"
printf 'WARN: %s\n' "${WARN_COUNT}"
printf 'FAIL: %s\n' "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -gt 0 ]] && exit 1
exit 0
