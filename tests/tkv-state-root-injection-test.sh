#!/usr/bin/env bash
# Adversarial regression tests for F-01 (TKV status SQLite Python code injection).
#
# Runs the affected TKV status scripts with TAW_STATE_ROOT set to:
#   1. a normal path
#   2. a path containing spaces
#   3. a path containing apostrophes
#   4. a path containing shell metacharacters
#   5. a crafted Python-expression payload
#
# The crafted paths are valid directories and must be treated exclusively as
# filenames: SQLite checks must keep working and no injected Python code may
# execute. Repository .local must remain unchanged.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "${repo_root}"

T="$(mktemp -d "${TMPDIR:-/tmp}/tkv-injection.XXXXXX")"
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

local_before="$(local_manifest)"
export COS_TKV_SKIP_PRESERVATION=1
export PYTHONDONTWRITEBYTECODE=1

run_case() {
  local label="$1"
  local status_script="$2"
  local state_root="$3"
  local required_check="$4"
  local out="${T}/out-$(printf '%s' "${label}" | tr -cd '[:alnum:]')-$RANDOM.txt"
  mkdir -p "${state_root}"
  if ! env TAW_STATE_ROOT="${state_root}" bash "${status_script}" >"${out}" 2>&1; then
    tail -40 "${out}" >&2
    fail "${label}: ${status_script} failed with TAW_STATE_ROOT=${state_root}"
  fi
  grep -q '^FAIL: 0$' "${out}" || { tail -40 "${out}" >&2; fail "${label}: status reported FAIL"; }
  grep -Fq -- "${required_check}" "${out}" || { tail -40 "${out}" >&2; fail "${label}: SQLite check missing: ${required_check}"; }
  pass "${label}: ${status_script} OK with literal path"
}

M7G_STATUS="scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-status.sh"
M2B_STATUS="scripts/teacher-knowledge-vault-m2b-repo-staging-metadata-status.sh"

# 1. Normal path.
normal="${T}/normal-state-root"
run_case "normal-m7g" "${M7G_STATUS}" "${normal}" "PASS: catalog_metadata catalog_mode is persistent_working_prototype"
run_case "normal-m2b" "${M2B_STATUS}" "${normal}" "PASS: 99_DO_NOT_SCAN blocked record is non-indexable"
[[ -f "${normal}/teacher-knowledge-vault/working-catalog-rollback-log.json" ]] || fail "normal: state not written under TAW_STATE_ROOT"

# 2. Path containing spaces.
spaces="${T}/state root with spaces"
run_case "spaces-m7g" "${M7G_STATUS}" "${spaces}" "PASS: teacher-only record has restricted_indexable flag"
run_case "spaces-m2b" "${M2B_STATUS}" "${spaces}" "PASS: teacher-only record has restricted_indexable flag"

# 3. Path containing apostrophes.
apostrophes="${T}/owen's state root's"
run_case "apostrophes-m7g" "${M7G_STATUS}" "${apostrophes}" "PASS: 99_DO_NOT_SCAN blocked record is non-indexable"
run_case "apostrophes-m2b" "${M2B_STATUS}" "${apostrophes}" "PASS: teacher-only record has restricted_indexable flag"

# 4. Path containing shell metacharacters.
metachars="${T}/meta \$(touch ${T}/meta-pwned) ; echo pwned & \`touch ${T}/bt-pwned\` | * ? [x]"
run_case "metachars-m7g" "${M7G_STATUS}" "${metachars}" "PASS: teacher-only record has restricted_indexable flag"
run_case "metachars-m2b" "${M2B_STATUS}" "${metachars}" "PASS: 99_DO_NOT_SCAN blocked record is non-indexable"

# 5. Crafted Python-expression payload (mirrors the independent audit).
payload="${T}/x');open('${T}/pwned','w').write('INJECTED');('"
mkdir -p "${payload}"
run_case "payload-m7g" "${M7G_STATUS}" "${payload}" "PASS: catalog_metadata catalog_mode is persistent_working_prototype"
run_case "payload-m2b" "${M2B_STATUS}" "${payload}" "PASS: 99_DO_NOT_SCAN blocked record is non-indexable"
[[ ! -e "${T}/pwned" ]] || fail "payload: arbitrary Python code executed (pwned file created)"
[[ ! -e "${T}/meta-pwned" ]] || fail "metachars: shell metacharacter executed (meta-pwned created)"
[[ ! -e "${T}/bt-pwned" ]] || fail "metachars: backtick command executed (bt-pwned created)"
pass "crafted payload and metacharacters executed no code and created no marker files"

local_after="$(local_manifest)"
if [[ "${local_before}" != "${local_after}" ]]; then
  echo "FAIL: repository .local changed during injection regression tests" >&2
  diff <(printf '%s\n' "${local_before}") <(printf '%s\n' "${local_after}") >&2 || true
  exit 1
fi
pass "repository .local unchanged during injection regression tests"
echo "PASS: TKV state-root injection regression tests complete"
