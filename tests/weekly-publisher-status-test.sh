#!/usr/bin/env bash
# NS3 GOLD 2.0 weekly publisher status proof. Read-only, no Canvas, no login Keychain.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

checks=0; failures=0
pass() { checks=$((checks + 1)); printf 'PASS %s\n' "$1"; }
fail() { checks=$((checks + 1)); failures=$((failures + 1)); printf 'FAIL %s\n' "$1"; }

out="$(bash scripts/weekly-publisher-status.sh 2>&1)"
code=$?
[[ $code -eq 0 ]] && pass "status script exits 0" || fail "status script exited ${code}"
grep -Fq 'FAIL: 0' <<<"${out}" && pass "status reports zero failures" || fail "status reports failures"
grep -Fq 'exactly one secret-read call site exists' <<<"${out}" && pass "secret-read call site counted" || fail "secret-read call site check missing"
grep -Fq 'the secret read is gated by an explicit owner diagnostic switch' <<<"${out}" && pass "secret read gated" || fail "secret read gate check missing"
grep -Fq 'no any-application Keychain flag' <<<"${out}" && pass "any-application flag rejected" || fail "any-application flag check missing"
grep -Fq 'no item-update Keychain flag' <<<"${out}" && pass "item-update flag rejected" || fail "item-update flag check missing"
grep -Fq 'historical Q2W9 activation preserved and fails closed on changed components' <<<"${out}" && pass "Q2W9 activation preserved and fail-closed" || fail "Q2W9 activation check missing"
grep -Fq 'dedicated Front Page body-update capability is present' <<<"${out}" && pass "Front Page capability present" || fail "Front Page capability check missing"
grep -Fq 'weekly modules contain no Q2W9 slug' <<<"${out}" && pass "no week hard-coding" || fail "week hard-coding check missing"
grep -Fq 'refuses a week absent from the canonical calendar' <<<"${out}" && pass "unknown week refused" || fail "unknown week check missing"
grep -Fq 'zero normal-path secret reads' <<<"${out}" && pass "zero secret reads reported" || fail "secret read reporting missing"
grep -Fq 'asset hosting fails closed until certified' <<<"${out}" && pass "asset gate checked" || fail "asset gate check missing"

printf '\nSummary\nPASS: %s\nWARN: 0\nFAIL: %s\n' "$((checks - failures))" "${failures}"
[[ "${failures}" -gt 0 ]] && exit 1
exit 0
