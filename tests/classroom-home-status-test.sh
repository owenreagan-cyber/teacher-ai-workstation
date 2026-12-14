#!/usr/bin/env bash
# Tests for the Classroom Home governance status.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${repo_root}"

echo "Running Classroom Home status tests..."

required_files=(
  scripts/classroom-home-status.sh
  docs/adr/classroom-home/0001-classroom-home-ownership.md
  docs/programs/classroom-home/README.md
  docs/programs/classroom-home/runtime-approval-record.md
  docs/programs/classroom-home/boundary-checklist.md
  docs/programs/classroom-home/m1-02-implementation-record.md
  docs/programs/classroom-home/m1-03-acceptance-criteria.md
)

for required in "${required_files[@]}"; do
  [[ -f "${required}" ]] || { echo "FAIL: required file missing: ${required}"; exit 1; }
done

tmp="$(mktemp "${TMPDIR:-/tmp}/classroom-home-status.XXXXXX")"
bash scripts/classroom-home-status.sh >"${tmp}" 2>&1 || { echo "FAIL: status script exited nonzero"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q '^FAIL: 0$' "${tmp}" || { echo "FAIL: status reported failures"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'Runtime approved: no' "${tmp}" || { echo "FAIL: missing runtime-not-approved banner"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'Student-facing runtime approved: no' "${tmp}" || { echo "FAIL: missing student-surface banner"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'Classroom-ready: no' "${tmp}" || { echo "FAIL: missing classroom-ready banner"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
rm -f "${tmp}"

cli_tmp="$(mktemp "${TMPDIR:-/tmp}/classroom-home-cli.XXXXXX")"
bin/chief-of-staff --classroom-home-status >"${cli_tmp}" 2>&1 || { echo "FAIL: CLI exited nonzero"; cat "${cli_tmp}"; rm -f "${cli_tmp}"; exit 1; }
grep -q '^FAIL: 0$' "${cli_tmp}" || { echo "FAIL: CLI reported failures"; cat "${cli_tmp}"; rm -f "${cli_tmp}"; exit 1; }
rm -f "${cli_tmp}"

# The M1-02 foundation must never be described as deployable.
for doc in docs/programs/classroom-home/README.md docs/programs/classroom-home/runtime-approval-record.md; do
  if grep -Eqi 'classroom-ready: yes|deployable: yes' "${doc}"; then
    echo "FAIL: ${doc} claims readiness it does not have"
    exit 1
  fi
done

echo "PASS: Classroom Home status tests"
