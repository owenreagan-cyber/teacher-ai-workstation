# FPK Canvas Project

Permanent project handoff for the FPK Canvas Builder inside the Teacher AI Workstation.

```text
Status: active governance (read-only / documentation + config consolidation)
Authority: this file is the front door; deeper authority lives in the files below
Runtime activation: none
```

## Identity

| Field | Value | Authority |
| --- | --- | --- |
| Teacher | Owen Reagan | OWNER_POLICY |
| Class | 4A - Reagan | OWNER_POLICY |
| Room | 203 | OWNER_POLICY |
| School year | 2026-2027 | OWNER_POLICY |
| Live pacing tab | 4A - Reagan | OWNER_POLICY |
| Active repo | `/Users/owen/Projects/teacher-ai-workstation` | OWNER_POLICY |

Machine-readable: `config/fpk/identity.json`.

## Source priority

```text
1. Owen's newest explicit instruction
2. live pacing / live Canvas reads
3. current canonical handoff and locked decisions
4. approved project examples
5. uploaded curriculum/source materials
6. older project precedent
7. model inference
```

Fail closed on ambiguity. Machine-readable: `config/fpk/pacing-source.json`.

## Architecture

The Canvas workflow is intentionally narrow and local-first. The highest authority is the owner-approved operating contract:

```text
docs/programs/canvas-llm/2026-2027-fpk-canvas-operating-contract.md
```

The workflow maintains:

- simplified subject agenda pages (Math, Reading/Spelling, Language Arts, History when active, Science when active)
- only required graded assignments
- minimal assessment announcements
- a monthly (rolling) Homeroom newsletter

Nothing in this project authorizes automatic Canvas publication. Publication is teacher-reviewed and explicitly approved.

## Canonical pointer map

| Concern | Canonical path |
| --- | --- |
| Operating contract | `docs/programs/canvas-llm/2026-2027-fpk-canvas-operating-contract.md` |
| Source matrix | `docs/programs/canvas-llm/canonical-context-pack/canonical-source-matrix.md` |
| Context-pack manifest | `docs/programs/canvas-llm/canonical-context-pack/context-pack-manifest.json` |
| Course routing | `config/curriculum/canvas-course-mappings.json` |
| Agenda page rules | `config/curriculum/canvas/agenda-page-rules.json` |
| Weekly agenda standard | `config/curriculum/canvas/weekly-agenda-standard-2026-2027.json` |
| Instructional weeks | `config/curriculum/canvas/instructional-weeks-2026-2027.json` |
| Quarter activation | `config/curriculum/canvas/quarter-subject-activation-2026-2027.json` |
| Homeroom newsletter | `docs/programs/canvas-llm/canonical-context-pack/newsletter-homeroom-contract.md` |
| FPK config layer | `config/fpk/` |
| Current live state | `docs/chief-of-staff/CURRENT_STATE.md` |
| Locked decisions | `docs/chief-of-staff/LOCKED_DECISIONS.md` |
| Operations | `docs/chief-of-staff/OPERATIONS.md` |
| Legacy archaeology | `docs/chief-of-staff/CANVAS_ARCHAEOLOGY.md` |
| GET-only sweep plan | `docs/programs/canvas-llm/canvas-get-only-sweep-plan.md` |

## Rule authority types

Every rule/precedent record uses one of three authorities (see `config/fpk/rule-authority.json`):

```text
OWNER_POLICY         — explicit owner-approved rule, binding
LIVE_CANVAS_PRECEDENT— observed live Canvas behavior, precedent only
MODEL_INFERENCE      — model inference, must never silently become policy
```

## Weekly lifecycle

Every weekly item preserves provenance across four states (see `config/fpk/weekly-lifecycle.json`):

```text
SOURCE → PROPOSED → TEACHER_APPROVED → PUBLISHED_VERIFIED
```

## Credential boundary

The Canvas credential lives outside the repo at `~/.config/teacher-ai-workstation/canvas.env` (mode 0600). Never print token contents. Never persist the token into repo files.

## Current operating status (2026-11-14)

The historical audit covering Q1W6–Q2W5 is complete. The permanent weekly workflow has been reconciled with Owen's 2026-11-14 owner policy decisions.

| Item | Path / state | Authority |
| --- | --- | --- |
| Weekly production workflow | `docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.md` | OWNER_APPROVED_POLICY (reconciled rules) + PROPOSED_STANDARD (open items) |
| Machine-readable workflow | `docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.json` | OWNER_APPROVED_POLICY (reconciled rules) + PROPOSED_STANDARD (open items) |
| Historical audit | `.local/canvas-llm/weekly-consistency-audit-q1w6-q2w5/` | LIVE_CANVAS_OBSERVED |
| Open owner decisions | `.local/canvas-llm/weekly-consistency-audit-q1w6-q2w5/unresolved-decisions.json` | UNRESOLVED |
| Q2W6 preview (not deployed) | `.local/canvas-llm/q2w6-build-preview/` | LOCAL_PREVIEW |

Operating notes:

- The audit confirms the six course IDs and Owen's Reagan sections. Homeroom remains 26429; 26427 is retired and unused.
- The reconciled rules below are binding owner policy. Remaining open items are limited to subtitle form, Reading/Spelling sub-headings, historical gaps, page-vs-pacing intent, and the monthly cadence config.
- Homeroom newsletter cadence is **weekly**, owner-approved 2026-11-14. `agenda-page-rules.json` and `canvas-course-mappings.json` were reconciled to `weekly`. Legacy Phase 22/23/24 monthly newsletter demos remain monthly fixtures and are not the standardized weekly path.
- The Homeroom Q2W6 newsletter page is to become the Homeroom front page when Q2W6 is deployed, subject to the normal deployment approval gate.
- No Canvas writes were performed by the audit. Q2W6 remains undeployed.

### PR #507 integration status (2026-12-20)

| Item | State |
| --- | --- |
| Software status | **INTEGRATED / MERGED** on `main` |
| PR | `#507` — https://github.com/owenreagan-cyber/teacher-ai-workstation/pull/507 |
| Merge commit | `ba6445f697077135a9bca53894b74aef34d7381c` (merged `2026-12-20T16:12:28Z`) |
| Certified feature HEAD | `3a8f28be3f9a86c3e4b6d176fb51a2c23038a909` |
| Independent certification | DeepSeek independent certification passed — SECURITY PASS, CORRECTNESS PASS, TEST COVERAGE PASS, REGRESSION SAFETY PASS, CI ENFORCEMENT PASS, MERGE READINESS APPROVE |
| CI evidence | PR run `50642828078` PASS on certified HEAD; post-merge `main` run `50648664175` PASS on merge commit |
| Local / remote main | Local `main` and `origin/main` synchronized at `ba6445f697077135a9bca53894b74aef34d7381c` |
| Release record | `docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md` |

Integrated software scope: assignment policy and course routing, Phase 22/23/26
pipeline alignment, announcement monitoring, scheduling, lifecycle verification,
write-ledger protections, historical-clock production transport isolation,
mandatory safety tests in CI, and Phase 23/26 generated artifact reconciliation.

**Software integration versus production execution:** PR #507 integrated and
validated software only. No real Canvas announcements or assignments were
published during the release mission; live Canvas calls and Canvas mutations
were both 0. Actual production Canvas publishing remains a separate
owner-approved operational workflow and is not marked complete by this
integration status.

### Owner policy reconciliation (2026-11-17)

Recorded authority: `OWNER_APPROVED_POLICY`. Supersedes the 2026-11-14 tests-only restriction for pacing-derived Math/Reading work.

| Policy | Rule |
| --- | --- |
| Gradebook assignments | Tests/assessments explicitly identified in the approved pacing and teacher-reviewed WeeklyPlan. Also auto-prepare pacing-derived Math homework, Math classwork, Reading workbook classwork, and Reading comprehension work as 100-point percent on-paper assignments due the same instructional day at 11:59 PM ET. Preparation is not publication; teacher approval and live readback remain mandatory. Quizzes, chapter activities, worksheets, investigations, projects, ordinary practice, Language Arts classroom practice, Science chapter work/quizzes, History activities, and unknown/ambiguous objects stay agenda-only unless Owen explicitly approves a matching structured request. |
| Spelling | Dual-course set: `RM4: Spelling Test N - Assessment` and `RM4: Spelling Test N - Announcement` in 26442; `ELA4A Spelling Test N - Assessment` in 28171. No spelling announcement in Language Arts. Historical LA spelling assessments are accepted and not repaired. |
| Weekly announcements | Every active subject gets one weekly agenda announcement: recap, preview, message directing families to the updated page, complete verified agenda, closing. Friday 4:00 PM ET or the prior instructional day. |
| At Home | Math and Reading include unfinished-classwork instructions where established and exact assigned homework where supported. LA/Science/History omit At Home when no homework exists. Never invent homework. |
| Homeroom newsletter | The weekly newsletter is both the weekly Homeroom agenda page and the family announcement, using the same approved content. Update the existing page in place and make it the Homeroom front page when deployed. |
| Missed Friday deadline | ASAP delivery, owner-approved 2026-11-15: 08:00–19:59:59 publish immediately after deployment authorization; before 08:00 schedule 08:00 same day; 20:00+ schedule 08:00 next day. Weekly subjects and Homeroom only; assessment notices keep their separate 4:00 PM policy. |

Hardening (2026-11-14):

- Every production assignment entrypoint is gated: Phase 3 planners, Phase 22 spec builder and draft generator, Phase 22 live writer, Phase 23 packet builder, Phase 26 manifest/readiness/export, and the `canvas-week` / `canvas-launch` wrappers.
- The Boolean-only override was removed. An owner override requires a structured approval record with owner identity, request ID, course, assignment type/title, APPROVED status, timestamp, and optional expiry/revocation. Missing or mismatched fields fail closed.
- Homeroom cadence was reconciled to `weekly` in `agenda-page-rules.json` and `canvas-course-mappings.json`.
- Executable gate: `scripts/canvas_llm_phase3/assignment_policy.py`, delegated from `pacing_routing.auto_create_allowed`.
- ASAP scheduler: `scripts/canvas_llm_phase3/announcement_scheduling.py`; regression test `tests/canvas-llm-asap-scheduling-test.sh`.
- Regression test: `tests/canvas-llm-workflow-assignment-policy-test.sh` (scoped Math/Reading policy, 100-point invariants, structured override, dual-course spelling, duplicate/semantic handling, every entrypoint, Homeroom cadence, weekly announcements).

## Announcement Lifecycle & Delivery Verification

Canonical lifecycle: `DRAFT → TEACHER_APPROVED → SCHEDULED_PENDING → RELEASE_TIME_ELAPSED → POSTED_VERIFIED | DELIVERY_UNVERIFIED`, plus `FAILED` and `CANCELLED`.

- A scheduled announcement is `published=true` with a future `delayed_post_at`; that is not delivery.
- `posted_at == created_at` on a future-scheduled announcement is not evidence of early publication.
- On release, Canvas rewrites `posted_at` (and `last_reply_at`) to the actual release instant and retains `delayed_post_at`. `release_observed` records that transition when a fresh GET, content check, and identity check all pass.
- `release_observed` is informational. It records the intended release time, actual `posted_at`, delta in seconds, and source (`CANVAS_POSTED_AT_TRANSITION`). It never promotes `DELIVERY_UNVERIFIED` to `POSTED_VERIFIED`.
- Canvas returns future-scheduled announcements to course administrators. Admin active-feed membership is not proof of student visibility.
- After the intended release time, Chief requires a fresh GET. Canvas publication and student visibility are reported separately. `DELIVERY_UNVERIFIED` remains unless an authoritative student-visibility signal exists; Chief never manufactures `POSTED_VERIFIED`.
- Published announcements may reject `published=false`; do not toggle published or delete/recreate to repair scheduling without owner authorization.
- Canvas file links are normalized for semantic comparison (`/files/ID` ≡ `/courses/COURSE/files/ID`), with exact file ID, course, and accessibility checks.
- Write ledgers separate successful, rejected, unknown, total attempts, and GET requests. Missing status is `UNKNOWN`, never invented.

Implementation: `scripts/canvas_llm_intake/scheduling.py`, `scripts/canvas_llm_intake/announcement_verification.py`, `scripts/canvas_llm_intake/write_ledger.py`.
Contract: `docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.md` §12.1 and the JSON `announcementLifecycle`.
Q2W6 evidence: `.local/canvas-llm/q2w6-deployment/` (Reading reminder `168496`, Math reminder `168497`; historical only).

Q2W6 historical reconciliation (raw snapshots unchanged):

| Reminder | Course | Intended release | `posted_at` | Canvas publication | Student visibility | Lifecycle |
| --- | ---: | --- | --- | --- | --- | --- |
| Reading `168496` | 26442 | `2026-11-15T21:00:00Z` | `2026-11-15T21:00:01Z` | CONFIRMED | UNVERIFIED | `DELIVERY_UNVERIFIED` |
| Math `168497` | 26404 | `2026-11-15T21:00:00Z` | `2026-11-15T21:00:01Z` | CONFIRMED | UNVERIFIED | `DELIVERY_UNVERIFIED` |

### Announcement Monitor

Run `bin/chief-of-staff --announcement-status` for a read-only announcement lifecycle report.

- Reads `.local/canvas-llm/announcement-monitor/records.json`.
- Checks future announcements only inside a 24-hour horizon, at most once per 15 minutes.
- After release, performs a fresh GET; rechecks at most hourly.
- Uses 2 bounded retries (3 attempts) and surfaces persistent errors. Retries and duplicate listings are counted in `Canvas GET requests`.
- Reports the eight lifecycle states and, separately, Canvas publication (`CONFIRMED` / `NOT DUE` / `NOT CONFIRMED`), release observation (`YES`/`NO` with delta), student visibility (`INDEPENDENTLY VERIFIED` / `NOT INDEPENDENTLY VERIFIED`), content integrity, and lifecycle.
- `release_observed` is publication evidence only. It does not establish that a student can see the announcement. It fails closed when `published` is not explicitly true, when `posted_at` is in the future or earlier than the intended release, or when identity/content evidence is missing.
- Duplicate-check contract: identity requires exactly one inventory row with the expected ID and exactly one with the expected title (same row, correct course). A successful empty listing means zero duplicates but does not verify identity. An HTTP or transport failure, malformed listing entry, or unverified identity raises `CanvasTransportError`/reports a verification error, blocks release observation, and never prints `Verification errors: none`.
- Retry policy: transport failures, `408`, `429`, and `5xx` get bounded retries (2 retries, 3 attempts); permanent `4xx` errors are attempted once. Every attempt is counted in `Canvas GET requests`.
- `DELIVERY_UNVERIFIED` means release time passed but teacher/admin credentials cannot establish student visibility. It is not a failure.
- Missing objects, title/content/timestamp drift, duplicate identity, and repeated errors surface as `FAILED` with evidence. No automatic repair.
- Q2W6 reminder records are seeded (`168496`, `168497`) and reference snapshots are written separately from deployment write history.

The existing Friday scheduler was not modified. A proposed weekday 07:00/13:00 plus release-aware schedule requires Owen's approval before installation.
