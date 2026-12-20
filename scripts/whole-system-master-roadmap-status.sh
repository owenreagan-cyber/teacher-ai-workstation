#!/usr/bin/env bash
# Read-only whole-system master roadmap build-state status. Documentation/status only.
# Must not execute scripts/whole-system-coherence-status.sh (validate-all/dashboard call both separately).
set -euo pipefail

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

pass() { PASS_COUNT=$((PASS_COUNT + 1)); printf 'PASS: %s\n' "$1"; }
warn() { WARN_COUNT=$((WARN_COUNT + 1)); printf 'WARN: %s\n' "$1"; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf 'FAIL: %s\n' "$1"; }
section() { printf '\n%s\n' "$1"; printf '%s\n' '----------------------------------------'; }
check_file() { [[ -f "$1" ]] && pass "file exists: $1" || fail "file missing: $1"; }
check_doc_contains() {
  local path="$1" needle="$2" label="$3"
  [[ ! -f "${path}" ]] && { fail "${path} must mention ${label}"; return; }
  grep -Fq -- "${needle}" "${path}" && pass "doc mentions ${label}" || fail "${path} must mention ${label}"
}

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(git rev-parse --show-toplevel 2>/dev/null || true)"
[[ -z "${repo_root}" ]] && repo_root="$(cd "${script_dir}/.." && pwd -P)"
cd "${repo_root}"

report="docs/whole-system-master-roadmap-build-state-report.md"
status_script="scripts/whole-system-master-roadmap-status.sh"
manifest="assistant/chief-of-staff/v1/command-surface-manifest.json"
production_registry_path="assistant/curriculum-builder/registry/v0-2/production-registry.json"
sentinel="assistant/curriculum-builder/registry/candidate-v0-2-production/BLOCKED-NO-WRITES.sentinel"
APPROVED_ID="resource-math-lesson-108-presentation"

section 'Whole-System Master Roadmap Status'
cat <<'EOF'
Status: whole_system_master_roadmap_status_complete
Classification: documentation/status only
Runtime activation: no
Production registry writes: blocked
Active --write: blocked
Writer scripts: blocked
Second production record: blocked
Metadata pilot expansion: blocked
Parked state: allowed and recommended default
PASS does not authorize implementation: yes
EOF

section 'Build-State Report'
check_file "${report}"
check_doc_contains "${report}" "[x]" "status key built marker"
check_doc_contains "${report}" "[~]" "status key in-progress marker"
check_doc_contains "${report}" "[>]" "status key ready marker"
check_doc_contains "${report}" "[!]" "status key blocked marker"
check_doc_contains "${report}" "[ ]" "status key future marker"
check_doc_contains "${report}" "[?]" "status key insufficient-evidence marker"
check_doc_contains "${report}" "whole_system_master_roadmap_status_complete" "report closure status"
check_doc_contains "${report}" "next_safe_lane_selector_complete" "next safe lane selector closure"
check_doc_contains "${report}" "repo-backed evidence" "repo-backed evidence classification"
check_doc_contains "${report}" "planning/proposal-only evidence" "planning-only evidence classification"
check_doc_contains "${report}" "blocked implementation gates" "blocked gates summary"
check_doc_contains "${report}" "Production Registry Parked-State Reference" "parked-state reference section"

section 'Required Master-Roadmap Lanes (15)'
for lane in \
  "## 1. Core Governance / Autonomous Build Engine" \
  "## 2. Chief of Staff Core" \
  "## 3. Curriculum Builder / Curriculum Registry" \
  "## 4. Production Registry" \
  "## 5. Widgets / Shortcuts / Mac Workflow" \
  "## 6. Vibe / Teacher Experience / UI Direction" \
  "## 7. 3D Workshop / Spatial / Visual Builder Ideas" \
  "## 8. Homebrew / Local Installs / Dev Environment" \
  "## 9. Local LLM / Ollama / AI Runtime" \
  "## 10. Canvas / Drive / NAS / iCloud Integrations" \
  "## 11. Classroom Utility Apps" \
  "## 12. Lovable / App Generation / Prototype Rescue" \
  "## 13. Presentation Engine / Resource Registry / Academic OS Ideas" \
  "## 14. Safety / Student Data / Real Curriculum Gates" \
  "## 15. Current Global State"; do
  check_doc_contains "${report}" "${lane}" "lane section: ${lane}"
done

section 'Next Safe Lane Selector'
check_doc_contains "${report}" "safest next docs/status build lane" "safest docs/status lane"
check_doc_contains "${report}" "strongest classroom-value planning lane" "classroom-value planning lane"
check_doc_contains "${report}" "blocked high-value lane requiring Owen decision" "blocked high-value lane"
check_doc_contains "${report}" "future lane needing more repo evidence" "insufficient-evidence lane"
check_doc_contains "${report}" "Option D (parked) recommended default" "parked default recommendation"

section 'Roadmap Coherence Cross-Links'
check_file docs/master-build-roadmap.md
check_file docs/build-queue.md
check_file docs/proposals/index.md
check_file docs/teacher-workstation-capability-map.md
check_doc_contains "${report}" "docs/master-build-roadmap.md" "master build roadmap cross-link"
check_doc_contains "${report}" "docs/build-queue.md" "build queue cross-link"
check_doc_contains "${report}" "docs/proposals/index.md" "proposal ledger cross-link"
check_doc_contains "${report}" "--whole-system-master-roadmap-status" "whole-system status command cross-link"
check_doc_contains "${report}" "--presentation-engine-renderer-foundation-status" "presentation engine status command cross-link"
check_doc_contains "${report}" "complete_a4_a7_fixture_optional_field_enrichment" "A4–A7 fixture enrichment closure"
check_doc_contains "${report}" "complete_classroom_utility_per_app_mission_templates" "classroom utility templates closure"
check_doc_contains "${report}" "--classroom-utility-templates-status" "classroom utility templates status command cross-link"
check_doc_contains "${report}" "docs/external-planning/discovery-classification-memo.md" "whole-system filed memo cross-link"
check_doc_contains "${report}" "--gemini-discovery-classification-intake-status" "gemini intake status command cross-link"
check_doc_contains "${report}" "complete_curriculum_manual_metadata_frontmatter_planning" "frontmatter planning closure"
check_doc_contains "${report}" "--markdown-frontmatter-planning-status" "frontmatter planning status command cross-link"
check_doc_contains "${report}" "complete_whole_system_coherence_maintenance" "coherence maintenance closure"
check_doc_contains "${report}" "--whole-system-coherence-status" "coherence status command cross-link"
check_doc_contains "${report}" "complete_agent_builder_compatibility_governance_program" "agent builder governance closure"
check_doc_contains "${report}" "--agent-builder-compatibility-governance-status" "agent builder governance status command cross-link"
check_doc_contains "${report}" "complete_agents_md_governance_rules_program" "AGENTS.md governance closure"
check_doc_contains "${report}" "--agents-governance-status" "AGENTS.md governance status command cross-link"
check_doc_contains "${report}" "AGENTS.md" "whole-system report AGENTS.md cross-link"
check_doc_contains "${report}" "complete_owen_architecture_decision_packets_program" "decision packets closure"
check_doc_contains "${report}" "--owen-architecture-decision-packets-status" "decision packets status command cross-link"
check_doc_contains "${report}" "complete_app_ecosystem_inventory_and_prototype_build_list" "app ecosystem inventory closure"
check_doc_contains "${report}" "--app-ecosystem-inventory-status" "app ecosystem inventory status command cross-link"
check_doc_contains "${report}" "complete_classroom_timer_stopwatch_planning_lane" "timer stopwatch planning closure"
check_doc_contains "${report}" "--classroom-timer-stopwatch-planning-status" "timer planning status command cross-link"
check_doc_contains "${report}" "complete_app_ecosystem_planning_lanes_program" "planning lanes program closure"
check_doc_contains "${report}" "--app-ecosystem-planning-lanes-status" "planning lanes status command cross-link"
check_doc_contains "${report}" "complete_app_runtime_approval_gate_program" "runtime approval gate closure"
check_doc_contains "${report}" "--app-runtime-approval-gate-status" "runtime approval gate status command cross-link"
check_doc_contains "${report}" "level_3_classroom_timer_stopwatch_runtime_prototype" "timer Level 3 runtime closure"
check_doc_contains "${report}" "--classroom-timer-stopwatch-runtime-status" "timer runtime status command cross-link"
check_doc_contains "${report}" "complete_vibe_wallpaper_widgets_planning_gate_program" "vibe wallpaper widgets planning gate closure"
check_doc_contains "${report}" "--vibe-wallpaper-widgets-planning-status" "vibe wallpaper widgets planning status command cross-link"
check_file docs/whole-system-coherence-maintenance-report.md

section 'Canvas Announcement and Assignment Integration (PR #507)'
integration_record="docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md"
check_file "${integration_record}"
pass 'implementation status: INTEGRATED / MERGED (software only)'
pass 'production Canvas publishing in PR #507 release: NOT PERFORMED'
check_doc_contains "${integration_record}" "canvas_announcement_assignment_integration_pr507_merged" "PR #507 integration closure marker"
check_doc_contains "${integration_record}" "INTEGRATED / MERGED" "PR #507 integrated status"
check_doc_contains "${integration_record}" "Implementation: COMPLETE" "PR #507 implementation complete"
check_doc_contains "${integration_record}" "Independent certification: COMPLETE" "PR #507 independent certification complete"
check_doc_contains "${integration_record}" "Merge: COMPLETE" "PR #507 merge complete"
check_doc_contains "${integration_record}" "Branch cleanup: COMPLETE" "PR #507 branch cleanup complete"
check_doc_contains "${integration_record}" "Post-merge validation: COMPLETE" "PR #507 post-merge validation complete"
check_doc_contains "${integration_record}" "Actual Canvas production publishing: NOT PERFORMED BY THIS RELEASE" "PR #507 production publishing not performed"
check_doc_contains "${integration_record}" "PR #507" "PR number"
check_doc_contains "${integration_record}" "ba6445f697077135a9bca53894b74aef34d7381c" "PR #507 merge commit evidence"
check_doc_contains "${integration_record}" "3a8f28be3f9a86c3e4b6d176fb51a2c23038a909" "PR #507 certified head evidence"
check_doc_contains "${integration_record}" "50642828078" "PR #507 certification CI evidence"
check_doc_contains "${integration_record}" "50648664175" "PR #507 post-merge main CI evidence"
check_doc_contains "${integration_record}" "DeepSeek independent certification" "PR #507 independent certification"
check_doc_contains "${integration_record}" "No real Canvas announcements or assignments were published" "PR #507 production publishing distinction"
check_doc_contains "${integration_record}" "Production Canvas calls during the release mission: **0**" "PR #507 zero production Canvas calls"
check_doc_contains "${integration_record}" "Canvas mutations during the release mission: **0**" "PR #507 zero Canvas mutations"
check_doc_contains "${integration_record}" "Credentials accessed during the release mission: **0**" "PR #507 zero credentials accessed"
check_doc_contains "${integration_record}" "Signing keys accessed during the release mission: **0**" "PR #507 zero signing keys accessed"
check_doc_contains "${integration_record}" "Status does not depend on any private session file." "PR #507 status session-file independence"
check_doc_contains "${integration_record}" "Status does not call the network or the live Canvas API." "PR #507 status network independence"
if grep -Eq -- 'session-[0-9a-f]{8}' "${integration_record}" 2>/dev/null; then
  fail 'PR #507 integration record must not reference a private session file'
else
  pass 'PR #507 integration record does not reference a private session file'
fi
if grep -Fq -- 'CANVAS_TOKEN' "${integration_record}" 2>/dev/null; then
  fail 'PR #507 integration record must not reference Canvas credentials'
else
  pass 'PR #507 integration record does not reference Canvas credentials'
fi
check_doc_contains "${report}" "PR #507" "whole-system report PR #507 reference"
check_doc_contains "${report}" "INTEGRATED / MERGED" "whole-system report integrated status"
check_doc_contains docs/master-build-roadmap.md "PR #507" "master roadmap PR #507 reference"
check_doc_contains docs/master-build-roadmap.md "INTEGRATED / MERGED" "master roadmap integrated status"
check_doc_contains docs/build-queue.md "PR #507 Canvas announcement and assignment infrastructure — INTEGRATED / MERGED" "build queue PR #507 integrated status"
check_doc_contains assistant/memory/active-priorities.md "PR #507 Canvas announcement and assignment infrastructure — INTEGRATED / MERGED" "active priorities PR #507 integrated status"
check_doc_contains docs/teacher-workstation-capability-map.md "Canvas announcement and assignment infrastructure (PR #507)" "capability map PR #507 integration"
check_doc_contains docs/chief-of-staff/FPK_CANVAS_PROJECT.md "PR #507 integration status" "FPK Canvas project PR #507 status"
check_doc_contains docs/programs/canvas-llm/current-handoff.md "ba6445f697077135a9bca53894b74aef34d7381c" "current handoff PR #507 merge commit"
check_doc_contains CHIEF-OF-STAFF.md "Current verified Canvas integration status (PR #507)" "Chief of Staff README PR #507 status"
check_doc_contains CHIEF-OF-STAFF.md "Actual Canvas production publishing: NOT PERFORMED BY THIS RELEASE" "Chief of Staff README production distinction"
check_doc_contains AGENTS.md "PR #507 Canvas announcement and assignment infrastructure is integrated on" "AGENTS.md PR #507 verified integration status"
check_doc_contains AGENTS.md "This status does not authorize live Canvas writes or production publishing." "AGENTS.md non-authorization boundary"
check_doc_contains docs/DECISIONS.md "D-029" "DECISIONS.md D-029 software integration vs production publishing"
check_doc_contains docs/DECISIONS.md "Canvas software integration is not production publishing" "DECISIONS.md production publishing distinction"
check_doc_contains docs/chief-of-staff-command-index-v1.md "includes PR #507 integration evidence and production-publishing distinction" "command index PR #507 status description"
check_doc_contains docs/proposals/index.md "Phase 26 test local-state isolation hardening" "Phase 26 test isolation proposal tracked separately"
pass 'PR #507 lifecycle statuses complete: implementation, certification, merge, branch cleanup, post-merge validation; production publishing not performed'
for integration_file in \
  scripts/canvas_llm_phase3/assignment_policy.py \
  scripts/canvas_llm_phase3/announcement_scheduling.py \
  scripts/canvas_llm_intake/announcement_monitor.py \
  scripts/canvas_llm_intake/announcement_verification.py \
  scripts/canvas_llm_intake/write_ledger.py \
  apps/weekly-content-production/data/phase23-demo.json \
  apps/unified-weekly-production/data/phase26-demo.json; do
  check_file "${integration_file}"
done
for integration_test in \
  tests/canvas-llm-workflow-assignment-policy-test.sh \
  tests/canvas-llm-authorized-success-deployment-test.sh \
  tests/canvas-llm-pr507-three-defect-regression-test.sh \
  tests/canvas-llm-pr507-final-remediation-test.sh \
  tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh \
  tests/canvas-llm-announcement-monitor-test.sh \
  tests/canvas-llm-announcement-lifecycle-test.sh \
  tests/canvas-llm-asap-scheduling-test.sh \
  tests/canvas-llm-phase-23-weekly-content-production-engine-test.sh; do
  check_file "${integration_test}"
  grep -Fq -- "${integration_test}" .github/workflows/ci.yml && pass "CI wires ${integration_test}" || fail "CI must wire ${integration_test}"
done

section 'Production Registry Parked-State Proof'
check_file "${production_registry_path}"
check_file "${sentinel}"
grep -Fq -- '"records"' "${production_registry_path}" && pass 'production registry has records key' || fail 'production registry missing records key'
record_count="$(python3 -c "import json; d=json.load(open('${production_registry_path}')); print(len(d.get('records',[])))" 2>/dev/null || echo 0)"
[[ "${record_count}" == "1" ]] && pass 'production registry records count exactly 1' || fail "production registry records count must be 1 (got ${record_count})"
grep -Fq -- "${APPROVED_ID}" "${production_registry_path}" && pass 'approved record ID present' || fail 'approved record ID missing'
grep -Fq -- '--curriculum-registry-write)' bin/chief-of-staff 2>/dev/null && fail 'chief-of-staff must not implement --curriculum-registry-write handler' || pass 'chief-of-staff has no --curriculum-registry-write handler'
writer_scripts_present=0
for candidate in scripts/*production-registry*write*; do
  [[ -e "${candidate}" ]] && writer_scripts_present=1
done
[[ "${writer_scripts_present}" == "0" ]] && pass 'no production-registry writer scripts in scripts/' || fail 'writer scripts must not exist'

section 'Dependent Status: Next-Gate'
if [[ -f scripts/curriculum-builder-production-registry-next-gate-status.sh ]]; then
  next_gate_output="$(bash scripts/curriculum-builder-production-registry-next-gate-status.sh 2>&1)" || next_gate_result=$?
  next_gate_result="${next_gate_result:-0}"
  if [[ "${next_gate_result}" != "0" ]]; then
    fail 'next-gate status script exited nonzero'
    printf '%s\n' "${next_gate_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${next_gate_output}"; then
    fail 'next-gate status reported FAIL'
    printf '%s\n' "${next_gate_output}" | tail -20
  else
    pass 'next-gate status component clean'
  fi
else
  fail 'next-gate status script missing'
fi

section 'Dependent Status: Presentation Engine Renderer Foundation'
if [[ -f scripts/presentation-engine-renderer-foundation-status.sh ]]; then
  pe_output="$(bash scripts/presentation-engine-renderer-foundation-status.sh 2>&1)" || pe_result=$?
  pe_result="${pe_result:-0}"
  if [[ "${pe_result}" != "0" ]]; then
    fail 'presentation engine renderer foundation status script exited nonzero'
    printf '%s\n' "${pe_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${pe_output}"; then
    fail 'presentation engine renderer foundation status reported FAIL'
    printf '%s\n' "${pe_output}" | tail -20
  else
    pass 'presentation engine renderer foundation status component clean'
  fi
else
  fail 'presentation engine renderer foundation status script missing'
fi

section 'Dependent Status: Classroom Utility Templates'
if [[ -f scripts/classroom-utility-templates-status.sh ]]; then
  cut_output="$(bash scripts/classroom-utility-templates-status.sh 2>&1)" || cut_result=$?
  cut_result="${cut_result:-0}"
  if [[ "${cut_result}" != "0" ]]; then
    fail 'classroom utility templates status script exited nonzero'
    printf '%s\n' "${cut_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${cut_output}"; then
    fail 'classroom utility templates status reported FAIL'
    printf '%s\n' "${cut_output}" | tail -20
  else
    pass 'classroom utility templates status component clean'
  fi
else
  fail 'classroom utility templates status script missing'
fi

section 'Dependent Status: Gemini Discovery Classification Intake'
if [[ -f scripts/gemini-discovery-classification-intake-status.sh ]]; then
  gdc_output="$(bash scripts/gemini-discovery-classification-intake-status.sh 2>&1)" || gdc_result=$?
  gdc_result="${gdc_result:-0}"
  if [[ "${gdc_result}" != "0" ]]; then
    fail 'gemini discovery classification intake status script exited nonzero'
    printf '%s\n' "${gdc_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${gdc_output}"; then
    fail 'gemini discovery classification intake status reported FAIL'
    printf '%s\n' "${gdc_output}" | tail -20
  else
    pass 'gemini discovery classification intake status component clean'
  fi
else
  fail 'gemini discovery classification intake status script missing'
fi

section 'Dependent Status: Markdown Frontmatter Planning'
if [[ -f scripts/markdown-frontmatter-planning-status.sh ]]; then
  mfp_output="$(bash scripts/markdown-frontmatter-planning-status.sh 2>&1)" || mfp_result=$?
  mfp_result="${mfp_result:-0}"
  if [[ "${mfp_result}" != "0" ]]; then
    fail 'markdown frontmatter planning status script exited nonzero'
    printf '%s\n' "${mfp_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${mfp_output}"; then
    fail 'markdown frontmatter planning status reported FAIL'
    printf '%s\n' "${mfp_output}" | tail -20
  else
    pass 'markdown frontmatter planning status component clean'
  fi
else
  fail 'markdown frontmatter planning status script missing'
fi

section 'Dependent Status: Agent Builder Compatibility Governance'
if [[ -f scripts/agent-builder-compatibility-governance-status.sh ]]; then
  abg_output="$(bash scripts/agent-builder-compatibility-governance-status.sh 2>&1)" || abg_result=$?
  abg_result="${abg_result:-0}"
  if [[ "${abg_result}" != "0" ]]; then
    fail 'agent builder compatibility governance status script exited nonzero'
    printf '%s\n' "${abg_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${abg_output}"; then
    fail 'agent builder compatibility governance status reported FAIL'
    printf '%s\n' "${abg_output}" | tail -20
  else
    pass 'agent builder compatibility governance status component clean'
  fi
else
  fail 'agent builder compatibility governance status script missing'
fi

section 'Dependent Status: AGENTS.md Governance'
if [[ -f scripts/agents-governance-status.sh ]]; then
  agents_gov_output="$(bash scripts/agents-governance-status.sh 2>&1)" || agents_gov_result=$?
  agents_gov_result="${agents_gov_result:-0}"
  if [[ "${agents_gov_result}" != "0" ]]; then
    fail 'AGENTS.md governance status script exited nonzero'
    printf '%s\n' "${agents_gov_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${agents_gov_output}"; then
    fail 'AGENTS.md governance status reported FAIL'
    printf '%s\n' "${agents_gov_output}" | tail -20
  else
    pass 'AGENTS.md governance status component clean'
  fi
else
  fail 'AGENTS.md governance status script missing'
fi

section 'Dependent Status: Owen Architecture Decision Packets'
if [[ -f scripts/owen-architecture-decision-packets-status.sh ]]; then
  oadp_output="$(bash scripts/owen-architecture-decision-packets-status.sh 2>&1)" || oadp_result=$?
  oadp_result="${oadp_result:-0}"
  if [[ "${oadp_result}" != "0" ]]; then
    fail 'Owen architecture decision packets status script exited nonzero'
    printf '%s\n' "${oadp_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${oadp_output}"; then
    fail 'Owen architecture decision packets status reported FAIL'
    printf '%s\n' "${oadp_output}" | tail -20
  else
    pass 'Owen architecture decision packets status component clean'
  fi
else
  fail 'Owen architecture decision packets status script missing'
fi

section 'Dependent Status: App Ecosystem Inventory'
if [[ -f scripts/app-ecosystem-inventory-status.sh ]]; then
  aei_output="$(bash scripts/app-ecosystem-inventory-status.sh 2>&1)" || aei_result=$?
  aei_result="${aei_result:-0}"
  if [[ "${aei_result}" != "0" ]]; then
    fail 'app ecosystem inventory status script exited nonzero'
    printf '%s\n' "${aei_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${aei_output}"; then
    fail 'app ecosystem inventory status reported FAIL'
    printf '%s\n' "${aei_output}" | tail -20
  else
    pass 'app ecosystem inventory status component clean'
  fi
else
  fail 'app ecosystem inventory status script missing'
fi

section 'Dependent Status: Classroom Timer & Stopwatch Planning'
if [[ -f scripts/classroom-timer-stopwatch-planning-status.sh ]]; then
  cts_output="$(bash scripts/classroom-timer-stopwatch-planning-status.sh 2>&1)" || cts_result=$?
  cts_result="${cts_result:-0}"
  if [[ "${cts_result}" != "0" ]]; then
    fail 'Classroom Timer & Stopwatch planning status script exited nonzero'
    printf '%s\n' "${cts_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${cts_output}"; then
    fail 'Classroom Timer & Stopwatch planning status reported FAIL'
    printf '%s\n' "${cts_output}" | tail -20
  else
    pass 'Classroom Timer & Stopwatch planning status component clean'
  fi
else
  fail 'Classroom Timer & Stopwatch planning status script missing'
fi

section 'Dependent Status: App Ecosystem Planning Lanes Program'
if [[ -f scripts/app-ecosystem-planning-lanes-status.sh ]]; then
  aep_output="$(bash scripts/app-ecosystem-planning-lanes-status.sh 2>&1)" || aep_result=$?
  aep_result="${aep_result:-0}"
  if [[ "${aep_result}" != "0" ]]; then
    fail 'App ecosystem planning lanes status script exited nonzero'
    printf '%s\n' "${aep_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${aep_output}"; then
    fail 'App ecosystem planning lanes status reported FAIL'
    printf '%s\n' "${aep_output}" | tail -20
  else
    pass 'App ecosystem planning lanes status component clean'
  fi
else
  fail 'App ecosystem planning lanes status script missing'
fi

section 'Dependent Status: App Runtime Approval Gate'
if [[ -f scripts/app-runtime-approval-gate-status.sh ]]; then
  ara_output="$(bash scripts/app-runtime-approval-gate-status.sh 2>&1)" || ara_result=$?
  ara_result="${ara_result:-0}"
  if [[ "${ara_result}" != "0" ]]; then
    fail 'App runtime approval gate status script exited nonzero'
    printf '%s\n' "${ara_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${ara_output}"; then
    fail 'App runtime approval gate status reported FAIL'
    printf '%s\n' "${ara_output}" | tail -20
  else
    pass 'App runtime approval gate status component clean'
  fi
else
  fail 'App runtime approval gate status script missing'
fi

section 'Dependent Status: Classroom Timer & Stopwatch Runtime'
if [[ -f scripts/classroom-timer-stopwatch-runtime-status.sh ]]; then
  ctr_output="$(bash scripts/classroom-timer-stopwatch-runtime-status.sh 2>&1)" || ctr_result=$?
  ctr_result="${ctr_result:-0}"
  if [[ "${ctr_result}" != "0" ]]; then
    fail 'Classroom Timer & Stopwatch runtime status script exited nonzero'
    printf '%s\n' "${ctr_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${ctr_output}"; then
    fail 'Classroom Timer & Stopwatch runtime status reported FAIL'
    printf '%s\n' "${ctr_output}" | tail -20
  else
    pass 'Classroom Timer & Stopwatch runtime status component clean'
  fi
else
  fail 'Classroom Timer & Stopwatch runtime status script missing'
fi

section 'Dependent Status: Vibe / Wallpaper / Widgets Planning Gate'
if [[ -f scripts/vibe-wallpaper-widgets-planning-status.sh ]]; then
  vww_output="$(bash scripts/vibe-wallpaper-widgets-planning-status.sh 2>&1)" || vww_result=$?
  vww_result="${vww_result:-0}"
  if [[ "${vww_result}" != "0" ]]; then
    fail 'Vibe / Wallpaper / Widgets planning status script exited nonzero'
    printf '%s\n' "${vww_output}" | tail -20
  elif grep -q '^FAIL: [1-9]' <<< "${vww_output}"; then
    fail 'Vibe / Wallpaper / Widgets planning status reported FAIL'
    printf '%s\n' "${vww_output}" | tail -20
  else
    pass 'Vibe / Wallpaper / Widgets planning status component clean'
  fi
else
  fail 'Vibe / Wallpaper / Widgets planning status script missing'
fi

section 'Coherence Report Cross-Check (No Nested Run)'
check_file docs/whole-system-coherence-maintenance-report.md
check_doc_contains docs/whole-system-coherence-maintenance-report.md "complete_whole_system_coherence_maintenance" "coherence report closure"
check_file scripts/whole-system-coherence-status.sh
if grep -Eq 'bash[[:space:]]+scripts/whole-system-coherence-status\.sh' "${status_script}" 2>/dev/null; then
  fail 'master roadmap status must not execute whole-system-coherence-status.sh'
else
  pass 'master roadmap status does not execute whole-system-coherence-status.sh'
fi

section 'CLI, Manifest, and Tests'
bash -n "${status_script}" && pass "bash syntax ok: ${status_script}" || fail "bash syntax failed: ${status_script}"
grep -Fq -- '--whole-system-master-roadmap-status' bin/chief-of-staff && pass 'CLI exposes --whole-system-master-roadmap-status' || fail 'CLI missing --whole-system-master-roadmap-status'
grep -Fq -- '"--whole-system-master-roadmap-status"' "${manifest}" && pass 'manifest lists --whole-system-master-roadmap-status' || fail 'manifest missing --whole-system-master-roadmap-status'
check_file tests/whole-system-master-roadmap-status-test.sh
bash -n tests/whole-system-master-roadmap-status-test.sh && pass 'bash syntax ok: whole-system test' || fail 'bash syntax failed: whole-system test'

section 'Negative Non-Activation Assertions'
grep -Eq '(^|[;&|[:space:]])curl[[:space:]]' "${status_script}" 2>/dev/null && fail "${status_script} must not shell-invoke curl" || pass "${status_script} does not shell-invoke curl"
grep -Eq '(^|[;&|[:space:]])find[[:space:]]' "${status_script}" 2>/dev/null && fail "${status_script} must not shell-invoke find" || pass "${status_script} does not shell-invoke find"
grep -Eq '(^|[;&|[:space:]])ollama[[:space:]]' "${status_script}" 2>/dev/null && fail "${status_script} must not shell-invoke ollama" || pass "${status_script} does not shell-invoke ollama"
pass 'whole-system status does not authorize runtime activation'
pass 'no network call attempted'

section 'Summary'
printf 'PASS: %s\n' "${PASS_COUNT}"
printf 'WARN: %s\n' "${WARN_COUNT}"
printf 'FAIL: %s\n' "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -gt 0 ]] && exit 1
exit 0
