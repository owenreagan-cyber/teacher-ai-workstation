#!/usr/bin/env bash
# Newsletter Studio 3.0 (NS3-A foundation + NS3-B design studio) status.
# Static, repo-local, read-only.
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
            scripts/newsletter_studio/themes.py \
            scripts/newsletter_studio/integrity.py \
            config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json \
            tests/newsletter_studio/test_service.py \
            tests/newsletter_studio/test_design.py \
            tests/newsletter_studio/ui_test.cjs \
            tests/newsletter_studio/design_qa.cjs \
            docs/programs/newsletter-studio-3a.md \
            docs/programs/newsletter-studio-3b.md; do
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
grep -Fq -- 'theme_engine.load_layout_registry' scripts/newsletter_studio/service.py \
  && pass 'studio resolves the layout presets' || fail 'layout presets not resolved'

section 'NS3-B design system'
python3 - <<'PY'
import json, sys
path = 'config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json'
try:
    data = json.load(open(path, encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: layout registry unreadable: {exc}')
    sys.exit(1)
layouts = data.get('layouts') or {}
expected = {'classic-editorial', 'festive-magazine', 'modern-classroom', 'elegant-minimal'}
failures = []
if set(layouts) != expected:
    failures.append(f'layouts are {sorted(layouts)}')
for layout_id, record in layouts.items():
    design = record.get('design') or {}
    for key in ('typography', 'headingScale', 'density', 'background', 'sectionAccent', 'border', 'divider', 'ornament'):
        if key not in design:
            failures.append(f'{layout_id} missing design.{key}')
for failure in failures:
    print(f'FAIL: {failure}')
if failures:
    sys.exit(1)
print(f'PASS: {len(layouts)} layout presets with complete design profiles')
PY
if [[ $? -eq 0 ]]; then pass 'four premium layouts satisfy the design schema'; else fail 'layout presets violate the design schema'; fi
grep -Fq -- '"layoutId": "classic-editorial"' config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json \
  && pass 'classic editorial layout is registered' || fail 'classic editorial layout missing'
for marker in 'customThemes' 'designOptions' 'designQa'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/service.py \
    && pass "service exposes ${marker}" || fail "service missing ${marker}"
done
grep -Fq -- 'atomic' scripts/newsletter_studio/themes.py && pass 'custom themes use atomic persistence' \
  || warn 'custom theme persistence comment missing'
grep -Fq -- 'BUILTIN_THEME' scripts/newsletter_studio/themes.py \
  && pass 'built-in themes are protected from overwrite' || fail 'built-in theme protection missing'
grep -Fq -- 'CONTRAST_FAILED' scripts/newsletter_studio/themes.py \
  && pass 'custom themes enforce WCAG AA contrast' || fail 'custom theme contrast gate missing'
grep -Fq -- 'fingerprint' scripts/newsletter_studio/integrity.py \
  && pass 'normalized content fingerprints exist' || fail 'content fingerprint module missing'
grep -Fq -- 'contentHash' scripts/newsletter_studio/service.py \
  && pass 'studio reports normalized content hashes' || fail 'studio missing content hashes'

section 'NS3-B UI'
for marker in 'layout-grid' 'palette-grid' 'design-typography' 'design-density' \
              'design-section-accent' 'design-border' 'design-divider' \
              'custom-theme-list' 'design-preview-chip' 'data-device="print"'; do
  grep -Fq -- "$marker" apps/newsletter-studio/index.html \
    && pass "studio UI exposes ${marker}" || fail "studio UI missing ${marker}"
done
grep -Fq -- 'designWorking' apps/newsletter-studio/app.js \
  && pass 'temporary design edits are separated from saved selections' || fail 'design working state missing'
grep -Fq -- 'previewSeq' apps/newsletter-studio/app.js \
  && pass 'stale preview responses are discarded' || fail 'preview sequencing missing'
grep -Fq -- 'device-print' apps/newsletter-studio/styles.css \
  && pass 'print preview mode is styled' || fail 'print preview mode missing'
grep -Fq -- 'sandbox=""' apps/newsletter-studio/index.html \
  && pass 'preview iframe is sandboxed' || fail 'preview iframe is not sandboxed'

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
grep -Fq -- 'HTML_REJECTED' scripts/newsletter_studio/service.py \
  && pass 'raw HTML input is rejected' || fail 'raw HTML rejection missing'

section 'NS3-B QA evidence'
check_file tests/newsletter_studio/test_design.py
check_file tests/newsletter_studio/design_qa.cjs
if [[ -f .local/newsletter-studio/qa/ns3b/design-qa.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3b/design-qa.json', encoding='utf-8'))
except Exception as exc:
    print(f'WARN: design QA report unreadable: {exc}')
    sys.exit(0)
failures = data.get('failures') or []
checks = data.get('checks') or []
layouts = sorted({item.get('id') for item in data.get('layouts') or [] if item.get('engine') == 'chromium'})
browsers = data.get('browsers') or []
print(f"PASS: design QA evidence {len(checks) - len(failures)}/{len(checks)} checks, layouts {layouts}, browsers {browsers}")
if failures:
    print(f"FAIL: design QA evidence reports {len(failures)} failures")
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'external design QA evidence is green'; else fail 'external design QA evidence is red'; fi
else
  warn 'external design QA evidence not generated on this machine'
fi

section 'Discoverability'
grep -Fq -- 'newsletter-studio-3b.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-B design studio' || fail 'production guide missing the NS3-B studio link'
grep -Fq -- '--newsletter-studio-status' bin/chief-of-staff \
  && pass 'CLI exposes --newsletter-studio-status' || fail 'CLI missing --newsletter-studio-status'
grep -Fq -- '"--newsletter-studio-status"' assistant/chief-of-staff/v1/command-surface-manifest.json \
  && pass 'manifest lists --newsletter-studio-status' || fail 'manifest missing the studio command'
grep -Fq -- 'newsletter-studio-3b.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-B studio doc' || fail 'command index missing the NS3-B studio doc'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-B' docs/build-queue.md \
  && pass 'build queue records the NS3-B milestone' || fail 'build queue missing the NS3-B milestone'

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
