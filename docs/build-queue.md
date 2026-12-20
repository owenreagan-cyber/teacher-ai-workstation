# Build Queue

Last updated: 2026-12-20

Agent quick-start: `AGENTS.md`

## Current Completed Phase

Phase 0E Vibe Engine.

## Canvas Announcement and Assignment Infrastructure Status (PR #507)

**Status: INTEGRATED / MERGED (software only).**

PR #507 is merged on `main` at merge commit `ba6445f697077135a9bca53894b74aef34d7381c` (certified feature head `3a8f28be3f9a86c3e4b6d176fb51a2c23038a909`, merged `2026-12-20T16:12:28Z`). Independent DeepSeek certification passed (SECURITY, CORRECTNESS, TEST COVERAGE, REGRESSION SAFETY, CI ENFORCEMENT: PASS; MERGE READINESS: APPROVE). CI run `50642828078` PASS on the certified PR head and post-merge `main` CI run `50648664175` PASS on the merge commit. Local `main` and `origin/main` are synchronized at the merge commit.

Integrated software scope: assignment policy and course routing; Phase 22/23/26 pipeline alignment; announcement monitoring, scheduling, lifecycle verification, and write-ledger protections; historical-clock production transport isolation; mandatory safety tests integrated into CI; Phase 23/26 generated artifacts reconciled.

**Important distinction:** no real Canvas announcements or assignments were published during the release mission; live Canvas calls and Canvas mutations were 0, and credentials/signing keys were not accessed. Actual Canvas production publishing remains a separate owner-approved operational workflow and is not marked complete. Phase 27/28/29 remain separate and are not marked complete by PR #507.

Canonical record: `docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md`. Status proof: `bin/chief-of-staff --whole-system-master-roadmap-status` and `bin/chief-of-staff --canvas-llm-phase-26-unified-weekly-production-workstation-status`.

## Current Focus

**Canvas LLM Phase 11 sandbox metadata import preview gate complete. Canvas LLM Phase 10 sandbox metadata review/import gate complete. Canvas LLM Phase 9B sandbox API metadata fetch execution complete. Canvas LLM Phase 9A sandbox metadata fetch scaffold complete. Canvas LLM Phase 8 sandbox/demo API fetch gate complete. Canvas LLM Phase 7 read-only Canvas API approval packet complete. Canvas LLM Phase 6 fake/local knowledge DB validator complete. Canvas LLM Phase 5 fake/local knowledge DB prototype complete. Canvas LLM Phase 4 knowledge architecture and pattern catalog complete. Canvas LLM Phase 3 manual evidence normalizer complete. Canvas LLM Phase 2 manual evidence intake complete. Canvas LLM Phase 1 fake/local validator complete. Canvas LLM Phase 0 standards foundation complete as docs/status/fake-local only. Master plan reality audit and build-state checklist hardening complete. Master plan persistence and program roadmap consolidation complete. Curriculum library setup and manual registry foundation complete. Teacher Knowledge Vault M0 expansion and M1-aligned freeze complete. Teacher Knowledge Vault M0–M7 complete. Teacher Knowledge Vault M7b–M7d complete. Teacher Knowledge Vault M7e local test catalog import complete. Teacher Knowledge Vault M7f persistent local working catalog approval gate complete. Teacher Knowledge Vault M7g persistent local working catalog prototype complete. Teacher Knowledge Vault M2b repo-owned staging metadata-only prototype complete. Teacher Knowledge Vault M2c selected local folder metadata scan approval gate complete. Teacher Knowledge Vault M2d first Owen-selected tiny local metadata scan complete. Validation performance repair complete. Canvas API/OAuth/live reads, Canvas writes/publishing, generation, self-healing runtime, student data, real Canvas validation, general folder scanning, runtime JSON/SQLite writes, M2e M7g import from M2d preview, Drive/NAS/Canvas connector implementation, runtime extraction/OCR, runtime search, runtime smart rename, runtime organization, and production/canonical catalog blocked.**

| Master inventory (app ecosystem): `docs/app-ecosystem-inventory-and-prototype-build-list.md`; `--app-ecosystem-inventory-status`. **Curriculum Library setup foundation** (`docs/curriculum-library/`; `--curriculum-library-foundation-status`; no real folders). **Teacher Knowledge Vault M0** (`--teacher-knowledge-vault-m0-architecture-freeze-status`). **Teacher Knowledge Vault M1 fake catalog** (`docs/teacher-knowledge-vault/m1-fake-catalog-foundation.md`; `--teacher-knowledge-vault-m1-fake-catalog-status`; no SQLite runtime). **Teacher Knowledge Vault M2 local discovery approval packet** (`docs/teacher-knowledge-vault/m2-local-filesystem-discovery-approval-packet.md`; `--teacher-knowledge-vault-m2-local-discovery-approval-status`; no scanning). **Teacher Knowledge Vault M3 fake duplicate/search** (`docs/teacher-knowledge-vault/m3-fake-duplicate-search-package-foundation.md`; `--teacher-knowledge-vault-m3-fake-duplicate-search-status`; no search runtime). **Teacher Knowledge Vault M4 smart rename** (`docs/teacher-knowledge-vault/m4-smart-rename-foundation.md`; `--teacher-knowledge-vault-m4-smart-rename-status`; no rename execution). **Teacher Knowledge Vault M5 organization/rollback** (`docs/teacher-knowledge-vault/m5-approved-organization-rollback-foundation.md`; `--teacher-knowledge-vault-m5-organization-rollback-status`; no organization execution). **Teacher Knowledge Vault M6 extraction/OCR approval** (`docs/teacher-knowledge-vault/m6-native-extraction-ocr-approval-packet.md`; `--teacher-knowledge-vault-m6-extraction-ocr-approval-status`; no extraction/OCR execution). **Teacher Knowledge Vault M7 connector approval** (`docs/teacher-knowledge-vault/m7-read-only-connector-approval-packet.md`; `--teacher-knowledge-vault-m7-connector-approval-status`; no connector/OAuth/API execution). **Teacher Knowledge Vault M7b manual source inventory** (`docs/teacher-knowledge-vault/m7b-manual-source-inventory-level-1.md`; `--teacher-knowledge-vault-m7b-manual-source-inventory-status`; no runtime ingestion). **Teacher Knowledge Vault M7c manual inventory import preview** (`docs/teacher-knowledge-vault/m7c-manual-inventory-import-preview.md`; `--teacher-knowledge-vault-m7c-manual-inventory-import-preview-status`; import preview only — no catalog import). **Teacher Knowledge Vault M7d runtime manual import approval gate** (`docs/teacher-knowledge-vault/m7d-runtime-manual-import-approval-gate.md`; `--teacher-knowledge-vault-m7d-runtime-import-approval-gate-status`; approval gate only — no runtime import). **Teacher Knowledge Vault M7e local test catalog import** (`docs/teacher-knowledge-vault/m7e-local-test-catalog-import.md`; `--teacher-knowledge-vault-m7e-local-test-catalog-import`; disposable test catalog only — no production writes). **Classroom Timer Level 3 prototype** (`apps/classroom-timer-stopwatch/`; `--classroom-timer-stopwatch-runtime-status`). **runtime approval gate** (`docs/app-runtime-approval-gate-program.md`; `--app-runtime-approval-gate-status`): 1 app approved (Timer only). app ecosystem planning lanes program complete (Tier 1–3). Tier 4–7 blocked summary: `docs/proposals/blocked/high-risk-app-planning-blocked-summary.md`. agent builder governance complete. first governed production registry record complete (Option D parked). No runtime activation beyond Timer local prototype.

Master program roadmap: `docs/master-build-roadmap.md` — Program Readiness Audit and mission sequencing for v1.0. Whole-system report: `docs/whole-system-master-roadmap-build-state-report.md`. Implementation does not proceed automatically from the roadmap.

Handoff and status clarity. Start from `docs/phase-1-chief-of-staff-status-audit.md` — Repo-Wide Parked Tracks and Active Status Map and `docs/build-queue.md`.

## Recently Completed

- **PR #507 Canvas announcement and assignment infrastructure — INTEGRATED / MERGED (2026-12-20):** merge commit `ba6445f697077135a9bca53894b74aef34d7381c`, certified head `3a8f28be3f9a86c3e4b6d176fb51a2c23038a909`; independent DeepSeek certification passed; PR CI run `50642828078` PASS; post-merge `main` CI run `50648664175` PASS; local `main` and `origin/main` synchronized; feature branch deleted. Assignment policy/course routing integrated, Phase 22/23/26 pipeline aligned, announcement monitoring/scheduling/lifecycle verification/write-ledger protections integrated, historical-clock production transport isolation completed, mandatory safety tests in CI, Phase 23/26 generated artifacts reconciled. **Software only:** no live Canvas calls/mutations and no real Canvas announcements or assignments published; production publishing remains separately approval-gated. Release record: `docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md`.
- **NS3 GOLD 2.1 — permanent Keychain remediation and one canonical weekly publisher (2026-12-13)**: `scripts/newsletter_studio/publishing/{keychain_cf,legacy_paths,weekly_assets,assignment_updates}.py` plus updates to `keychain_claims`, `weekly_runner`, `weekly_plan` and `production_release`. The prompt-free claim authority now reads attributes in-process through `SecItemCopyMatching` (never `kSecReturnData`), so a consume spawns only the two atomic writes: a 16-operation fake release drops from 97 Keychain CLI invocations to **32** and from 1.92 s to ~1.15 s (median) of execute time, with **zero** secret reads. The frozen Q2W9 claim service is still consulted through the attribute channel, so historical claims block replay and fail closed; incomplete claim comments are rejected. `legacy_paths` registers the four frozen modules that still contain a `-w` call site as `QUARANTINED` and refuses an injected legacy authority. Generic manifest-driven asset hosting (course/folder/parent/name/MIME/size/SHA-256 binding, duplicate and ancestry detection, read-then-retry recovery) and assignment update reconciliation (closed field set, before-state hash, stale-local-data refusal, field diff, independent verify) are implemented and fail closed on live mutation until an owner re-signs an activation that adds the new scopes to covered code. Operator commands add `--prepare`, `--gold` and `--legacy-status`; the GOLD packet now carries per-stage and per-operation timings, capability-issuance time and claim counters, and `docs/programs/weekly-publisher-gold-21-production-validation.md` is the bounded owner procedure for the production popup check. Also fixes a time-bomb in `test_ns3v3_content_runner.py` whose hard-coded near-future schedule had just expired. `tests/newsletter_studio/test_ns3gold21_{keychain,assets,assignments,publisher}.py` (15 + 24 + 22 + 19 tests); `scripts/weekly-publisher-status.sh` (57 PASS); `docs/programs/weekly-publisher-gold-21.md`. Q2W9 covered components are byte-identical and the signed activation still verifies. Engineering GOLD; production popup verification NOT performed (owner-mediated); no live Canvas write in this mission.

- **NS3 GOLD 2.0 — reusable weekly publisher and prompt-free Keychain (2026-12-12)**: new `scripts/newsletter_studio/publishing/{weekly_runner,weekly_plan,keychain_claims}.py`. `weekly_runner` provides `--status`, `--preflight`, `--preview`, `--publish`, `--verify` and `--reconcile-unknown` for any week in the canonical calendar, with read-only defaults and gates for canonical week, owner-approved plan fingerprint, signed activation, conflict-free preflight, backups, one-use Ed25519 capabilities and independent live verification. `keychain_claims` replaces ACL-gated `security … -w` replay reads with the Keychain attribute channel (claim state in the item comment), so normal-path publishing issues **zero secret reads** and cannot raise a Keychain prompt; the claim token is never stored or passed in argv. Q2W9-covered files are byte-identical and the signed Q2W9 activation still verifies (verified `AUTHORITATIVE CONVERGENCE`). Engineering GOLD; live school publication NOT performed and no live Canvas write in this mission. `tests/newsletter_studio/{test_ns3gold2_keychain.py,test_ns3gold2_weekly.py}` (16 + 21 tests); `scripts/weekly-publisher-status.sh`; `docs/programs/weekly-publisher-gold-2.md`. Note: `Q2W10` does not exist in the canonical calendar (Quarter 2 ends at Q2W9).

- Newsletter Studio 3.0 Phase NS3-O (2026-12-07): write-capability boundary; one-use signed release capability enforced inside TrustedLivePageBodyWriter and Phase22LiveCanvasClient, blocking direct writer/client env+token writes and legacy live publisher paths; production artifact built privately from merged source with runtime-only tree, pinned public key, PAGE_BODY_UPDATE allowlist, fake-client writer certification, simulated end-to-end, and Q2W9 packet; `tests/newsletter_studio/test_ns3o.py`; `docs/programs/newsletter-studio-3o.md`. PR #488 merged at `fa6febd`. Post-merge closeout hardening: explicit `page_id:<id>` Canvas path, signed-body binding, abort-before-consume, and required before-state. NS3-A..NS3-O ENGINEERING GOLD; operational Keychain CERTIFIED for the isolated temporary Keychain (NS3-N 12/12, real login-Keychain consume NOT RUN). Live release NOT AUTHORIZED; live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-N (2026-12-07): trusted replay authority; macOS Keychain candidate + authorization claims outside rollback-prone `.local`; atomic create-if-absent, cross-process one-winner, local-snapshot replay refused, locked/unavailable Keychain fails closed; executor binds proven-no-write claim release; actual temporary-Keychain adversarial tests; `test_ns3n.py`; replay authority CERTIFIED; production activation still BLOCKED pending a reviewed build-activation mission; live Canvas write count ZERO. `docs/programs/newsletter-studio-3n.md`.
- Newsletter Studio 3.0 Phase NS3-M (2026-12-06): authenticated Canvas HTTP hardening; every redirect refused for GET/HEAD/mutations, environment proxies ignored, bearer tokens never forwarded, exception/log redaction; durable fsync-backed replay/lock/claim markers with explicit non-rollback-resistance; NS3-K pytest fail-closed discovery fix; private evidence index; trusted production writer re-verified; fake-transport rehearsal `SIMULATED VERIFIED`; production activation BLOCKED pending an OS-backed or external monotonic replay registry; live Canvas write count ZERO. `tests/newsletter_studio/test_ns3m_http.py`, `test_ns3m_replay.py`; `docs/programs/newsletter-studio-3m.md`.
- Newsletter Studio 3.0 Phase NS3-L (2026-12-06): owner Ed25519 key ceremony; private key 0600 in a 0700 private directory outside Git; public key pinned by reviewed commit with trustAnchor.keyId `f9803812…c2642b`; cryptographic self-tests; production-capable fake-transport rehearsal `SIMULATION CERTIFIED`; frozen Q2W9 candidate `ns3d-q2w9-r5-3985d4e3` `CURRENT LOCAL VERIFIED` with Canvas state historically verified; `test_ns3l.py`; `docs/programs/newsletter-studio-3l.md`. Live release NOT AUTHORIZED; live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-K (2026-12-06): trusted production release authority; Ed25519-signed, short-lived, single-use owner capability bound to candidate/manifest/HTML/content/verification/course/page/slug/title/operation/before-state/published/front-page/approval nonce; signed owner confirmation phrase; single-write page-body executor with backup-before-write, audit health, replay protection, exact or approved semantic readback, no retry/rollback, front-page and announcement isolation; production live writer remains gated by `BUILD_SUPPORTS_LIVE_WRITES=false`; no owner key installed; `tests/newsletter_studio/test_ns3k.py`; `--newsletter-production-authority-status`; `docs/programs/newsletter-studio-3k.md`. Live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-H (2026-12-06): first controlled release preflight; exact NS3-G candidate `ns3d-q2w9-r5-3985d4e3` re-verified live (course 26429, Q2W9 page, before-state `fce415ea…e28143`, current front page Q2W8, 24 announcements, no Q2W9 announcement, 0 writes); production preflight 15/16 PASS with only the owner-approval gate open; fake rehearsal of page update, front-page selection, immediate announcement, interrupted deployment, reconciliation, rollback, and audit (16 events); page rollback `RECOVERED_VERIFIED`; front-page and announcement recovery limits documented; private roster hardened to 0600; local packet `READY_FOR_OWNER_AUTHORIZATION` with 0 blockers and no authority; fixes for print-document metadata, simulated target labelling, announcement preflight independence, and rollback display status; `tests/newsletter_studio/test_ns3h.py`; `docs/programs/newsletter-studio-3h.md`. Live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-G (2026-12-06): Q2W9 editorial completion and gold release candidate; current-year spirit-week and report-card facts verified from the Week 6 announcement and published Q2W8 page; canonical track-out range reconciled by using the agreed last-day/return anchors; private birthday roster restored through the existing adapter (18/18 sections); internal verification wording removed; new versioned v4 artifact (`016e28bd…5dba08e`) without overwriting the accepted baseline; 33/33 validation, 11/11 links, 18 sections, studio/artifact hash agreement; 37/37 cross-browser visual QA; 4-page US Letter print certification; live read-only target re-verification with 0 writes; local approval packet `READY_FOR_OWNER_REVIEW` and explicitly NOT AUTHORIZED; `tests/newsletter_studio/{test_ns3g.py,ns3g_qa.cjs}`; `docs/programs/newsletter-studio-3g.md`. Q2W8/Q2W9 baselines unchanged; live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-F (2026-12-06): production verification and first-release readiness; authorized read-only Canvas GET verification of Homeroom course 26429 and the exact Q2W9 page; front-page reconciliation (current home page is Q2W8; Q2W9 body update and front-page selection are separate operations); verified target contract bound to course/page/title/slug/published/front-page/body hash/time/provenance; strict read-only page methods so auth failures are SOURCE_UNAVAILABLE, not target-missing; canonical artifact freeze; local release packet marked NOT AUTHORIZED and NOT_READY; Q2W8 and Q2W9 candidates preserved; Q2W9 blocked on unresolved date/dress verification and internal verification wording; synthetic no-write mechanics rehearsal and Q2W9 print certification; `tests/newsletter_studio/test_ns3f.py`; `--newsletter-studio-target-status`; `docs/programs/newsletter-studio-3f.md`. Live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-E (2026-12-06): production readiness and release authorization boundary; read-only Canvas target verification with exact status vocabulary and fixture/live provenance; six non-interchangeable operation scopes (`PAGE_BODY_UPDATE`, `FRONT_PAGE_SELECTION`, `ANNOUNCEMENT_CREATE`, `ANNOUNCEMENT_UPDATE`, `ANNOUNCEMENT_SCHEDULE`, `ROLLBACK_EXECUTE`) with single-use nonces and before-state binding; independent front-page selection; audited announcement reuse/update/schedule with `America/New_York` DST handling; append-only hash-chained audit ledger with CLI verification and rotation; rollback preparation and `FAILED`/`PARTIAL`/`UNKNOWN`/`RECOVERED_VERIFIED` reconciliation; idempotent local weekly preparation automation; production transport contract that always fails closed (`BUILD_SUPPORTS_LIVE_WRITES = False`); production readiness dashboard, recovery and audit panels; `tests/newsletter_studio/{test_ns3e.py,ns3e_qa.cjs}`; `--newsletter-studio-ledger-status`, `--newsletter-weekly-prep-status`; `docs/programs/newsletter-studio-3e.md`. Q2W8 immutable; Q2W9 local/unpublished; live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-D (2026-12-06): teacher approval and controlled Canvas publishing rehearsal; immutable candidate freeze binding manifest/HTML/content/verification/target; separate page and announcement approvals with expiry, revocation, and revision supersession; read-only target resolution and preflight; backup-before-write and read-back verification through the existing `FakeDeployClient`; duplicate/exact-match announcement handling; partial-write reconciliation; prepared-but-unauthorized recovery; live writes hard-disabled (`LIVE_WRITES_DISABLED`), no live client constructed; `tests/newsletter_studio/{test_publishing.py,ns3d_qa.cjs}`; `docs/programs/newsletter-studio-3d.md`. Q2W8 immutable; Q2W9 local/unpublished; live Canvas write count ZERO.
- Newsletter Studio 3.0 Phase NS3-C (2026-12-06): smart weekly preparation and calendar intelligence; canonical school-calendar parsing, local authorized event sources, normalized event model, conflict/duplicate detection, local approval history tied to event version + source fingerprint, merge/replace comparison, source-unavailable handling, weekly theme reuse, compact US Letter print edition with the same content fingerprint, print page-image certification and stress fixtures; `tests/newsletter_studio/{test_ns3c.py,ns3c_qa.cjs,make_print_fixtures.py}`; `docs/programs/newsletter-studio-3c.md`. Q2W8 immutable; Q2W9 local/unpublished; no Canvas writes, announcements, or live transport.
- Newsletter Studio 3.0 Phase NS3-B (2026-12-06): Advanced Theme & Design Studio in `apps/newsletter-studio/`; four presentation-only layout presets (`config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json`); palette/typography/heading/spacing/decoration/border controls; seasonal design defaults; atomic local custom themes with built-in protection and WCAG AA gate (`scripts/newsletter_studio/themes.py`); normalized cross-layout content fingerprints (`scripts/newsletter_studio/integrity.py`); desktop/tablet/mobile/print preview; Chromium/Firefox/WebKit design QA (`tests/newsletter_studio/design_qa.cjs`); `--newsletter-studio-status`; `docs/programs/newsletter-studio-3b.md`. Q2W8 immutable; Q2W9 local/unpublished; no Canvas writes, announcement, or live transport.
- Newsletter Studio 3.0 Phase NS3-A (2026-12-05): `apps/newsletter-studio/` served at `/studio` by the local Teacher Workstation server; `scripts/newsletter_studio/service.py` reuses the Homeroom engine for drafts, preview, validation and local candidate export; atomic drafts under `.local/newsletter-studio/`; Q2W8 read-only; `tests/newsletter_studio/{test_service.py,ui_test.cjs}`; `--newsletter-studio-status`; `docs/programs/newsletter-studio-3a.md`. Local only — no Canvas writes, no announcement, no live transport.
- Canonical Math and Reading assignment release closeout (PR #467, 2026-11-23): merge commit `708b73b`, CI run #140 PASS; canonical Math/Reading assignment naming, duplicate Reading homework removed, whole-week Reading regression added, Q2W5 safety tests isolated from real publication history; deployment and rollover safeguards unchanged; no live Canvas writes. Record: `docs/programs/canvas-llm/pr467-canonical-assignment-release-closeout.md`. Next: no-write Q2W6 restricted release readiness verification.
- Homeroom Newsletter Standard v2.0 + Q2W8 live correction (2026-12-05): `docs/programs/homeroom-newsletter-standard-v2.md`; executable guards `scripts/homeroom_newsletter/{content_integrity,print_qa,canvas_normalize,release}.py` and `visual_qa_matrix.cjs`; `tests/homeroom-newsletter-premium-test.sh` (132 assertions, incl. adversarial subject exclusion, policy dilution, plan metadata, announcement duplicate guard); `--homeroom-newsletter-status`; corrected Q2W8 Homeroom page published to course 26429 with backup and read-back, plus one correction announcement. Homeroom-only; no subject course, assignment, or weekly announcement changed.
- Weekly Planner Agent Change Detection + Reconciliation (2026-10-24): `scripts/weekly_planner_agent/{snapshot,change_detection,event_store,impact,canvas_observation,freshness,reconciliation}.py`; persistent versioned snapshots, real diff-based change detection (stable event IDs + dedup), durable event lifecycle + teacher-override persistence, read-only Canvas planning observation, assessment communication contract, change cards in the Teacher Workstation UI, `/api/agent/{changes,sync,resolve}` routes; `docs/programs/canvas-llm/weekly-planner-change-detection.md`. Planning/review layer only — no Canvas writes, no notification delivery, no LaunchAgent install.
- Weekly Planner Agent Foundation (2026-10-24): `scripts/weekly_planner_agent/` (WeeklyPlan, SourceChangeEvent, teacher-instruction parser, Assessment Date Watch, communication rules, notification model, Friday Review state machine, agent service); `apps/teacher-workstation/` Weekly Planner Agent view (Today / Week plan / Friday review / Agent); `scripts/teacher_workstation/server.py` `/api/agent/*` routes; active-announcement `context_codes[]` HTTP 400 fix; `scripts/weekly-planner-agent-status.sh`; `docs/programs/canvas-llm/weekly-planner-agent-foundation.md`; `tests/weekly_planner_agent/`. Planning/review foundation only — no LaunchAgent install, no autonomous Canvas writes, no notification delivery.
- Manual Curriculum Intake & Lesson Package Workflow (2026-07-28): `scripts/curriculum_production/curriculum_intake.py`, `approval_workflow.py`, `workflow.py`, `lesson_package.py`, `intake_validation.py`; manual priority workflow; teacher approval states; Lesson Package Plan output; `--lesson-package-status`; fictional fixtures; no generation, scanning, OCR, or network.
- Lesson Specification & Blueprint System (2026-07-28): `scripts/lesson_blueprint/`; review packet, consistency engine, shared registries, artifact blueprints, content budgets, approval workflow; `--lesson-blueprint-status`; `docs/lesson-blueprint-system.md`; fictional fixtures; no artifact generation, scanning, OCR, or network; Artifact Quality and CPE Phases 4–5 preserved.
- Curriculum Production Engine foundation (2026-07-28): `scripts/curriculum_production/`; lesson model, content prioritization placeholders, instructional sequences, artifact planning, relationship graph, production registry, validators; `--curriculum-production-status`; `docs/curriculum-production-engine-foundation.md`; no lesson generation, curriculum scanning, Canvas, network, or real curriculum ingestion; Artifact Quality Phases 1–3 unchanged.
- Instructional Artifact Quality System Phase 3 educational layout (2026-07-28): `scripts/artifact_quality/educational_layout.py`; Grade 4 typography, cognitive load, chunking, writing space, directions, worksheet/guided-notes/assessment/slide/subject heuristics; instructional layout report; separate educational score; `tests/artifact_quality/test_educational_layout.py`; no network or classroom auto-approval.
- Instructional Artifact Quality System Phase 2 visual geometry (2026-07-28): `scripts/artifact_quality/visual_geometry.py`; rendered-page metrics; annotated previews; contact sheets; visual student/key comparison; no network, Canvas, student data, or automatic print deployment.
- Instructional Artifact Quality System foundation (2026-07-27): `standards/instructional-artifacts/`; `configs/artifact-profiles/`; `scripts/artifact_quality/`; `scripts/artifact-quality-status.sh`; `--artifact-quality-status`; `docs/instructional-artifact-quality-foundation.md`; local PDF/DOCX/HTML/PPTX preflight with PASS/WARN/FAIL reporting; synthetic programmatic fixtures; no network, Canvas, student data, or automatic print deployment.
- Repo-wide AGENTS.md governance rules program (2026-07-10): `AGENTS.md`; `scripts/agents-governance-status.sh`; `--agents-governance-status`; `complete_agents_md_governance_rules_program`; global agent guidance only — not implementation approval; no runtime, Canvas writes, registry writes, or phase-specific global rules.
- Canvas LLM Phase 11 Sandbox Metadata Import Preview Gate (2026-07-07): `docs/programs/canvas-llm/canvas-phase-11-sandbox-import-preview-gate.md`; `scripts/canvas-llm-sandbox-import-preview.py`; `scripts/canvas-llm-phase-11-status.sh`; `--canvas-llm-phase-11-status`; `canvas_llm_phase_11_sandbox_metadata_import_preview_gate_complete`; local ignored Phase 9B metadata preview only, course 24399 only, import blocked, no Canvas API call, no knowledge DB write, no runtime SQLite/database write, no Canvas writes/publishing, no student data, no real curriculum body ingestion, no generation, embeddings, RAG, local model execution, or production writes; expected WARN preserved for announcements_metadata=0.
- Canvas LLM Phase 10 Sandbox Metadata Review And Import Gate (2026-07-07): `docs/programs/canvas-llm/canvas-phase-10-sandbox-metadata-review-gate.md`; `scripts/canvas-llm-sandbox-metadata-review.py`; `scripts/canvas-llm-phase-10-status.sh`; `--canvas-llm-phase-10-status`; `canvas_llm_phase_10_sandbox_metadata_review_gate_complete`; local ignored Phase 9B metadata review only, course 24399 only, import blocked, no Canvas API call, no Canvas writes/publishing, no student data, no real curriculum body ingestion, no runtime SQLite/database writes, no generation, embeddings, RAG, local model execution, or production writes; expected WARN preserved for announcements_metadata=0.
- Canvas LLM Phase 9B Sandbox API Metadata Fetch Execution (2026-07-07): `docs/programs/canvas-llm/canvas-phase-9b-sandbox-api-metadata-fetch.md`; `scripts/canvas-llm-sandbox-metadata-fetch.py`; `scripts/canvas-llm-phase-9b-status.sh`; `--canvas-llm-phase-9b-status`; `canvas_llm_phase_9b_sandbox_api_metadata_fetch_complete`; approved course 24399 only, read-only GET metadata fetch only, local env only, local ignored staging only, no tracked fetched metadata, no tracked school Canvas URL, no token printed, no Canvas writes/publishing, no student data, no real curriculum body ingestion, no runtime SQLite/database writes, no generation, embeddings, RAG, local model execution, or production writes.
- Canvas LLM Phase 9A Sandbox Metadata Fetch Scaffold (2026-07-07): `docs/programs/canvas-llm/canvas-phase-9a-sandbox-metadata-fetch-scaffold.md`; `scripts/canvas-llm-sandbox-metadata-fetch-scaffold.py`; `scripts/canvas-llm-phase-9a-status.sh`; `--canvas-llm-phase-9a-status`; `canvas_llm_phase_9a_sandbox_metadata_fetch_scaffold_complete`; dry-run scaffold only - course 24399 only, no live fetch implemented, no Canvas API/OAuth/live reads performed, no token printed, no Canvas writes/publishing, no student data, no real curriculum body ingestion, no runtime SQLite/database writes, no generation, embeddings, RAG, network integrations, or production writes.
- Canvas LLM Phase 8 Sandbox/Demo API Fetch Gate (2026-07-07): `docs/programs/canvas-llm/canvas-phase-8-sandbox-api-fetch-gate.md`; `scripts/canvas-llm-phase-8-status.sh`; `--canvas-llm-phase-8-status`; `canvas_llm_phase_8_sandbox_api_fetch_gate_complete`; gate only - no Canvas API/OAuth/live reads, no token use, no Canvas writes/publishing, no student data, no real curriculum ingestion, no runtime SQLite/database writes, no generation, embeddings, RAG, network integrations, or production writes. Demo/sandbox course 24399 remains only a future candidate until separately approved for a read-only metadata fetch.
- Canvas LLM Phase 7 Read-Only Canvas API Approval Packet (2026-07-07): `docs/programs/canvas-llm/canvas-phase-7-read-only-api-approval-packet.md`; `scripts/canvas-llm-phase-7-status.sh`; `--canvas-llm-phase-7-status`; `canvas_llm_phase_7_read_only_api_approval_packet_complete`; approval packet only - no Canvas API/OAuth/live reads, no tokens, no Canvas writes/publishing, no student data, no real curriculum ingestion, no runtime SQLite/database writes, no generation, embeddings, RAG, network integrations, or production writes. Demo/sandbox course 24399 is documented only as a future candidate for a separately approved Phase 8 read-only sandbox/demo test.
- Canvas LLM Phase 6 Fake/Local Knowledge DB Validator (2026-07-07): `docs/programs/canvas-llm/canvas-phase-6-knowledge-db-validator.md`; `scripts/canvas-llm-knowledge-db-validator.py`; `scripts/canvas-llm-phase-6-status.sh`; `--canvas-llm-phase-6-status`; `canvas_llm_phase_6_fake_local_knowledge_db_validator_complete`; read-only fake/local fixture relationship validation only - no real Canvas course IDs, Canvas API/OAuth/live reads, Canvas writes/publishing, student data, real curriculum ingestion, runtime SQLite/database writes, generation, embeddings, RAG, network integrations, or production writes.
- Canvas LLM Phase 5 Fake/Local Knowledge DB Prototype (2026-07-07): `docs/programs/canvas-llm/canvas-phase-5-fake-local-knowledge-db.md`; `docs/programs/canvas-llm/canvas-knowledge-db-query-patterns.md`; `fixtures/canvas-llm/knowledge-db/`; `scripts/canvas-llm-phase-5-status.sh`; `--canvas-llm-phase-5-status`; `canvas_llm_phase_5_fake_local_knowledge_db_complete`; docs/status/fake-local JSON only - inactive historical courses including 2024-2025 and 2025-2026 remain approval-gated, sandbox/demo Canvas courses are future-only and preferred for API testing because they can contain no student data, and Canvas API/OAuth/live reads, Canvas writes/publishing, student data, real curriculum ingestion, runtime SQLite/database writes, generation, embeddings, RAG, network integrations, and production writes remain blocked.
- Canvas LLM Phase 4 Knowledge Architecture And Pattern Catalog (2026-07-07): `docs/programs/canvas-llm/canvas-phase-4-knowledge-architecture.md`; `docs/programs/canvas-llm/canvas-knowledge-object-model.md`; `docs/programs/canvas-llm/canvas-pattern-catalog-schema.md`; `docs/programs/canvas-llm/canvas-evidence-levels-and-source-classes.md`; `docs/programs/canvas-llm/canvas-local-storage-schema-plan.md`; `fixtures/canvas-llm/knowledge-architecture/`; `scripts/canvas-llm-phase-4-status.sh`; `--canvas-llm-phase-4-status`; `canvas_llm_phase_4_knowledge_architecture_complete`; docs/status/schema/fake-local only — inactive historical courses including 2024-2025 and 2025-2026 remain approval-gated, sandbox/demo Canvas courses are future-only and preferred for API testing because they can contain no student data, and Canvas API/OAuth/live reads, Canvas writes/publishing, student data, real curriculum ingestion, runtime JSON/SQLite writes, generation, embeddings, RAG, network integrations, and production writes remain blocked.

- Canvas LLM Phase 2 Manual Evidence Intake (2026-07-07): `evidence/canvas-llm/`; `scripts/canvas-llm-manual-evidence-intake-status.sh`; `--canvas-llm-phase-2-status`; `canvas_llm_phase_2_manual_evidence_intake_complete`; manual/exported/redacted scaffold only — no automatic scanning, live Canvas, student data, or generation.

- Canvas LLM Phase 3 Manual Evidence Normalizer (2026-07-07): `scripts/canvas-llm-manual-evidence-normalizer.sh`; `scripts/canvas-llm-phase-3-status.sh`; `docs/programs/canvas-llm/canvas-phase-3-manual-evidence-normalizer.md`; `fixtures/canvas-llm/manual-evidence-packets/`; `--canvas-llm-phase-3-status`; `canvas_llm_phase_3_manual_evidence_normalizer_complete`; dry-run normalization for explicit fake/local/redacted packet fixtures only — no Canvas API/OAuth/live reads, Canvas writes, student data, real curriculum ingestion, broad scanning, generation, embeddings, RAG, network integrations, or production writes.

- Antigravity 2.0 Toolchain Evaluation Policy (2026-07-07): `docs/programs/toolchain/`; `--antigravity-evaluation-status`; `antigravity_2_evaluation_policy_complete`; documentation/status only — Antigravity remains [CANDIDATE], [SANDBOX-ONLY], [BLOCKED-IN-PRIMARY], and [MANUAL-COPY-ONLY]; no install, `agy`, active `.antigravity` config, runtime agent behavior, credentials, Canvas API/OAuth/live reads/writes, Drive/NAS/iCloud, Supabase/Firebase, production writes, or direct sandbox-to-main merge.


- Canvas LLM Phase 1 Fake/Local Validator (2026-07-07): `scripts/canvas-llm-fake-local-validator.sh`; `docs/programs/canvas-llm/canvas-phase-1-fake-local-validator.md`; `--canvas-llm-phase-1-status`; `canvas_llm_phase_1_fake_local_validator_complete`; validates only fixed fake/local fixtures under `fixtures/canvas-llm/` — no Canvas API/OAuth/live reads, Canvas writes, real Canvas validation, self-healing runtime, student data, generation, network integrations, or Supabase/Firebase.

- Canvas LLM Phase 0 Standards Foundation (2026-07-06): `docs/programs/canvas-llm/THALES_CANVAS_STANDARD.md`; `docs/programs/canvas-llm/canvas-phase-0-readiness.md`; `fixtures/canvas-llm/`; `--canvas-llm-phase-0-status`; `canvas_llm_phase_0_standards_foundation_complete`; docs/status/fake-local only — no Canvas API/OAuth/live reads, Canvas writes, self-healing runtime, student data, generation, real curriculum ingestion, network integrations, or Supabase/Firebase.

- Master Plan Reality Audit and Build-State Checklist Hardening (2026-07-06): `docs/master-plan/build-state-checklist.md`; `docs/master-plan/current-focus.md`; `docs/programs/`; `--master-plan-status`; `master_plan_reality_audit_build_state_complete`; evidence-backed status labels now distinguish BUILT, PARTIAL, DOCS-ONLY, PLANNED, BLOCKED, DEPRECATED, CANDIDATE, and UNKNOWN / NEEDS REPO AUDIT. Documentation/status only — no runtime behavior or product writes.

- Master Plan Persistence and Program Roadmap Consolidation (2026-07-06): `docs/master-plan/`; `docs/planning-inbox/`; `docs/programs/`; `--master-plan-status`; `master_plan_persistence_status_complete`; documentation/status only — no runtime behavior, live integrations, production writes, Canvas API/OAuth, Supabase/Firebase, real curriculum ingestion, student data, or generation.

- Teacher Knowledge Vault M2d First Owen-Selected Tiny Local Metadata Scan (2026-07-05): `docs/teacher-knowledge-vault/m2d-first-selected-folder-metadata-scan.md`; `assistant/teacher-knowledge-vault/m2d/`; `--teacher-knowledge-vault-m2d-selected-folder-metadata-scan`; `complete_teacher_knowledge_vault_m2d_first_selected_folder_metadata_scan`; fixed path `/Users/owen/Projects/teacher-ai-workstation-local-test/m2d-tiny-folder` only; metadata-only; M7g preview only — general folder scanning blocked.

- Teacher Knowledge Vault M2c Selected Local Folder Metadata Scan Approval Gate hardening (2026-07-05): `docs/teacher-knowledge-vault/m2d-readiness-checklist.md`; expanded M2c denial/rollback fixtures; stronger status/test wiring checks.

- Teacher Knowledge Vault M2c Selected Local Folder Metadata Scan Approval Gate (2026-07-05): `docs/teacher-knowledge-vault/m2c-selected-local-folder-approval-gate.md`; `assistant/teacher-knowledge-vault/m2c/`; `--teacher-knowledge-vault-m2c-selected-local-folder-approval-gate-status`; `complete_teacher_knowledge_vault_m2c_selected_local_folder_approval_gate`; approval gate only — M2d real selected-folder scan blocked pending explicit Owen approval and named path.

- Teacher Knowledge Vault M2b Repo-Owned Staging Metadata-Only Prototype (2026-07-05): `docs/teacher-knowledge-vault/m2b-repo-owned-staging-metadata-prototype.md`; `assistant/teacher-knowledge-vault/m2b/`; `--teacher-knowledge-vault-m2b-repo-staging-metadata-discovery`; `complete_teacher_knowledge_vault_m2b_repo_owned_staging_metadata_prototype`; repo-owned fixture staging metadata only — real selected-folder scan blocked.

- Teacher Knowledge Vault M7g Persistent Local Working Catalog Prototype (2026-07-05): `docs/teacher-knowledge-vault/m7g-persistent-working-catalog-prototype.md`; `assistant/teacher-knowledge-vault/m7g/`; `--teacher-knowledge-vault-m7g-persistent-working-catalog-import`; `complete_teacher_knowledge_vault_m7g_persistent_working_catalog_prototype`; persistent working catalog prototype from fixtures only — production/canonical catalog blocked.

- Teacher Knowledge Vault M7f Persistent Local Working Catalog Approval Gate (2026-07-05): `docs/teacher-knowledge-vault/m7f-persistent-working-catalog-approval-gate.md`; `assistant/teacher-knowledge-vault/m7f/`; `--teacher-knowledge-vault-m7f-persistent-working-catalog-approval-gate-status`; `complete_teacher_knowledge_vault_m7f_persistent_working_catalog_approval_gate`; approval gate only — M7g prototype implemented in separate mission.

- Teacher Knowledge Vault M7e Runtime Manual Import into Local Test Catalog (2026-07-04): `docs/teacher-knowledge-vault/m7e-local-test-catalog-import.md`; `assistant/teacher-knowledge-vault/m7e/`; `--teacher-knowledge-vault-m7e-local-test-catalog-import`; `complete_teacher_knowledge_vault_m7e_local_test_catalog_import`; disposable test catalog only — M7g persistent catalog runtime blocked.

- Teacher Knowledge Vault M7d Runtime Manual Import Approval Gate (2026-07-04): `docs/teacher-knowledge-vault/m7d-runtime-manual-import-approval-gate.md`; `assistant/teacher-knowledge-vault/m7d/`; `--teacher-knowledge-vault-m7d-runtime-import-approval-gate-status`; `complete_teacher_knowledge_vault_m7d_runtime_manual_import_approval_gate`; approval gate only — runtime catalog import blocked.

- Teacher Knowledge Vault M7c Manual Inventory Validator and Import Preview (2026-07-04): `docs/teacher-knowledge-vault/m7c-manual-inventory-import-preview.md`; `assistant/teacher-knowledge-vault/m7c/`; `--teacher-knowledge-vault-m7c-manual-inventory-import-preview-status`; `complete_teacher_knowledge_vault_m7c_manual_inventory_import_preview`; import preview only — runtime catalog import blocked.

- Teacher Knowledge Vault M7b Manual Source Inventory Level 1 (2026-07-04): `docs/teacher-knowledge-vault/m7b-manual-source-inventory-level-1.md`; `assistant/teacher-knowledge-vault/m7b/`; `--teacher-knowledge-vault-m7b-manual-source-inventory-status`; `complete_teacher_knowledge_vault_m7b_manual_source_inventory_level_1`; runtime manual import blocked.

- Teacher Knowledge Vault M7 Read-Only Connector Approval Packet (2026-07-04): `docs/teacher-knowledge-vault/m7-read-only-connector-approval-packet.md`; `assistant/teacher-knowledge-vault/m7/`; `--teacher-knowledge-vault-m7-connector-approval-status`; `complete_teacher_knowledge_vault_m7_read_only_connector_approval_packet`; Drive/NAS/Canvas connector implementation blocked.

- Teacher Knowledge Vault M6 Native Extraction and OCR Approval Packet (2026-07-04): `docs/teacher-knowledge-vault/m6-native-extraction-ocr-approval-packet.md`; `assistant/teacher-knowledge-vault/m6/`; `--teacher-knowledge-vault-m6-extraction-ocr-approval-status`; `complete_teacher_knowledge_vault_m6_extraction_ocr_approval_packet`; runtime extraction/OCR blocked.

- Teacher Knowledge Vault M5 Approved Organization Operations with Rollback Foundation (2026-07-04): `docs/teacher-knowledge-vault/m5-approved-organization-rollback-foundation.md`; `assistant/teacher-knowledge-vault/m5/`; `--teacher-knowledge-vault-m5-organization-rollback-status`; `complete_teacher_knowledge_vault_m5_organization_rollback_foundation`; runtime organization blocked.

- Teacher Knowledge Vault M4 Smart Rename Foundation (2026-07-04): `docs/teacher-knowledge-vault/m4-smart-rename-foundation.md`; `assistant/teacher-knowledge-vault/m4/`; `--teacher-knowledge-vault-m4-smart-rename-status`; `complete_teacher_knowledge_vault_m4_smart_rename_foundation`; runtime smart rename blocked.

- Teacher Knowledge Vault M3 Fake Duplicate Search and Resource Package Foundation (2026-07-04): `docs/teacher-knowledge-vault/m3-fake-duplicate-search-package-foundation.md`; `assistant/teacher-knowledge-vault/m3/`; `--teacher-knowledge-vault-m3-fake-duplicate-search-status`; `complete_teacher_knowledge_vault_m3_fake_duplicate_search_foundation`; runtime search blocked.

- Teacher Knowledge Vault M2 Local Discovery Approval Packet (2026-07-04): `docs/teacher-knowledge-vault/m2-local-filesystem-discovery-approval-packet.md`; `assistant/teacher-knowledge-vault/m2/`; `--teacher-knowledge-vault-m2-local-discovery-approval-status`; `complete_teacher_knowledge_vault_m2_local_discovery_approval_packet`; M2b prototype blocked.

- Teacher Knowledge Vault M0 Expansion and M1 Alignment (2026-07-04): full ADR set, expanded architecture docs, M0 sample fixtures; M1 catalog M1 aligned to expanded M0; `complete_teacher_knowledge_vault_m0_expansion_m1_alignment`; M2+ blocked.

- Teacher Knowledge Vault M1 Fake Catalog Foundation (2026-07-04): PR #254; `assistant/teacher-knowledge-vault/m1/`; `--teacher-knowledge-vault-m1-fake-catalog-status`.

- Teacher Knowledge Vault M0 Architecture Freeze (2026-07-04): `docs/teacher-knowledge-vault/`; fake fixtures; `--teacher-knowledge-vault-m0-architecture-freeze-status`; planning only — no `assistant/memory/knowledge/` population; auto-load blocked.

- Curriculum Library Setup and Manual Registry Foundation (2026-07-04): `docs/curriculum-library/`; fake fixtures; `--curriculum-library-foundation-status`; planning only — no `~/TeacherAI-Curriculum-Library/` creation.

- Classroom Timer & Stopwatch Level 3 Runtime Hardening (2026-07-04): accessibility, keyboard presets, focus rings, aria-live announcements; `--classroom-timer-stopwatch-runtime-status`. Still Level 3 only.

- Classroom Timer & Stopwatch Level 3 Runtime Prototype (2026-07-04): `apps/classroom-timer-stopwatch/`; countdown/stopwatch; Owen approved; `--classroom-timer-stopwatch-runtime-status`. Other apps blocked.

- Vibe / Wallpaper / Widgets Planning Gate (2026-07-04): `docs/vibe-wallpaper-widgets/`; fake/local examples; `--vibe-wallpaper-widgets-planning-status`. Planning/docs/status/tests only; widget install, shortcut install/execution, wallpaper change, Mac system change, Homebrew install, app execution, external integrations, AI runtime behavior, and production writes blocked.

- App Runtime Approval Gate Program (2026-07-04): shared gate; readiness matrix; Timer only Level 3 approved.

- Classroom Timer & Stopwatch Planning Lane (2026-07-04): Tier 1 single-app planning; fake presets; `--classroom-timer-stopwatch-planning-status`. Owen selected classroom timer first; runtime blocked.

- App Ecosystem Inventory and Prototype Build List Program (2026-07-03): 52-app inventory; risk tiers; `--app-ecosystem-inventory-status`; classroom priority packet updated. No runtime activation.

- Owen Architecture Decision Packet Program (2026-07-03): six decision packets; main index; `--owen-architecture-decision-packets-status`. Owen owns decisions; no runtime activation.

- Agent Builder Compatibility and External Tool Governance Program (2026-07-03): builder classification; safe trial checklist; mission proof template; `--agent-builder-compatibility-governance-status`. No tool install or CoS agent launch.

- Whole-System Coherence Maintenance (2026-07-03): coherence maintenance — stale count fixes; expected WARNs discoverability; safe enhancement backlog; `--whole-system-coherence-status`. No runtime activation.

- Curriculum Manual Metadata / Markdown Frontmatter Planning Program (2026-07-03): frontmatter planning complete — `docs/curriculum-manual-metadata-frontmatter-planning.md`; field idea table; fake illustrations; `--markdown-frontmatter-planning-status`. No schema, parser, or validator.

- Gemini Discovery & Classification External Planning Intake (2026-07-03): filed memo at `docs/external-planning/discovery-classification-memo.md`; theme classification; blocked runtime boundaries; `--gemini-discovery-classification-intake-status`. No schemas, discovery runtime, or Gemini API.

- Classroom Utility Per-App Mission Templates (2026-07-03): canonical mission template; candidate matrix; 9 per-app planning templates; student-data boundaries; fake fixtures; `--classroom-utility-templates-status`. No runtime apps or student data.

- A4–A7 Fixture Optional-Field Enrichment (2026-07-03): fake/local optional fields in `local-registry.json`; negative fixtures; `docs/curriculum-builder-registry-a4-a7-fixture-evidence.md`; targeted WARNs 7 → 0. No ingestion or registry mutation.

- Presentation Engine Renderer Foundation Planning (2026-07-03): `docs/presentation-engine-renderer-foundation.md`; static interface plan; blocked runtime boundaries; fake/local fixtures; `--presentation-engine-renderer-foundation-status`. No runtime rendering, export, or generation.

- Whole-System Master Roadmap Build-State Report (2026-07-03): `docs/whole-system-master-roadmap-build-state-report.md`; `--whole-system-master-roadmap-status`; 15-lane evidence classification; next safe lane selector; blocked gates summary; production registry parked-state reference. No runtime activation.

- Lane-Review Hardening Sprint (2026-07-02): health/updater boundary banners, check-only updater guardrails, Mac E1/F1 cross-links, Canvas frozen banner, Lovable no-API guardrails, R0+D1 cross-links, routing matrix version stamp, operating modes discovery banner, ABE sprint queue template, 3D planning-only banner, consolidated guardrail tests. No runtime activation.

- Post-#218 Safe Work Mega Run (2026-07-02): Owen decision worksheet, post-decision map, metadata pilot planning, status banner hardening, Level 2 review sync, expected WARN global/component clarity. No writes.

- Governance-First Production Registry Foundation (2026-07-02): CB-PROD-GOV docs, candidate path skeleton, `--curriculum-production-registry-governance-status`, guardrail tests. Blocked writes; Owen checklist items still pending.

- Owen § J Production Registry Review Packet (2026-07-02): `docs/curriculum-builder-production-registry-owen-review-packet.md` — decision table, categories, non-approval language. Product-decision wall documented. No production writes.

- Master Build Plan Safe Autopilot (2026-07-02): registry lane aggregate includes source readiness + Owen § J checklist; `--curriculum-production-registry-owen-checklist-status`; F1 fake catalog index; CAL1 prototype inventory template + G1 boundary; classroom utility blocked intake doc; dry-run promotion banner. Documentation/status only.

- Curriculum Source Readiness + Fake Metadata Inventory Foundation (2026-07-02): boundary plan, fake schema/fixtures, `--curriculum-source-readiness-status`, negative guardrail tests, external planning intake map, Program B vs CLI surface map. No real curriculum ingestion.

- Autonomous Backlog Implementation Sprint (2026-07-02): `--governance-lane-status`, `--workstation-ops-lane-status`, status-banner hardening, negative non-mutation guardrail tests. Ledger items moved from proposed to implemented. Documentation/status only.

- Autonomous Build Engine Safe Work Sprint (2026-07-02): fifteen Level 2 lane reviews (`docs/proposals/lane-reviews/`), proposal folder structure (Class H), dry-run→fixture promotion planning spec, Safe Work Class H in ABE governance. All program lanes `reviewed` in roadmap § Program Lane Status. Documentation/status only — no runtime activation.

- Three-Level Discovery Governance established: operating modes § discovery levels, unified proposal ledger schema, Level 2/3 mission templates, program lane_status in roadmap (`docs/cursor-operating-modes-and-approval-gates.md`). Documentation/status only.

- Curriculum Builder metadata contract schemas Programs A4–A7 complete: resource, source reference, review state, and lesson link contract docs, inactive samples, `--curriculum-contracts-status`, status script, tests (`docs/curriculum-builder-canonical-contract-schemas.md`). Read-only planning only.

- Cursor Operating Modes and Proposal Governance Foundation complete: operating modes doc, domain boundaries doc, proposal ledger, `--cursor-operating-modes-status`, status script, tests (`docs/cursor-operating-modes-and-approval-gates.md`). Documentation/status only.

- Teacher Workstation System Updater Program I complete: architecture doc, `--system-update-check`, `--system-update-plan`, update planning scripts, tests (`docs/teacher-workstation-system-updater-foundation.md`). Read-only planning only.

- Teacher Workstation Health Monitor Program H complete: architecture doc, `--system-health`, `--workstation-health`, health status script, tests (`docs/teacher-workstation-health-monitor-foundation.md`). Read-only observe/report only.

- Chief of Staff v1 Agent Core Program B complete: daily operations, closeout, approval/blocker queues, mode status, Program B closure (`docs/chief-of-staff-v1-program-b-closure.md`). Commands: `--daily-status`, `--closeout`, `--approval-queue`, `--blocker-queue`, `--mode-status`. Read-only only.

- Chief of Staff v1 Agent Core Program B1: agent core docs, command surface manifest, `--commands`, `--chief-of-staff-v1-status`, operating model, proof workflow (`docs/chief-of-staff-v1-foundation.md`). Read-only foundation only.

- Long-term future programs planning index (`docs/long-term-future-programs-roadmap.md`): standardized Future / Approval-Gated / Planning Only entries for all approved future programs. Documentation/status only.

- Expanded Master Plan gap-fill: CoS future capabilities (approval/blocker queues, health summary), Canvas Manual Restart staged sequence (C0–C6), integration staging model (G0–G5), capability map updates. Documentation/status only.

- Long-term Master Build Plan formalization: capability map, AI tool routing matrix, Health Monitor, System Updater, 3D Builder Workshop Agent, expanded program sequence in `docs/master-build-roadmap.md`. Documentation/status only — no activation.

- Renderer Foundation v1 (Phase 3 Workstream C): interface/status foundation complete (`docs/renderer-v1-foundation.md`). Input readiness manifest, fail-safe rules, and Chief of Staff integration active. No renderer implementation.

- Chief of Staff command launcher / status dashboard.
- Lesson planning workspace scaffold.
- Developer Mode project templates.
- Lesson brief helper.
- Lesson activity and assessment helper.
- Lesson pack status and planner.
- Lesson brief queue integration after human review.
- Single-slug lesson review view.
- Align next recommended PR.
- Review notes template.
- Safe local document indexing plan.
- Chief of Staff command launcher / status dashboard refinement.
- Dashboard polish and command grouping follow-up.
- Appearance & Vibe automated wallpaper/photo curator plan.
- Wallpaper/photo rotation folder design.
- Wallpaper/photo dry-run folder validator.
- Wallpaper/photo manual folder creation helper.
- Wallpaper/photo metadata schema and sample records.
- Wallpaper/photo temp queue rules.
- Wallpaper/photo queue file format and dry-run validator.
- Wallpaper/photo Approve/Dismiss UI design.
- Wallpaper/photo image processing rules.
- Wallpaper/photo local automation scheduler plan.
- Wallpaper/photo approved-source fetcher plan.
- Wallpaper/photo source allowlist foundation.
- Wallpaper/photo simulated approved-source discovery plan.
- Wallpaper/photo live local review UI prototype plan.
- Wallpaper/photo image processor foundation.
- Wallpaper/photo scheduler foundation.
- Wallpaper/photo notification foundation.
- Wallpaper/photo rotation handoff and safety audit.
- Return to Chief of Staff / Teacher Workstation core.
- Chief of Staff dashboard readability pass.
- Chief of Staff command map cleanup.
- Chief of Staff help examples polish.
- Chief of Staff workflow quick-start guide.
- Dashboard section summary polish.
- Teacher planning command organization.
- Lesson review workflow polish.
- Review notes workflow polish.
- Local document indexing follow-up.
- Project memory cleanup.
- Testing/checklist consolidation.
- Command/check bundle reference polish.
- Lesson-planning template readiness polish.
- Lesson-planning placeholder template skeleton and placeholder template registry scaffold.
- Lesson-planning placeholder readiness closeout (PR #125).
- Curriculum Builder planning stack (PRs #107–#124): complete and parked for now.
- Repo-wide parked tracks and active status map (PR #128).
- Active priorities and build queue handoff alignment (PR #129).
- Prompt pack post-parked-tracks stale-reference alignment (PR #130).
- Chief of Staff command surface status alignment (PR #131).
- Chief of Staff status command consistency audit (PR #132).
- Curriculum Builder next-stage readiness audit (PR #133).
- Curriculum Builder manual registry schema planning (PR #134).
- Curriculum Builder manual registry sample proof plan (PR #135).
- Curriculum Builder manual registry sample proof (PR #136).
- Curriculum Builder static sample validation plan (PR #137).
- Curriculum Builder static sample validation checks (PR #138).
- Curriculum Builder sample format decision (PR #139).
- Curriculum Builder CSV placeholder sample plan (PR #140).
- Curriculum Builder CSV placeholder sample artifact (PR #141).
- Curriculum Builder CSV static validation maintenance (PR #142).
- Curriculum Builder Markdown/CSV alignment proof (PR #143).
- Teacher App Designer / Canvas LLM local-first foundation (PR #144).
- Canvas LLM placeholder schema and approval states (PR #145).
- Canvas LLM manual export package placeholder plan (PR #146).
- Canvas LLM manual export review checklist (PR #147).
- Canvas LLM manual completion status placeholder plan (PR #148).
- Canvas LLM weekly export bundle placeholder plan (PR #149).
- Canvas LLM planning foundation capstone (PR #150).
- Canvas LLM planning foundation closure audit (PR #151).
- Canvas LLM planning foundation index and freeze (PR #152).
- Canvas LLM frozen foundation handoff snapshot (PR #153).
- Canvas LLM stop marker and Curriculum Builder return handoff (PR #154).
- Curriculum Builder output contract planning foundation (PR #155).
- Curriculum Builder static source registry plan (PR #157).
- Canvas LLM section completion audit and closure (PR #159).
- Curriculum Builder section completion audit and closure (PR #162).
- Implementation approval gate and track intake foundation (PR #164).
- Engineering Constitution Phase 2 transition (PR #166).
- Curriculum Registry v0 manual metadata foundation (Phase 2 Mission 1).
- Curriculum Output Contract v0 bounded validator (Phase 2 Mission 2).
- Registry–Contract Binding v0 (Phase 2 Mission 3).
- Teacher Script Contract Schema v0 (Phase 2 Mission 4).
- Worksheet Contract Schema v0 (Phase 2 Mission 5).
- Review Game Contract Schema v0 (Phase 2 Mission 6).
- Canvas Export Package Contract Schema v0 (Phase 2 Mission 7).

## Curriculum Builder v1 Foundation Status

Curriculum Builder v1 foundation is complete for the approved Phase 2 scope. See `docs/curriculum-builder-v1-foundation.md`. All five output contract types are canonical; registry, binding, validation, tests, and Chief of Staff integration are active. Renderers, generation, real registry records, and integrations remain approval-gated.

## Renderer Foundation v1 Status

Renderer Foundation v1 is complete for the approved Phase 3 interface/status scope. See `docs/renderer-v1-foundation.md` and `docs/renderer-input-readiness-v0.md`. Interface manifests, input readiness manifest, validators, and Chief of Staff/dashboard integration are active. No renderer implementation, HTML/PDF generation, or exported artifacts exist.

## Lovable Classroom App Builder Integration Status

**Classification:** Future / Approval-Gated

Planning only — not connected. Chief of Staff may eventually route approved classroom-app ideas into Lovable for teacher tools, mini-apps, review games, dashboards, and workflow helpers. Chief of Staff must not become Lovable; it decides, validates, routes, tracks, and provides status only.

See `docs/master-build-roadmap.md` Program G1 and `assistant/model-routing.md`. No Lovable API, OAuth, credentials, network calls, app generation, deployment, automation, or student-facing app generation is active.

## Master Build Roadmap Status

Canonical program roadmap is active (`docs/master-build-roadmap.md`). Phase 3 foundations complete. Chief of Staff Program B, Health Monitor H, System Updater I, AI Tool Routing, Local LLM D1, Mac Workstation E1, Widget and Shortcut Builder F1, Classroom App Lab CAL1, Lovable G1, 3D Builder J1, Cursor Operating Modes governance, Autonomous Build Engine governance (CB-AUTO-GOV), Curriculum Builder metadata contract schemas A4–A7, Registry v0.2 dry-run (CB-IMPL-1), Registry v0.2 local foundation lane CB-IMPL-2–4, production registry workflow planning brief (CB-PROD-PLAN), and registry hardening bundle (CB-REG-HARDEN) complete. Production registry implementation remains approval-gated — Owen checklist required.

Companion docs: `docs/teacher-workstation-capability-map.md`, `docs/ai-tool-routing-matrix.md`, `docs/3d-builder-workshop-agent-roadmap.md`.

## Long-Term Master Plan Status

Roadmap formalization complete for documentation/status only. No integrations, Mac changes, LLM installs, APIs, widgets, shortcuts, 3D generation, or automation activated.

## Engineering Constitution Status

Canonical engineering authority: `docs/engineering-constitution.md`. Phase 2 transition — engineering governance active; implementation approval-gated by default.

## Implementation Approval Gate Status

Repo-wide implementation approval gate is active. No implementation is approved by default. See `docs/implementation-approval-gate.md`. Track-specific gates remain required (Curriculum Builder, Canvas LLM freeze/stop marker).

## Canvas LLM Foundation Status

Canvas LLM docs/status foundation is complete for now. Runtime/export/API/generation work is frozen unless separately and explicitly approved. final handoff snapshot recorded. stop marker active. section completion audit recorded. Recommended next focus: Curriculum Builder foundation.

## Canvas Package Contract v0 Status

Canvas Export Package Contract Schema v0 is active (Phase 2 Mission 7). See `docs/curriculum-canvas-package-contract-v0.md`. Fifth canonical output contract with fictional module placeholders; read-only validation only. No Canvas API, package building, or publishing.

## Review Game Contract v0 Status

Review Game Contract Schema v0 is active (Phase 2 Mission 6). See `docs/curriculum-review-game-contract-v0.md`. Fourth canonical output contract with fictional round placeholders; read-only validation only. No game generation or interactive runtime.

## Worksheet Contract v0 Status

Worksheet Contract Schema v0 is active (Phase 2 Mission 5). See `docs/curriculum-worksheet-contract-v0.md`. Third canonical output contract with fictional exercise placeholders; read-only validation only. No worksheet generation, PDF output, or renderers.

## Teacher Script Contract v0 Status

Teacher Script Contract Schema v0 is active (Phase 2 Mission 4). See `docs/curriculum-teacher-script-contract-v0.md`. Second canonical output contract with fictional teacher script sections; read-only validation only. No script generation, renderers, or runtime execution.

## Registry–Contract Binding v0 Status

Registry–Contract Binding v0 is active (Phase 2 Mission 3). See `docs/curriculum-binding-v0.md`. Read-only lookup and consistency validation between Registry v0 and Output Contract v0. Optional alignment WARNs only. No lesson generation, renderers, ingestion, APIs, OAuth, network calls, or student data.

## Curriculum Output Contract v0 Status

Curriculum Output Contract v0 is active (Phase 2 Mission 2). See `docs/curriculum-output-contract-v0.md`. Bounded read-only contract validation with one canonical Direct Instruction slide deck contract and four placeholder contracts. Registry ID references validated against Registry v0. No lesson generation, renderers, HTML/PDF, Canvas package building, ingestion, APIs, OAuth, or student data.

## Curriculum Registry v0 Status

Curriculum Registry v0 is active (Phase 2 Mission 1). See `docs/curriculum-registry-v0.md`. Local-first read-only manual metadata registry with deterministic validation. Fictional placeholder records only. No scanning, ingestion, RAG, lesson generation, APIs, OAuth, or student data.

## Curriculum Builder Registry v0.2 Dry-Run Status (CB-IMPL-1)

Registry v0.2 manual entry dry-run is active. See `docs/curriculum-builder-registry-v0-2-manual-entry-dry-run.md`. Fake candidate validation only; no registry writes.

## Curriculum Builder Registry v0.2 Local Foundation Lane (CB-IMPL-2–4)

Registry v0.2 local foundation lane complete. See `docs/curriculum-builder-registry-v0-2-lane-closure.md`. Fake fixture records, metadata preview renderer, and local retrieval hooks; no production writes, no real curriculum, no generation.

## Curriculum Builder Production Registry Workflow Planning (CB-PROD-PLAN)

Production registry workflow planning brief complete. See `docs/curriculum-builder-production-registry-workflow-planning-brief.md`. `--curriculum-production-registry-planning-status` read-only proof only. Production writes, active `--write`, real metadata intake, and integrations remain blocked until Owen completes approval checklist.

## Curriculum Builder Registry Hardening Bundle (CB-REG-HARDEN)

Registry authority map, aggregate lane status, and A4–A7 fixture schema cross-validation complete. See `docs/curriculum-builder-registry-authority-map.md`. `--curriculum-registry-lane-status` and `--curriculum-registry-a4-a7-fixture-schema-status` read-only only. No production writes or fixture promotion.

## Autonomous Build Engine Governance (CB-AUTO-GOV)

Autonomous Build Engine governance foundation complete. See `docs/cursor-autonomous-build-engine.md`. `--autonomous-build-engine-status` read-only proof; continuation loop, safe work classes, exhaustion rules. Expected registry WARNs: `docs/curriculum-builder-registry-expected-warns.md`. No runtime activation.

## Curriculum Builder Foundation Status

Curriculum Builder planning foundation is complete for now. Registry v0, Output Contract Schema v0, Registry–Contract Binding v0, and Teacher Script Contract Schema v0 are active under Phase 2 Missions 1–4. Ingestion, live resolution, renderers, and generation work remain approval-gated unless separately and explicitly approved. section completion audit recorded. Recommended next focus: additional canonical contract schemas with explicit intake.

## Current PR

Previously parked — start from `docs/phase-1-chief-of-staff-status-audit.md` — Repo-Wide Parked Tracks and Active Status Map.

Engineering Constitution Phase 2 transition is complete (PR #166). See `docs/engineering-constitution.md`. Canonical engineering authority active.

Implementation approval gate and track intake foundation is complete (PR #164). See `docs/implementation-approval-gate.md`. Gate active; no implementation approved by default.

Curriculum Builder section completion audit and closure is complete (PR #162). See `docs/curriculum-builder-section-completion-audit.md`. Planning foundation section-complete; Registry v0 activation documented.

Curriculum Registry v0 manual metadata foundation is active (Phase 2 Mission 1). See `docs/curriculum-registry-v0.md`. Read-only validation only; no ingestion or generation.

Curriculum Output Contract v0 bounded validator is active (Phase 2 Mission 2). See `docs/curriculum-output-contract-v0.md`. Read-only contract validation only; no generation or rendering.

Registry–Contract Binding v0 is active (Phase 2 Mission 3). See `docs/curriculum-binding-v0.md`. Read-only lookup and consistency validation only.

Canvas LLM section completion audit and closure is complete (PR #159). See `docs/canvas-llm-section-completion-audit.md`. Stop marker remains active.

Curriculum Builder static source registry plan is complete (PR #157). See `docs/curriculum-builder-static-source-registry-plan.md`.

Curriculum Builder output contract planning foundation is complete (PR #155). See `docs/curriculum-builder-output-contract-foundation.md`.

Lesson-planning: placeholder skeleton and registry exist and pass readiness checks. Future follow-ons are documentation/status-only unless explicitly approved. Static template schema planning remains planning-only.

Curriculum Builder: planning foundation section-complete (PR #162). Output contract planning foundation complete (PR #155). Static source registry plan complete (PR #157). Implementation requires approval gate and completed decision intake.

Appearance & Vibe wallpaper/photo curator foundation stack: complete for now.
Live curator implementation: not started.

## Next PR

Pause active lesson-planning implementation.

Future lesson-planning follow-ons are documentation/status-only unless explicitly approved. Static template schema planning remains planning-only and must not activate schema file, validator, or generation behavior.

## Next Recommended PRs

1. Pause lesson-planning implementation; optional documentation/status-only follow-ons only with explicit approval.
2. Later: permissioned Gmail/Drive integrations.
3. Later: Lovable Classroom App Builder Integration (approval-gated; Chief of Staff routing concept only until explicit mission).
4. Later: secrets/capability broker.

## Parked / Future

- Repo-wide parked tracks and active status map: `docs/phase-1-chief-of-staff-status-audit.md` — Repo-Wide Parked Tracks and Active Status Map.
- 3D Design Factory Agent: Parked until Chief of Staff and Teacher Workstation foundations are mature. Master plan program name: **3D Builder Workshop Agent** (`docs/3d-builder-workshop-agent-roadmap.md`). Planning only.
- Appearance & Vibe: Automated Wallpaper and Photo Curator (foundation stack complete for now; live curator not started; paused while returning to Chief of Staff / Teacher Workstation core). Status audit: `docs/phase-1-chief-of-staff-status-audit.md` — Appearance & Vibe Wallpaper/Vibe Status Audit.

## Open Threads

- Reddit API approval pending.
- Unsplash real candidates pending.
- Photos widget manual setup pending, if still true.
- Spotify automation pending.
- Vibe Panel pending.
- Gmail/Drive/email integrations permission-gated.
- Lovable Classroom App Builder Integration: planning only — future / approval-gated; see `docs/master-build-roadmap.md` Program G1. Not connected.
- Secrets/capability broker reserved for a later phase.
- OpenSCAD optional warning may remain unless Owen chooses to install it.
- Phase 26 test local-state isolation hardening is tracked separately as a proposed test-hardening improvement in `docs/proposals/index.md`; do not reopen PR #507 to address it.

## Rule

This build queue should be updated after major PRs merge.

## Canvas Phase 2 Closure

Build queue Canvas Phase 2 closure: manual/exported/redacted evidence intake scaffold added for local-only Canvas LLM evidence preparation. No Canvas API/OAuth/live reads, Canvas writes, student data, automatic scanning, network access, generation/runtime behavior, Supabase, or Firebase.
