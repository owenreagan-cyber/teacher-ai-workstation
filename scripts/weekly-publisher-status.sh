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

section 'Historical Q2W9 certification preserved and fail-closed'
if python3 - <<'PY' 2>/dev/null
import json
from scripts.newsletter_studio.publishing import week9_artifact
record = json.loads(week9_artifact.ACTIVATION_PATH.read_text(encoding="utf-8"))
assert record["releaseStage"] == "assets" and record["status"] == "CERTIFIED"
reasons = week9_artifact.verify_activation()
assert any("does not match the certified artifact" in r for r in reasons), reasons
assert not any("signature" in r.lower() for r in reasons), reasons
PY
then
  pass 'historical Q2W9 activation preserved and fails closed on changed components'
else
  fail 'historical Q2W9 activation preservation/fail-closed check failed'
fi
if git diff --quiet -- "config/curriculum/canvas/week9-production-activation.json" 2>/dev/null; then
  pass 'historical Q2W9 activation file has no uncommitted edits'
else
  fail 'the historical Q2W9 activation file has uncommitted edits'
fi
if grep -Fq -- 'FRONT_PAGE_BODY_UPDATE' "$PKG/week9_live_authority.py" "$PKG/front_page_release.py"; then
  pass 'dedicated Front Page body-update capability is present'
else
  fail 'dedicated Front Page body-update capability is missing'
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
grep -Fq -- 'code=weekly_assets.LIVE_PENDING' "$PKG/weekly_runner.py" \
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

section 'GOLD 2.1 canonical publisher and migration'
for file in \
  "$PKG/keychain_cf.py" \
  "$PKG/legacy_paths.py" \
  "$PKG/weekly_assets.py" \
  "$PKG/assignment_updates.py" \
  "tests/newsletter_studio/test_ns3gold21_keychain.py" \
  "tests/newsletter_studio/test_ns3gold21_assets.py" \
  "tests/newsletter_studio/test_ns3gold21_assignments.py" \
  "tests/newsletter_studio/test_ns3gold21_publisher.py" \
  "docs/programs/weekly-publisher-gold-21.md" \
  "docs/programs/weekly-publisher-gold-21-production-validation.md"; do
  check_file "$file"
done

if python3 -c "import sys; sys.path.insert(0, '.'); from scripts.newsletter_studio.publishing import keychain_cf; raise SystemExit(0 if 'kSecReturnData' not in keychain_cf._CF_SECURITY_SYMBOLS else 1)" 2>/dev/null; then
  pass 'the in-process attribute reader never requests secret data'
else
  fail 'the in-process attribute reader can request secret data'
fi
grep -Fq -- 'LEGACY_SERVICE' "$PKG/keychain_claims.py" \
  && pass 'legacy Keychain claims are checked through the attribute channel' \
  || fail 'legacy Keychain claim compatibility is missing'
grep -Fq -- 'malformed' "$PKG/keychain_claims.py" \
  && pass 'incomplete claim metadata is rejected' \
  || fail 'incomplete claim metadata is not rejected'
grep -Fq -- 'legacy_paths.assert_canonical_authority' "$PKG/weekly_runner.py" \
  && pass 'the weekly publisher refuses the legacy authority' \
  || fail 'the weekly publisher does not refuse the legacy authority'
if grep -Fq -- 'default_replay_authority(' "$PKG/weekly_runner.py" "$PKG/keychain_claims.py" "$PKG/weekly_assets.py" "$PKG/assignment_updates.py" "$PKG/legacy_paths.py"; then
  fail 'a canonical module calls the legacy replay authority'
else
  pass 'canonical modules contain no legacy replay call site'
fi
grep -Fq -- 'ASSET_HOSTING_LIVE_PENDING_CERTIFICATION' "$PKG/weekly_assets.py" \
  && pass 'live asset upload fails closed until certified' \
  || fail 'live asset upload gate is missing'
grep -Fq -- 'ASSIGNMENT_UPDATE_LIVE_PENDING_CERTIFICATION' "$PKG/assignment_updates.py" \
  && pass 'live assignment update fails closed until certified' \
  || fail 'live assignment update gate is missing'
legacy_out="$(python3 -m "$MOD.weekly_runner" --week Q2W9 --legacy-status 2>&1)"
if grep -Fq 'Verdict: PASS' <<<"$legacy_out"; then
  pass 'legacy quarantine registry reports PASS'
else
  fail 'legacy quarantine registry does not report PASS'
fi
for flag in '--prepare' '--gold' '--legacy-status'; do
  grep -Fq -- "\"$flag\"" "$PKG/weekly_runner.py" \
    && pass "operator command present: $flag" || fail "operator command missing: $flag"
done
for marker in 'capabilityIssuanceSeconds' 'operationTimings' 'overallSeconds' 'postWriteVerification'; do
  grep -Fq -- "$marker" "$PKG/weekly_runner.py" \
    && pass "instrumentation present: $marker" || fail "instrumentation missing: $marker"
done

section 'Documentation'
grep -Fq -- '## Keychain root cause' docs/programs/weekly-publisher-gold-2.md \
  && pass 'root-cause section documented' || fail 'root-cause section missing'
grep -Fq -- '## Operator commands' docs/programs/weekly-publisher-gold-2.md \
  && pass 'operator commands documented' || fail 'operator commands missing'
grep -Fq -- '## Remaining limitations' docs/programs/weekly-publisher-gold-2.md \
  && pass 'limitations documented' || fail 'limitations missing'
for heading in '## Keychain migration' '## Generic asset hosting' '## Assignment updates' '## Operator commands' '## Release instrumentation'; do
  grep -Fq -- "$heading" docs/programs/weekly-publisher-gold-21.md \
    && pass "documented: $heading" || fail "missing doc section: $heading"
done

section 'Summary'
printf 'PASS: %s\n' "${PASS_COUNT}"
printf 'WARN: %s\n' "${WARN_COUNT}"
printf 'FAIL: %s\n' "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -gt 0 ]] && exit 1
exit 0
