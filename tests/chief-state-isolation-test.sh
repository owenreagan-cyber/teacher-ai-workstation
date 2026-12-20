#!/usr/bin/env bash
# Focused state-isolation regression tests (COS-OPS-01).
#
# Proves the D-027 TAW_STATE_ROOT contract and the Phase 26 isolation fix:
#   - invalid explicit state roots fail clearly (no silent fallback)
#   - the dashboard and its nested status scripts never write repository .local
#   - the full Phase 26 test keeps quarantine inside a temporary root
#   - repeated execution stays isolated and idempotent
#   - cleanup failures are surfaced, never hidden with `|| true`
#
# Every test uses fresh temporary directories; repository .local is hashed
# before and after and must remain byte-identical.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${repo_root}"

T="$(mktemp -d "${TMPDIR:-/tmp}/cos-ops-01.XXXXXX")"
T="$(cd "${T}" && pwd -P)"
trap 'rm -rf "${T}"' EXIT

pass() { printf 'PASS: %s\n' "$1"; }
fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }

local_manifest() {
  if [[ -d .local ]]; then
    python3 - <<'PY'
import hashlib
from pathlib import Path
root = Path(".local")
entries = [root, *sorted(root.rglob("*"), key=lambda p: str(p))]
for path in entries:
    st = path.lstat()
    kind = "d" if path.is_dir() and not path.is_symlink() else "f" if path.is_file() and not path.is_symlink() else "l"
    digest = hashlib.sha256(path.read_bytes()).hexdigest() if kind == "f" else ""
    print(kind, int(st.st_mtime_ns), str(path), digest)
PY
  fi
}

run_expect_fail() {
  local desc="$1"
  local pattern="$2"
  shift 2
  local out rc
  set +e
  out="$("$@" 2>&1)"
  rc=$?
  set -e
  [[ "${rc}" -ne 0 ]] || fail "${desc}: expected non-zero exit"
  if ! grep -Eq -- "${pattern}" <<< "${out}"; then
    fail "${desc}: expected output matching '${pattern}', got: ${out}"
  fi
  pass "${desc}"
}

unset TAW_STATE_ROOT PHASE26_LOCAL_ROOT PHASE23_LOCAL_ROOT 2>/dev/null || true

local_before="$(local_manifest)"

# --- 1. Shell state-root helper contract -----------------------------------
source scripts/state-root.sh

default_tkv="$(taw_tkv_state_root "${repo_root}")"
[[ "${default_tkv}" == ".local/teacher-knowledge-vault" ]] || fail "unset TAW_STATE_ROOT must keep historical default"
default_root="$(taw_resolve_state_root "${repo_root}")"
[[ "${default_root}" == "${repo_root}/.local" ]] || fail "unset TAW_STATE_ROOT resolver default mismatch: ${default_root}"
[[ "$(taw_abs_from_repo "${repo_root}" ".local/x")" == "${repo_root}/.local/x" ]] || fail "relative path helper mismatch"
[[ "$(taw_abs_from_repo "${repo_root}" "/tmp/abs-x")" == "/tmp/abs-x" ]] || fail "absolute path helper mismatch"
pass "unset TAW_STATE_ROOT keeps backward-compatible .local paths"

mkdir -p "${T}/helper-root"
[[ "$(TAW_STATE_ROOT="${T}/helper-root" taw_resolve_state_root "${repo_root}")" == "${T}/helper-root" ]] || fail "valid TAW_STATE_ROOT not returned"
[[ "$(TAW_STATE_ROOT="${T}/helper-root" taw_tkv_state_root "${repo_root}")" == "${T}/helper-root/teacher-knowledge-vault" ]] || fail "valid TAW_STATE_ROOT not applied to TKV root"
pass "valid TAW_STATE_ROOT resolves to the single state root"

run_expect_fail "helper rejects empty TAW_STATE_ROOT" "set but empty" \
  env TAW_STATE_ROOT="" bash -c 'source scripts/state-root.sh; taw_resolve_state_root "$PWD"'
run_expect_fail "helper rejects relative TAW_STATE_ROOT" "absolute path" \
  env TAW_STATE_ROOT="relative/root" bash -c 'source scripts/state-root.sh; taw_resolve_state_root "$PWD"'
run_expect_fail "helper rejects filesystem root" "filesystem root" \
  env TAW_STATE_ROOT="/" bash -c 'source scripts/state-root.sh; taw_resolve_state_root "$PWD"'
printf 'not a directory\n' > "${T}/helper-blocker"
run_expect_fail "helper rejects file TAW_STATE_ROOT" "not a directory" \
  env TAW_STATE_ROOT="${T}/helper-blocker" bash -c 'source scripts/state-root.sh; taw_resolve_state_root "$PWD"'
run_expect_fail "helper rejects path under file" "cannot be created" \
  env TAW_STATE_ROOT="${T}/helper-blocker/child" bash -c 'source scripts/state-root.sh; taw_resolve_state_root "$PWD"'
mkdir -p "${T}/readonly-root"
chmod 500 "${T}/readonly-root"
run_expect_fail "helper rejects unwritable TAW_STATE_ROOT" "not writable" \
  env TAW_STATE_ROOT="${T}/readonly-root" bash -c 'source scripts/state-root.sh; taw_resolve_state_root "$PWD"'
chmod 700 "${T}/readonly-root"
pass "invalid explicit state roots fail clearly with no fallback"

# --- 2. Python state-root contract tests -----------------------------------
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="${repo_root}"
if ! python3 tests/state_root_contract_test.py >"${T}/py-contract.out" 2>&1; then
  cat "${T}/py-contract.out" >&2
  fail "Python state-root contract tests failed"
fi
pass "Python state-root contract tests pass"

# --- 3. Phase 23 / Phase 26 root precedence --------------------------------
p23_default="$(env -u PHASE23_LOCAL_ROOT -u TAW_STATE_ROOT python3 -c 'from scripts.canvas_llm_phase23 import phase23_content_engine as p; print(p.LOCAL_ROOT)')"
[[ "${p23_default}" == "${repo_root}/.local/canvas-llm/phase-23-weekly-content-production" ]] || fail "Phase 23 default changed: ${p23_default}"
p23_taw="$(env -u PHASE23_LOCAL_ROOT TAW_STATE_ROOT="${T}/p23-taw" python3 -c 'from scripts.canvas_llm_phase23 import phase23_content_engine as p; print(p.LOCAL_ROOT)')"
[[ "${p23_taw}" == "${T}/p23-taw/canvas-llm/phase-23-weekly-content-production" ]] || fail "Phase 23 TAW override mismatch: ${p23_taw}"
# Import storage with an isolated root first so module import never probes repo .local;
# the default literal is checked here and unset-env resolution is covered by the
# Python contract tests with a patched DEFAULT_LOCAL_ROOT.
p26_default="$(env -u TAW_STATE_ROOT PHASE26_LOCAL_ROOT="${T}/p26-import-default" python3 -c 'from scripts.canvas_llm_phase26 import storage; print(storage.DEFAULT_LOCAL_ROOT)')"
[[ "${p26_default}" == "${repo_root}/.local/canvas-llm/phase-26-unified-weekly-production" ]] || fail "Phase 26 default changed: ${p26_default}"
p26_taw="$(env -u PHASE26_LOCAL_ROOT TAW_STATE_ROOT="${T}/p26-taw-resolve" python3 -c 'from scripts.canvas_llm_phase26 import storage; print(storage.resolve_local_root())')"
[[ "${p26_taw}" == "$(cd "${T}" && pwd -P)/p26-taw-resolve/canvas-llm/phase-26-unified-weekly-production" ]] || fail "Phase 26 TAW override mismatch: ${p26_taw}"
pass "Phase 23/26 defaults unchanged; TAW_STATE_ROOT overrides resolve correctly"

# --- 4. Phase 26 CLI honors canonical TAW_STATE_ROOT only ------------------
mkdir -p "${T}/p26-cli-taw"
if ! env -u PHASE26_LOCAL_ROOT -u PHASE23_LOCAL_ROOT TAW_STATE_ROOT="${T}/p26-cli-taw" \
    python3 scripts/canvas_llm_phase26/phase26_workstation.py build-demo --week Q1W5 --output "${T}/p26-cli.json" \
    >"${T}/p26-cli.out" 2>&1; then
  cat "${T}/p26-cli.out" >&2
  fail "Phase 26 CLI failed with canonical TAW_STATE_ROOT"
fi
[[ -f "${T}/p26-cli-taw/canvas-llm/phase-26-unified-weekly-production/workstation.db" ]] || fail "Phase 26 CLI did not write under TAW_STATE_ROOT"
pass "Phase 26 CLI writes state under TAW_STATE_ROOT"

# --- 5. Negative Phase 26 state-root cases ---------------------------------
run_expect_fail "Phase 26 rejects empty PHASE26_LOCAL_ROOT" "PHASE26_LOCAL_ROOT is set but empty" \
  env -u TAW_STATE_ROOT PHASE26_LOCAL_ROOT="" python3 scripts/canvas_llm_phase26/phase26_workstation.py build-demo --week Q1W5 --output "${T}/bad.json"
run_expect_fail "Phase 26 rejects empty TAW_STATE_ROOT" "TAW_STATE_ROOT is set but empty" \
  env -u PHASE26_LOCAL_ROOT TAW_STATE_ROOT="" python3 scripts/canvas_llm_phase26/phase26_workstation.py build-demo --week Q1W5 --output "${T}/bad.json"
run_expect_fail "Phase 26 rejects relative TAW_STATE_ROOT" "absolute path" \
  env -u PHASE26_LOCAL_ROOT TAW_STATE_ROOT="relative/root" python3 scripts/canvas_llm_phase26/phase26_workstation.py build-demo --week Q1W5 --output "${T}/bad.json"
run_expect_fail "Phase 26 rejects unwritable state path" "cannot be created" \
  env -u TAW_STATE_ROOT PHASE26_LOCAL_ROOT="${T}/helper-blocker/child" python3 scripts/canvas_llm_phase26/phase26_workstation.py build-demo --week Q1W5 --output "${T}/bad.json"

# --- 6. TKV scripts: nested subprocesses inherit TAW_STATE_ROOT ------------
run_expect_fail "TKV status rejects empty TAW_STATE_ROOT" "state-root configuration error" \
  env TAW_STATE_ROOT="" bash scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-status.sh
run_expect_fail "TKV status rejects relative TAW_STATE_ROOT" "state-root configuration error" \
  env TAW_STATE_ROOT="relative/root" bash scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-status.sh
run_expect_fail "TKV cleanup rejects invalid TAW_STATE_ROOT" "state-root configuration error" \
  env TAW_STATE_ROOT="${T}/helper-blocker/child" bash scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-cleanup.sh

tkv_nested="${T}/tkv-nested"
for run in 1 2; do
  if ! TAW_STATE_ROOT="${tkv_nested}" bash scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-status.sh >"${T}/tkv-run${run}.out" 2>&1; then
    cat "${T}/tkv-run${run}.out" >&2
    fail "TKV nested status run ${run} failed"
  fi
  grep -q '^FAIL: 0$' "${T}/tkv-run${run}.out" || fail "TKV nested status run ${run} reported FAIL"
done
[[ -f "${tkv_nested}/teacher-knowledge-vault/working-catalog-rollback-log.json" ]] || fail "TKV nested temp state not created under TAW_STATE_ROOT"
pass "TKV nested subprocesses inherit TAW_STATE_ROOT across repeated runs"

if ! TAW_STATE_ROOT="${T}/tkv-m2b" bash scripts/teacher-knowledge-vault-m2b-repo-staging-metadata-status.sh >"${T}/tkv-m2b.out" 2>&1; then
  cat "${T}/tkv-m2b.out" >&2
  fail "TKV M2b status failed with TAW_STATE_ROOT"
fi
grep -q '^FAIL: 0$' "${T}/tkv-m2b.out" || fail "TKV M2b status reported FAIL"
[[ -f "${T}/tkv-m2b/teacher-knowledge-vault/working-catalog-rollback-log.json" ]] || fail "TKV M2b temp state not created under TAW_STATE_ROOT"
pass "TKV M2b import/cleanup chain stays inside TAW_STATE_ROOT"

# --- 7. Cleanup failure is surfaced, never concealed -----------------------
mkdir -p "${T}/cleanup-fail/teacher-knowledge-vault/working-catalog"
mkdir -p "${T}/cleanup-fail/teacher-knowledge-vault/working-catalog-rollback-log.json"
run_expect_fail "cleanup failure exits non-zero" "Error|FAIL" \
  env TAW_STATE_ROOT="${T}/cleanup-fail" bash scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-cleanup.sh
set +e
cleanup_fail_out="$(env TAW_STATE_ROOT="${T}/cleanup-fail" bash scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-status.sh 2>&1)"
cleanup_fail_rc=$?
set -e
[[ "${cleanup_fail_rc}" -ne 0 ]] || fail "status must not conceal cleanup failure"
grep -q '^FAIL:' <<< "${cleanup_fail_out}" || fail "status must report FAIL when cleanup fails"
pass "status surfaces cleanup failures instead of concealing them"

# --- 8. Full Phase 26 test stays isolated ----------------------------------
if ! env TAW_STATE_ROOT="${T}/p26-taw" PHASE26_LOCAL_ROOT="${T}/p26-root" \
    bash tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh >"${T}/p26-test.out" 2>&1; then
  cat "${T}/p26-test.out" >&2
  fail "Phase 26 test failed with isolated state roots"
fi
grep -q 'PASS: repository .local unchanged during Phase 26 test' "${T}/p26-test.out" || fail "Phase 26 test did not prove .local isolation"
grep -q 'PASS local-state and quarantine recovery' "${T}/p26-test.out" || fail "Phase 26 quarantine recovery check missing"
if ! find "${T}/p26-root/quarantine" -name '*corrupt-db*.sqlite3' | grep -q .; then
  fail "Phase 26 quarantine artifact not found inside temporary root"
fi
pass "full Phase 26 test quarantines inside temporary root and leaves .local unchanged"

if ! env -u PHASE26_LOCAL_ROOT TAW_STATE_ROOT="${T}/p26-status" bash scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh >"${T}/p26-status.out" 2>&1; then
  cat "${T}/p26-status.out" >&2
  fail "Phase 26 status failed"
fi
grep -q '^FAIL: 0$' "${T}/p26-status.out" || fail "Phase 26 status reported FAIL"
[[ -f "${T}/p26-status/canvas-llm/phase-26-unified-weekly-production/workstation.db" ]] || fail "Phase 26 status did not write beneath TAW_STATE_ROOT"
pass "Phase 26 status passes and writes under temporary TAW_STATE_ROOT"

# F-07: Phase 26 test/status override precedence (each case independent).
if ! env -u PHASE26_LOCAL_ROOT TAW_STATE_ROOT="${T}/p26-taw-only-test" \
    bash tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh >"${T}/p26-taw-only.out" 2>&1; then
  tail -40 "${T}/p26-taw-only.out" >&2
  fail "Phase 26 test failed with TAW_STATE_ROOT only"
fi
[[ -n "$(find "${T}/p26-taw-only-test" -mindepth 1 -print -quit)" ]] || fail "Phase 26 TAW_STATE_ROOT-only test wrote nothing beneath TAW_STATE_ROOT"
[[ -f "${T}/p26-taw-only-test/canvas-llm/phase-26-unified-weekly-production/workstation.db" ]] || fail "Phase 26 TAW_STATE_ROOT-only test missing workstation.db"
pass "Phase 26 test honors TAW_STATE_ROOT when PHASE26_LOCAL_ROOT is unset"

if ! env TAW_STATE_ROOT="${T}/p26-shadow-taw" PHASE26_LOCAL_ROOT="${T}/p26-explicit" \
    bash tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh >"${T}/p26-explicit.out" 2>&1; then
  tail -40 "${T}/p26-explicit.out" >&2
  fail "Phase 26 test failed with explicit PHASE26_LOCAL_ROOT"
fi
[[ -f "${T}/p26-explicit/workstation.db" ]] || fail "Phase 26 explicit PHASE26_LOCAL_ROOT not used"
[[ ! -e "${T}/p26-shadow-taw/canvas-llm/phase-26-unified-weekly-production" ]] || fail "Phase 26 explicit PHASE26_LOCAL_ROOT let TAW_STATE_ROOT shadow it"
if find "${T}/p26-shadow-taw" -name 'workstation.db' 2>/dev/null | grep -q .; then
  fail "Phase 26 explicit PHASE26_LOCAL_ROOT wrote Phase 26 state under TAW_STATE_ROOT"
fi
pass "Phase 26 test gives explicit PHASE26_LOCAL_ROOT precedence over TAW_STATE_ROOT"

if ! env -u PHASE26_LOCAL_ROOT -u TAW_STATE_ROOT \
    bash tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh >"${T}/p26-default.out" 2>&1; then
  tail -40 "${T}/p26-default.out" >&2
  fail "Phase 26 test failed with no state-root overrides"
fi
grep -q 'PASS: repository .local unchanged during Phase 26 test' "${T}/p26-default.out" || fail "Phase 26 no-env default run did not prove .local isolation"
pass "Phase 26 test without overrides keeps isolated historical default"

if ! env -u PHASE26_LOCAL_ROOT TAW_STATE_ROOT="${T}/p26-status-taw-only" \
    bash scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh >"${T}/p26-status-taw-only.out" 2>&1; then
  tail -40 "${T}/p26-status-taw-only.out" >&2
  fail "Phase 26 status failed with TAW_STATE_ROOT only"
fi
[[ -f "${T}/p26-status-taw-only/canvas-llm/phase-26-unified-weekly-production/workstation.db" ]] || fail "Phase 26 status TAW_STATE_ROOT-only did not write beneath TAW_STATE_ROOT"
if ! env TAW_STATE_ROOT="${T}/p26-status-shadow-taw" PHASE26_LOCAL_ROOT="${T}/p26-status-explicit" \
    bash scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh >"${T}/p26-status-explicit.out" 2>&1; then
  tail -40 "${T}/p26-status-explicit.out" >&2
  fail "Phase 26 status failed with explicit PHASE26_LOCAL_ROOT"
fi
[[ -f "${T}/p26-status-explicit/workstation.db" ]] || fail "Phase 26 status explicit PHASE26_LOCAL_ROOT not used"
[[ ! -e "${T}/p26-status-shadow-taw/canvas-llm/phase-26-unified-weekly-production" ]] || fail "Phase 26 status explicit PHASE26_LOCAL_ROOT let TAW_STATE_ROOT shadow it"
if find "${T}/p26-status-shadow-taw" -name 'workstation.db' 2>/dev/null | grep -q .; then
  fail "Phase 26 status explicit PHASE26_LOCAL_ROOT wrote Phase 26 state under TAW_STATE_ROOT"
fi
if ! env -u PHASE26_LOCAL_ROOT -u TAW_STATE_ROOT \
    bash scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh >"${T}/p26-status-default.out" 2>&1; then
  tail -40 "${T}/p26-status-default.out" >&2
  fail "Phase 26 status failed with no state-root overrides"
fi
grep -q '^FAIL: 0$' "${T}/p26-status-default.out" || fail "Phase 26 no-env status reported FAIL"
pass "Phase 26 status honors explicit PHASE26_LOCAL_ROOT, TAW_STATE_ROOT-only, and default precedence"

if ! env -u PHASE23_LOCAL_ROOT TAW_STATE_ROOT="${T}/p23-status" bash scripts/canvas-llm-phase-23-weekly-content-production-engine-status.sh >"${T}/p23-status.out" 2>&1; then
  cat "${T}/p23-status.out" >&2
  fail "Phase 23 status failed"
fi
grep -q '^FAIL: 0$' "${T}/p23-status.out" || fail "Phase 23 status reported FAIL"
pass "Phase 23 status passes with temporary TAW_STATE_ROOT"

# --- 9. Dashboard isolation (nested status scripts) ------------------------
if ! TAW_STATE_ROOT="${T}/dashboard-root" bin/chief-of-staff --dashboard >"${T}/dashboard.out" 2>&1; then
  tail -40 "${T}/dashboard.out" >&2
  fail "dashboard failed with temporary TAW_STATE_ROOT"
fi
grep -q '^FAIL: 0$' "${T}/dashboard.out" || fail "dashboard reported FAIL"
[[ -d "${T}/dashboard-root/teacher-knowledge-vault" ]] || fail "dashboard did not create temp state under TAW_STATE_ROOT"
if ! find "${T}/dashboard-root" -type f | grep -q .; then
  fail "dashboard did not write expected temporary state files"
fi
pass "dashboard creates state under TAW_STATE_ROOT and reports no FAIL"

# --- 10. Final repository .local proof -------------------------------------
local_after="$(local_manifest)"
if [[ "${local_before}" != "${local_after}" ]]; then
  echo "FAIL: repository .local changed during state-isolation tests" >&2
  if ! diff <(printf '%s\n' "${local_before}") <(printf '%s\n' "${local_after}"); then
    :
  fi
  exit 1
fi
pass "repository .local byte-identical before and after all isolation tests"
echo "PASS: Chief of Staff state-isolation tests complete"
