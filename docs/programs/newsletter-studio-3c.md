# Newsletter Studio 3.0 — Phase NS3-C

Status: implemented weekly workflow, event verification, and compact print edition
Owner: Owen Reagan
Canonical requirements: `docs/programs/homeroom-newsletter-standard-v2.md`
Foundation: `docs/programs/newsletter-studio-3a.md`, `docs/programs/newsletter-studio-3b.md`

NS3-C turns the NS3-A editor and NS3-B design studio into a full weekly
preparation workflow. It reuses the canonical content model, renderer,
validator, theme registry, draft store, and publication boundary. It adds no
second newsletter engine and no Canvas write path.

Launch:

```bash
cd ~/Projects/teacher-ai-workstation
python3 -m scripts.teacher_workstation.server
# open http://127.0.0.1:4310/studio
```

Status: `bin/chief-of-staff --newsletter-studio-status`

## Weekly preparation workflow

1. Select a canonical instructional week.
2. Open **Prepare draft**. The studio loads the saved draft, permanent content,
   family links, calendar context, local weekly sources, and the suggested theme.
3. Review the source cards and the comparison before applying.
4. **Apply merge** fills only empty fields and preserves teacher-authored work.
   **Replace with imported** is disabled until the teacher confirms that
   populated fields may be overwritten.
5. Review events in the **Editorial verification center**. Approve, exclude,
   request a correction, reopen, or resolve conflicting dates.
6. Edit the teacher message and any weekly details.
7. Preview the digital newsletter and the compact US Letter print edition.
8. Save the draft and export a local candidate when validation passes.

The draft is never replaced silently. A source proposal is always compared
against the current draft, and a replace decision requires explicit confirmation.

## Calendar intelligence

The authoritative source remains:

```text
docs/programs/canvas-llm/canonical-context-pack/school-calendar-2026-27.md
```

`scripts/newsletter_studio/calendar.py` parses its track-in/out and closure
tables deterministically. It classifies each weekday as instructional,
holiday, no-school, track-out, summer break, weekend, or owner confirmation
required. It also returns the previous and next instructional day and the
monthly theme default. Missing/unreadable calendar data returns
`SOURCE_UNAVAILABLE`; dates are never inferred from gaps.

## Authorized event sources

| Source | Status | Use |
| --- | --- | --- |
| Canonical school calendar | `AVAILABLE` | Owner-approved closures and track-out context; verified |
| Local verified candidate under the configured outbox | `AVAILABLE` when present | Weekly dates and teacher copy; needs review |
| Tracked owner-approved plan | `AVAILABLE` when present | Owner-approved plan data; verified |
| Canvas read-only calendar | `SOURCE_UNAVAILABLE` unless an authorized read-only client is attached | Never fabricated; no network in this workflow |

No new service, paid API, sign-in, or credential is introduced. The workflow is
fully deterministic with local sources.

## Normalized event model

Each event carries:

- stable `eventId` (source identity + source event id + title)
- `versionHash` (title, start, end, time, category, description)
- title, start/end date, time label, `America/New_York`
- source id, source path, source timestamp, source fingerprint
- verification status
- category
- description
- last confirmed timestamp
- conflicts, warnings, approval record, and effective resolved dates

Statuses are exactly:

```text
VERIFIED
NEEDS_VERIFICATION
CONFLICT
SOURCE_UNAVAILABLE
NOT_APPLICABLE
```

## Conflict and duplicate detection

The engine detects and explains:

- exact duplicate imports (cross-source exact duplicates are informational and
  collapsed for readiness; same-source duplicates warn)
- the same title with conflicting dates across sources (`FAIL`)
- the same title with conflicting time values across sources (`FAIL`)
- events outside the selected week (`WARN`)
- events on a non-instructional day / during track-out (`WARN`)
- missing source timestamps (`WARN`)
- source observations older than 30 days (`WARN`)
- events with no time/detail (`WARN`)
- approvals whose event version or source fingerprint changed (stale approval)

A conflict is never silently resolved. Readiness is `FAIL` while an unresolved
conflict exists. The teacher can record a resolution; the resolution is bound to
the event version and source fingerprint and stored locally.

## Editorial verification center

The studio shows each event with its source evidence, version, fingerprint,
warnings, conflicts, and current teacher decision. The teacher can:

- **Approve** — ties the approval to the exact event version and source
  fingerprint.
- **Exclude** — marks the event `NOT_APPLICABLE`.
- **Request correction** — returns the event to review with a note.
- **Reopen** — reopens a prior decision.
- **Resolve dates** — records a documented resolution for the conflict group and
  applies the resolved date to the draft when the teacher saves.

Approval history is stored under
`.local/newsletter-studio/verification/approvals.json` with atomic writes. If
the event version or source fingerprint changes, the old approval is invalidated
and the event returns to `NEEDS_VERIFICATION`.

## Protected permanent content

NS3-C does not edit or dilute the permanent contract. The preparation workflow
consumes the existing approved content:

- class identity and Level Up Together motto
- Behavior Tracker policy
- classroom routines
- school communication guidance
- all 11 Family Quick Links
- arrival/car-pool, water, snack, attendance, and family information

Policy changes still require the separate authorized policy-edit workflow.
Subject-specific announcements remain in their subject Canvas courses.

## Theme reuse

NS3-C reuses the NS3-B registry, four layouts, and custom theme store. The
preparation proposal suggests a theme in this order:

1. last week's approved theme when available
2. the monthly theme default
3. the current draft theme when one exists

The teacher can use the suggested theme, choose another saved theme, or apply a
week-specific override. Changing theme or layout never changes content.

## Compact print edition

`scripts/newsletter_studio/print_edition.py` wraps the **exact canonical
fragment** in a US Letter print stylesheet. It does not summarize, drop, or
re-render content. It compacts spacing, uses 9.5pt body text, removes decorative
glyphs, forces grayscale-friendly colours, keeps section cards together, and
preserves working links.

The digital and print editions share the same normalized content fingerprint.
Typical, short, dense, many-date, and long-policy content certify at 4 pages;
the synthetic birthday-heavy stress fixture certifies at 5 pages without
dropping required content. Page counts are reported, not forced by deleting
content.

## Performance

Preview responses report `modelMs`, `renderMs`, `validateMs`, `integrityMs`,
`fingerprintMs`, and `totalMs`. The UI records round-trip latency and keeps a
bounded history. The print toggle swaps the already-rendered print wrapper and
performs no additional server render. Stale response sequencing from NS3-B is
preserved.

## Tests and evidence

```bash
python3 tests/newsletter_studio/test_service.py
python3 tests/newsletter_studio/test_design.py
python3 tests/newsletter_studio/test_ns3c.py
python3 -m scripts.newsletter_studio.calendar
python3 -m scripts.newsletter_studio.events
python3 -m scripts.newsletter_studio.prepare
python3 -m scripts.newsletter_studio.print_edition
python3.12 -m scripts.newsletter_studio.print_certify --self-test
NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)" \
  node tests/newsletter_studio/ui_test.cjs
NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)" \
  node tests/newsletter_studio/ns3c_qa.cjs
bin/chief-of-staff --newsletter-studio-status
```

Evidence is written under `.local/newsletter-studio/qa/ns3c/`:

- dashboard, preparation comparison, conflict, resolved, verified screenshots
- digital and print screenshots
- `print-actual.pdf` and page images
- stress-fixture PDFs, page images, `print-*-cert.json`, `print-*-qa.json`
- `ns3c-qa.json` with checks, failures, browser matrix, performance metrics, and
  content fingerprints

## Boundaries

- No Canvas reads or writes, no announcements, no live transport.
- Q2W8 is immutable.
- Q2W9 remains a local unpublished candidate.
- Student data stays private; test rosters are synthetic.
- `.local` evidence is untracked.
- No credentials or private deployment metadata are committed.
- A merge or passing test is not publication authorization.
