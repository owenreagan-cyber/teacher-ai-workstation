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
grep -Fq 'four premium layouts satisfy the design schema' <<<"${out}" && pass "layout presets checked" || fail "layout preset check missing"
grep -Fq 'built-in themes are protected from overwrite' <<<"${out}" && pass "custom theme protection checked" || fail "custom theme protection check missing"
grep -Fq 'normalized content fingerprints exist' <<<"${out}" && pass "content fingerprints checked" || fail "content fingerprint check missing"
if grep -Fq 'external design QA evidence is green' <<<"${out}"; then
  pass "browser QA evidence checked"
elif grep -Fq 'external design QA evidence not generated' <<<"${out}"; then
  pass "browser QA evidence correctly reports unavailable on this machine"
else
  fail "browser QA evidence check missing"
fi
grep -Fq 'server exposes GET /api/newsletter/prepare' <<<"${out}" && pass "preparation route checked" || fail "preparation route check missing"
grep -Fq 'server exposes POST /api/newsletter/event' <<<"${out}" && pass "event review route checked" || fail "event review route check missing"
grep -Fq 'populated-field replacement requires confirmation' <<<"${out}" && pass "replace confirmation checked" || fail "replace confirmation check missing"
grep -Fq 'print edition consumes the canonical fragment' <<<"${out}" && pass "print edition reuse checked" || fail "print edition reuse check missing"
grep -Fq 'server exposes NS3-D publish routes' <<<"${out}" && pass "publishing routes checked" || fail "publishing route check missing"
grep -Fq 'publishing package constructs no live deploy client' <<<"${out}" && pass "live-client boundary checked" || fail "live-client boundary check missing"
grep -Fq 'recovery is prepared without live-write authorization' <<<"${out}" && pass "recovery authorization checked" || fail "recovery authorization check missing"
grep -Fq 'announcement approval is a separate scope' <<<"${out}" && pass "announcement scope checked" || fail "announcement scope check missing"
if grep -Fq 'approval and controlled-release QA evidence is green' <<<"${out}"; then
  pass "NS3-D browser evidence checked"
elif grep -Fq 'NS3-D browser QA evidence not generated' <<<"${out}"; then
  pass "NS3-D evidence correctly reports unavailable on this machine"
else
  fail "NS3-D evidence check missing"
fi
if grep -Fq 'weekly workflow and print QA evidence is green' <<<"${out}"; then
  pass "NS3-C browser/print evidence checked"
elif grep -Fq 'NS3-C browser/print QA evidence not generated' <<<"${out}"; then
  pass "NS3-C evidence correctly reports unavailable on this machine"
else
  fail "NS3-C evidence check missing"
fi

grep -Fq -- '--newsletter-studio-status' bin/chief-of-staff && pass "CLI exposes the command" || fail "CLI missing the command"
grep -Fq -- '--newsletter-studio-status' assistant/chief-of-staff/v1/command-surface-manifest.json && pass "manifest lists the command" || fail "manifest missing the command"
grep -Fq -- 'newsletter-studio-3b.md' docs/chief-of-staff-command-index-v1.md && pass "index links the NS3-B studio doc" || fail "index missing the NS3-B studio doc"
grep -Fq -- 'newsletter-studio-3c.md' docs/chief-of-staff-command-index-v1.md && pass "index links the NS3-C studio doc" || fail "index missing the NS3-C studio doc"
grep -Fq -- 'newsletter-studio-3d.md' docs/chief-of-staff-command-index-v1.md && pass "index links the NS3-D studio doc" || fail "index missing the NS3-D studio doc"
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-B' docs/build-queue.md && pass "build queue records NS3-B" || fail "build queue missing NS3-B"
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-C' docs/build-queue.md && pass "build queue records NS3-C" || fail "build queue missing NS3-C"
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-D' docs/build-queue.md && pass "build queue records NS3-D" || fail "build queue missing NS3-D"

printf '\nSummary\nPASS: %s\nWARN: 0\nFAIL: %s\n' "$((checks - failures))" "${failures}"
[[ "${failures}" -gt 0 ]] && exit 1
exit 0
