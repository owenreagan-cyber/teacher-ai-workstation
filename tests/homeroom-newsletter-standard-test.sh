#!/usr/bin/env bash
# Homeroom Newsletter Standard v2.0 status proof. Read-only, no network, no Canvas.
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

checks=0
failures=0
pass() { checks=$((checks + 1)); printf 'PASS %s\n' "$1"; }
fail() { checks=$((checks + 1)); failures=$((failures + 1)); printf 'FAIL %s\n' "$1"; }

out="$(bash scripts/homeroom-newsletter-status.sh 2>&1)"
code=$?
[[ $code -eq 0 ]] && pass "status script exits 0" || fail "status script exited ${code}"
grep -Fq 'FAIL: 0' <<<"${out}" && pass "status summary reports zero failures" || fail "status summary reports failures"
grep -Fq 'standard covers: F. Premium visual design' <<<"${out}" && pass "standard covers design requirements" \
  || fail "standard missing design requirements"
grep -Fq 'PASS: 18 sections' <<<"${out}" && pass "registry reports 18 sections" || fail "registry section count"

bin_out="$(bin/chief-of-staff --homeroom-newsletter-status 2>&1)"
bc=$?
[[ $bc -eq 0 ]] && pass "CLI status exits 0" || fail "CLI status exited ${bc}"
grep -Fq 'PASS:' <<<"${bin_out}" && pass "CLI emits PASS lines" || fail "CLI emitted no PASS lines"

grep -Fq -- '--homeroom-newsletter-status' assistant/chief-of-staff/v1/command-surface-manifest.json \
  && pass "manifest lists the command" || fail "manifest missing the command"
grep -Fq -- 'homeroom-newsletter-standard-v2.md' docs/chief-of-staff-command-index-v1.md \
  && pass "command index links the standard" || fail "command index missing the standard"

printf '\nSummary\n'
printf 'PASS: %s\n' "$((checks - failures))"
printf 'WARN: 0\n'
printf 'FAIL: %s\n' "${failures}"
[[ "${failures}" -gt 0 ]] && exit 1
exit 0
