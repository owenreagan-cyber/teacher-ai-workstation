#!/usr/bin/env bash
# Tests for whole-system master roadmap build-state status.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${repo_root}"

echo "Running whole-system master roadmap status tests..."

status_script="scripts/whole-system-master-roadmap-status.sh"
report="docs/whole-system-master-roadmap-build-state-report.md"

tmp="$(mktemp "${TMPDIR:-/tmp}/whole-system-master-roadmap-status.XXXXXX")"
bash "${status_script}" >"${tmp}" 2>&1 || {
  echo "FAIL: whole-system-master-roadmap-status.sh exited nonzero"
  cat "${tmp}"
  rm -f "${tmp}"
  exit 1
}
grep -q '^FAIL: 0$' "${tmp}" || { echo "FAIL: status reported failures"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'whole_system_master_roadmap_status_complete' "${tmp}" || { echo "FAIL: missing closure status"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'implementation status: INTEGRATED / MERGED (software only)' "${tmp}" || { echo "FAIL: missing PR #507 integrated implementation status"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'production Canvas publishing in PR #507 release: NOT PERFORMED' "${tmp}" || { echo "FAIL: missing PR #507 production publishing distinction"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'PR #507 merge commit evidence' "${tmp}" || { echo "FAIL: missing PR #507 merge commit evidence check"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'PR #507 certification CI evidence' "${tmp}" || { echo "FAIL: missing PR #507 CI evidence check"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'PR #507 lifecycle statuses complete: implementation, certification, merge, branch cleanup, post-merge validation; production publishing not performed' "${tmp}" || { echo "FAIL: missing PR #507 lifecycle status check"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'Chief of Staff README PR #507 status' "${tmp}" || { echo "FAIL: missing CHIEF-OF-STAFF PR #507 status check"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'AGENTS.md PR #507 verified integration status' "${tmp}" || { echo "FAIL: missing AGENTS.md PR #507 status check"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
grep -q 'DECISIONS.md D-029 software integration vs production publishing' "${tmp}" || { echo "FAIL: missing DECISIONS.md D-029 check"; cat "${tmp}"; rm -f "${tmp}"; exit 1; }
rm -f "${tmp}"

if grep -Fq -- 'feat/canvas-announcements-on-main' "${status_script}"; then
  echo "FAIL: status script must not depend on deleted feature branch"
  exit 1
fi
if grep -Fq -- 'session-803d' "${status_script}"; then
  echo "FAIL: status script must not depend on private session file"
  exit 1
fi

cli_tmp="$(mktemp "${TMPDIR:-/tmp}/whole-system-master-roadmap-cli.XXXXXX")"
bin/chief-of-staff --whole-system-master-roadmap-status >"${cli_tmp}" 2>&1 || {
  echo "FAIL: --whole-system-master-roadmap-status exited nonzero"
  cat "${cli_tmp}"
  rm -f "${cli_tmp}"
  exit 1
}
grep -q '^FAIL: 0$' "${cli_tmp}" || { echo "FAIL: CLI reported failures"; cat "${cli_tmp}"; rm -f "${cli_tmp}"; exit 1; }
rm -f "${cli_tmp}"

if ! bin/chief-of-staff --help 2>&1 | grep -Fq -- '--whole-system-master-roadmap-status'; then
  echo "FAIL: --help missing --whole-system-master-roadmap-status"
  exit 1
fi

cmds_tmp="$(mktemp "${TMPDIR:-/tmp}/whole-system-master-roadmap-commands.XXXXXX")"
bin/chief-of-staff --commands >"${cmds_tmp}" 2>&1 || true
if ! grep -Fq -- '--whole-system-master-roadmap-status' "${cmds_tmp}"; then
  echo "FAIL: --commands does not list --whole-system-master-roadmap-status"
  rm -f "${cmds_tmp}"
  exit 1
fi
rm -f "${cmds_tmp}"

if ! grep -Fq -- '"--whole-system-master-roadmap-status"' assistant/chief-of-staff/v1/command-surface-manifest.json; then
  echo "FAIL: manifest missing whole-system master roadmap status command"
  exit 1
fi

if ! grep -Fq -- 'whole_system_master_roadmap_status_complete' "${report}"; then
  echo "FAIL: report missing closure marker"
  exit 1
fi

if ! grep -Fq -- 'next_safe_lane_selector_complete' "${report}"; then
  echo "FAIL: report missing next safe lane selector closure"
  exit 1
fi

if ! grep -Fq -- 'canvas_announcement_assignment_integration_pr507_merged' "${report}"; then
  echo "FAIL: report missing PR #507 integration closure marker"
  exit 1
fi

if ! grep -Fq -- 'INTEGRATED / MERGED' "${report}"; then
  echo "FAIL: report missing PR #507 integrated status"
  exit 1
fi

grep -Fq -- '--curriculum-registry-write)' bin/chief-of-staff 2>/dev/null && {
  echo "FAIL: chief-of-staff must not implement --curriculum-registry-write handler"
  exit 1
}

echo "PASS: whole-system master roadmap status tests complete"
