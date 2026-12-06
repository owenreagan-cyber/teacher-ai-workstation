# Newsletter Studio 3.0 — Phase NS3-A

Status: implemented foundation (local drafts + preview + export)
Owner: Owen Reagan
Canonical requirements: `docs/programs/homeroom-newsletter-standard-v2.md`
Design studio extension: `docs/programs/newsletter-studio-3b.md` (NS3-B)
Weekly workflow and print edition: `docs/programs/newsletter-studio-3c.md` (NS3-C)

Newsletter Studio is the teacher-facing workspace for the Homeroom newsletter.
NS3-A is a real editor over the existing newsletter engine. It adds no second
renderer and performs no Canvas writes.

## Launch

```bash
cd ~/Projects/teacher-ai-workstation
python3 -m scripts.teacher_workstation.server
# open http://127.0.0.1:4310/studio
```

`TEACHER_WORKSTATION_PORT` overrides the port. The studio uses the same local
server, request token, and same-origin write guard as the Teacher Workstation.

## Screens

| Area | What it does |
| --- | --- |
| Week bar | Canonical instructional weeks from `instructional-weeks-2026-2027.json`; quarter grouping; baseline marker |
| Status chip | `DRAFT` / `NEEDS VERIFICATION` / `VALIDATED LOCAL` / `READY FOR APPROVAL` / `LIVE VERIFIED` |
| Permanent rail | The 12 `PERMANENT` sections, read-only, with the standard's protection note |
| Editor | Teacher introduction, important dates, holiday/track-out, personal closing, theme, birthdays |
| Live preview | Real engine output in a sandboxed iframe; desktop, tablet (760 px), mobile (380 px) modes |
| Readiness | Content, design, and release tabs with PASS/WARN/FAIL/NOT RUN |
| History | Local drafts and candidate packages for the week |

`LIVE VERIFIED` requires an authorized read-back report in
`.local/canvas/deployments/<week>/gold-release/release-report.json`. A local
validator result never produces it.

## Data and storage

| Item | Path |
| --- | --- |
| Drafts | `.local/newsletter-studio/drafts/<week>.json` (atomic writes) |
| Export plan | `.local/newsletter-studio/plans/<week>.json` |
| Candidate packages | `.local/canvas/outbox/<week>/studio-candidate-<UTC>/` |
| History source | candidate manifests plus the draft revision |
| Test overrides | `NEWSLETTER_STUDIO_HOME`, `NEWSLETTER_STUDIO_OUTBOX`, `NEWSLETTER_STUDIO_EXPORT_ROOT` |

Drafts are versioned with a revision counter and a bounded change history.
Corrupt drafts are quarantined as `<week>.corrupt-<UTC>.json`; the UI shows the
problem and enables a recovery save.

## Renderer reuse

`scripts/newsletter_studio/service.py` builds the plan, then calls the existing
`content.build_model`, `render.render_html`, `validate.validate_candidate`,
`content_integrity.check`, and `newsletter_cli.command_generate`. The preview is
the Canvas fragment inside `render_preview_document`, loaded into an iframe with
`sandbox=""` so user text cannot execute. Inputs reject `<` and `>`.

## Themes

The theme registry is read from `config/curriculum/canvas/themes/homeroom-theme-registry-2026-2027.json`.
Selection is a weekly override of the monthly default. Changing the theme alters
presentation only; content, dates, links, policies, and section order are
unchanged. NS3-B adds layout presets and custom themes on top of this registry
without replacing it.

## Validation

| Layer | Rule |
| --- | --- |
| Content | Required sections, policy integrity, subject exclusion, quick links, HTML safety |
| Design | Static contrast from the validator; browser checks are reported `NOT RUN` |
| Release | Open verification items, exportability, live read-back evidence |

Browser visual QA is deliberately not claimed in-app. It remains a separate
headless runner (`scripts/homeroom_newsletter/visual_qa_matrix.cjs`).

## Baseline protection

Q2W8 is read-only: the editor is disabled, export is disabled, and the banner
explains that it is the accepted historical baseline. The studio never touches
`.local/canvas/outbox/q2w8/premium-candidate-gold/`.

## Not supported in NS3-A

- Publishing to Canvas (guarded publishing is a later phase)
- Announcement creation
- Editing permanent policy wording in the UI (a policy change request is
  required; the standard governs it)
- Styling beyond the registered themes (see NS3-B: layout presets, palette
  overrides, and local custom themes)
- Automated browser QA inside the app (see NS3-B: external isolated runner)
- Multi-user or remote access

## Tests

```bash
python3 tests/newsletter_studio/test_service.py
NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)" node tests/newsletter_studio/ui_test.cjs
bin/chief-of-staff --newsletter-studio-status
```

The UI suite starts its own server on an ephemeral port, uses a temporary studio
home, and writes no Canvas data.
