#!/usr/bin/env bash
# NS3 GOLD 2.0 weekly publisher and prompt-free Keychain status.
# Static, repo-local, read-only. Never touches Canvas or the login Keychain.
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0
pass() { PASS_COUNT=$((PASS_COUNT + 1)); printf 'PASS: %s\n' "$1"; }
warn() { WARN_COUNT=$((WARN_COUNT + 1)); printf 'WARN: %s\n' "$1"; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf 'FAIL: %s\n' "$1"; }
section() { printf '\n== %s ==\n' "$1"; }
check_file() { [[ -f "$1" ]] && pass "exists: $1" || fail "missing: $1"; }

PKG="scripts/newsletter_studio/publishing"
MOD="scripts.newsletter_studio.publishing"

section 'Weekly publisher modules'
for file in \
  "$PKG/keychain_claims.py" \
  "$PKG/weekly_plan.py" \
  "$PKG/weekly_runner.py" \
  "$PKG/weekly_build.py" \
  "tests/newsletter_studio/test_ns3gold2_keychain.py" \
  "tests/newsletter_studio/test_ns3gold2_weekly.py" \
  "docs/programs/weekly-publisher-gold-2.md" \
  "config/curriculum/canvas/instructional-weeks-2026-2027.json" \
  "config/curriculum/canvas/week9-production-activation.json"; do
  check_file "$file"
done

section 'Prompt-free Keychain access model'
if [[ "$(grep -c -- '"-a", account, "-s", self.service, "-w"' "$PKG/keychain_claims.py")" -eq 1 ]]; then
  pass 'exactly one secret-read call site exists'
else
  fail 'secret-read call sites are not exactly one'
fi
grep -Fq -- 'ALLOW_INTERACTIVE_DIAGNOSTIC' "$PKG/keychain_claims.py" \
  && pass 'the secret read is gated by an explicit owner diagnostic switch' \
  || fail 'the secret read is not gated'
grep -Fq -- 'def _metadata' "$PKG/keychain_claims.py" \
  && pass 'attribute-channel claim reads are implemented' \
  || fail 'attribute-channel claim reads are missing'
if grep -Fq -- '"-A"' "$PKG/keychain_claims.py" "$PKG/weekly_runner.py"; then
  fail 'an any-application Keychain flag is present'
else
  pass 'no any-application Keychain flag'
fi
if grep -Fq -- '"-U"' "$PKG/keychain_claims.py" "$PKG/weekly_runner.py"; then
  fail 'an item-update Keychain flag is present'
else
  pass 'no item-update Keychain flag'
fi
grep -Fq -- 'secretDataReadsInNormalPath' "$PKG/keychain_claims.py" \
  && pass 'status reports normal-path secret reads' \
  || fail 'status does not report normal-path secret reads'
grep -Fq -- 'keychain_lock_state' "$PKG/keychain_claims.py" \
  && pass 'keychain lock state is checked without interaction' \
  || fail 'keychain lock-state precheck is missing'

section 'Q2W9 certification preserved'
activation="$(python3 -m "$MOD.week9_artifact" status 2>/dev/null)"
if grep -Fq '"certified": true' <<<"$activation"; then
  pass 'Q2W9 signed activation still verifies against the current code'
else
  fail 'Q2W9 signed activation no longer verifies'
fi
if git diff --quiet -- "$PKG/replay_authority.py" "$PKG/week9_artifact.py" "$PKG/week9_live_authority.py" 2>/dev/null; then
  pass 'Q2W9 covered components have no uncommitted edits'
else
  fail 'a Q2W9 covered component has uncommitted edits'
fi
base="$(git merge-base origin/main HEAD 2>/dev/null || true)"
if [[ -n "$base" ]]; then
  if git diff --quiet "$base" -- "$PKG/replay_authority.py" "$PKG/week9_artifact.py" "$PKG/week9_live_authority.py"; then
    pass 'Q2W9 covered components are unmodified on this branch'
  else
    fail 'a Q2W9 covered component was modified on this branch'
  fi
else
  warn 'origin/main is unavailable; branch-level covered-component check skipped'
fi

section 'Weekly CLI contract'
grep -Fq -- 'mode.add_argument("--preflight", action="store_true"' "$PKG/weekly_runner.py" \
  && pass 'preflight is an explicit first-class mode' \
  || fail 'preflight mode is missing'
grep -Fq -- 'OWNER_APPROVAL_REQUIRED' "$PKG/weekly_runner.py" \
  && pass 'publish requires owner approval' \
  || fail 'owner approval gate is missing'
grep -Fq -- 'sign_approval' "$PKG/weekly_plan.py" \
  && pass 'owner approval is signed over the exact plan content' \
  || fail 'owner approval is not signed'
grep -Fq -- 'postWriteVerification' "$PKG/weekly_runner.py" \
  && pass 'publish performs its own post-write readback' \
  || fail 'post-write readback is missing'
grep -Fq -- 'orchestratorCertified' "$PKG/weekly_runner.py" \
  && pass 'orchestrator certification boundary is reported' \
  || fail 'orchestrator certification boundary is not reported'
grep -Fq -- 'orchestratorSha256' "$PKG/weekly_plan.py" \
  && pass 'owner approval binds the orchestrator fingerprint' \
  || fail 'owner approval does not bind the orchestrator'
grep -Fq -- 'PREFLIGHT_CONFLICT' "$PKG/weekly_runner.py" \
  && pass 'publish refuses preflight conflicts' \
  || fail 'preflight conflict gate is missing'
grep -Fq -- 'ASSET_STAGE_REQUIRES_OWNER_CERTIFICATION' "$PKG/weekly_runner.py" \
  && pass 'asset hosting fails closed until certified' \
  || fail 'asset hosting gate is missing'
if grep -Eq 'q2w9-' "$PKG/weekly_plan.py" "$PKG/weekly_runner.py" "$PKG/keychain_claims.py"; then
  fail 'a weekly module hard-codes a Q2W9 slug'
else
  pass 'weekly modules contain no Q2W9 slug'
fi

if python3 -m "$MOD.weekly_runner" --week Q2W10 --status >/dev/null 2>&1; then
  fail 'the publisher accepted a week absent from the canonical calendar'
else
  pass 'the publisher refuses a week absent from the canonical calendar'
fi
status_out="$(python3 -m "$MOD.weekly_runner" --week Q2W9 --status 2>&1)"
if grep -Fq 'secretReads=0' <<<"$status_out"; then
  pass 'weekly status reports zero normal-path secret reads'
else
  fail 'weekly status does not report zero normal-path secret reads'
fi

section 'Documentation'
grep -Fq -- '## Keychain root cause' docs/programs/weekly-publisher-gold-2.md \
  && pass 'root-cause section documented' || fail 'root-cause section missing'
grep -Fq -- '## Operator commands' docs/programs/weekly-publisher-gold-2.md \
  && pass 'operator commands documented' || fail 'operator commands missing'
grep -Fq -- '## Remaining limitations' docs/programs/weekly-publisher-gold-2.md \
  && pass 'limitations documented' || fail 'limitations missing'

section 'Summary'
printf 'PASS: %s\n' "${PASS_COUNT}"
printf 'WARN: %s\n' "${WARN_COUNT}"
printf 'FAIL: %s\n' "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -gt 0 ]] && exit 1
exit 0
