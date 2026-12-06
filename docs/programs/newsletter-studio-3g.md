# Newsletter Studio 3.0 — Phase NS3-G: Q2W9 Editorial Completion and Gold Candidate

```text
Status: GOLD RELEASE CANDIDATE (teacher review ready)
Week: Q2W9 — December 14–18, 2026
Live Canvas writes: ZERO
Publication: NOT AUTHORIZED
```

NS3-G completed the Q2W9 Homeroom newsletter using the accepted Newsletter
Standard v2.0 and Newsletter Studio 3.0. Every verifiable fact was resolved from
a current source, the private birthday section was restored, the premium design
was preserved, digital and print editions were certified, and an exact approval
packet was produced.

No live Canvas mutation was performed.

## 1. Baselines and new candidate

| Artifact | SHA-256 |
| --- | --- |
| Q2W8 GOLD (unchanged) | `fe78c6ff…927d207` |
| Q2W9 accepted baseline (unchanged) | `cb998e29…b9c55cf` |
| Q2W9 v4 candidate HTML | `016e28bd…5dba08e` |
| Q2W9 v4 content fingerprint | `3985d4e3…e0c5e010` |
| Q2W9 v4 print HTML | `592ac37c…1e270bf` |
| Frozen candidate | `ns3d-q2w9-r5-3985d4e3` |

The v4 candidate is a new versioned artifact; the accepted baseline was not
modified.

## 2. Source verification

| Claim | Family-facing text | Status | Source |
| --- | --- | --- | --- |
| December 15 | Twinkle Tuesday — shiny or light-up accessories | VERIFIED | Current-year 4th Grade Happenings Week 6 announcement (2026-11-15); published Q2W8 page (2026-12-05) |
| December 16 | Winter Wonderland Wednesday — holiday hat or headband | VERIFIED | Same |
| December 17 | Tinsel Toes Thursday — holiday socks | VERIFIED | Same |
| December 18 | Festive Friday — holiday shirt | VERIFIED | Same; the specific uniform detail was not confirmed, so it is not stated |
| Winter track-out | Begins after school Friday, December 18; students return Monday, January 11 | VERIFIED (anchors) | Canonical 2026–27 calendar + current-year teacher communication |
| Report Cards | December 22 | VERIFIED | Current-year Week 6 announcement; published Q2W8 page |

### Track-out conflict, preserved

- Canonical calendar: **December 19, 2026 – January 10, 2027**.
- Previously published family shorthand: **December 21 – January 8**.
- Both agree the last school day is **Friday, December 18** and students return
  **Monday, January 11**.

The family text uses only those agreed anchors and does not publish a disputed
range boundary. The conflict and both sources are preserved in
`.local/ns3g/editorial-register.json`.

## 3. Birthday section

The authorized private roster exists and was loaded through the existing
birthday adapter. The new candidate contains all **18 sections**, including the
birthday section, and the Studio render now matches the canonical artifact
byte-for-byte.

Privacy:

- Student names and dates appear only in private `.local` artifacts.
- Tests use synthetic names.
- The redacted packet contains no student names.
- The private roster file is currently mode `0644`; tightening it to `0600` is
  recommended (WARN, not a content blocker).

## 4. Content integrity

- 18/18 canonical sections.
- 16/16 required sections.
- 11/11 Family Quick Links, with identical destinations to the accepted
  baseline.
- Permanent policies, Behavior Tracker, carpool rules, water policy, attendance,
  Canvas guidance, contact guidance, and teacher note are unchanged.
- Visible-text differences from the accepted baseline are limited to Important
  Dates and Holiday/Track Out (the intended corrections).
- No internal verification wording remains.
- Validation: PASS, 33/33 checks.

## 5. Design and visual certification

- Theme: `christmas-evergreen`; layout: `classic-editorial`.
- Both Important Dates and Holiday/Track Out retain the "THIS WEEK" highlight
  from the accepted design.
- Desktop, tablet, mobile, narrow (320 px), and 200% zoom states have no
  horizontal overflow.
- All three browsers pass: Chromium, Firefox, WebKit.
- Visual QA: 37/37 checks.
- Screenshots are private under `.local/newsletter-studio/qa/ns3g/`.

## 6. Print certification

- US Letter (612 × 792 pt), 4 pages.
- 18 sections, 11 links, no clipping, no blank page, no tiny text.
- Print and digital semantic fingerprints agree.
- Print certification is bound to the frozen print artifact by hash.

## 7. Canvas target

Read-only verification was refreshed in this phase:

| Field | Result |
| --- | --- |
| Course | Homeroom — 4th Grade, 26429 |
| Target | Q2W9 weekly page, exact slug and title verified |
| Published | true |
| Current front page | Q2W8 page |
| Q2W9 before-state | `fce415ea…e28143` |
| Announcements | 24; no Q2W9 same-title announcement |
| Canvas writes | 0 |

Q2W9 is not the front page. A `FRONT_PAGE_SELECTION` operation is a separate
owner decision, not an implicit part of the body update.

## 8. Approval packet

Private location: `.local/ns3g-studio/release-packet/q2w9/`

- `packet.json`
- `packet-redacted.md`

Status: `READY_FOR_OWNER_REVIEW`.

- Blockers: none.
- Warnings: front-page selection is a separate decision; no announcement has
  been prepared.
- Authorization: **NOT AUTHORIZED FOR LIVE PUBLICATION**.
- Teacher approval: **not issued**.
- Next steps: `TEACHER_APPROVAL_REQUIRED`, `FRONT_PAGE_DECISION`,
  `ANNOUNCEMENT_DECISION`.

An approval packet is not an approval.

## 9. Code fixes

1. **Private roster path override** (`HOMEROOM_BIRTHDAY_ROSTER_PATH`) lets an
   isolated worktree render the authorized roster in place without copying
   private student data.
2. **Studio highlight preservation** keeps both accepted "THIS WEEK" sections
   instead of resetting to Important Dates only.
3. **Versioned artifact support** in the packet builder (`--artifact-dir`) so a
   new candidate can be frozen without overwriting the accepted baseline.
4. **Next-step packet semantics** separate substantive blockers from the
   teacher-approval decision, making `READY_FOR_OWNER_REVIEW` reachable.
5. **Verification register** in the packet preserves every claim, status, source,
   and the Track Out conflict.

## 10. Remaining teacher decisions

1. Approve `PAGE_BODY_UPDATE` for candidate `ns3d-q2w9-r5-3985d4e3`.
2. Decide whether Q2W9 becomes the course front page; if yes, approve
   `FRONT_PAGE_SELECTION` separately.
3. Decide whether an announcement is needed; if yes, prepare and approve
   `ANNOUNCEMENT_CREATE`.

Live writes remain disabled (`BUILD_SUPPORTS_LIVE_WRITES = False`). A separate
owner-authorized activation mission is required before any Canvas mutation.

## 11. Commands

```bash
# Regenerate the v4 candidate locally (private roster path, no copy)
HOMEROOM_BIRTHDAY_ROSTER_PATH="$HOME/Projects/teacher-ai-workstation/.local/canvas-llm/homeroom/class-4a-birthday-roster-2026-2027.json" \
  python3 .local/ns3g/generate_v4.py

# Build the live-read-only packet against the versioned artifact
NEWSLETTER_STUDIO_HOME="$PWD/.local/ns3g-studio" \
  NEWSLETTER_STUDIO_OUTBOX="$PWD/.local/canvas/outbox" \
  HOMEROOM_BIRTHDAY_ROSTER_PATH="$HOME/Projects/teacher-ai-workstation/.local/canvas-llm/homeroom/class-4a-birthday-roster-2026-2027.json" \
  python3 -m scripts.newsletter_studio.release_packet --week Q2W9 --live \
  --artifact-dir .local/canvas/outbox/q2w9/editorial-v4 \
  --print-certification .local/newsletter-studio/qa/ns3g/q2w9-v4-print-summary.json \
  --editorial-register .local/ns3g/editorial-register.json

# Cached status
bin/chief-of-staff --newsletter-studio-target-status
```
