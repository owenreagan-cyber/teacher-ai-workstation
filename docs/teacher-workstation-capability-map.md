# Teacher Workstation Capability Map

Last updated: 2026-12-20

```text
Status: documentation/status only
Authority: companion to docs/master-build-roadmap.md
Implementation approval status: not approved by default
```

## Purpose

This document is the **canonical capability map** for Teacher AI Workstation. It lists all major systems and future capabilities in one place with consistent status labels.

Cross-references:

- Agent quick-start: `AGENTS.md`
- Master program sequence: `docs/master-build-roadmap.md` §4
- AI tool roles: `docs/ai-tool-routing-matrix.md`, `assistant/model-routing.md`
- Long-term future programs: `docs/long-term-future-programs-roadmap.md`

## Status Labels

| Label | Meaning |
| --- | --- |
| **planned** | Documented future capability; no foundation artifacts |
| **foundation complete** | Docs, interfaces, validators, or status proof exist; no runtime |
| **integrated / merged** | Implementation independently certified and merged to `main`; separate production/operational approval gates may remain |
| **implemented read-only** | Operational read-only checks or local-first proof surfaces |
| **write-capable** | Approved writes under explicit human/approval gates |
| **active integration** | Live external connection approved and bounded |
| **automated** | Background or unattended behavior approved and bounded |
| **production** | Teacher-reviewed daily-use capability with proof on `main` |

## Central Control Plane

| Capability | Status | Notes |
| --- | --- | --- |
| Chief of Staff CLI | implemented read-only | `bin/chief-of-staff`; status/orchestration |
| Chief of Staff dashboard | implemented read-only | PASS/WARN/FAIL health surface |
| Project memory / intake | implemented read-only | Local memory; human-reviewed |
| Proof runner | implemented read-only | `scripts/run-workstation-proof.sh` |
| Command surface index (`--commands`) | **foundation complete** | Program B |
| Chief of Staff v1 Agent Core | **foundation complete** | Program B — see `docs/chief-of-staff-v1-program-b-closure.md` |
| Next-action recommendation | implemented read-only | `--next-action` |
| Daily status / closeout | **implemented read-only** | `--daily-status`, `--closeout` (Program B2/B3) |
| Approval / blocker queues | **implemented read-only** | `--approval-queue`, `--blocker-queue` (Program B4) |
| Mode awareness (conceptual) | **implemented read-only** | `--mode-status` (Program B5); no Mac changes |
| Cursor operating modes governance | **implemented read-only** | `--cursor-operating-modes-status`; approval gates + proposal ledger |
| AGENTS.md governance | **implemented read-only** | `AGENTS.md`; `--agents-governance-status`; global guidance — not implementation approval |
| Autonomous Build Engine governance | **implemented read-only** | `--autonomous-build-engine-status`; continuation loop + exhaustion rules |
| Governance lane aggregate status | **implemented read-only** | `--governance-lane-status`; operating modes + ABE + proposal folders |
| Whole-system master roadmap build-state report | **implemented read-only** | `--whole-system-master-roadmap-status`; 15-lane posture + next safe lane selector |
| Daily briefing (AI) | planned | Approval-gated |
| Tool routing surface | implemented read-only | `--model-routing-status`; matrix at `docs/ai-tool-routing-matrix.md` |
| Health summary | planned | Aggregated report via Program H |

**Architecture rule:** Chief of Staff is the central agent/control plane. It coordinates, validates, routes, tracks, and reports. It does not become external builders (Lovable, renderers, 3D tools, Canvas runtime).

## Curriculum and Content Foundations

| Capability | Status | Notes |
| --- | --- | --- |
| Engineering Constitution / Approval Gate | foundation complete | Active governance |
| Curriculum Builder v1 | foundation complete | Registry, 5 output contracts, binding, validation |
| Curriculum Builder metadata contracts A4–A7 | implemented read-only | `--curriculum-contracts-status`; inactive planning schemas |
| Curriculum Builder Registry v0.2 dry-run (CB-IMPL-1) | implemented read-only | `--curriculum-registry-dry-run-status`; fake candidates only; no writes |
| Curriculum Builder Registry v0.2 local records (CB-IMPL-2) | implemented read-only | `--curriculum-registry-records-status`; fake fixture registry only |
| Curriculum Builder Registry v0.2 renderer preview (CB-IMPL-3) | implemented read-only | `--curriculum-registry-renderer-status`; metadata preview only |
| Curriculum Builder Registry v0.2 retrieval hooks (CB-IMPL-4) | implemented read-only | `--curriculum-registry-retrieval-status`; fake lookup only |
| Curriculum Builder production registry planning (CB-PROD-PLAN) | implemented read-only | `--curriculum-production-registry-planning-status`; planning brief only; no writes |
| Production registry post-first-record hardening | implemented read-only | sentinel semantics, negative validator tests, next-gate classification |
| Production registry next-gate decision packet | implemented read-only | `--curriculum-production-registry-next-gate-status`; options blocked; Owen decision required |
| Production registry first governed record | implemented read-only | `--curriculum-production-registry-first-record-status`; exactly one manual metadata record; write tooling blocked |
| Production registry metadata pilot execution planning | implemented read-only | `--curriculum-production-registry-metadata-pilot-plan-status`; one-record protocol; first record executed |
| Production registry empty-file shell | implemented read-only (historical) | `--curriculum-production-registry-empty-file-status`; pre-write empty shell baseline |
| Production registry metadata boundary refinement | implemented read-only | `--curriculum-production-registry-metadata-boundary-status`; field contracts and guardrails; no record mutation |
| Owen § J production registry checklist tracker | implemented read-only | `--curriculum-production-registry-owen-checklist-status`; 11 approved, 0 deferred |
| Production registry Phase 2 preflight | implemented read-only | `--curriculum-production-registry-phase-2-preflight-status`; audit/rollback readiness; no mutation |
| Owen § J decision worksheet + post-decision map | implemented read-only | `docs/curriculum-builder-production-registry-owen-decision-worksheet.md`; routing table; governance batch recorded; no implied write approval |
| Metadata pilot planning boundary (no intake) | implemented read-only | `docs/curriculum-builder-metadata-pilot-planning-boundary.md`; fake examples only |
| Manual metadata boundary | implemented read-only | `docs/curriculum-builder-manual-metadata-boundary.md`; field taxonomy; no real records |
| Governance-first production registry (CB-PROD-GOV) | implemented read-only | `--curriculum-production-registry-governance-status`; blocked-write proof; candidate skeleton |
| Curriculum Builder Registry authority map + lane hardening | implemented read-only | `--curriculum-registry-lane-status` (includes source readiness + Owen checklist); `--curriculum-registry-a4-a7-fixture-schema-status` (0 targeted WARN); see authority map + A4–A7 evidence doc |
| Instructional Artifact Quality System | **complete (Phases 1–3)** | `--artifact-quality-status`; mechanical + visual + educational layout preflight; no classroom auto-approval |
| Curriculum Production Engine | foundation complete | `--curriculum-production-status`; lesson models, registry, validators; no generation or curriculum scanning |
| Manual Curriculum Intake Workflow | **complete (Phase 5)** | `--lesson-package-status`; manual intake → Lesson Package Plan; no artifact generation |
| Lesson Specification & Blueprint System | **complete (Milestone 2)** | `--lesson-blueprint-status`; review packet, consistency, registries, blueprints; no generation |
| Future artifact generation | planned | Presentation, guided notes, worksheet, teacher script, package assembly — blocked |
| Curriculum Source Readiness (fake metadata inventory) | implemented read-only | `--curriculum-source-readiness-status`; fake fixtures only; no real ingestion |
| Whole-system coherence maintenance | implemented read-only | `--whole-system-coherence-status`; audit + safe enhancement backlog |
| Agent builder compatibility governance | implemented read-only | `--agent-builder-compatibility-governance-status`; external tool classification; no CoS agent launch |
| Owen architecture decision packets | implemented read-only | `--owen-architecture-decision-packets-status`; six decision packets; Owen owns choices |
| App ecosystem inventory | implemented read-only | `--app-ecosystem-inventory-status`; 52-app inventory; prototype build tiers |
| Classroom Timer & Stopwatch planning | implemented read-only | `--classroom-timer-stopwatch-planning-status`; Tier 1 planning lane; runtime blocked |
| App ecosystem planning lanes program | implemented read-only | `--app-ecosystem-planning-lanes-status`; Tier 1–3 aggregate (27 lanes); runtime blocked |
| App runtime approval gate | implemented read-only | `--app-runtime-approval-gate-status`; 1 runtime approved (Timer only) |
| Classroom Timer & Stopwatch runtime | implemented read-only | `--classroom-timer-stopwatch-runtime-status`; Level 3 local prototype |
| Markdown frontmatter / manual metadata planning | implemented read-only (planning) | `--markdown-frontmatter-planning-status`; field ideas only; no parser/validator |
| Gemini discovery/classification external planning intake | implemented read-only | `--gemini-discovery-classification-intake-status`; filed memo + classification; no runtime discovery |
| Production registry writes / real records | planned | Approval-gated — Owen checklist required; `--curriculum-registry-write` blocked |
| Lesson Planning Foundation | foundation complete | Phase 3 Workstream A |
| Curriculum Library Foundation | foundation complete | Phase 3 Workstream B |
| Renderer Foundation v1 | foundation complete | Interface/status only; no renderers |
| Presentation Engine renderer foundation | foundation complete (planning) | `--presentation-engine-renderer-foundation-status`; classroom display planning only; no rendering |
| Local Retrieval Foundation v0 | foundation complete | Planning/interfaces; no engines |
| Integration Planning Foundation v0 | foundation complete | Drive/Canvas/OAuth planning; inactive |
| Real registry records | planned | Approval-gated |
| Teacher-reviewed renderers | planned | Per-contract intake |
| Lesson generation | planned | Human-reviewed only when approved |
| Local retrieval engines | planned | Non-RAG first |

## AI and Model Surfaces

| Capability | Status | Notes |
| --- | --- | --- |
| AI Tool Routing Matrix | foundation complete | `docs/ai-tool-routing-foundation.md` |
| Model routing policy | foundation complete | `assistant/model-routing.md` |
| Local LLM / Ollama workstation | implemented read-only | `--local-llm-workstation-status`; Program D1 foundation |
| Cloud API routing (OpenAI/Anthropic/Google) | planned | Blocked until explicit approval |
| Automated model selection | planned | Chief of Staff routing concept only |

## Workstation Operations

| Capability | Status | Notes |
| --- | --- | --- |
| Teacher Workstation Health Monitor | **implemented read-only** | Program H — `--system-health` |
| Teacher Workstation System Updater | **implemented read-only** | Program I — `--system-update-check` |
| Workstation ops lane aggregate status | **implemented read-only** | `--workstation-ops-lane-status`; Health H + Updater I |
| Widget catalog | implemented read-only | `--widget-shortcut-status`; Program F1 foundation |
| Shortcut catalog | implemented read-only | `--widget-shortcut-status`; Program F1 foundation |
| Vibe / Wallpaper / Widgets planning gate | implemented read-only | `--vibe-wallpaper-widgets-planning-status`; planning/docs/status/tests only; no install/runtime/Mac changes |
| Classroom App Lab / Prototype Rescue | implemented read-only | `--classroom-app-lab-status`; CAL1 foundation |
| Classroom Utility per-app mission templates | implemented read-only (planning) | `--classroom-utility-templates-status`; templates + matrix; no runtime apps |
| Mac teacher modes | implemented read-only | `--mac-workstation-status`; Program E1 foundation |
| Wallpaper / appearance | foundation complete | Planning stack; live curator not started |

## External Builders and Integrations

| Capability | Status | Notes |
| --- | --- | --- |
| Lovable classroom app builder | implemented read-only | `--lovable-status`; Program G1 foundation |
| Canvas LLM manual export | foundation complete | Frozen/stopped historical planning boundary; Program C |
| Canvas announcement and assignment infrastructure (PR #507) | **integrated / merged (software)** | Merge `ba6445f697077135a9bca53894b74aef34d7381c`; certified head `3a8f28be3f9a86c3e4b6d176fb51a2c23038a909`; independent DeepSeek certification passed; CI runs `50642828078` and `50648664175` PASS; assignment policy/routing, Phase 22/23/26 alignment, announcement monitoring/scheduling/lifecycle/write-ledger protections, historical-clock isolation, CI safety tests, and Phase 23/26 artifact reconciliation integrated. **Software only — no live Canvas calls/mutations and no real announcements or assignments published; production publishing remains approval-gated.** Record: `docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md` |
| Google Drive / Gmail / Canvas API | planned | Last-stage integrations; Program G; production Canvas publishing separately approval-gated |
| OAuth / secrets broker | planned | Phase 0F; blocked |
| Integration staging (G0–G5) | foundation complete | Documentation/dry-run only; see Program G |

## Integrations and Automation (Staged)

| Stage | Status | Notes |
| --- | --- | --- |
| G0 Documentation only | foundation complete | Roadmaps, inactive manifests |
| G1 Manual links | planned | Browser profiles; paste-only |
| G2 Local dry-run | foundation complete | Integration planning foundation v0 |
| G3 Read-only integration | planned | Blocked |
| G4 Write integration | planned | Blocked |
| G5 Automation | planned | Blocked |

## 3D Builder Workshop Agent

| Capability | Status | Notes |
| --- | --- | --- |
| 3D Builder Workshop Agent | implemented read-only | `--3d-builder-status`; Program J1 foundation |
| 3d-agent readiness stack | foundation complete | `3d-agent/` policies/workflows; parked |
| Builder Brain / asset library | planned | Rules and scorecards first; no training |
| CAD generation / slicing / printing | planned | Blocked until explicit missions |

Legacy name **3D Design Factory Agent** remains in parked-track status strings; the master plan program name is **3D Builder Workshop Agent**. See `docs/3d-builder-workshop-agent-roadmap.md`.

## Non-Activation

This capability map is Markdown planning text only. It does not activate integrations, Mac changes, LLM installs, APIs, widgets, shortcuts, 3D generation, slicing, printing, automation, or student-data workflows.
