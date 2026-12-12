# Newsletter Studio 3.0 — Phase NS3-R: Controlled Q2W9 Release Readiness

```text
Status: ENGINEERING GOLD / RELEASE PACKET READY FOR OWNER AUTHORIZATION
Live Canvas publication: NOT AUTHORIZED
Live Canvas mutations: ZERO
Real capabilities issued: ZERO
Keychain access: NONE
```

NS3-R builds on the merged NS3-Q capability layer and adds the missing
Front Page operations, the two-level Homeroom folder hierarchy, the fifth
Winter Celebration asset, the final Homeroom content revision, and full
announcement scheduling.

## New capabilities

- `FRONT_PAGE_SELECTION` / `SELECT_FRONT_PAGE`
- `FRONT_PAGE_RESTORE` / `RESTORE_FRONT_PAGE`

Both are separate signed, one-use operations bound to the exact course, page
id, slug, title, published state, previous Front Page, candidate/package
identity, before-state, nonce, expiry, and audit record. Selection changes only
the Front Page flag; restore is bound to the exact previous page.

## Homeroom r8

- Parent lineage: r5 → canonical r6 → pre-freeze r6 → simulated r7.
- New pre-upload revision: `ns3d-q2w9-r8-57b96428`.
- 21 sections, 11 Family Quick Links, five image placeholders.
- Four Spirit Week cards plus the Winter Celebration feature with both
  SignupGenius links and all visitor/sign-out instructions.
- A fifth original illustration:
  `winter-minute-to-win-it-family-picnic.png`.
- Prefix hashes are recomputed; the candidate is frozen but not publishable
  until real Canvas uploads return records.

## Week 9 package

43 operations (37 core + 3 assessment reminders + their 3 schedules): 5 page updates, 5 Front Page selections, 5 uploads,
2 folder creations, 8 assignments, 6 announcement creates, 6 schedules.

The fake release executes all 43 operations as `SIMULATED VERIFIED` with zero
live writes. Front Page recovery is tested separately.

## Boundaries

- No live upload, page, Front Page, assignment, announcement, folder, or
  Keychain action.
- No real capability signed.
- No private packet or credential committed.
