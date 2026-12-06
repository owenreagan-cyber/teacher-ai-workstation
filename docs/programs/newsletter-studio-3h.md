# Newsletter Studio 3.0 — Phase NS3-H: First Controlled Release Preflight

```text
Status: READY FOR OWNER AUTHORIZATION (page body update)
Week: Q2W9 — December 14–18, 2026
Candidate: ns3d-q2w9-r5-3985d4e3
Live Canvas writes: ZERO
```

NS3-H prepared the first controlled production release without executing any
Canvas mutation. The exact NS3-G candidate was re-verified against the live
Homeroom course, a production preflight was run, the page/front-page/
announcement/rollback mechanics were rehearsed against a fake Canvas, and a
release authorization packet was produced.

## 1. Candidate identity

| Field | Value |
| --- | --- |
| Candidate | `ns3d-q2w9-r5-3985d4e3` |
| HTML SHA-256 | `016e28bd…5dba08e` |
| Content fingerprint | `3985d4e3…e0c5e010` |
| Print HTML SHA-256 | `592ac37c…1e270bf` |
| Sections / links | 18 / 11 |
| Validation | PASS, 33/33 |
| Target | Homeroom 26429, Q2W9 page, `fce415ea…e28143` before-state |

The frozen candidate was immutable and untampered. Q2W8 (`fe78c6ff…927d207`)
and the accepted Q2W9 baseline (`cb998e29…b9c55cf`) were unchanged.

## 2. Live read-only verification

- Course 26429, Homeroom — 4th Grade, available.
- Q2W9 page exact slug/title, published, not the current front page.
- Current front page: Q2W8.
- Q2W9 body exactly matches the candidate before-state.
- One page per slug (no duplicate target).
- 24 announcements; no Q2W9 announcement.
- 0 Canvas writes.

## 3. Production preflight

16 checks, 15 PASS, 0 WARN, and one intentional failure: `teacher-approval`
(no owner authorization exists). The preflight used the exact live before-state
and the frozen verification evidence. `canvasWrites: 0`.

The preflight was run with a fake transport seeded with the live before-state, so
its target check is explicitly `SIMULATED_READ_ONLY`. Live identity is proven
separately by the fresh read-only Canvas verification.

## 4. Fake deployment rehearsal

| Operation | Result |
| --- | --- |
| Page body update | `SIMULATED VERIFIED — PUBLISHED — READBACK VERIFIED`, 1 fake write, readback matched |
| Reconciliation | `PUBLISHED_VERIFIED` |
| Front-page selection | `SIMULATED VERIFIED — FRONT PAGE`, 1 fake write, exactly one front page |
| Announcement create (immediate) | `SIMULATED VERIFIED — PUBLISHED — READBACK VERIFIED`, 1 fake write |
| Interrupted deployment | `PARTIAL / UNKNOWN`; reconciliation `FAILED`; state `PARTIAL`; no automatic second write |
| Page rollback | `RECOVERED VERIFIED`, backup matched, 1 fake write |
| Audit | 16 events, hash chain verified, head anchored |

No simulated status says `LIVE PUBLISHED`.

## 5. Operations and recovery limits

### A. PAGE_BODY_UPDATE — required
Fully rehearsed and recoverable. `ROLLBACK_EXECUTE` restores the agenda backup.

### B. FRONT_PAGE_SELECTION — optional owner decision
Required to make Q2W9 the course home. Rehearsed, but there is **no automated
inverse** in this build. If reversed, the previous front page must be re-selected
manually or a future scoped recovery operation must be added.

### C. ANNOUNCEMENT_CREATE — optional owner decision
Immediate announcement only; no send time is proposed. Rehearsed, but there is
**no automated delete/edit inverse**. A wrong announcement must be corrected
manually.

## 6. Release source set

The candidate was frozen against the clean editorial-v4 source set and the
canonical calendar. The historical `premium-candidate-gold` Q2W9 plan is a
superseded baseline and must **not** be included in the release source set.
Using the owner's default outbox without that exclusion reintroduces stale
verification flags and correctly blocks preflight.

Before authorizing, re-run the live target check and confirm the candidate
verification hash still matches the current preparation state.

## 7. Birthday privacy

The authorized private roster is now mode `0600`, owner-only, untracked, and
still loads through the adapter. The candidate retains all 18 sections. No
student names are present in tracked files or the redacted packet.

## 8. Packet

Private location: `.local/ns3h/release-packet/q2w9/`

- `packet.json`
- `packet-redacted.md`
- `teacher-summary.md`

Status: `READY_FOR_OWNER_AUTHORIZATION`, 0 blockers. Authorization flags are
false: no teacher approval, no live token, no live publication authority.

## 9. Code repairs

1. Print certification `status: PASS` now satisfies the preflight document check
   when the older `document` field is absent.
2. Target provenance is derived from the transport kind: a fake/simulated
   resolution is labeled `SIMULATED_READ_ONLY`, a genuine read-only or live
   transport is labeled `LIVE_VERIFIED`.
3. Announcement preflight no longer requires the page body/front-page state; an
   announcement can be preflighted after a page release.
4. Rollback reports expose `RECOVERED VERIFIED` / `PARTIAL / UNKNOWN` display
   statuses.

Regression tests: `tests/newsletter_studio/test_ns3h.py`.

## 10. Stop boundary

No Canvas page update, front-page change, announcement, or rollback was
executed. Live writes remain disabled. Each operation requires a separate owner
authorization.
