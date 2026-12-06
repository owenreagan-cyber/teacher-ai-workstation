#!/usr/bin/env bash
# Newsletter Studio 3.0 (NS3-A) status — static, repo-local, read-only.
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

section 'Studio assets'
for file in apps/newsletter-studio/index.html \
            apps/newsletter-studio/styles.css \
            apps/newsletter-studio/app.js \
            scripts/newsletter_studio/__init__.py \
            scripts/newsletter_studio/service.py \
            tests/newsletter_studio/test_service.py \
            tests/newsletter_studio/ui_test.cjs \
            docs/programs/newsletter-studio-3a.md; do
  check_file "$file"
done

section 'Server wiring'
grep -Fq -- '/studio' scripts/teacher_workstation/server.py \
  && pass 'server serves /studio' || fail 'server does not serve /studio'
grep -Fq -- 'resource == "newsletter"' scripts/teacher_workstation/server.py \
  && pass 'server exposes newsletter GET routes' || fail 'newsletter GET routes missing'
grep -Fq -- 'parts[1] == "newsletter"' scripts/teacher_workstation/server.py \
  && pass 'server exposes newsletter write routes' || fail 'newsletter write routes missing'

section 'Renderer reuse'
grep -Fq -- 'from scripts.homeroom_newsletter import content' scripts/newsletter_studio/service.py \
  && pass 'studio reuses the newsletter content model' || fail 'content model not reused'
grep -Fq -- 'render.render_html' scripts/newsletter_studio/service.py \
  && pass 'studio reuses the newsletter renderer' || fail 'renderer not reused'
grep -Fq -- 'validate.validate_candidate' scripts/newsletter_studio/service.py \
  && pass 'studio reuses the validator' || fail 'validator not reused'
grep -Fq -- 'theme_engine.load_registry' scripts/newsletter_studio/service.py \
  && pass 'studio reads the theme registry' || fail 'theme registry not reused'

section 'Baseline protection'
grep -Fq -- 'BASELINE_WEEKS = {"Q2W8"}' scripts/newsletter_studio/service.py \
  && pass 'Q2W8 is a protected baseline' || fail 'Q2W8 baseline protection missing'
grep -Fq -- 'PROTECTED_WEEK' scripts/newsletter_studio/service.py \
  && pass 'protected-week refusals are explicit' || fail 'protected-week refusal missing'

section 'Boundaries'
if grep -Eq 'urllib|requests|http\.client|Phase22Live|create_announcement|update_page' \
     scripts/newsletter_studio/service.py; then
  fail 'studio service must not reference Canvas or network transports'
else
  pass 'studio service has no network or Canvas transport code'
fi
grep -Fq -- 'sandbox=""' apps/newsletter-studio/index.html \
  && pass 'preview iframe is sandboxed' || fail 'preview iframe is not sandboxed'
grep -Fq -- 'HTML_REJECTED' scripts/newsletter_studio/service.py \
  && pass 'raw HTML input is rejected' || fail 'raw HTML rejection missing'

section 'Discoverability'
grep -Fq -- 'newsletter-studio-3a.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the studio' || fail 'production guide missing studio link'
grep -Fq -- '--newsletter-studio-status' bin/chief-of-staff \
  && pass 'CLI exposes --newsletter-studio-status' || fail 'CLI missing --newsletter-studio-status'
grep -Fq -- '"--newsletter-studio-status"' assistant/chief-of-staff/v1/command-surface-manifest.json \
  && pass 'manifest lists --newsletter-studio-status' || fail 'manifest missing the studio command'
grep -Fq -- 'newsletter-studio-3a.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the studio doc' || fail 'command index missing the studio doc'

section 'Governance'
grep -Fq -- 'newsletter-studio ' config/apps-allowlist.txt \
  && pass 'apps allowlist registers newsletter-studio' || fail 'apps allowlist missing newsletter-studio'
grep -Fq -- 'Newsletter Studio 3.0' docs/build-queue.md \
  && pass 'build queue records the studio milestone' || fail 'build queue missing the studio milestone'

section 'Summary'
printf 'PASS: %s\n' "${PASS_COUNT}"
printf 'WARN: %s\n' "${WARN_COUNT}"
printf 'FAIL: %s\n' "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -gt 0 ]] && exit 1
exit 0
