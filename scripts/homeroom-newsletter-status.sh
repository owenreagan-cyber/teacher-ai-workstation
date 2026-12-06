#!/usr/bin/env bash
# Homeroom Newsletter Standard v2.0 status — static, repo-local, read-only.
# Verifies that the standard, registries, and executable guards are present.
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

pass() { PASS_COUNT=$((PASS_COUNT + 1)); printf 'PASS: %s\n' "$1"; }
warn() { WARN_COUNT=$((WARN_COUNT + 1)); printf 'WARN: %s\n' "$1"; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf 'FAIL: %s\n' "$1"; }

section() { printf '\n== %s ==\n' "$1"; }

STANDARD='docs/programs/homeroom-newsletter-standard-v2.md'
REGISTRY='config/curriculum/canvas/homeroom-section-registry-2026-2027.json'
THEMES='config/curriculum/canvas/themes/homeroom-theme-registry-2026-2027.json'
LAYOUTS='config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json'
PERMANENT='config/curriculum/canvas/homeroom-permanent-content-2026-2027.json'
GUIDE='docs/programs/homeroom-newsletter-production-guide.md'

check_file() {
  if [[ -f "$1" ]]; then pass "exists: $1"; else fail "missing: $1"; fi
}

section 'Standard document'
check_file "${STANDARD}"
for marker in 'A. Purpose' 'B. Content preservation' 'C. Class identity' \
              'D. Communication structure' 'E. Theming' 'F. Premium visual design' \
              'G. Content accuracy' 'H. Family links' 'I. Release QA' 'J. Publication rules'; do
  grep -Fq -- "${marker}" "${STANDARD}" && pass "standard covers: ${marker}" \
    || fail "standard missing section: ${marker}"
done

section 'Registries'
check_file "${REGISTRY}"
check_file "${THEMES}"
check_file "${LAYOUTS}"
check_file "${PERMANENT}"

python3 - "${REGISTRY}" "${THEMES}" "${LAYOUTS}" <<'PY'
import json, sys
registry_path, theme_path, layout_path = sys.argv[1], sys.argv[2], sys.argv[3]
failures = []
try:
    registry = json.load(open(registry_path, encoding="utf-8"))
    themes = json.load(open(theme_path, encoding="utf-8"))
    layouts = json.load(open(layout_path, encoding="utf-8"))
except Exception as exc:  # noqa: BLE001
    print(f"FAIL: registry unreadable: {exc}")
    sys.exit(1)

sections = registry.get("sections") or []
taxonomy = set(registry.get("classificationTaxonomy") or {})
expected = {"PERMANENT", "RECURRING", "TIME_SENSITIVE", "OPTIONAL_SEASONAL"}
if len(sections) != 18:
    failures.append(f"section count is {len(sections)}, expected 18")
if taxonomy != expected:
    failures.append(f"classification taxonomy is {sorted(taxonomy)}")
unclassified = [s.get("id") for s in sections if s.get("classification") not in expected]
if unclassified:
    failures.append(f"unclassified sections: {unclassified}")
required = [s for s in sections if s.get("requirement") == "required"]
if len(required) < 14:
    failures.append(f"only {len(required)} required sections")
theme_ids = set((themes.get("themes") or {}).keys())
for theme in ("christmas-evergreen", "winter-wonderland", "classic-school"):
    if theme not in theme_ids:
        failures.append(f"missing theme: {theme}")
layout_ids = set((layouts.get("layouts") or {}).keys())
expected_layouts = {"classic-editorial", "festive-magazine", "modern-classroom", "elegant-minimal"}
if layout_ids != expected_layouts:
    failures.append(f"layout presets are {sorted(layout_ids)}")
for layout_id, record in (layouts.get("layouts") or {}).items():
    for key in ("typography", "headingScale", "density", "background", "sectionAccent", "border", "divider", "ornament"):
        if key not in (record.get("design") or {}):
            failures.append(f"{layout_id} missing design.{key}")
for failure in failures:
    print(f"FAIL: {failure}")
if failures:
    sys.exit(1)
print(f"PASS: 18 sections, {len(required)} required, 4 classifications")
print(f"PASS: {len(theme_ids)} themes including christmas-evergreen and winter-wonderland")
print(f"PASS: {len(layout_ids)} presentation-only layout presets")
PY
if [[ $? -eq 0 ]]; then pass 'registries satisfy the standard'; else fail 'registries violate the standard'; fi

section 'Executable guards'
for tool in scripts/homeroom_newsletter/validate.py \
            scripts/homeroom_newsletter/content_integrity.py \
            scripts/homeroom_newsletter/print_qa.py \
            scripts/homeroom_newsletter/canvas_normalize.py \
            scripts/homeroom_newsletter/release.py \
            scripts/homeroom_newsletter/visual_qa_matrix.cjs \
            scripts/newsletter_studio/themes.py \
            scripts/newsletter_studio/integrity.py \
            scripts/newsletter_studio/calendar.py \
            scripts/newsletter_studio/events.py \
            scripts/newsletter_studio/prepare.py \
            scripts/newsletter_studio/print_edition.py; do
  check_file "${tool}"
done
check_file tests/homeroom-newsletter-premium-test.sh
grep -Fq -- 'test_adversarial_subject_exclusion' tests/homeroom-newsletter-premium-test.py \
  && pass 'premium suite carries adversarial subject exclusion' \
  || fail 'premium suite missing adversarial subject exclusion'
grep -Fq -- 'test_announcement_duplicate_guard' tests/homeroom-newsletter-premium-test.py \
  && pass 'premium suite carries announcement duplicate guard' \
  || fail 'premium suite missing announcement duplicate guard'

section 'Discoverability'
grep -Fq -- 'homeroom-newsletter-standard-v2.md' "${GUIDE}" \
  && pass 'production guide links the standard' || fail 'production guide does not link the standard'
grep -Fq -- 'newsletter-studio-3b.md' "${GUIDE}" \
  && pass 'production guide links the NS3-B design studio' || fail 'production guide does not link NS3-B'
grep -Fq -- 'newsletter-studio-3c.md' "${GUIDE}" \
  && pass 'production guide links the NS3-C weekly workflow' || fail 'production guide does not link NS3-C'
grep -Fq -- '--homeroom-newsletter-status' bin/chief-of-staff \
  && pass 'CLI exposes --homeroom-newsletter-status' || fail 'CLI missing --homeroom-newsletter-status'
grep -Fq -- '"--homeroom-newsletter-status"' assistant/chief-of-staff/v1/command-surface-manifest.json \
  && pass 'manifest lists --homeroom-newsletter-status' || fail 'manifest missing --homeroom-newsletter-status'
grep -Fq -- 'homeroom-newsletter-standard-v2.md' docs/chief-of-staff-command-index-v1.md \
  && pass 'command index references the standard' || fail 'command index does not reference the standard'

section 'Privacy'
if grep -REq '"[A-Z][a-z]+" *: *[0-9]{1,2}, *"month"|[Bb]irthday.*"[A-Z][a-z]+ [A-Z]' \
     "${PERMANENT}" "${REGISTRY}" 2>/dev/null; then
  fail 'tracked registries appear to contain inline student data'
else
  pass 'tracked registries contain no inline student data'
fi

section 'Summary'
printf 'PASS: %s\n' "${PASS_COUNT}"
printf 'WARN: %s\n' "${WARN_COUNT}"
printf 'FAIL: %s\n' "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -gt 0 ]] && exit 1
exit 0
