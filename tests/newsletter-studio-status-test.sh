#!/usr/bin/env bash
# Newsletter Studio 3.0 status proof. Read-only, no server, no Canvas.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

checks=0; failures=0
pass() { checks=$((checks + 1)); printf 'PASS %s\n' "$1"; }
fail() { checks=$((checks + 1)); failures=$((failures + 1)); printf 'FAIL %s\n' "$1"; }

out="$(bash scripts/newsletter-studio-status.sh 2>&1)"
code=$?
[[ $code -eq 0 ]] && pass "status script exits 0" || fail "status script exited ${code}"
grep -Fq 'FAIL: 0' <<<"${out}" && pass "status reports zero failures" || fail "status reports failures"
grep -Fq 'studio reuses the newsletter renderer' <<<"${out}" && pass "renderer reuse checked" || fail "renderer reuse check missing"
grep -Fq 'preview iframe is sandboxed' <<<"${out}" && pass "preview sandbox checked" || fail "preview sandbox check missing"
grep -Fq 'Q2W8 is a protected baseline' <<<"${out}" && pass "baseline protection checked" || fail "baseline protection check missing"

grep -Fq -- '--newsletter-studio-status' bin/chief-of-staff && pass "CLI exposes the command" || fail "CLI missing the command"
grep -Fq -- '--newsletter-studio-status' assistant/chief-of-staff/v1/command-surface-manifest.json && pass "manifest lists the command" || fail "manifest missing the command"
grep -Fq -- 'newsletter-studio-3a.md' docs/chief-of-staff-command-index-v1.md && pass "index links the studio doc" || fail "index missing the studio doc"

printf '\nSummary\nPASS: %s\nWARN: 0\nFAIL: %s\n' "$((checks - failures))" "${failures}"
[[ "${failures}" -gt 0 ]] && exit 1
exit 0
