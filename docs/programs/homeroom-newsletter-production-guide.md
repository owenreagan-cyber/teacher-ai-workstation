# Homeroom Newsletter Production Guide (2026–2027)

Canonical requirements: **`docs/programs/homeroom-newsletter-standard-v2.md`**
**Newsletter Studio 3.0 (NS3-A/NS3-B/NS3-C/NS3-D/NS3-E):** `docs/programs/newsletter-studio-3a.md` (editor foundation), `docs/programs/newsletter-studio-3b.md` (Advanced Theme & Design Studio), `docs/programs/newsletter-studio-3c.md` (weekly preparation, event verification, compact print edition), `docs/programs/newsletter-studio-3d.md` (teacher approval and controlled release), `docs/programs/newsletter-studio-3e.md` (production readiness and release authorization boundary), `docs/programs/newsletter-studio-3f.md` (live read-only verification and first-release readiness), `docs/programs/newsletter-studio-3g.md` (Q2W9 editorial completion and gold candidate), `docs/programs/newsletter-studio-3h.md` (first controlled release preflight and authorization packet), `docs/programs/newsletter-studio-3k.md` (trusted signed release authority and page-body executor), `docs/programs/newsletter-studio-3l.md` (owner key ceremony, trust anchor, and fake-transport certification), `docs/programs/newsletter-studio-3m.md` (authenticated redirect security, replay durability, and activation blocking), `docs/programs/newsletter-studio-3n.md` (macOS Keychain replay authority and engineering certification), and `docs/programs/newsletter-studio-3o.md` (write-capability boundary and production artifact certification) — local editor, source comparison, event approval, layout presets, palette/typography/spacing controls, custom themes, live digital/tablet/mobile/print preview, validation, immutable candidate freeze, six operation-specific approval scopes, read-only Canvas target verification, fake-transport page/announcement/front-page release, read-back verification, reconciliation, prepared recovery, append-only audit ledger, local weekly preparation automation, and a production transport contract that remains unreachable. Launch with `python3 -m scripts.teacher_workstation.server` and open `http://127.0.0.1:4310/studio`. Status: `bin/chief-of-staff --newsletter-studio-status`; ledger: `--newsletter-studio-ledger-status`; weekly prep: `--newsletter-weekly-prep-status`; live target/packet: `--newsletter-studio-target-status`.
 (Homeroom Newsletter Standard v2.0). Status check: `bin/chief-of-staff --homeroom-newsletter-status`.

```text
Status: active development tooling
Audience: Owen, future coding agents
Runtime activation: none (local generation only)
Canvas publishing: never automatic; owner approval required
```

## What this system is

A deterministic, local-first production system for the weekly **Homeroom family
newsletter**. It keeps permanent family content in versioned records, applies a
seasonal design-token theme, renders Canvas-safe inline HTML, and certifies the
result before anyone considers publishing it.

It is **not** a subject-course generator. Academic schedules belong in Math,
Reading/Spelling, Language Arts, and Science courses.

## Scope boundary

Homeroom contains school news, important dates, birthdays, classroom
expectations and procedures, family reminders, quick links, and teacher notes.

Homeroom must not contain lesson numbers, subject schedules, spelling lists,
subject assessments, or subject homework instructions. The validator fails the
candidate if any leak in.

The one exception is the standing **Science & History Notes** procedure. It
explains how study packets come home; it is not a weekly curriculum update.

## Files

| Path | Purpose |
| --- | --- |
| `config/curriculum/canvas/homeroom-newsletter-content-2026-2027.json` | Approved canonical content (behavior, carpool, links, motto) |
| `config/curriculum/canvas/homeroom-permanent-content-2026-2027.json` | Recovered permanent content (expectations, routines, emergency, Canvas) |
| `config/curriculum/canvas/homeroom-section-registry-2026-2027.json` | Required/optional section registry and leakage rules |
| `config/curriculum/canvas/themes/homeroom-theme-registry-2026-2027.json` | Ten semantic-token themes and monthly defaults |
| `config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json` | Four presentation-only layout presets (NS3-B) |
| `config/curriculum/canvas/examples/homeroom-weekly-plan-q2w9-example.json` | Commented example plan for a future week |
| `scripts/homeroom_newsletter/theme_engine.py` | Theme + design resolution, deep merge, WCAG contrast math |
| `scripts/homeroom_newsletter/content.py` | Plan validation, model building, private birthday join |
| `scripts/homeroom_newsletter/render.py` | Deterministic Canvas-safe fragment renderer |
| `scripts/homeroom_newsletter/validate.py` | Section, leakage, link, date, HTML, contrast, privacy checks |
| `scripts/homeroom_newsletter/diffreport.py` | PRESERVED/RESTORED/IMPROVED/REMOVED/NEEDS_VERIFICATION/BLOCKED report |
| `scripts/homeroom_newsletter/cli.py` | `generate`, `validate`, `themes`, `check-plan`, `record-qa`, `selftest` |
| `scripts/homeroom_newsletter/visual_qa.cjs` | Headless Chromium desktop/tablet/mobile/print QA |
| `scripts/homeroom_newsletter/visual_qa_matrix.cjs` | Multi-engine (Chromium/WebKit), six-viewport layout, contrast, link and keyboard matrix |
| `scripts/homeroom_newsletter/print_qa.py` | Print pagination, split-card, orphan and dark-background checks |
| `scripts/homeroom_newsletter/content_integrity.py` | Policy-detail preservation and subject-leakage checks |
| `scripts/newsletter_studio/themes.py` | Atomic local custom-theme store with built-in protection |
| `scripts/newsletter_studio/integrity.py` | Cross-layout normalized content fingerprints |
| `scripts/newsletter_studio/calendar.py` | Canonical calendar parsing and instructional-day context |
| `scripts/newsletter_studio/events.py` | Normalized event sources, conflicts, approvals |
| `scripts/newsletter_studio/prepare.py` | Merge/replace weekly preparation comparison |
| `scripts/newsletter_studio/print_edition.py` | Compact US Letter wrapper around the canonical fragment |
| `scripts/newsletter_studio/print_certify.py` | Page-image, page-size, font, and ink certification |
| `tests/newsletter_studio/design_qa.cjs` | Chromium/Firefox/WebKit layout, accessibility, and print QA |
| `tests/newsletter_studio/ns3c_qa.cjs` | Weekly workflow, event resolution, performance, and print QA |
| `tests/newsletter_studio/make_print_fixtures.py` | Deterministic print stress fixtures |
| `tests/homeroom-newsletter-premium-test.py` | Deterministic test suite (100+ assertions) |

Candidate output is always private:

```text
.local/canvas/outbox/<week>/premium-candidate-v1/
```

## Weekly workflow

### 0. Prepare in Newsletter Studio

Open `/studio`, select the canonical week, and use **Prepare draft**. Review the
source cards, calendar context, and comparison. **Apply merge** fills only empty
fields; **Replace with imported** requires explicit confirmation. Review every
event in the **Editorial verification center**, resolve conflicts with source
evidence, and approve or exclude events. Then edit, preview the digital and
compact print editions, save, and export the local candidate.

### 1. Start from the example plan

Copy the example, rename it for the week, and set `exampleOnly` to `false`.

```bash
cp config/curriculum/canvas/examples/homeroom-weekly-plan-q2w9-example.json \
   .local/canvas/outbox/q2w9/plans/q2w9-plan.json
```

Set:

```json
"status": "DRAFT",
"exampleOnly": false
```

### 2. Prepare the plan

```json
{
  "week": "Q2W9",
  "quarter": "Q2",
  "weekNumber": 9,
  "title": "Q2W9 - December 14–18, 2026",
  "slug": "q2w9-december-14-18-2026",
  "dates": {"start": "2026-12-14", "end": "2026-12-18", "display": "December 14–18, 2026"},
  "theme": {"id": "christmas-evergreen"},
  "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["..."]},
  "importantDates": [{"dateLabel": "TUESDAY, DECEMBER 15", "event": "Twinkle Tuesday", "note": "..."}],
  "birthdays": {"source": "private-roster"},
  "sectionsToHighlight": ["important-dates"],
  "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["..."]},
  "verification": []
}
```

Rules enforced by the loader:

- `dates.start` / `dates.end` are real ISO dates and span at most seven days.
- `dates.display` and `title` and `slug` are derived from the dates; mismatches fail.
- `theme.id` must exist in the registry.
- `birthdays.source` must be `private-roster`. Inline names are refused.
- `exampleOnly` plans cannot be generated.
- `sectionsToHighlight` may only contain registered section ids.

### 3. Verify every date

Do not copy last week's calendar forward. Confirm each date against the school's
authoritative information. Mark anything unconfirmed in `verification` and keep
it out of published wording.

### 4. Generate the candidate

```bash
python3 -m scripts.homeroom_newsletter generate \
  --plan .local/canvas/outbox/q2w9/plans/q2w9-plan.json \
  --out  .local/canvas/outbox/q2w9/premium-candidate-v1
```

The command refuses to write outside `.local/` and will not overwrite an
existing candidate directory; it creates `-v2`, `-v3`, and so on.

To preview the same content under a different theme without touching the plan:

```bash
python3 -m scripts.homeroom_newsletter generate \
  --plan .local/canvas/outbox/q2w9/plans/q2w9-plan.json \
  --out  .local/canvas/outbox/q2w9/theme-preview-winter-wonderland \
  --theme winter-wonderland
```

Content is identical; only the design tokens change.

### 5. Run visual QA

```bash
export NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)"
node scripts/homeroom_newsletter/visual_qa.cjs \
  --input .local/canvas/outbox/q2w9/premium-candidate-v1/Homeroom.preview.html \
  --out   .local/canvas/outbox/q2w9/premium-candidate-v1/visual-qa
python3 -m scripts.homeroom_newsletter record-qa \
  --out .local/canvas/outbox/q2w9/premium-candidate-v1 \
  --qa  .local/canvas/outbox/q2w9/premium-candidate-v1/visual-qa/visual-qa.json
```

This runs headless Chromium only. It never controls the visible desktop. It
captures desktop, laptop (1024px), tablet, mobile, and print screenshots plus an
A4 PDF, and checks horizontal overflow, clipped text, tall sections, small tap
targets, and sampled contrast.

### 6. Review and approve

Review:

- `Homeroom.preview.html` in a browser
- `difference-report.md`
- `content-checklist.md`
- `visual-qa/desktop.png`, `tablet.png`, `mobile.png`, `print.png`
- `validation-report.json`

Approve the **exact candidate SHA-256** in `homeroom-manifest.json`. A previous
week's authorization never authorizes revised content.

### 7. Publish only after approval

Follow `publication-plan.md`. The short version:

1. Fresh authenticated GET of the existing page.
2. Save its current body as the rollback source.
3. Confirm exactly one target page exists for the slug.
4. PUT only that page body.
5. GET read-back and verify identity, published, front page, body hash, theme marker.
6. Do not touch announcements, assignments, subject pages, or historical newsletters.

Newsletter Studio 3.0 NS3-D rehearses this exact sequence through the existing
guarded transport boundary, but only with a fake transport. Live writes are
hard-disabled (`LIVE_WRITES_DISABLED`); the approval screen cannot authorize a
live Canvas action in this build. See `docs/programs/newsletter-studio-3d.md` and `docs/programs/newsletter-studio-3e.md` for the NS3-E readiness dashboard, operation scopes, audit ledger, and activation blockers.

## Theme selection

Themes are selected independently of content.

```bash
python3 -m scripts.homeroom_newsletter themes
```

| Theme | Use |
| --- | --- |
| `christmas-evergreen` | Evergreen & Gold; December and early January |
| `winter-wonderland` | Midnight blue, icy blue, silver, snow white |
| `autumn` | September–October |
| `halloween` | October |
| `thanksgiving` | November |
| `valentines` | February |
| `spring` | March–May |
| `end-of-year` | June |
| `classic-school` | Neutral fallback |
| `custom` | Weekly overrides |

Precedence: weekly override → monthly default → `classic-school`.

A custom theme needs explicit overrides:

```json
"theme": {
  "id": "custom",
  "overrides": {
    "bannerSolid": "#123456",
    "callouts": {"gold": {"heading": "#4A3A08"}}
  }
}
```

Content is theme-independent. The test suite verifies that every section's text
is identical under `christmas-evergreen` and `winter-wonderland`.

A weekly plan may also select one of four presentation-only layouts:

```json
"layout": "modern-classroom",
"design": {"density": "compact", "sectionAccent": "top-rule"}
```

Layouts: `classic-editorial`, `festive-magazine`, `modern-classroom`,
`elegant-minimal`. Layout and design fields never change the content model,
section order, links, dates, or policies. In Newsletter Studio, custom themes
are stored locally under `.local/newsletter-studio/themes/` and rendered through
the approved `custom` base; built-in registry themes remain immutable. See
`docs/programs/newsletter-studio-3b.md`.

## Full QA (optional, before a high-stakes release)

```bash
export NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)"
node scripts/homeroom_newsletter/visual_qa_matrix.cjs \
  --input .local/canvas/outbox/<week>/premium-candidate-v*/Homeroom.preview.html \
  --out   .local/canvas/outbox/<week>/qa-matrix
python3 -m scripts.homeroom_newsletter.print_qa \
  --pdf .local/canvas/outbox/<week>/qa-matrix/chromium/Homeroom-print.pdf \
  --html .local/canvas/outbox/<week>/premium-candidate-v*/Homeroom.html
python3 -m scripts.homeroom_newsletter.content_integrity \
  --html .local/canvas/outbox/<week>/premium-candidate-v*/Homeroom.html \
  --plan .local/canvas/outbox/<week>/premium-candidate-v*/weekly-plan.json
```

`print_qa` fails when a card is split across pages; every rendered card carries
inline `break-inside:avoid` so print pagination stays clean. `content_integrity`
checks policy details, not headings.

## Validation gates

| Gate | Failure behaviour |
| --- | --- |
| Required section present | FAIL |
| Duplicate or unknown section | FAIL |
| Subject schedule/assessment leak | FAIL |
| Stale month (September–November) | FAIL |
| Uncorroborated date | WARN |
| Missing quick link / changed URL | FAIL |
| Invalid link or missing accessible text | FAIL |
| Unsafe HTML (script/style/iframe/forms) | FAIL |
| Non-inline styling | FAIL |
| Skipped heading level / multiple h1 | FAIL |
| Contrast below WCAG AA | FAIL |
| Empty section card | FAIL |
| Candidate outside `.local/` | FAIL |
| Student data in tracked fixtures | FAIL |
| Conflicting dress instructions without confirmation | FAIL |
| Section missing a contract classification | FAIL |
| Visual QA report from another build attached | FAIL |

## Section classification

Every section in `homeroom-section-registry-2026-2027.json` carries one
`classification` from a fixed four-value taxonomy. The validator fails the
candidate if any section is unclassified or uses an unknown value, so a new
section cannot be added without an explicit scope decision.

| Classification | Meaning | Count |
| --- | --- | --- |
| `PERMANENT` | Standing identity, policy, and procedure wording | 12 |
| `RECURRING` | Appears every issue; content written per week | 4 |
| `TIME_SENSITIVE` | Included when the week or adjacent weekend triggers it | 2 |
| `OPTIONAL_SEASONAL` | May be added without changing the required contract | 0 rendered |

`optionalSeasonal` documents the seasonal candidates (staff favorites, holiday
celebrations, classroom highlights, special school activities). Optional content
never substitutes for a required section and never carries subject schedules.

## Visual QA certification

`record-qa` refuses a QA report whose `input` is not this candidate's own
`Homeroom.preview.html`, so a report from a different build cannot be attached
to a manifest. Regenerating into an existing directory never overwrites it; the
CLI writes a new versioned package instead (`premium-candidate-v2`, ...).

## Privacy rules

- Birthday values come only from the owner-approved private roster at
  `.local/canvas-llm/homeroom/class-4a-birthday-roster-2026-2027.json`.
- Plans never inline student names or birthdays.
- Candidate HTML, manifests, screenshots, and reports stay under `.local/`.
- No student data goes into Git, tests, logs, or external services.

## Q2W9 reuse example

```json
{
  "week": "Q2W9",
  "dates": {"start": "2026-12-14", "end": "2026-12-18", "display": "December 14–18, 2026"},
  "theme": {"id": "christmas-evergreen"},
  "importantDates": ["...verify each date first..."],
  "birthdays": {"source": "private-roster"},
  "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["..."]}
}
```

The permanent content, quick links, behavior policy, carpool rules, and theme
tokens are loaded automatically. Only the weekly inputs change.

## Tests

```bash
python3 tests/homeroom-newsletter-premium-test.py
python3 -m scripts.homeroom_newsletter selftest
python3 -m scripts.homeroom_newsletter check-plan \
  --plan config/curriculum/canvas/examples/homeroom-weekly-plan-q2w9-example.json
```

## Non-activation

Reading this document does not authorize a Canvas write, a network call, a
student-data import, or a change to any live page. Generation is local. Live
publication remains a separate, owner-approved action.

NS3-D approvals are rehearsal-only: they bind a frozen candidate and a single
operation, but the publishing package exposes no live client and constructs no
live transport. A merge of NS3-D is not live-publication authorization.