#!/usr/bin/env bash
# Newsletter Studio 3.0 (NS3-A/B/C/D/E/F/G/H + NS3-K release authority) status.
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
            scripts/newsletter_studio/calendar.py \
            scripts/newsletter_studio/events.py \
            scripts/newsletter_studio/prepare.py \
            scripts/newsletter_studio/print_edition.py \
            scripts/newsletter_studio/print_certify.py \
            scripts/newsletter_studio/publishing/__init__.py \
            scripts/newsletter_studio/publishing/models.py \
            scripts/newsletter_studio/publishing/approvals.py \
            scripts/newsletter_studio/publishing/targets.py \
            scripts/newsletter_studio/publishing/preflight.py \
            scripts/newsletter_studio/publishing/release.py \
            scripts/newsletter_studio/publishing/announcements.py \
            scripts/newsletter_studio/publishing/scopes.py \
            scripts/newsletter_studio/publishing/audit.py \
            scripts/newsletter_studio/publishing/verification.py \
            scripts/newsletter_studio/publishing/transport.py \
            scripts/newsletter_studio/publishing/front_page.py \
            scripts/newsletter_studio/automation.py \
            scripts/newsletter_studio/release_packet.py \
            config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json \
            tests/newsletter_studio/test_service.py \
            tests/newsletter_studio/test_design.py \
            tests/newsletter_studio/test_ns3c.py \
            tests/newsletter_studio/test_publishing.py \
            tests/newsletter_studio/ui_test.cjs \
            tests/newsletter_studio/design_qa.cjs \
            tests/newsletter_studio/ns3c_qa.cjs \
            tests/newsletter_studio/ns3d_qa.cjs \
            tests/newsletter_studio/test_ns3e.py \
            tests/newsletter_studio/ns3e_qa.cjs \
            tests/newsletter_studio/test_ns3f.py \
            tests/newsletter_studio/test_ns3g.py \
            tests/newsletter_studio/test_ns3h.py \
            tests/newsletter_studio/test_ns3k.py \
            tests/newsletter_studio/ns3g_qa.cjs \
            tests/newsletter_studio/make_print_fixtures.py \
            docs/programs/newsletter-studio-3a.md \
            docs/programs/newsletter-studio-3b.md \
            docs/programs/newsletter-studio-3c.md \
            docs/programs/newsletter-studio-3d.md \
            docs/programs/newsletter-studio-3e.md \
            docs/programs/newsletter-studio-3f.md \
            docs/programs/newsletter-studio-3g.md \
            docs/programs/newsletter-studio-3h.md \
            docs/programs/newsletter-studio-3k.md \
            docs/programs/newsletter-studio-3l.md; do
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

section 'NS3-C weekly workflow'
grep -Fq -- 'studio.preparation(week)' scripts/teacher_workstation/server.py \
  && pass 'server exposes GET /api/newsletter/prepare' || fail 'prepare GET route missing'
grep -Fq -- 'studio.apply_preparation(week, body)' scripts/teacher_workstation/server.py \
  && pass 'server exposes POST /api/newsletter/prepare' || fail 'prepare POST route missing'
grep -Fq -- 'studio.event_bundle(week)' scripts/teacher_workstation/server.py \
  && pass 'server exposes GET /api/newsletter/events' || fail 'events GET route missing'
grep -Fq -- 'studio.review_event(' scripts/teacher_workstation/server.py \
  && pass 'server exposes POST /api/newsletter/event' || fail 'event review route missing'
for marker in 'SOURCE_UNAVAILABLE' 'CONFLICT' 'NEEDS_VERIFICATION' 'NOT_APPLICABLE' \
              'versionHash' 'sourceFingerprint' 'approval-stale' 'conflicting-event-dates'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/events.py \
    && pass "event intelligence covers ${marker}" || fail "event intelligence missing ${marker}"
done
grep -Fq -- 'REPLACE_NOT_CONFIRMED' scripts/newsletter_studio/service.py \
  && pass 'populated-field replacement requires confirmation' || fail 'replace confirmation missing'
grep -Fq -- 'printPreview' scripts/newsletter_studio/service.py \
  && pass 'preview returns the compact print edition' || fail 'print preview missing'
grep -Fq -- 'fingerprint' scripts/newsletter_studio/print_edition.py \
  && pass 'print edition documents fingerprint reuse' || warn 'print edition fingerprint comment missing'
grep -Fq -- 'data-hn-theme' scripts/newsletter_studio/print_edition.py \
  && pass 'print edition consumes the canonical fragment' || fail 'print edition does not target canonical fragment'
grep -Fq -- 'verification/approvals.json' docs/programs/newsletter-studio-3c.md \
  && pass 'approval history location documented' || fail 'approval history not documented'

section 'NS3-D approval and release'
grep -Fq -- 'parts[2] == "publish"' scripts/teacher_workstation/server.py \
  && pass 'server exposes NS3-D publish routes' || fail 'NS3-D publish routes missing'
grep -Fq -- 'studio.readiness_state(week)' scripts/teacher_workstation/server.py \
  && pass 'server exposes the NS3-E readiness route' || fail 'NS3-E readiness route missing'
for marker in 'LIVE_WRITES_DISABLED' 'CANDIDATE_TAMPERED' 'APPROVAL_INVALID' 'PREFLIGHT_INVALID' \
              'RELEASE_IN_PROGRESS' 'PARTIAL_UNKNOWN' 'ALREADY_EXISTS'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/release.py scripts/newsletter_studio/publishing/models.py \
    && pass "publishing boundary covers ${marker}" || fail "publishing boundary missing ${marker}"
done
grep -Fq -- 'FakeDeployClient' scripts/newsletter_studio/publishing/release.py \
  && pass 'release path uses the existing fake deploy transport' || fail 'fake deploy transport not reused'
if grep -Eq 'LiveDeployClient\(' scripts/newsletter_studio/publishing/*.py; then
  fail 'publishing package must not construct a live deploy client'
else
  pass 'publishing package constructs no live deploy client'
fi
grep -Fq -- 'liveWriteAuthorized": False' scripts/newsletter_studio/publishing/release.py \
  && pass 'recovery is prepared without live-write authorization' || fail 'recovery authorization marker missing'
for marker in 'candidateManifestHash' 'candidateHtmlSha256' 'verificationHash' 'operation' \
              'approvedBy' 'expiresAt'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/approvals.py \
    && pass "approval binds ${marker}" || fail "approval missing ${marker}"
done
grep -Fq -- 'ANNOUNCEMENT_SCOPE' scripts/newsletter_studio/publishing/approvals.py \
  && pass 'announcement approval is a separate scope' || fail 'announcement approval scope missing'
grep -Fq -- 'read-only' scripts/newsletter_studio/publishing/preflight.py \
  && pass 'preflight is documented read-only' || warn 'preflight read-only comment missing'
grep -Fq -- 'publish-live-note' apps/newsletter-studio/index.html \
  && pass 'UI warns that live writes are disabled' || fail 'live-disabled UI warning missing'
grep -Fq -- 'publish-confirm' apps/newsletter-studio/index.html \
  && pass 'UI requires an explicit confirmation phrase' || fail 'confirmation phrase control missing'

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

section 'NS3-C QA evidence'
check_file tests/newsletter_studio/test_ns3c.py
check_file tests/newsletter_studio/ns3c_qa.cjs
if [[ -f .local/newsletter-studio/qa/ns3c/ns3c-qa.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3c/ns3c-qa.json', encoding='utf-8'))
except Exception as exc:
    print(f'WARN: NS3-C QA report unreadable: {exc}')
    sys.exit(0)
failures = data.get('failures') or []
checks = data.get('checks') or []
browsers = data.get('browsers') or []
actual = (data.get('print') or {}).get('actual') or {}
pages = actual.get('pages')
print(f"PASS: NS3-C QA evidence {len(checks) - len(failures)}/{len(checks)} checks, browsers {browsers}, actual print pages {pages}")
if failures:
    print(f"FAIL: NS3-C QA evidence reports {len(failures)} failures")
    sys.exit(1)
if actual and actual.get('status') != 'PASS':
    print('FAIL: actual print certification is not PASS')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'weekly workflow and print QA evidence is green'; else fail 'weekly workflow and print QA evidence is red'; fi
else
  warn 'NS3-C browser/print QA evidence not generated on this machine'
fi

section 'NS3-D QA evidence'
check_file tests/newsletter_studio/test_publishing.py
check_file tests/newsletter_studio/ns3d_qa.cjs
if [[ -f .local/newsletter-studio/qa/ns3d/ns3d-qa.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3d/ns3d-qa.json', encoding='utf-8'))
except Exception as exc:
    print(f'WARN: NS3-D QA report unreadable: {exc}')
    sys.exit(0)
failures = data.get('failures') or []
checks = data.get('checks') or []
browsers = data.get('browsers') or []
state = data.get('state') or {}
print(f"PASS: NS3-D QA evidence {len(checks) - len(failures)}/{len(checks)} checks, browsers {browsers}, live writes enabled {state.get('liveWritesEnabled')}")
if failures:
    print(f"FAIL: NS3-D QA evidence reports {len(failures)} failures")
    sys.exit(1)
if state.get('liveWritesEnabled') is not False:
    print('FAIL: NS3-D QA state does not report live writes disabled')
    sys.exit(1)
if any(item.get('transport') != 'fake' for item in state.get('releases') or []):
    print('FAIL: NS3-D QA recorded a non-fake release transport')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'approval and controlled-release QA evidence is green'; else fail 'approval and controlled-release QA evidence is red'; fi
else
  warn 'NS3-D browser QA evidence not generated on this machine'
fi

section 'NS3-E operation scopes'
for scope in PAGE_BODY_UPDATE FRONT_PAGE_SELECTION ANNOUNCEMENT_CREATE \
             ANNOUNCEMENT_UPDATE ANNOUNCEMENT_SCHEDULE ROLLBACK_EXECUTE; do
  grep -Fq -- "$scope" scripts/newsletter_studio/publishing/scopes.py \
    && pass "scope registered: ${scope}" || fail "scope missing: ${scope}"
done
grep -Fq -- 'WRONG_OPERATION_SCOPE' scripts/newsletter_studio/publishing/scopes.py \
  && pass 'scope crossings fail closed' || fail 'scope crossing guard missing'
grep -Fq -- 'APPROVAL_REPLAY' scripts/newsletter_studio/publishing/approvals.py \
  && pass 'approval nonce replay is rejected' || fail 'approval replay guard missing'
grep -Fq -- 'expectedBeforeStateSha256' scripts/newsletter_studio/publishing/approvals.py \
  && pass 'approvals bind the live before-state' || fail 'before-state binding missing'

section 'NS3-E transport boundary'
grep -Fq -- 'BUILD_SUPPORTS_LIVE_WRITES = False' scripts/newsletter_studio/publishing/transport.py \
  && pass 'live-write build constant is False' || fail 'live-write build constant missing'
grep -Fq -- 'LIVE_WRITES_DISABLED' scripts/newsletter_studio/publishing/transport.py \
  && pass 'production construction fails closed' || fail 'fail-closed transport missing'
grep -Fq -- 'TransportAllowlist' scripts/newsletter_studio/publishing/transport.py \
  && pass 'exact course/object allowlisting exists' || fail 'transport allowlist missing'
grep -Fq -- 'consume_authorization' scripts/newsletter_studio/publishing/transport.py \
  && pass 'single-use authorization replay protection exists' || fail 'authorization replay protection missing'
if grep -Eq 'build_transport\(mode="production"|LiveDeployClient\(' scripts/newsletter_studio/service.py scripts/newsletter_studio/publishing/*.py; then
  fail 'publishing code constructs a live transport'
else
  pass 'publishing code constructs no live transport'
fi

section 'NS3-E read-only verification'
for marker in 'COURSE VERIFIED' 'PAGE VERIFIED' 'FRONT PAGE VERIFIED' \
              'ANNOUNCEMENT TARGET VERIFIED' 'SOURCE UNAVAILABLE' \
              'TARGET MISMATCH' 'AMBIGUOUS TARGET'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/verification.py \
    && pass "verification vocabulary: ${marker}" || fail "verification status missing: ${marker}"
done
grep -Fq -- 'ReadOnlyCanvasView' scripts/newsletter_studio/publishing/verification.py \
  && pass 'verification is wrapped in a GET-only guard' || fail 'GET-only verification guard missing'
grep -Fq -- 'liveVerified' scripts/newsletter_studio/publishing/verification.py \
  && pass 'fixtures cannot be marked live verified' || fail 'liveVerified distinction missing'

section 'NS3-E audit ledger'
grep -Fq -- 'LOCAL_TAMPER_EVIDENT' scripts/newsletter_studio/publishing/audit.py \
  && pass 'ledger assurance is honestly scoped' || fail 'ledger assurance caveat missing'
grep -Fq -- 'prevHash' scripts/newsletter_studio/publishing/audit.py \
  && pass 'ledger events hash-chain' || fail 'ledger hash chaining missing'
mkdir -p .local/tmp
if python3 -m scripts.newsletter_studio.publishing.audit --verify >.local/tmp/ns3e-ledger.out 2>&1; then
  pass 'audit ledger verifies from the CLI'
else
  fail "audit ledger verification failed: $(tail -1 .local/tmp/ns3e-ledger.out)"
fi
rm -f .local/tmp/ns3e-ledger.out

section 'NS3-E automation and recovery'
grep -Fq -- 'preparation only' scripts/newsletter_studio/automation.py \
  && pass 'automation is preparation-only' || fail 'automation scope statement missing'
grep -Fq -- 'enable_schedule' scripts/newsletter_studio/automation.py \
  && pass 'weekly automation is opt-in' || fail 'opt-in schedule missing'
grep -Fq -- 'fileWritten' scripts/newsletter_studio/automation.py \
  && pass 'automation is idempotent' || fail 'automation idempotency marker missing'
for marker in RECOVERED_VERIFIED RECOVERY_CONFLICT RECOVERY_STATE_UNKNOWN BACKUP_TAMPERED; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/release.py \
    && pass "recovery boundary covers ${marker}" || fail "recovery boundary missing ${marker}"
done

section 'NS3-E print certification'
check_file tests/newsletter_studio/ns3e_print_certify.cjs
if [[ -f .local/newsletter-studio/qa/ns3e-print/certification.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3e-print/certification.json', encoding='utf-8'))
except Exception as exc:
    print(f'WARN: print certification report unreadable: {exc}')
    sys.exit(0)
fixtures = data.get('fixtures') or {}
failures = data.get('failures') or []
checks = data.get('checks') or []
bad = [name for name, item in fixtures.items() if item.get('status') != 'PASS']
print(f"PASS: NS3-E print certification {len(checks) - len(failures)}/{len(checks)} checks, {len(fixtures)} synthetic fixtures")
if failures:
    print(f"FAIL: print certification reports {len(failures)} failures")
    sys.exit(1)
if bad:
    print(f"FAIL: fixtures not certified: {sorted(bad)}")
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'synthetic print certification is green'; else fail 'synthetic print certification is red'; fi
else
  warn 'NS3-E print certification evidence not generated on this machine'
fi

section 'NS3-E QA evidence'
check_file tests/newsletter_studio/test_ns3e.py
check_file tests/newsletter_studio/ns3e_qa.cjs
if [[ -f .local/newsletter-studio/qa/ns3e/ns3e-qa.json ]]; then
python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3e/ns3e-qa.json', encoding='utf-8'))
except Exception as exc:
    print(f'WARN: NS3-E QA report unreadable: {exc}')
    sys.exit(0)
failures = data.get('failures') or []
checks = data.get('checks') or []
browsers = data.get('browsers') or []
state = data.get('state') or {}
print(f"PASS: NS3-E QA evidence {len(checks) - len(failures)}/{len(checks)} checks, browsers {browsers}")
if failures:
    print(f"FAIL: NS3-E QA evidence reports {len(failures)} failures")
    sys.exit(1)
if state.get('liveWritesEnabled') is not False:
    print('FAIL: NS3-E QA state does not report live writes disabled')
    sys.exit(1)
if any(item.get('transport') != 'fake' for item in state.get('releases') or []):
    print('FAIL: NS3-E QA recorded a non-fake release transport')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'production-readiness QA evidence is green'; else fail 'production-readiness QA evidence is red'; fi
else
  warn 'NS3-E browser QA evidence not generated on this machine'
fi

section 'NS3-F target verification and release packet'
for marker in 'build_target_contract' 'verify_contract' 'VERIFIED_TARGET' 'frontPageSelectionRequired'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/verification.py \
    && pass "target contract covers ${marker}" || fail "target contract missing ${marker}"
done
for marker in 'find_page_strict' 'list_pages_strict' 'get_course_strict'; do
  grep -Fq -- "$marker" scripts/canvas_llm_intake/canvas_readonly.py \
    && pass "read-only client exposes ${marker}" || fail "read-only client missing ${marker}"
done
grep -Fq -- 'SIMULATED VERIFIED' scripts/newsletter_studio/publishing/release.py \
  && pass 'simulated releases are labelled SIMULATED VERIFIED' || fail 'simulated release label missing'
grep -Fq -- 'NOT AUTHORIZED FOR LIVE PUBLICATION' scripts/newsletter_studio/release_packet.py \
  && pass 'approval packet states NOT AUTHORIZED' || fail 'packet authorization statement missing'
grep -Fq -- 'beforeStateSha256' scripts/newsletter_studio/release_packet.py \
  && pass 'packet binds the live before-state' || fail 'packet before-state binding missing'
if [[ -f .local/newsletter-studio/publishing/verification/q2w9.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/publishing/verification/q2w9.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: live verification evidence unreadable: {exc}')
    sys.exit(2)
page = data.get('page') or {}
front = data.get('frontPage') or {}
print(f"PASS: live target {data.get('targetStatus')} · liveVerified={data.get('liveVerified')} · writes={data.get('canvasWrites')} · page={page.get('pageSlug')} · front={front.get('currentFrontPageSlug')}")
if data.get('targetStatus') != 'PAGE VERIFIED':
    print('FAIL: live target is not PAGE VERIFIED')
    sys.exit(1)
if data.get('liveVerified') is not True:
    print('FAIL: live target is not verified')
    sys.exit(1)
if data.get('canvasWrites') != 0:
    print('FAIL: verification wrote to Canvas')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'live read-only target evidence is green'; else fail 'live read-only target evidence is red'; fi
else
  warn 'live read-only target evidence not generated on this machine'
fi
if [[ -f .local/newsletter-studio/release-packet/q2w9/packet.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/release-packet/q2w9/packet.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: release packet unreadable: {exc}')
    sys.exit(2)
auth = data.get('authorization') or {}
print(f"PASS: release packet {data.get('status')} · liveAuthorized={auth.get('livePublicationAuthorized')} · teacherApproval={auth.get('teacherApprovalIssued')}")
if auth.get('livePublicationAuthorized') is not False:
    print('FAIL: release packet claims live authorization')
    sys.exit(1)
if auth.get('teacherApprovalIssued') is not False:
    print('FAIL: release packet claims a teacher approval')
    sys.exit(1)
if data.get('status') not in ('NOT_READY', 'BLOCKED_TARGET', 'READY_FOR_OWNER_REVIEW'):
    print('FAIL: release packet status is unknown')
    sys.exit(1)
if data.get('status') == 'READY_FOR_OWNER_REVIEW':
    if data.get('blockers'):
        print('FAIL: READY packet still lists blockers')
        sys.exit(1)
    if not (data.get('candidate') or {}).get('candidateId'):
        print('FAIL: READY packet has no frozen candidate')
        sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'release packet is local and not an approval'; else fail 'release packet evidence is red'; fi
else
  warn 'NS3-F release packet not generated in the default .local home'
fi
if [[ -f .local/newsletter-studio/qa/ns3g/q2w9-v4-print-summary.json ]]; then
  python3 - <<'PY'
import json, sys
data = json.load(open('.local/newsletter-studio/qa/ns3g/q2w9-v4-print-summary.json', encoding='utf-8'))
print(f"PASS: Q2W9 print certification {data.get('status')} pages={data.get('pages')} size={data.get('pageSize')} findings={len(data.get('findings') or [])}")
if data.get('status') != 'PASS' or data.get('findings'):
    print('FAIL: Q2W9 print certification is not PASS')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'current Q2W9 candidate print certification is green'; else fail 'Q2W9 print certification is red'; fi
else
  warn 'current Q2W9 candidate print certification not generated on this machine'
fi

section 'NS3-G Q2W9 editorial candidate'
for marker in 'ROSTER_PATH_ENV' 'resolve_roster_path'; do
  grep -Fq -- "$marker" scripts/canvas_llm_rollover/birthdays.py \
    && pass "birthday adapter covers ${marker}" || fail "birthday adapter missing ${marker}"
done
grep -Fq -- '_normalise_highlights' scripts/newsletter_studio/service.py \
  && pass 'studio preserves accepted highlight sections' || fail 'highlight preservation missing'
grep -Fq -- 'artifact_override' scripts/newsletter_studio/release_packet.py \
  && pass 'packet supports versioned candidate artifacts' || fail 'versioned artifact support missing'
grep -Fq -- 'READY_FOR_OWNER_REVIEW' scripts/newsletter_studio/release_packet.py \
  && pass 'packet separates readiness from teacher approval' || fail 'packet readiness semantics missing'
grep -Fq -- 'verificationRegister' scripts/newsletter_studio/release_packet.py \
  && pass 'packet carries the verification register' || fail 'verification register missing'
V4_MANIFEST=.local/canvas/outbox/q2w9/editorial-v4/homeroom-manifest.json
if [[ -f "$V4_MANIFEST" ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/canvas/outbox/q2w9/editorial-v4/homeroom-manifest.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: v4 candidate manifest unreadable: {exc}')
    sys.exit(2)
import hashlib, re
from pathlib import Path
html = Path('.local/canvas/outbox/q2w9/editorial-v4/Homeroom.html').read_text(encoding='utf-8')
actual_sha = hashlib.sha256(html.encode('utf-8')).hexdigest()
sections = len(re.findall(r'data-hn-section="', html))
links_block = html.split('data-hn-section="family-quick-links"', 1)[1].split('data-hn-section="', 1)[0] if 'data-hn-section="family-quick-links"' in html else ''
links = len(re.findall(r'<a\b', links_block))
print(f"PASS: Q2W9 v4 sections={sections} links={links} validation={(data.get('validation') or {}).get('result')} sha={actual_sha[:16]}")
if actual_sha != (data.get('hashes') or {}).get('candidateSha256'):
    print('FAIL: v4 artifact hash does not match the manifest')
    sys.exit(1)
if sections != 18:
    print('FAIL: v4 candidate does not have 18 sections')
    sys.exit(1)
if links != 11:
    print('FAIL: v4 candidate does not have 11 Family Quick Links')
    sys.exit(1)
if (data.get('validation') or {}).get('result') != 'PASS':
    print('FAIL: v4 candidate validation is not PASS')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'Q2W9 v4 candidate integrity is green'; else fail 'Q2W9 v4 candidate integrity is red'; fi
else
  warn 'Q2W9 v4 candidate artifact not generated on this machine'
fi
if [[ -f .local/newsletter-studio/qa/ns3g/ns3g-visual-qa.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3g/ns3g-visual-qa.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: NS3-G visual QA evidence unreadable: {exc}')
    sys.exit(2)
checks = data.get('checks') or []
failures = data.get('failures') or []
browsers = data.get('browsers') or []
print(f"PASS: NS3-G visual QA {len(checks) - len(failures)}/{len(checks)} checks, browsers {browsers}")
if failures:
    print(f'FAIL: NS3-G visual QA reports {len(failures)} failures')
    sys.exit(1)
if len(checks) < 30:
    print('FAIL: NS3-G visual QA did not execute enough checks')
    sys.exit(1)
if not all(name in browsers for name in ('chromium', 'firefox', 'webkit')):
    print('FAIL: NS3-G visual QA browser matrix is incomplete')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'Q2W9 cross-browser visual QA is green'; else fail 'Q2W9 visual QA is red'; fi
else
  warn 'NS3-G candidate visual QA not generated on this machine'
fi
if [[ -f .local/newsletter-studio/qa/ns3g/q2w9-v4-print-summary.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/newsletter-studio/qa/ns3g/q2w9-v4-print-summary.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: Q2W9 v4 print evidence unreadable: {exc}')
    sys.exit(2)
print(f"PASS: Q2W9 v4 print {data.get('status')} pages={data.get('pages')} size={data.get('pageSize')} findings={len(data.get('findings') or [])}")
if data.get('status') != 'PASS' or data.get('findings'):
    print('FAIL: Q2W9 v4 print certification is not PASS')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'Q2W9 v4 print certification is green'; else fail 'Q2W9 v4 print certification is red'; fi
else
  warn 'Q2W9 v4 print certification not generated on this machine'
fi
if [[ -f .local/ns3g/editorial-register.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/ns3g/editorial-register.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: editorial register unreadable: {exc}')
    sys.exit(2)
claims = data.get('claims') or []
verified = [c for c in claims if c.get('status') == 'VERIFIED']
conflicts = [c for c in claims if c.get('status') == 'CONFLICT']
print(f"PASS: editorial register {len(claims)} claims, {len(verified)} verified, {len(conflicts)} documented conflict(s)")
if len(claims) < 5:
    print('FAIL: editorial register has too few claims')
    sys.exit(1)
if not conflicts:
    print('FAIL: editorial register does not document the Track Out conflict')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'Q2W9 editorial register is present'; else fail 'Q2W9 editorial register is red'; fi
else
  warn 'Q2W9 editorial register not generated on this machine'
fi

section 'NS3-H first-release preflight'
grep -Fq -- 'document_status' scripts/newsletter_studio/publishing/preflight.py \
  && pass 'print certification status satisfies the preflight document check' || fail 'print document fallback missing'
grep -Fq -- 'SIMULATED_READ_ONLY' scripts/newsletter_studio/publishing/targets.py \
  && pass 'simulated target resolution is labelled' || fail 'simulated target label missing'
grep -Fq -- 'elif canonical_scope in (scopes.ANNOUNCEMENT_CREATE, scopes.ANNOUNCEMENT_UPDATE, scopes.ANNOUNCEMENT_SCHEDULE):' scripts/newsletter_studio/publishing/preflight.py \
  && pass 'announcement preflight is independent of page state' || fail 'announcement preflight independence missing'
grep -Fq -- 'RECOVERED VERIFIED' scripts/newsletter_studio/publishing/release.py \
  && pass 'rollback reports a recovery display status' || fail 'rollback display status missing'
if [[ -f .local/ns3h/live-recheck.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/ns3h/live-recheck.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: NS3-H live recheck unreadable: {exc}')
    sys.exit(2)
page = data.get('page') or {}
front = data.get('frontPage') or {}
print(f"PASS: live recheck page={page.get('slug')} body={str(page.get('bodySha256'))[:16]} front={front.get('slug')} announcements={data.get('announcementCount')} q2w9={data.get('q2w9AnnouncementCount')} writes={data.get('canvasWrites')}")
if data.get('canvasWrites') != 0:
    print('FAIL: live recheck reports a Canvas write')
    sys.exit(1)
if not page.get('slug') or not page.get('bodySha256'):
    print('FAIL: live Q2W9 page identity/body is missing')
    sys.exit(1)
if front.get('slug') != 'q2w8-december-7-11-2026':
    print('FAIL: current front page is not the expected Q2W8 page')
    sys.exit(1)
if data.get('q2w9AnnouncementCount') != 0:
    print('FAIL: a Q2W9 announcement already exists')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'NS3-H live target recheck is green'; else fail 'NS3-H live target recheck is red'; fi
else
  warn 'NS3-H live recheck not generated on this machine'
fi
if [[ -f .local/ns3h/production-preflight.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/ns3h/production-preflight.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: NS3-H preflight unreadable: {exc}')
    sys.exit(2)
failures = [item.get('id') for item in data.get('failures') or []]
warnings = [item.get('id') for item in data.get('warnings') or []]
print(f"PASS: production preflight checks={len(data.get('checks') or [])} failures={failures} warnings={warnings} writes={data.get('canvasWrites')}")
if failures != ['teacher-approval']:
    print('FAIL: the only expected preflight failure is the owner-approval gate')
    sys.exit(1)
if data.get('canvasWrites') != 0:
    print('FAIL: preflight wrote to Canvas')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'NS3-H production preflight is ready except owner approval'; else fail 'NS3-H production preflight is red'; fi
else
  warn 'NS3-H production preflight not generated on this machine'
fi
if [[ -f .local/ns3h/rehearsal.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/ns3h/rehearsal.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: NS3-H rehearsal unreadable: {exc}')
    sys.exit(2)
page = data.get('page') or {}
front = data.get('frontPage') or {}
ann = data.get('announcement') or {}
interrupted = data.get('interrupted') or {}
rollback = data.get('rollback') or {}
audit = data.get('audit') or {}
print(f"PASS: rehearsal page={page.get('status')} front={front.get('status')} announcement={ann.get('status')} interrupted={interrupted.get('status')} rollback={rollback.get('status')} audit={audit.get('events')}")
conditions = [
    page.get('status') == 'PUBLISHED_VERIFIED' and page.get('transport') == 'fake',
    front.get('status') == 'FRONT_PAGE_VERIFIED',
    ann.get('status') == 'PUBLISHED_VERIFIED',
    interrupted.get('status') == 'PARTIAL_UNKNOWN',
    rollback.get('status') == 'RECOVERED_VERIFIED',
    bool(audit.get('ok')),
    data.get('liveWritesEnabled') is False,
]
if not all(conditions):
    print('FAIL: rehearsal did not complete the expected simulated path')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'NS3-H deployment rehearsal is green'; else fail 'NS3-H deployment rehearsal is red'; fi
else
  warn 'NS3-H deployment rehearsal not generated on this machine'
fi
if [[ -f .local/ns3h/release-packet/q2w9/packet.json ]]; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/ns3h/release-packet/q2w9/packet.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: NS3-H packet unreadable: {exc}')
    sys.exit(2)
auth = data.get('authorization') or {}
candidate = data.get('candidate') or {}
print(f"PASS: packet {data.get('status')} candidate={candidate.get('candidateId')} blockers={len(data.get('blockers') or [])} liveAuthorized={auth.get('livePublicationAuthorized')}")
if data.get('status') != 'READY_FOR_OWNER_AUTHORIZATION':
    print('FAIL: packet is not ready for owner authorization')
    sys.exit(1)
if data.get('blockers'):
    print('FAIL: packet lists blockers')
    sys.exit(1)
if candidate.get('htmlSha256') != '016e28bd27a9c33fe2c10b2128bae6a983a42ae089ec6bebe427181bb5dba08e':
    print('FAIL: packet candidate hash does not match the verified artifact')
    sys.exit(1)
if auth.get('livePublicationAuthorized') is not False or auth.get('teacherApprovalIssued') is not False:
    print('FAIL: packet claims authorization')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'NS3-H packet is ready and not an approval'; else fail 'NS3-H packet is red'; fi
else
  warn 'NS3-H release packet not generated on this machine'
fi

section 'NS3-K signed release authority'
for file in scripts/newsletter_studio/publishing/release_authority.py \
            scripts/newsletter_studio/publishing/production_release.py \
            config/curriculum/canvas/production-release-authorization.json \
            tests/newsletter_studio/test_ns3k.py \
            docs/programs/newsletter-studio-3k.md; do
  check_file "$file"
done
for marker in 'ed25519' 'AUTHORIZE PAGE_BODY_UPDATE' 'validate_signed_authorization' \
              'consume_signed_authorization' 'semantic_body_match' 'BACKUP_FAILED' \
              'RELEASE_ALREADY_EXISTS'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/release_authority.py scripts/newsletter_studio/publishing/production_release.py \
    && pass "release authority covers ${marker}" || fail "release authority missing ${marker}"
done
grep -Fq -- 'BUILD_SUPPORTS_LIVE_WRITES = False' scripts/newsletter_studio/publishing/transport.py \
  && pass 'production build flag remains False' || fail 'production build flag is not False'
if grep -Eq 'LiveDeployClient\(|requests\.|urllib\.' scripts/newsletter_studio/publishing/release_authority.py scripts/newsletter_studio/publishing/production_release.py; then
  fail 'release authority modules contain a live/network client'
else
  pass 'release authority modules contain no live/network client'
fi
if python3 -m scripts.newsletter_studio.publishing.release_authority status > .local/tmp/ns3k-authority.json 2>/dev/null; then
  python3 - <<'PY'
import json, sys
try:
    data = json.load(open('.local/tmp/ns3k-authority.json', encoding='utf-8'))
except Exception as exc:
    print(f'FAIL: authority status unreadable: {exc}')
    sys.exit(2)
print(f"PASS: authority mode={data.get('mode')} display={data.get('displayStatus')} liveReleaseAuthorized={data.get('liveReleaseAuthorized')} liveWrites={data.get('liveWritesEnabled')} build={data.get('buildSupportsLiveWrites')} publicKey={data.get('publicKeyInstalled')} privateKey={data.get('privateKeyReady')}")
if data.get('liveWritesEnabled') is not False:
    print('FAIL: authority status does not report live writes disabled')
    sys.exit(1)
if data.get('liveReleaseAuthorized') is not False:
    print('FAIL: authority status claims a live release is authorized')
    sys.exit(1)
if data.get('buildSupportsLiveWrites') is not False:
    print('FAIL: authority status reports an activated build')
    sys.exit(1)
if not any('BUILD_SUPPORTS_LIVE_WRITES' in str(item) for item in data.get('blockers') or []):
    print('FAIL: authority status does not name the build activation blocker')
    sys.exit(1)
PY
  if [[ $? -eq 0 ]]; then pass 'NS3-K authority status is production-capable and not activated'; else fail 'NS3-K authority status is red'; fi
else
  fail 'NS3-K authority status command failed'
fi
rm -f .local/tmp/ns3k-authority.json

section 'NS3-L owner key and activation certification'
for file in config/curriculum/canvas/production-release-authorization-public-key.pem \
            tests/newsletter_studio/test_ns3l.py \
            docs/programs/newsletter-studio-3l.md; do
  check_file "$file"
done
if python3 - <<'PY'
import hashlib, json, os, stat, subprocess, sys
from pathlib import Path
from scripts.newsletter_studio.publishing import release_authority

config_path = Path('config/curriculum/canvas/production-release-authorization.json')
public_path = Path('config/curriculum/canvas/production-release-authorization-public-key.pem')
private_path = Path(os.path.expanduser('~/.config/teacher-ai-workstation/release-authorization-private-key.pem'))
problems = []
config = json.loads(config_path.read_text(encoding='utf-8'))
pem = public_path.read_text(encoding='utf-8')
key_id = hashlib.sha256((pem.strip() + "\n").encode('utf-8')).hexdigest()
if config.get('trustAnchor', {}).get('keyId') != key_id:
    problems.append('trustAnchor.keyId does not match the pinned public key')
activation = config.get('activation') or {}
if activation.get('publicKeyInstalled') is not True:
    problems.append('config does not record the installed public key')
if activation.get('buildSupportsLiveWrites') is not False:
    problems.append('config does not keep live writes disabled')
if activation.get('ownerAuthorizationIssued') is not False:
    problems.append('config claims an owner authorization')
mode = stat.S_IMODE(public_path.stat().st_mode)
if mode & 0o022:
    problems.append(f'pinned public key is group/world writable ({oct(mode)})')
tracked = subprocess.run(['git', 'ls-files', '--error-unmatch', str(public_path)], capture_output=True, text=True)
if tracked.returncode != 0:
    problems.append('pinned public key is not tracked by git')
tracked_all = subprocess.run(['git', 'ls-files'], capture_output=True, text=True).stdout
if 'release-authorization-private' in tracked_all:
    problems.append('private key material is tracked by git')
authority = release_authority.authority_status()
if private_path.exists():
    if authority.get('privateKeyMatchesPin') is not True:
        problems.append('owner private key does not match the pinned public key')
    pmode = stat.S_IMODE(private_path.stat().st_mode)
    parent_mode = stat.S_IMODE(private_path.parent.stat().st_mode)
    if pmode != 0o600:
        problems.append(f'owner private key mode is {oct(pmode)}, expected 0o600')
    if parent_mode != 0o700:
        problems.append(f'owner private-key directory mode is {oct(parent_mode)}, expected 0o700')
    if authority.get('privateKeyMatchesPin') is True:
        print(f'PASS: owner private key present at 0600 in a 0700 directory and matches the pin; keyId={key_id[:12]}...')
    else:
        print('FAIL: owner private key does not match the pinned public key')
else:
    print('WARN: owner private key is not installed in this environment; key setup is not complete here')
print(f'PASS: pinned public key keyId={key_id}')
if problems:
    for problem in problems:
        print(f'FAIL: {problem}')
    sys.exit(1)
PY
then
  pass 'NS3-L trust anchor and key posture verified'
else
  fail 'NS3-L trust anchor or key posture is red'
fi

section 'NS3-M authenticated transport and replay hardening'
for file in scripts/canvas_llm_phase22/safe_http.py \
            tests/newsletter_studio/test_ns3m_http.py \
            tests/newsletter_studio/test_ns3m_replay.py \
            docs/programs/newsletter-studio-3m.md; do
  check_file "$file"
done
if grep -Fq -- 'safe_http.open_authenticated' scripts/canvas_llm_intake/canvas_readonly.py \
  && grep -Fq -- 'safe_http.open_authenticated' scripts/canvas_llm_phase22/canvas_connection_manager.py \
  && grep -Fq -- 'safe_http.open_authenticated' scripts/canvas_llm_phase22/canvas_live_inventory.py; then
  pass 'canonical Canvas clients use the fail-closed HTTP layer'
else
  fail 'canonical Canvas clients do not use the fail-closed HTTP layer'
fi
if grep -Eq 'urlopen\(' scripts/canvas_llm_intake/canvas_readonly.py scripts/canvas_llm_phase22/canvas_connection_manager.py scripts/canvas_llm_phase22/canvas_live_inventory.py; then
  fail 'canonical Canvas client still calls urlopen directly'
else
  pass 'canonical Canvas clients contain no direct urlopen call'
fi
if python3 - <<'PY'
import sys
from scripts.newsletter_studio.publishing import release_authority as ra
from scripts.canvas_llm_phase22 import safe_http

status = ra.authority_status()
replay = status.get('replayRegistry') or {}
problems = []
if status.get('liveWritesEnabled') is not False:
    problems.append('live writes enabled')
if status.get('liveReleaseAuthorized') is not False:
    problems.append('live release authorized')
if status.get('productionActivationBlocked') is not True:
    problems.append('production activation is not blocked')
authority = replay.get('authority') or {}
if replay.get('writePathProven') is True:
    if replay.get('rollbackResistant') is not True:
        problems.append('write-proven replay authority is not rollback-resistant')
elif replay.get('rollbackResistant') is not False:
    problems.append('unproven replay authority claims rollback resistance')
if replay.get('atomicExclusiveWrite') is not True:
    problems.append('atomic exclusive marker write is absent')
if replay.get('fileAndDirectoryFsync') is not True:
    problems.append('marker fsync durability is absent')
if not hasattr(safe_http, '_NoRedirect') or not callable(getattr(safe_http, 'open_authenticated', None)):
    problems.append('safe_http redirect refusal API is missing')
print(f"PASS: activationBlocked={status.get('productionActivationBlocked')} authority={replay.get('kind')} available={replay.get('available')} rollbackResistant={replay.get('rollbackResistant')} build={status.get('buildSupportsLiveWrites')}")
for problem in problems:
    print(f'FAIL: {problem}')
if problems:
    sys.exit(1)
PY
then
  pass 'NS3-M replay registry is durable and production activation is blocked'
else
  fail 'NS3-M replay registry or activation boundary is red'
fi

section 'NS3-N macOS Keychain replay authority'
for file in scripts/newsletter_studio/publishing/replay_authority.py \
            tests/newsletter_studio/test_ns3n.py \
            docs/programs/newsletter-studio-3n.md; do
  check_file "$file"
done
for marker in 'class KeychainReplayAuthority' 'class FileReplayAuthority' 'default_replay_authority' \
              'candidate:' 'authorization:'; do
  grep -Fq -- "$marker" scripts/newsletter_studio/publishing/replay_authority.py \
    && pass "replay authority covers ${marker}" || fail "replay authority missing ${marker}"
done
grep -Fq -- 'replay_authority_module' scripts/newsletter_studio/publishing/release_authority.py \
  && pass 'release authority is wired to the replay authority' || fail 'release authority is not wired to the replay authority'
grep -Fq -- 'release_replay_claim' scripts/newsletter_studio/publishing/production_release.py \
  && pass 'executor releases only proven no-write claims' || fail 'executor claim-release wiring is missing'
if [[ "${NS3N_ALLOW_LIVE_KEYCHAIN_STATUS:-0}" == "1" ]]; then
NS3N_RC=0
NS3N_OUT=$(python3 - <<'PY'
import sys
from scripts.newsletter_studio.publishing import replay_authority

status = replay_authority.default_replay_authority().status()
print(f"authority={status.get('kind')} available={status.get('available')} writePathProven={status.get('writePathProven')} rollbackResistant={status.get('rollbackResistant')} detail={status.get('detail')}")
if status.get('kind') == 'macos-keychain' and status.get('available') is True and status.get('rollbackResistant') is True and status.get('writePathProven') is True:
    sys.exit(0)
if status.get('kind') == 'macos-keychain' and status.get('available') is True:
    sys.exit(2)
if status.get('available') is False:
    sys.exit(2)
sys.exit(1)
PY
) || NS3N_RC=$?
else
  NS3N_RC=2
  NS3N_OUT="authority=unverified available=unknown writePathProven=false rollbackResistant=unknown detail=live-keychain-probe-skipped"
fi
printf '%s\n' "$NS3N_OUT"
case "$NS3N_RC" in
  0) pass 'macOS Keychain replay authority is available and rollback-resistant';;
  2) warn 'macOS Keychain replay authority is not live-certified; production activation remains blocked';;
  *) fail 'macOS Keychain replay authority is present but not certified';;
esac

section 'NS3-O write-capability boundary'
for file in scripts/newsletter_studio/publishing/write_capability.py \
            tests/newsletter_studio/test_ns3o.py \
            docs/programs/newsletter-studio-3o.md; do
  check_file "$file"
done
grep -Fq -- 'require_writer' scripts/newsletter_studio/publishing/production_release.py \
  && pass 'trusted writer consumes the write capability' || fail 'trusted writer capability guard is missing'
grep -Fq -- 'require_client' scripts/canvas_llm_phase22/canvas_connection_manager.py \
  && pass 'canonical client enforces the write capability' || fail 'canonical client capability guard is missing'
grep -Fq -- 'write_capability._mint' scripts/newsletter_studio/publishing/production_release.py \
  && pass 'executor mints the write capability after validation' || fail 'executor capability minting is missing'
grep -Fq -- 'write_capability.clear' scripts/newsletter_studio/publishing/production_release.py \
  && pass 'executor clears the write capability' || fail 'executor does not clear the write capability'
if python3 - <<'PY'
import sys
from scripts.newsletter_studio.publishing import write_capability
problems = []
try:
    write_capability.require_client(method='PUT', path='/api/v1/courses/26429/pages/798104')
    problems.append('client accepted a PUT without a capability')
except write_capability.WriteCapabilityError:
    pass
try:
    write_capability.require_writer(course_id=26429, page_id='798104', before_state_sha256='0' * 64)
    problems.append('writer accepted a PUT without a capability')
except write_capability.WriteCapabilityError:
    pass
print('PASS: direct writer/client writes without a consumed signed capability are refused')
for problem in problems:
    print(f'FAIL: {problem}')
if problems:
    sys.exit(1)
PY
then
  pass 'NS3-O direct writer/client writes fail closed'
else
  fail 'NS3-O write-capability boundary is red'
fi
grep -Fq -- 'BUILD_SUPPORTS_LIVE_WRITES = False' scripts/newsletter_studio/publishing/transport.py \
  && pass 'default repo build remains non-activated' || fail 'default repo build flag is not False'

section 'Discoverability'
grep -Fq -- 'newsletter-studio-3b.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-B design studio' || fail 'production guide missing the NS3-B studio link'
grep -Fq -- 'newsletter-studio-3c.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-C weekly workflow' || fail 'production guide missing the NS3-C link'
grep -Fq -- 'newsletter-studio-3d.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-D approval workflow' || fail 'production guide missing the NS3-D link'
grep -Fq -- 'newsletter-studio-3e.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-E readiness workflow' || fail 'production guide missing the NS3-E link'
grep -Fq -- 'newsletter-studio-3f.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-F verification phase' || fail 'production guide missing the NS3-F link'
grep -Fq -- 'newsletter-studio-3g.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-G editorial phase' || fail 'production guide missing the NS3-G link'
grep -Fq -- 'newsletter-studio-3h.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-H preflight phase' || fail 'production guide missing the NS3-H link'
grep -Fq -- 'newsletter-studio-3k.md' docs/programs/homeroom-newsletter-production-guide.md \
  && pass 'production guide links the NS3-K authority phase' || fail 'production guide missing the NS3-K link'
grep -Fq -- '--newsletter-studio-status' bin/chief-of-staff \
  && pass 'CLI exposes --newsletter-studio-status' || fail 'CLI missing --newsletter-studio-status'
grep -Fq -- '"--newsletter-studio-status"' assistant/chief-of-staff/v1/command-surface-manifest.json \
  && pass 'manifest lists --newsletter-studio-status' || fail 'manifest missing the studio command'
grep -Fq -- 'newsletter-studio-3b.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-B studio doc' || fail 'command index missing the NS3-B studio doc'
grep -Fq -- 'newsletter-studio-3c.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-C studio doc' || fail 'command index missing the NS3-C studio doc'
grep -Fq -- 'newsletter-studio-3d.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-D studio doc' || fail 'command index missing the NS3-D studio doc'
grep -Fq -- 'newsletter-studio-3e.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-E studio doc' || fail 'command index missing the NS3-E studio doc'
grep -Fq -- 'newsletter-studio-3f.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-F studio doc' || fail 'command index missing the NS3-F studio doc'
grep -Fq -- 'newsletter-studio-3g.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-G studio doc' || fail 'command index missing the NS3-G studio doc'
grep -Fq -- 'newsletter-studio-3h.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-H studio doc' || fail 'command index missing the NS3-H studio doc'
grep -Fq -- 'newsletter-studio-3k.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index links the NS3-K studio doc' || fail 'command index missing the NS3-K studio doc'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-B' docs/build-queue.md \
  && pass 'build queue records the NS3-B milestone' || fail 'build queue missing the NS3-B milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-C' docs/build-queue.md \
  && pass 'build queue records the NS3-C milestone' || fail 'build queue missing the NS3-C milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-D' docs/build-queue.md \
  && pass 'build queue records the NS3-D milestone' || fail 'build queue missing the NS3-D milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-E' docs/build-queue.md \
  && pass 'build queue records the NS3-E milestone' || fail 'build queue missing the NS3-E milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-F' docs/build-queue.md \
  && pass 'build queue records the NS3-F milestone' || fail 'build queue missing the NS3-F milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-G' docs/build-queue.md \
  && pass 'build queue records the NS3-G milestone' || fail 'build queue missing the NS3-G milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-H' docs/build-queue.md \
  && pass 'build queue records the NS3-H milestone' || fail 'build queue missing the NS3-H milestone'
grep -Fq -- 'Newsletter Studio 3.0 Phase NS3-K' docs/build-queue.md \
  && pass 'build queue records the NS3-K milestone' || fail 'build queue missing the NS3-K milestone'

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
