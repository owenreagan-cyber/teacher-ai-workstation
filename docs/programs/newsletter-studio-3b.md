# Newsletter Studio 3.0 — Phase NS3-B

Status: implemented design studio (advanced themes, four layouts, custom themes)
Owner: Owen Reagan
Canonical requirements: `docs/programs/homeroom-newsletter-standard-v2.md`
Foundation: `docs/programs/newsletter-studio-3a.md`
Weekly workflow and print edition: `docs/programs/newsletter-studio-3c.md` (NS3-C)

NS3-B turns Newsletter Studio into a premium visual design environment without
rebuilding the editor, renderer, or publication boundary. Every preview and
export still comes from `scripts/homeroom_newsletter/`.

Launch:

```bash
cd ~/Projects/teacher-ai-workstation
python3 -m scripts.teacher_workstation.server
# open http://127.0.0.1:4310/studio
```

Status: `bin/chief-of-staff --newsletter-studio-status`

## What the design studio controls

| Group | Controls | Effect |
| --- | --- | --- |
| Layout preset | Classic Editorial, Festive Magazine, Modern Classroom, Elegant Minimal | Changes spacing, type pairing, hero alignment, cards, dates, motto, quick-link treatment, footer, and decoration |
| Palette | Page background, card surface, heading, accent heading, banner, link, border, body text, secondary text | Semantic token overrides; validated against WCAG AA contrast |
| Typography | Type pairing, heading scale, heading tracking | Safe local font stacks only; no external fonts |
| Heading hierarchy | 0.85×–1.25× display scale | Scales h1/h2 hierarchy through the renderer |
| Spacing & density | Compact, Comfortable, Spacious | Section padding, gaps, and body leading |
| Background | Solid, Soft wash, Paper, Crisp white | Canvas-safe inline colour/gradient treatment |
| Section accents | Left rule, Top rule, Accent bar, None | Adds an accent without changing section identity |
| Borders & dividers | Hairline, Soft, Defined, None; Gradient, Hairline, Double, None | Card borders, radii, and hero/divider rules |
| Date layout | Grid, List, Magazine | Presentation of the same date records |
| Decorative level | Minimal, Balanced, Festive | One restrained ornament per composition; text glyphs only |
| Quick links | Dark panel, Light panel, Outline | Same 11 verified links, different presentation |
| Motto / footer | Banner band, Card, Outline; Centered, Rule, Split | Same class identity and sign-off |

Temporary visual edits are previewed in the design working copy. **Apply design**
attaches them to the week; **Save draft** persists them locally. **Discard
preview** returns to the saved draft. Theme and layout cards apply immediately
and are persisted by the normal draft save.

## Layout presets

Layouts change presentation only. They never add, remove, reorder, or reword a
content section.

| Preset | Character |
| --- | --- |
| `classic-editorial` | Warm stationery, centered masthead, serif display, generous cards, gold rule |
| `festive-magazine` | Left masthead, expressive display type, magazine date grid, layered seasonal accents |
| `modern-classroom` | Sans hierarchy, compact rhythm, crisp surfaces, strong left rules |
| `elegant-minimal` | Centered masthead, airy spacing, hairline rules, outlined panels, no clutter |

The registry is
`config/curriculum/canvas/themes/homeroom-layout-presets-2026-2027.json`.
Design precedence is: weekly design override → theme design → layout preset →
default. Unknown fields, enum values, numbers, gradients, or tokens are refused.

## Seasonal library

The existing owner-approved themes remain the source of colour truth:
Christmas / Evergreen & Gold, Winter Wonderland, Valentine's, Spring, Autumn,
Halloween, Thanksgiving, End of Year, Classic School, and Custom. NS3B adds
seasonal design defaults (ornament level, divider treatment, background) and
renders them through the same token system. Decorations are text glyphs and
hairline rules; there are no images, icon fonts, external CSS, or scripts.

## Custom theme management

| Action | Behaviour |
| --- | --- |
| Create | Creates a local theme from the current effective palette/design |
| Duplicate | Copies a built-in or custom theme under a new stable id |
| Edit | Loads the custom record into the design working copy |
| Rename | Persists a bounded display-name change |
| Save | Updates the custom record with a new revision |
| Restore defaults | Restores a custom theme to its approved base theme |
| Preview theme | Renders the custom palette/design without saving or applying it |
| Apply to week | Uses the custom theme for this week's draft |

Storage is `.local/newsletter-studio/themes/custom-themes.json` with a schema
version, atomic `os.replace`, fsync, and no temporary files left behind. Built-in
theme ids are refused for update, rename, delete, and restore. Custom ids look
like `custom-<slug>-<8 hex>` and cannot collide with a built-in id.

Custom palettes are rejected when any required WCAG AA contrast pair fails. The
theme store is separate from the owner-approved registry, so restore-defaults is
always available and built-ins can never be silently overwritten.

## Content integrity

Every preview reports two normalized hashes:

- `contentHash`: section order, visible text with all `aria-hidden` decoration
  removed, and every link label + destination.
- `structureHash`: the ordered section ids.

The NS3-B test matrix renders all four layouts and every seasonal theme and
asserts one content hash and one structure hash. The accepted Q2W8 candidate is
read-only and is never rewritten. Q2W9 remains local and unpublished.

## Live preview

The preview iframe is sandboxed and receives the real Canvas fragment inside a
local document wrapper. Desktop, tablet (760 px), mobile (380 px), and print
(816 px) modes are available. Preview requests are sequenced so an older
response can never replace a newer edit. Input text is rejected if it contains
`<` or `>`, and every rendered value passes through `html.escape` or
`textContent`.

## Readiness

The Design tab reports static contrast, Canvas HTML safety, section identity,
structure hash, layout/typography, and the external QA evidence if present.
In-app browser telemetry stays `NOT RUN`; browser proof is produced by an
isolated headless runner, not claimed from the UI itself.

## Tests and evidence

```bash
python3 tests/newsletter_studio/test_service.py
python3 tests/newsletter_studio/test_design.py
NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)" \
  node tests/newsletter_studio/ui_test.cjs
NODE_PATH="$(ls -d ~/.npm/_npx/*/node_modules | head -1)" \
  node tests/newsletter_studio/design_qa.cjs
bin/chief-of-staff --newsletter-studio-status
```

`design_qa.cjs` starts an isolated server, seeds Q2W9 from the verified local
candidate, renders every layout in Chromium, Firefox, and WebKit, checks
overflow, 200 % zoom, contrast, headings, links, Canvas-safe HTML, content
hashes, keyboard entry, and print-to-PDF. Evidence is written under
`.local/newsletter-studio/qa/ns3b/`:

- `design-qa.json` (checks, failures, browser matrix, print summary)
- `layout-<preset>-desktop.png` and `layout-<preset>-mobile.png`
- `theme-<season>-desktop.png`
- `theme-custom-room4a-desktop.png` and `custom-theme-store.json`
- `print-<preset>.pdf` and `print-qa-<preset>.json`
- `studio-ns3b-desktop.png` and `studio-ns3b-mobile.png`

## Boundaries

- No Canvas reads or writes, no announcements, no live transport.
- No external images, fonts, CSS, or JavaScript in the newsletter fragment.
- No visual control may change content, dates, policies, links, or section order.
- No built-in theme may be overwritten or deleted.
- No publication authority is created by a merge or a passing test.
