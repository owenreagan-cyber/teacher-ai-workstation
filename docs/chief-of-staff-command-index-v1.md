# Chief of Staff Command Index v1

Last updated: 2026-07-11

```text
Status: documentation/status only
Index status: active_v1
Read-only: yes — commands report PASS/WARN/FAIL; they do not activate runtime work
Manifest: assistant/chief-of-staff/v1/command-surface-manifest.json
CLI index: bin/chief-of-staff --commands
```

## Purpose

Canonical grouped index of Chief of Staff v1 commands. Separates **implemented**, **planned**, and **blocked** surfaces.

Cross-references:

- Agent quick-start: `AGENTS.md`
- Agent Core: `docs/chief-of-staff-agent-core.md`
- Operating model: `docs/chief-of-staff-operating-model.md`
- Proof workflow: `docs/chief-of-staff-proof-workflow.md`
- B1 closure: `docs/chief-of-staff-v1-foundation.md`
- Program B closure: `docs/chief-of-staff-v1-program-b-closure.md`
- Daily operations: `docs/chief-of-staff-daily-operations.md`
- Dashboard: `docs/chief-of-staff-dashboard.md`

## Implemented Commands

These flags exist in `bin/chief-of-staff` and work as read-only local status surfaces unless noted.

### Core Status

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --dashboard` | Full local health dashboard |
| `bin/chief-of-staff --status` | Basic CLI status |
| `bin/chief-of-staff --cursor-workflow-status` | Cursor workflow and governance checks |
| `bin/chief-of-staff --cursor-operating-modes-status` | Cursor operating modes, approval gates, and proposal governance |
| `bin/chief-of-staff --autonomous-build-engine-status` | Autonomous Build Engine governance, continuation loop, exhaustion rules |
| `bin/chief-of-staff --governance-lane-status` | Aggregate governance lane status (operating modes + ABE + proposal folders) |
| `bin/chief-of-staff --whole-system-master-roadmap-status` | Whole-system master roadmap build-state report and next safe lane selector proof; includes PR #507 Canvas announcement/assignment integration status (software only; production publishing not performed) |
| `bin/chief-of-staff --whole-system-coherence-status` | Whole-system coherence maintenance audit and cross-link proof |
| `bin/chief-of-staff --agent-builder-compatibility-governance-status` | Agent builder compatibility and external tool governance (no agent launch) |
| `bin/chief-of-staff --agents-governance-status` | Repo-wide AGENTS.md governance quick-start proof (not implementation approval) |
| `bin/chief-of-staff --artifact-quality-status` | Instructional Artifact Quality System foundation status (local preflight validators) |
| `bin/chief-of-staff --curriculum-production-status` | Curriculum Production Engine foundation status (lesson models, registry, validators; no generation) |
| `bin/chief-of-staff --lesson-package-status` | Manual curriculum intake and lesson package planning workflow (Phase 5; no artifact generation) |
| `bin/chief-of-staff --lesson-blueprint-status` | Lesson specification and blueprint system (Milestone 2; review packet, consistency, blueprints; no generation) |
| `bin/chief-of-staff --owen-architecture-decision-packets-status` | Owen architecture decision packet index and boundary proof (Owen owns decisions) |
| `bin/chief-of-staff --app-ecosystem-inventory-status` | App ecosystem inventory and prototype build list (52 apps; Owen owns priority) |
| `bin/chief-of-staff --classroom-timer-stopwatch-planning-status` | Classroom Timer & Stopwatch planning lane (Owen selected; no runtime) |
| `bin/chief-of-staff --app-ecosystem-planning-lanes-status` | App ecosystem planning lanes program — Tier 1–3 aggregate (27 lanes; no runtime) |
| `bin/chief-of-staff --classroom-timer-stopwatch-runtime-status` | Classroom Timer & Stopwatch Level 3 runtime prototype status (does not launch app) |
| `bin/chief-of-staff --classroom-home-status` | Classroom Home governance, ownership and runtime-approval status (`docs/programs/classroom-home/`; application in a separate repository; read-only, runtime not approved, never launches the app) |
| `bin/chief-of-staff --app-runtime-approval-gate-status` | App runtime approval gate (Timer only approved) |
| `bin/chief-of-staff --gemini-discovery-classification-intake-status` | Gemini discovery/classification external planning intake (classification only) |
| `bin/chief-of-staff --markdown-frontmatter-planning-status` | Markdown frontmatter / manual metadata planning (read-only; no parser) |
| `bin/chief-of-staff --return-to-core-status` | Parked tracks / return-to-core map |
| `bin/chief-of-staff --master-plan-status` | Durable master plan persistence and program roadmap consolidation proof |
| `bin/chief-of-staff --commands` | Deterministic command surface index |
| `bin/chief-of-staff --chief-of-staff-v1-status` | Chief of Staff v1 Agent Core foundation status |
| `bin/chief-of-staff --chief-of-staff-command-index-v1-status` | Command index v1 status proof |
| `bin/chief-of-staff --teacher-workstation-foundation-status` | Phase 3 foundation orchestration |
| `bin/chief-of-staff --canvas-llm-phase-23-weekly-content-production-engine-status` | Canvas LLM Phase 23 weekly content production engine status |
| `bin/chief-of-staff --canvas-llm-phase-24-predictive-teacher-brain-status` | Canvas LLM Phase 24 predictive teacher brain status |
| `bin/chief-of-staff --canvas-llm-phase-25-curriculum-source-intelligence-status` | Canvas LLM Phase 25 curriculum source intelligence status |
| `bin/chief-of-staff --canvas-llm-phase-26-unified-weekly-production-workstation-status` | Canvas LLM Phase 26 unified weekly production workstation status; includes PR #507 integration evidence and production-publishing distinction |
| `bin/chief-of-staff --canvas-llm-phase-27-canvas-readiness-and-safety-diff-status` | Canvas LLM Phase 27 canvas readiness and safety diff status |
| `bin/chief-of-staff --canvas-llm-canonical-context-pack-status` | Canvas LLM canonical context pack integrity and safety status |
| `bin/chief-of-staff --canvas-llm-artifact-health-status` | Read-only Canvas LLM artifact readiness and safety summary |
| `bin/chief-of-staff --approval-queue-status` | Read-only Canvas LLM teacher approval queue summary |
| `bin/chief-of-staff --teacher-decision-status` | Read-only teacher decision history and approval state summary |
| `bin/chief-of-staff --canvas-deployment-readiness-status` | Read-only Canvas LLM deployment readiness summary |
| `bin/chief-of-staff --canvas-connector-status` | Read-only Canvas connector mode and write-disable summary |
| `bin/chief-of-staff --canvas-write-gate-status` | Read-only Canvas write gate blocked-state summary |
| `bin/chief-of-staff --canvas-deployment-plan-status` | Read-only deployment plan readiness summary |
| `bin/chief-of-staff --canvas-audit-status` | Read-only deployment audit event summary |
| `bin/chief-of-staff --announcement-status` | Read-only Canvas announcement monitor: publication vs. student visibility, release observation, content integrity, lifecycle (`DELIVERY_UNVERIFIED` until visibility is independently verified) |
| `bin/chief-of-staff --canvas-duplicate-scan` | Canvas duplicate scan with risk classification (no automatic deletion) |
| `bin/chief-of-staff --canvas-cleanup-preview` | Canvas cleanup preview with teacher approval gate |
| `bin/chief-of-staff --newsletter-studio-status` | Newsletter Studio 3.0 (NS3-A/B/C/D + NS3-E) status (`docs/programs/newsletter-studio-3a.md`, `newsletter-studio-3b.md`, `newsletter-studio-3c.md`, `newsletter-studio-3d.md`, `newsletter-studio-3e.md`): assets, routes, layout presets, custom themes, calendar/event verification, print certification, content fingerprints, immutable candidates, six operation-specific approval scopes, read-only Canvas target verification, fake-transport release evidence, append-only audit ledger, recovery boundary, weekly preparation automation, boundary checks |
| `bin/chief-of-staff --newsletter-studio-ledger-status` | Verify the NS3-E release audit ledger (hash chain, rotation segments, head) read-only; a failure blocks publication authorization |
| `bin/chief-of-staff --newsletter-production-authority-status` | Show NS3-K/NS3-L/NS3-M/NS3-N/NS3-O signed production release authority status: pinned public key key ID, owner private-key readiness, redirect hardening, macOS Keychain replay authority, one-use write-capability boundary, production activation block, display status, and blockers. Read-only; no key material or live write authority (`docs/programs/newsletter-studio-3k.md`, `docs/programs/newsletter-studio-3l.md`) |
| `bin/chief-of-staff --newsletter-studio-target-status` | Show the cached NS3-F live target contract, front-page reconciliation, and release-packet status read-only (no network, no writes); packet is not an approval (`docs/programs/newsletter-studio-3f.md`, `newsletter-studio-3g.md`, `newsletter-studio-3h.md`, `newsletter-studio-3k.md`, `newsletter-studio-3l.md`, `newsletter-studio-3m.md`, `newsletter-studio-3n.md`, `newsletter-studio-3o.md`) |
| `bin/chief-of-staff --newsletter-weekly-prep-status` | Show NS3-E weekly preparation readiness reports and opt-in schedule state; preparation only, no publication authority |
| `bin/chief-of-staff --homeroom-newsletter-status` | Homeroom Newsletter Standard v2.0 status (`docs/programs/homeroom-newsletter-standard-v2.md`): standard doc, section registry, theme registry, executable guards, discoverability (read-only, no Canvas) |
| `bin/chief-of-staff --communication-status` | Communication readiness status (announcements, daily brief, morning email) |
| `bin/chief-of-staff --canvas-connection-status` | Canvas connection authentication and mapping validation summary |
| `bin/chief-of-staff --live-q1w2-deployment-preview` | Live Q1W2 controlled deployment preview |
| `bin/chief-of-staff --live-q1w2-deployment-status` | Live Q1W2 controlled deployment status and verification summary |
| `bin/chief-of-staff --canvas-live-transport-status` | Canvas live API transport readiness summary |
| `bin/chief-of-staff --canvas-weekly-release` | Prepare, review, approve, or publish one weekly Canvas release through the existing rollover engine |
| `bin/chief-of-staff --c2c2-q1w2-live-status` | C2C2 Q1W2 live deployment status with transport verification |

### Proof

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --proof-run` | Pre-merge proof runner |
| `bin/chief-of-staff --validate-all` | Core validation orchestration |

### Planning (Program B)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --next-action` | Deterministic next recommended program/focus |
| `bin/chief-of-staff --daily-status` | Unified daily operating summary |
| `bin/chief-of-staff --closeout` | End-of-work closeout checklist |

### Safety / Queues

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --memory-status` | Project memory status |
| `bin/chief-of-staff --validate-memory` | Project memory validation |
| `bin/chief-of-staff --approval-queue` | Approval queue categories |
| `bin/chief-of-staff --blocker-queue` | Blocker queue surfacing |
| `bin/chief-of-staff --mode-status` | Operating context mode concepts |

### System Updater (Program I)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --system-update-check` | System Updater read-only foundation check (check-only; no install) |
| `bin/chief-of-staff --system-update-plan` | Manual update planning checklist — separate from Health H |

### Workstation Operations (Aggregate)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --workstation-ops-lane-status` | Aggregate workstation ops lane status (Health H + Updater I) |

### Health Monitor (Program H)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --system-health` | Teacher Workstation Health Monitor report (observe-only; separate from Updater I) |
| `bin/chief-of-staff --workstation-health` | Alias for `--system-health` |
| `bin/chief-of-staff --workstation-ops-lane-status` | Aggregate Health H + Updater I lane status |

### Program Status — Curriculum & Foundations

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --curriculum-builder-foundation-status` | Curriculum Builder v1 |
| `bin/chief-of-staff --curriculum-contracts-status` | Metadata contract schemas A4–A7 (read-only) |
| `bin/chief-of-staff --curriculum-registry-dry-run-status` | Registry v0.2 manual entry dry-run (CB-IMPL-1; no writes) |
| `bin/chief-of-staff --curriculum-registry-records-status` | Registry v0.2 local fake records (CB-IMPL-2; fixture only) |
| `bin/chief-of-staff --curriculum-registry-renderer-status` | Registry v0.2 fake-record renderer preview (CB-IMPL-3) |
| `bin/chief-of-staff --curriculum-registry-retrieval-status` | Registry v0.2 fake-record retrieval hooks (CB-IMPL-4) |
| `bin/chief-of-staff --curriculum-registry-lane-status` | Registry lane aggregate status (CB-IMPL-1–4 + planning + hardening) |
| `bin/chief-of-staff --curriculum-registry-a4-a7-fixture-schema-status` | A4–A7 canonical schema cross-validation for v0.2 fake fixtures |
| `bin/chief-of-staff --curriculum-production-registry-planning-status` | Production registry workflow planning status (CB-PROD-PLAN; planning-only; no writes) |
| `bin/chief-of-staff --curriculum-production-registry-owen-checklist-status` | Owen § J production registry approval checklist tracker (planning-only; Owen decisions required) — companion: `docs/curriculum-builder-production-registry-owen-decision-worksheet.md` |
| `bin/chief-of-staff --curriculum-production-registry-governance-status` | Governance-first production registry foundation (blocked writes; CB-PROD-GOV) — companions: post-decision map, metadata pilot boundary docs |
| `bin/chief-of-staff --curriculum-production-registry-phase-2-preflight-status` | Phase 2 production registry preflight (audit/rollback readiness; no file, no record, no write) |
| `bin/chief-of-staff --curriculum-production-registry-metadata-boundary-status` | Production registry metadata-boundary refinement (contracts and guardrails; no mutation) |
| `bin/chief-of-staff --curriculum-production-registry-empty-file-status` | Production registry empty-file shell status (records blocked; sentinel intact) |
| `bin/chief-of-staff --curriculum-production-registry-metadata-pilot-plan-status` | Metadata pilot execution planning status (one-record protocol) |
| `bin/chief-of-staff --curriculum-production-registry-first-record-status` | First governed production registry record status (one record; write tooling blocked) |
| `bin/chief-of-staff --curriculum-production-registry-next-gate-status` | Next-gate decision prep status (options blocked; Owen decision required) |
| `bin/chief-of-staff --curriculum-source-readiness-status` | Curriculum Source Readiness fake metadata inventory foundation (no real ingestion) |
| `bin/chief-of-staff --curriculum-library-foundation-status` | Curriculum Library v1 |
| `bin/chief-of-staff --lesson-planning-foundation-status` | Lesson Planning v1 |
| `bin/chief-of-staff --renderer-foundation-status` | Renderer Foundation v1 |
| `bin/chief-of-staff --presentation-engine-renderer-foundation-status` | Presentation Engine renderer-foundation planning (read-only; no rendering) |
| `bin/chief-of-staff --teacher-knowledge-vault-m0-architecture-freeze-status` | Teacher Knowledge Vault M0 architecture freeze (read-only; no vault population) |
| `bin/chief-of-staff --teacher-knowledge-vault-m1-fake-catalog-status` | Teacher Knowledge Vault M1 fake catalog foundation (read-only; no SQLite runtime) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2-local-discovery-approval-status` | Teacher Knowledge Vault M2 local discovery approval packet (read-only; no scanning) |
| `bin/chief-of-staff --teacher-knowledge-vault-m3-fake-duplicate-search-status` | Teacher Knowledge Vault M3 fake duplicate/search/package foundation (read-only; no search runtime) |
| `bin/chief-of-staff --teacher-knowledge-vault-m4-smart-rename-status` | Teacher Knowledge Vault M4 smart rename foundation (read-only; no rename execution) |
| `bin/chief-of-staff --teacher-knowledge-vault-m5-organization-rollback-status` | Teacher Knowledge Vault M5 organization/rollback foundation (read-only; no organization execution) |
| `bin/chief-of-staff --teacher-knowledge-vault-m6-extraction-ocr-approval-status` | Teacher Knowledge Vault M6 extraction/OCR approval packet (read-only; no extraction/OCR execution) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7-connector-approval-status` | Teacher Knowledge Vault M7 connector approval packet (read-only; no connector/OAuth/API execution) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7b-manual-source-inventory-status` | Teacher Knowledge Vault M7b manual source inventory Level 1 (read-only; no ingestion/OAuth/API) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7c-manual-inventory-import-preview-status` | Teacher Knowledge Vault M7c manual inventory validator and import preview (read-only; no catalog import/OAuth/API) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7c-manual-inventory-fixture-validator` | Teacher Knowledge Vault M7c manual inventory fixture validator (fixed paths only; read-only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7d-runtime-import-approval-gate-status` | Teacher Knowledge Vault M7d runtime manual import approval gate (read-only; no catalog import/write) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7e-local-test-catalog-import` | Teacher Knowledge Vault M7e local test catalog import (fixed fixtures/path; disposable test catalog) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7e-local-test-catalog-cleanup` | Teacher Knowledge Vault M7e local test catalog cleanup (fixed generated path only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7e-local-test-catalog-status` | Teacher Knowledge Vault M7e local test catalog status (bounded runtime-write proof) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7f-persistent-working-catalog-approval-gate-status` | Teacher Knowledge Vault M7f persistent local working catalog approval gate (read-only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7g-persistent-working-catalog-import` | Teacher Knowledge Vault M7g persistent working catalog import (fixed fixtures/path; prototype catalog) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7g-persistent-working-catalog-backup` | Teacher Knowledge Vault M7g persistent working catalog backup (fixed generated path only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7g-persistent-working-catalog-cleanup` | Teacher Knowledge Vault M7g persistent working catalog cleanup (fixed generated path only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m7g-persistent-working-catalog-status` | Teacher Knowledge Vault M7g persistent working catalog prototype status (bounded runtime-write proof) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2b-repo-staging-metadata-discovery` | Teacher Knowledge Vault M2b repo staging metadata discovery (fixed fixture folder; stat metadata only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2b-repo-staging-metadata-import` | Teacher Knowledge Vault M2b repo staging metadata import to M7g prototype catalog (fixed paths only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2b-repo-staging-metadata-cleanup` | Teacher Knowledge Vault M2b repo staging metadata cleanup (fixed generated paths only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2b-repo-staging-metadata-status` | Teacher Knowledge Vault M2b repo staging metadata prototype status (metadata-only proof) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2c-selected-local-folder-approval-gate-status` | Teacher Knowledge Vault M2c selected local folder metadata scan approval gate status (approval gate only; no real scan) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2d-selected-folder-preflight` | Teacher Knowledge Vault M2d Step 1 preflight (fixed Owen-approved tiny test folder only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2d-selected-folder-metadata-scan` | Teacher Knowledge Vault M2d Step 2 metadata scan (fixed path only; stat metadata only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2d-selected-folder-metadata-preview` | Teacher Knowledge Vault M2d M7g import preview (no catalog import) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2d-selected-folder-cleanup` | Teacher Knowledge Vault M2d cleanup (fixed generated paths only) |
| `bin/chief-of-staff --teacher-knowledge-vault-m2d-selected-folder-status` | Teacher Knowledge Vault M2d first selected folder metadata scan status |
| `bin/chief-of-staff --teacher-knowledge-vault-knowledge-entry-v0-validate` | Teacher Knowledge Vault knowledge entry v0 validator (read-only) |
| `bin/chief-of-staff --local-retrieval-foundation-status` | Local Retrieval v0 |
| `bin/chief-of-staff --integration-planning-foundation-status` | Integration Planning v0 |
| `bin/chief-of-staff --teacher-app-designer-canvas-llm-status` | Canvas LLM frozen foundation |
| `bin/chief-of-staff --canvas-llm-phase-0-status` | Canvas LLM Phase 0 standards foundation (docs/status/fake-local only) |
| `bin/chief-of-staff --canvas-llm-phase-1-status` | Canvas LLM Phase 1 fake/local validator (fixed fixtures only; no live Canvas) |
| `bin/chief-of-staff --canvas-llm-phase-2-status` | Canvas LLM Phase 2 manual/redacted evidence intake scaffold (no automatic scanning/live Canvas) |
| `bin/chief-of-staff --canvas-llm-phase-3-status` | Canvas LLM Phase 3 manual evidence normalizer (explicit fake/redacted packets only; no live Canvas) |
| `bin/chief-of-staff --canvas-llm-phase-4-status` | Canvas LLM Phase 4 knowledge architecture and pattern catalog (docs/status/schema/fake-local only; no live Canvas) |
| `bin/chief-of-staff --canvas-llm-phase-5-status` | Canvas LLM Phase 5 fake/local knowledge DB prototype (docs/status/fake-local JSON only; no live Canvas) |
| `bin/chief-of-staff --canvas-llm-phase-6-status` | Canvas LLM Phase 6 fake/local knowledge DB relationship validator (read-only fake/local fixtures only; no live Canvas) |
| `bin/chief-of-staff --canvas-llm-phase-7-status` | Canvas LLM Phase 7 read-only Canvas API approval packet (approval packet only; no API/OAuth/live reads) |
| `bin/chief-of-staff --canvas-llm-phase-8-status` | Canvas LLM Phase 8 sandbox/demo API fetch gate (gate only; no API/OAuth/live reads) |
| `bin/chief-of-staff --canvas-llm-phase-9a-status` | Canvas LLM Phase 9A sandbox metadata fetch scaffold (dry-run scaffold only; no live fetch implemented) |
| `bin/chief-of-staff --canvas-llm-phase-9b-status` | Canvas LLM Phase 9B read-only sandbox API metadata fetch status (approved course 24399 only; local env only; no tracked metadata) |
| `bin/chief-of-staff --canvas-llm-phase-10-status` | Canvas LLM Phase 10 sandbox metadata review/import gate status (local ignored metadata review only; no import) |
| `bin/chief-of-staff --canvas-llm-phase-11-status` | Canvas LLM Phase 11 sandbox metadata import preview gate status (preview only; no import or database writes) |
| `bin/chief-of-staff --antigravity-evaluation-status` | Antigravity 2.0 candidate/sandbox-only policy status (read-only; no install or execution) |

### AI Tool Routing (Operational Surface)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --model-routing-status` | AI tool routing matrix operational status (read-only) |

### Local LLM / Ollama Workstation (Program D1)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --local-llm-workstation-status` | Local LLM/Ollama read-only status foundation |

### Mac Workstation Experience (Program E1)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --mac-workstation-status` | Mac workstation experience read-only planning foundation |

### Widget and Shortcut Builder (Program F1)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --widget-shortcut-status` | Widget and shortcut catalog read-only foundation |

### Classroom App Lab (Prototype Rescue Foundation)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --classroom-app-lab-status` | Classroom App Lab prototype rescue read-only foundation |
| `bin/chief-of-staff --classroom-utility-templates-status` | Classroom Utility per-app mission templates (planning only) |

### Lovable Classroom App Builder (Program G1)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --lovable-status` | Lovable integration read-only planning surface |

### 3D Builder Workshop Agent (Program J1)

| Command | Purpose |
| --- | --- |
| `bin/chief-of-staff --3d-builder-status` | 3D Builder Workshop Agent read-only planning surface |

## Planned Commands

Documented for future programs. **Not implemented** unless added to CLI.

| Command | Program | Purpose |
| --- | --- | --- |
| `bin/chief-of-staff --daily-briefing` | B2+ | Daily briefing surface (AI approval-gated) |
| `bin/chief-of-staff --prove-main` | Proof | Local main cleanliness proof |
| `bin/chief-of-staff --local-llm-health` | D3 | Live Ollama health (blocked) |
| `bin/chief-of-staff --widget-health` | F2 | Live widget catalog health (blocked) |
| `bin/chief-of-staff --shortcut-health` | F3 | Live shortcut catalog health (blocked) |

## Blocked Commands

Intentionally not available until explicit approval supersedes stop markers or gates.

| Command | Reason |
| --- | --- |
| Canvas restart / live export | Canvas LLM stop marker active |
| Lovable API / app generation | Program G1 — planning only |
| Drive/Gmail/Canvas API surfaces | Program G — integrations blocked |
| Ollama install / model download | Program D — approval-gated |
| `--apply-approved-updates` | System Updater apply blocked without approval mission |

## Proof Scripts

| Script | Purpose |
| --- | --- |
| `bash scripts/run-workstation-proof.sh` | Full local proof runner |
| `bash scripts/chief-of-staff-validate-all.sh` | Core validation orchestration |
| `bash tests/smoke-chief-of-staff-cli.sh` | CLI smoke tests |
| `bash tests/chief-of-staff-v1-operating-test.sh` | Operating command tests |
| `bash tests/chief-of-staff-daily-operations-test.sh` | Program B daily operations tests |
| `bash tests/teacher-workstation-health-monitor-test.sh` | Health Monitor tests |

## Boundaries

Chief of Staff v1 commands:

- orchestrate read-only status and validation
- recommend next approved work deterministically
- do not generate lessons, curriculum, or review notes
- do not call external APIs, OAuth, or network services
- do not scan folders, index documents, or run LLM inference for planning

## no lesson generation

Chief of Staff coordinates work; it does not generate lesson content.
