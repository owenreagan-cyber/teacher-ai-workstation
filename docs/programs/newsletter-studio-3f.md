# Newsletter Studio 3.0 — Phase NS3-F: Production Verification and First-Release Readiness

> **Historical phase note:** this document records NS3-F. The Q2W9 packet has
> since been completed and is now `READY_FOR_OWNER_REVIEW` under NS3-G. See
> `docs/programs/newsletter-studio-3g.md` for the current candidate and packet.

```text
Status: verified read-only certification complete
Phase: NS3-F (follows NS3-E, PR #479 / merge 4124087)
Live Canvas writes in this phase: ZERO
Q2W9: NOT READY for live publication
Q2W8: preserved and unchanged
```

NS3-F certifies the completed Newsletter Studio against the real Homeroom Canvas
environment using authorized GET-only reads. It resolves the target/front-page
question, preserves the historical and next-week candidates, fixes a live
verification defect, and produces a local first-release packet that is
explicitly **not** an approval.

No Canvas page, front page, announcement, or rollback was written.

## 1. Verified Homeroom identity

Resolved from the canonical course registry and live read-only Canvas GETs:

| Field | Value |
| --- | --- |
| Course | Homeroom — 4th Grade, course 26429 |
| Workflow state | available |
| Weekly page | pre-created Q2W9 page, exact identity verified by slug and title |
| Published | true |
| Current front page | the accepted Q2W8 page (not the Q2W9 page) |
| Current Q2W9 body | the pre-existing weekly agenda, hash `fce415ea…e28143` |
| Evidence | `.local/newsletter-studio/publishing/verification/q2w9.json` (private) |

Exact page IDs and live metadata stay in private `.local` storage. They are not
committed to tracked documentation.

## 2. Front-page reconciliation

The live structure resolves the apparent discrepancy:

- Newsletter Studio's weekly slug resolution is correct. A dedicated page exists
  for every week, including Q2W9, and the Q2W9 page is the canonical target.
- The accepted production workflow updates that week's existing page body.
- The current course front page is the **Q2W8** page. Q2W8 was already the front
  page *before* its body release (recorded pre-release evidence), so front-page
  assignment was never a side effect of the body update.
- The Q2W9 page is **not** the current front page. Updating its body alone will
  not make Q2W9 the course home. Making Q2W9 the home page requires a separate
  `FRONT_PAGE_SELECTION` operation and an explicit owner decision.

The packet therefore lists `PAGE_BODY_UPDATE` as required and
`FRONT_PAGE_SELECTION` as a separate owner decision.

## 3. Historical and next-week preservation

| Artifact | SHA-256 | Result |
| --- | --- | --- |
| Q2W8 accepted candidate | `fe78c6ff…927d207` | unchanged |
| Q2W8 live page readback | `1ab4e5e6…54b6c2` | exactly matches the recorded post-release readback; no drift |
| Q2W9 candidate | `cb998e29…b9c55cf` | unchanged |
| Q2W9 live baseline | `fce415ea…e28143` | exactly matches the pre-existing page body |

The local candidate hash and the live page hash differ by design: the candidate
is pre-normalization HTML; the live hash is Canvas's stored body. The accepted
Q2W8 live body still matches its own recorded post-release readback.

## 4. Q2W9 editorial readiness — NOT READY

The canonical candidate validates PASS (33/33 checks, 18 sections, 11/11 Family
Quick Links), but it is **not release-ready**:

- Two carried-forward verification items remain: example dates and December 18
  dress guidance.
- All five important-date entries are marked `verificationRequired`.
- The candidate contains internal verification wording that must not be
  published to families ("Verify with the school before publishing", "The school
  will confirm final uniform details").
- Preparation readiness is FAIL: unresolved verification plus conflicts.

These are preserved, not hidden or "fixed" with invented facts. The packet marks
`NOT_READY` and lists every blocker.

## 5. Studio render divergence

The studio's seeded render is **not** byte-identical to the canonical candidate.
The observable difference is the birthday section: the studio has no private
roster source in this environment, so it renders 17 sections while the canonical
artifact has 18.

For this week the packet freezes the byte-exact canonical artifact instead of the
studio preview. Freezing from the studio preview would silently drop the birthday
section. The packet records `STUDIO_RENDER_DIFFERS` and
`studioRenderMatchesArtifact: false`.

## 6. Defects found and fixed

1. **Live verification used the page-index object, which omits `body`**, producing
   an empty-string content fingerprint. The verifier now prefers the direct page
   GET when it is the same page the index matched.
2. **Soft page reads could turn an auth/transport failure into "target missing".**
   The read-only client now exposes strict `get_course_strict`,
   `find_page_strict`, and `list_pages_strict` GET variants; verification uses
   them so failures report `SOURCE UNAVAILABLE`.
3. **No verified target contract.** Added `build_target_contract` and
   `verify_contract`, binding course/page/title/slug/front-page/published/body
   hash/time/provenance/operation. A freeze now requires a `VERIFIED_TARGET`
   contract.
4. **The studio could not reconcile canonical-scope page releases.** Reconciliation
   now normalizes the canonical scope.
5. **Simulated releases could read as live publications.** Verified non-live
   releases now display `SIMULATED VERIFIED — …`.
6. **No first-release packet.** Added a local packet generator that freezes the
   canonical artifact and states `NOT AUTHORIZED FOR LIVE PUBLICATION`.

## 7. First-release packet

Generated privately under
`.local/newsletter-studio/release-packet/q2w9/`:

- `packet.json` — full evidence
- `packet-redacted.md` — shareable, no student names or credentials

Packet status: `NOT_READY`.

Required operations:

- `PAGE_BODY_UPDATE` for the exact frozen candidate and verified target.
- `FRONT_PAGE_SELECTION` only if the owner decides Q2W9 should become the home
  page.
- `ANNOUNCEMENT_CREATE` only if a separate announcement is approved.

No approval, token, or live authorization is issued by the packet.

## 8. No-write certification

- Live read-only verification: PAGE VERIFIED, `liveVerified: true`,
  `canvasWrites: 0`.
- Target contract re-verification: valid, `canvasWrites: 0`.
- Q2W9 simulated preflight: blocked on unresolved editorial verification and the
  mandatory teacher approval; `canvasWrites: 0`.
- Synthetic mechanics rehearsal: preflight 0 writes, fake transport only,
  backup/readback verified, reconciliation `PUBLISHED_VERIFIED`, audit ledger
  4 events verified, display `SIMULATED VERIFIED — PUBLISHED — READBACK VERIFIED`.
- Q2W9 print certification: PASS, 4 US Letter pages, 18 sections, no findings.
- Live Canvas write count: **0**.

The Q2W9 packet itself does not reach a release simulation because it is blocked
at preflight. The mechanics rehearsal is explicitly synthetic and is not a Q2W9
publication.

## 8a. Certification evidence

| Check | Result |
| --- | --- |
| NS3-F verification tests | PASS 10 |
| NS3-E production-readiness tests | PASS 42 |
| NS3-D publishing tests | PASS 20 |
| Service / design / NS3-C Python suites | PASS 9 / 12 / 10 |
| NS3-F browser QA | PASS 33/33, Chromium + Firefox + WebKit |
| NS3-D browser QA | PASS 35/35 |
| NS3-E browser QA | PASS 40/40 |
| NS3-B design QA | PASS 392/392 |
| NS3-A UI test | PASS 38/38 |
| Synthetic print certification | PASS 26/26 |
| Q2W9 candidate print certification | PASS, 4 US Letter pages, 0 findings |
| Newsletter Studio status | PASS 198 / WARN 1 / FAIL 0 |
| NS3-C browser QA | NOT RUN (owner local source data absent in this worktree) |

Screenshots and reports are private under
`.local/newsletter-studio/qa/ns3f/` and `.local/newsletter-studio/qa/ns3e/`.
axe-core and VoiceOver remain NOT RUN for the same reasons as NS3-E (not
installed / visible-desktop requirement).

## 9. Commands

```bash
# Read-only live target verification (authorized GETs only)
python3 -m scripts.newsletter_studio.publishing.verification --week Q2W9 --live

# Build the local first-release packet (not an approval)
python3 -m scripts.newsletter_studio.release_packet --week Q2W9 --live \
  --print-certification .local/newsletter-studio/qa/ns3f/q2w9-print-summary.json

# Cached status, no network
bin/chief-of-staff --newsletter-studio-target-status
```

## 10. Remaining production blockers

1. Resolve the two carried-forward verification items and the five date/dress
   notes; remove internal verification wording by replacing it with confirmed
   facts.
2. Re-freeze and rebuild the packet after the content changes.
3. Obtain the owner's `PAGE_BODY_UPDATE` approval for the exact candidate.
4. Decide whether Q2W9 becomes the course front page; if yes, approve the
   separate `FRONT_PAGE_SELECTION` operation.
5. Decide whether an announcement is needed; if yes, prepare, duplicate-check,
   and approve `ANNOUNCEMENT_CREATE`.
6. Only then consider a separate owner-authorized live activation mission. Live
   writes remain disabled in this build (`BUILD_SUPPORTS_LIVE_WRITES = False`).

## 11. Non-activation statement

This phase produced no Canvas mutation, no publication, no announcement, no
front-page change, and no rollback. It reports the real target, the real
front-page state, the real content fingerprint, and the real unresolved editorial
work.
