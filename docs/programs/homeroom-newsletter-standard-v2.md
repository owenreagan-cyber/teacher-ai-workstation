# Homeroom Newsletter Standard v2.0

Status: active standard (documentation + executable checks)
Owner: Owen Reagan
Authority: repository standard for every Homeroom newsletter, every week
Applies to: `scripts/homeroom_newsletter/`, the Canvas Homeroom course (26429), and any future generator

This standard is enforced by `python3 -m scripts.homeroom_newsletter selftest`,
`bash tests/homeroom-newsletter-premium-test.sh`, and
`bin/chief-of-staff --homeroom-newsletter-status`.

---

## A. Purpose

Homeroom is the **family communication hub**. Subject courses contain academic
lessons, homework, assessment reminders, and curriculum updates.

Homeroom must not duplicate subject instruction. A general direction to Canvas
subject pages is correct; a weekly Math, Reading, Spelling, Language Arts, or
Science schedule is not.

## B. Content preservation

Required permanent sections cannot disappear without explicit owner approval.
Substantive policy wording must be preserved, not summarized into generic advice:

- Behavior Tracker: verbal reminder, warning tallies, weekly reset, five-tally
  consequence, Grow Note, escalation, parent meeting, immediate consequences.
- Water Bottles & Drinks: permitted drinks, straw-cup guidance, noise reduction,
  snack and lunch boundaries.
- Carpool: morning and afternoon times plus the safety rules.
- Attendance, snacks and lunch, labels, weather and recess, preparedness.

The validator fails a candidate when a required section or its details are
missing.

## C. Class identity

```text
4th Grade Happenings
Class 4A: Level Up Together.

Think sharp. Choose well. Work hard.
Have each other's back.
```

## D. Communication structure

| Class | Meaning |
| --- | --- |
| PERMANENT | Standing identity, policy, and procedure wording |
| RECURRING | Appears every issue; content written per week |
| TIME_SENSITIVE | Included when the week or adjacent weekend triggers it |
| OPTIONAL_SEASONAL | May be added without changing the required contract |

Every section in `config/curriculum/canvas/homeroom-section-registry-2026-2027.json`
carries one of these classifications. An unclassified section fails validation.

## E. Theming

Each month has a default theme; each week may override it. Supported themes:
Christmas / Evergreen & Gold, Winter Wonderland, Valentines, Spring, Autumn,
Halloween, Thanksgiving, Classic School, End of Year, Custom.

Changing the theme must not change content, dates, policies, links, or section
order. Decoration glyphs, type, spacing, borders, and layout treatments are the
only permitted differences. A weekly plan may select a layout preset
(Classic Editorial, Festive Magazine, Modern Classroom, Elegant Minimal) or a
local custom theme; both are presentation-only and use the same renderer.
Custom themes are stored outside the owner-approved registry and must meet the
same WCAG AA contrast contract. The weekly workflow may reuse last week's
approved theme, the monthly default, another saved theme, or a week-specific
override. Theme and layout changes never alter content.

## F. Premium visual design

Require: strong visual hierarchy, warm personal teacher voice, readable
typography, differentiated card layouts, consistent spacing, excellent mobile
presentation, appropriate seasonal decoration, accessible contrast,
Canvas-safe HTML, and working links.

Design rules learned from the Q2W8 gold build:

- one accent element per composition (the gold motto pill), not a stack of chips
- no clip-art emoji rows; use a hairline ornament with a single theme glyph
- at most three consecutive identical card shapes before a different treatment
- secondary notes use a hairline rule instead of card chrome
- every printed card stays on one page where it fits
- a layout preset may change alignment, type, spacing, borders, and decoration,
  but never the content model, section identity, or order
- custom palettes must pass the same WCAG AA contrast gate as built-in themes
- the compact print edition is a presentation of the same canonical content;
  it may simplify decoration but may not summarize or delete required content

## G. Content accuracy

Never invent school policies, student information, event dates, dress-code
instructions, URLs, or emergency procedures. Unverified items stay out of
published claims and remain in the editorial verification register.

## H. Family links

Maintain the complete verified family-resource registry (11 links): Academic
Calendar, Canvas, My Hot Lunchbox, School Spirit Store, Lands' End Uniform Store,
After-School Care, After-School Clubs, Carpool Map, 4th Grade Supply List,
Student Handbook, Attendance Policy. A missing or changed link fails validation.

## I. Release QA

Required before any live update:

1. Source verification against the saved pre-deployment page.
2. Content preservation (`content_integrity.py`).
3. Subject exclusion, including adversarial cases.
4. Date and week metadata verification.
5. Visual QA at desktop, laptop, iPad portrait and landscape, iPhone, small mobile.
6. Accessibility: contrast, heading order, link names, focus, 200 % zoom.
7. HTML safety and Canvas-normalization approximation.
8. Theme regression across three themes.
9. Print QA: no split cards, no orphan headings, no blank pages.
10. Backup of the live body, post-write read-back, and a rollback body.

Before generating a candidate, the weekly preparation workflow must compare
imported source data against the existing draft, surface conflicts with source
evidence, and require a teacher decision for any populated-field replacement or
unresolved event conflict. Event approvals are bound to the event version and
source fingerprint; a later source change invalidates the approval. The digital
and compact print editions must share one normalized content fingerprint.

Newsletter Studio 3.0 (`docs/programs/newsletter-studio-3a.md`,
`docs/programs/newsletter-studio-3b.md`,
`docs/programs/newsletter-studio-3c.md`, and
`docs/programs/newsletter-studio-3d.md`) runs steps 2–9 through this same
engine, including the four layout presets, local custom themes, weekly
preparation, event verification, and the compact print edition. NS3-D adds a
rehearsal of the publication sequence: an immutable candidate is frozen, page
and announcement approvals are recorded separately and bound to that candidate,
read-only preflight runs, and a fake-transport release records backup,
read-back, reconciliation, and a prepared-but-unauthorized recovery. NS3-D
constructs no live client and hard-disables live writes; it is an editor and a
publication rehearsal, not a publisher.

## J. Publication rules

Publish only the intended Homeroom page. Never duplicate a weekly page. Verify
announcement identity before creating one (see
`scripts/homeroom_newsletter/release.py`). Do not reuse a stale release
fingerprint. Preserve deployment history and the rollback source.

Live writes require explicit owner authorization and the repository's live
transport gates. A Git merge is not publication authorization, and publication
is not evidence of email or push delivery.

An NS3-D approval covers exactly one operation on one frozen candidate. Page
approval never authorizes an announcement, and an announcement approval never
authorizes a page update. A new candidate revision revokes prior approvals.
Approvals expire, are invalidated by content, verification, or target changes,
and are bound to the candidate manifest, HTML, content, verification hash,
course, page, operation, approver, and timestamp. None of these records grant
live permission while live writes remain disabled.
