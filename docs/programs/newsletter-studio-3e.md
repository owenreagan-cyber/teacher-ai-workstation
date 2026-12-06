# Newsletter Studio 3.0 — Phase NS3-E: Production Readiness and Release Authorization Boundary

```text
Status: implemented and simulated-certified
Phase: NS3-E (follows NS3-D, PR #477/#478)
Live Canvas writes: ZERO
Live publish button: absent by design
Owner approval required for: any real page update, front-page selection,
  announcement create/update/schedule, or rollback
```

NS3-E finishes the production-readiness architecture on top of NS3-A/B/C/D. It
adds read-only target verification, an unreachable-but-reviewable production
transport contract, six non-interchangeable operation approvals, independent
front-page selection, audited announcement reuse/update, an append-only audit
ledger, rollback preparation, and local weekly automation.

It does **not** publish anything. Every release in this phase runs against the
existing `FakeDeployClient`.

## 1. Why this phase exists

NS3-D could freeze a candidate and run a fake-transport release. It could not
answer four production questions:

1. Is the Canvas target really the page we think it is, right now?
2. Can one approval accidentally authorize a different operation?
3. Can we reconstruct exactly what happened, after the fact, from evidence?
4. Can weekly preparation happen without a teacher re-deriving everything?

NS3-E answers those questions without granting live authority.

## 2. Modules

| Path | Role |
| --- | --- |
| `scripts/newsletter_studio/publishing/scopes.py` | Six operation scopes; scope↔operation binding; fail-closed crossing guard |
| `scripts/newsletter_studio/publishing/verification.py` | GET-only Canvas target verification with provenance and status vocabulary |
| `scripts/newsletter_studio/publishing/transport.py` | Production transport contract, release authorization, allowlist, replay protection; **construction always fails in this build** |
| `scripts/newsletter_studio/publishing/front_page.py` | Independent front-page preflight and simulated release |
| `scripts/newsletter_studio/publishing/audit.py` | Append-only, hash-chained ledger, verification, rotation, export |
| `scripts/newsletter_studio/publishing/approvals.py` | Operation approvals, nonces, before-state binding (extends NS3-D) |
| `scripts/newsletter_studio/publishing/release.py` | Announcement update/reschedule, release-state classification, simulated rollback |
| `scripts/newsletter_studio/automation.py` | Idempotent weekly preparation; preparation only, never publication |
| `apps/newsletter-studio/` | Production readiness dashboard, operation approval panel, recovery and audit panels |

Existing abstractions are reused: the frozen candidate model, the fake deploy
client, the canonical renderer, the theme engine, the event verification model,
and the NS3-D `LIVE_WRITES_DISABLED` guard.

## 3. Read-only Canvas target verification

`verification.py` can only call GET-style methods. `ReadOnlyCanvasView` raises
`READ_ONLY_VIOLATION` for every mutation method, records which reads were
issued, and asserts that a verification run performs zero Canvas writes.

Status vocabulary:

```text
COURSE VERIFIED
PAGE VERIFIED
FRONT PAGE VERIFIED
ANNOUNCEMENT TARGET VERIFIED
SOURCE UNAVAILABLE
TARGET MISMATCH
AMBIGUOUS TARGET
```

Provenance rules:

- `evidence: "live"` only when an authorized Canvas GET produced the data in
  this session. An injected client is **fixture** evidence unless the caller
  explicitly declares `evidence="live"`.
- `liveVerified: true` only when evidence is live, the page identity matched,
  and zero writes occurred.
- A fixture or local baseline can be useful, but it is reported as
  `evidence: "fixture"`/`"none"` and `verificationClass: "FIXTURE"`/`"LOCAL"`.
- Cached metadata is written only under `.local/newsletter-studio/publishing/verification/`
  and contains hashes and identities, never page bodies or credentials.

When no authorized read-only connection is available, the report is
`SOURCE UNAVAILABLE`. That is the expected result in this phase's automated run
and is not a failure of local engineering.

Owner-run live check (read-only):

```bash
python3 -m scripts.newsletter_studio.publishing.verification --week Q2W9 --live
```

The default (no `--live`) never opens a network connection.

## 4. Secure live transport boundary

`transport.py` defines the contract a future live adapter must satisfy:

- Short-lived, single-use `ReleaseAuthorization` bound to candidate id,
  manifest hash, HTML hash, content hash, verification hash, course id, object
  id, operation, issue/expiry, and expected before-state hash.
- Exact course/object/operation allowlist (`TransportAllowlist`).
- Replay protection through an `O_EXCL` consumed marker.
- Dependency injection only; no module-level writable Canvas singleton.
- Audit before and after every operation.

Three barriers are required for a live write. Only the first two can exist in
this build:

1. A valid release authorization from the trusted approval boundary.
2. A transport constructed with that authorization and allowlist.
3. `BUILD_SUPPORTS_LIVE_WRITES = True` — a **source constant**. It is `False`.

No environment variable, local boolean, feature flag, CLI switch, UI toggle, or
browser request can change a module constant at runtime. `build_transport()`
therefore raises `LIVE_WRITES_DISABLED` for every production request, even with
a syntactically valid authorization and every local flag set.

`GuardedProductionTransport` exists so review can read the intended contract and
so tests can prove its constructor fails closed.

Remaining activation dependency before any real write: a reviewed code change
that sets the build constant, a separate owner-authorized live mission, live
credential presence, and a successful read-only preflight against the real
target. Until then, live writes remain zero.

## 5. Operation-specific approval scopes

| Scope | Authorizes | TTL |
| --- | --- | --- |
| `PAGE_BODY_UPDATE` | Page body only | 8 h |
| `FRONT_PAGE_SELECTION` | Selecting the course front page | 60 min |
| `ANNOUNCEMENT_CREATE` | Creating one new announcement | 8 h |
| `ANNOUNCEMENT_UPDATE` | Editing one existing announcement | 60 min |
| `ANNOUNCEMENT_SCHEDULE` | Changing delivery time | 60 min |
| `ROLLBACK_EXECUTE` | Restoring a page from a verified backup | 30 min |

Scopes are not interchangeable. `scopes.assert_operation` rejects every crossing
with `WRONG_OPERATION_SCOPE`. Approvals additionally bind:

- candidate id, manifest hash, HTML hash, content hash, verification hash;
- course/page/slug and the expected before-state hash for target-bound scopes;
- the exact announcement title, body, existing announcement id, original body
  hash, and proposed delivery time for announcement scopes;
- a single-use nonce consumed by the release that uses it; reuse raises
  `APPROVAL_REPLAY`. Legacy and canonical scope aliases share one release
  history, so a record cannot be executed twice through different names.

Legacy NS3-D scopes (`page`, `announcement`, `rollback`) remain accepted and
normalize to exactly one canonical scope; they never widen authority.

## 6. Front-page selection

Front-page selection is an independent operation:

- its own preflight (`front_page.run_front_page_preflight`);
- its own approval (`FRONT_PAGE_SELECTION`);
- its own confirmation phrase (`SET Q2W9 FRONT PAGE`);
- its own release record and display status;
- its own readback (exactly one front page, and it is the requested page).

A page-body release never changes `front_page`, and a front-page release never
changes the page body. Already-selected pages produce `ALREADY_FRONT_PAGE` with
no write. Concurrent front-page changes, wrong course, missing target, expired
approval, and readback mismatch all fail closed.

## 7. Announcement reconciliation, reuse, and update

`announcements.reconcile` classifies existing same-title announcements:

| Matches | Classification | Decision |
| --- | --- | --- |
| 0 | `NEW` | `CREATE_NEW` (`ANNOUNCEMENT_CREATE`) |
| 1, identical body and schedule | `EXACT_MATCH` | `REUSE_EXISTING`, no write |
| 1, same body, different schedule | `SCHEDULE_CHANGED` | `REQUIRE_SCHEDULE` |
| 1, different body | `TITLE_CHANGED_BODY` | `REQUIRE_UPDATE` |
| 2+ | `AMBIGUOUS` | `BLOCK_RESOLVE` |

An update always captures the existing announcement's identity and body hash
before writing, and readback must match the approved draft. A body-only update
leaves an existing delivery schedule untouched; a schedule change requires its
own approval. Reloading the
release screen on an exact match produces `ALREADY_EXISTS — NO WRITE` rather
than a second announcement.

Scheduling uses `America/New_York` wall-clock time and Canvas
`delayed_post_at`. `dst_info` rejects nonexistent spring-forward times
(`NONEXISTENT_LOCAL_TIME`) and reports fall-back ambiguity instead of silently
choosing an instant.

## 8. Append-only audit ledger

`.local/newsletter-studio/publishing/ledger/events.jsonl` stores one JSON event
per line. Each event carries `prevHash` and `eventHash`, and a separate head anchor
records the expected newest sequence and hash. Editing, reordering, or deleting
an event anywhere in the chain — including the newest event — breaks
verification at a known sequence, and appending onto a broken chain is refused.

Events include: candidate frozen/superseded, approval created/revoked/expired,
preflight started/passed/failed, target verified, backup created, operation
attempted/acknowledged, readback matched/mismatched, reconciliation
started/completed, recovery prepared, release finalized, ledger rotated, and
automation run. Every event records timestamp, week, candidate, scope,
operation, target, source fingerprint, approval reference, transport
provenance, before/after hashes, result classification, and the chain hashes.

Sensitive keys (`token`, `secret`, `password`, `cookie`, `authorization`,
`credential`, `bearer`, API keys) are redacted defensively. No student data is
recorded.

Verification is read-only and available from the CLI and Chief of Staff:

```bash
python3 -m scripts.newsletter_studio.publishing.audit --verify
bin/chief-of-staff --newsletter-studio-ledger-status
```

A failed verification reports `TAMPERED_OR_CORRUPT`, blocks publication
authorization (`require_healthy`), and never repairs history silently.

Rotated segments are archived under `ledger/segments/` with an index; the active
file continues the chain from the last archived hash. Verification walks
segments first, then the active tail.

A missing head anchor is itself reported as a verification failure, so deleting
only the anchor does not disable detection.

**Honest limitation:** hash chaining plus the head anchor detects local editing,
reordering, insertion, tail deletion, and anchor removal. It cannot prevent
deletion of the entire local ledger (events and head anchor together) by someone
with filesystem access. The assurance label is therefore `LOCAL_TAMPER_EVIDENT`,
not "immutable".

## 9. Rollback and recovery

Recovery is prepared, not automatic:

1. `evaluate_release_state` classifies the live state read-only as
   `RECOVERED_VERIFIED`, `FAILED`, `PARTIAL`, or `UNKNOWN`.
2. `prepare_recovery` writes a plan with `liveWriteAuthorized: false`.
3. `approve_operation(ROLLBACK_EXECUTE)` binds the release id and backup hash.
4. `simulate_rollback` (fake transport) restores the backup body, published
   state, and front-page flag, and requires readback to match them.

Automatic rollback is refused when the live state is unknown, another user
changed the page, the backup is missing or tampered, the target identity changed,
the approval is invalid, or the release outcome is unknown. A failed readback
never triggers a second write.

## 10. Weekly automation

`scripts/newsletter_studio/automation.py` prepares and never publishes:

- resolves the upcoming instructional week from the canonical calendar;
- reports draft state, required content, editorial verification, theme, print
  readiness, invalidated approvals, and read-only target status;
- surfaces the next required teacher action;
- respects track-out and non-instructional weeks;
- writes one report per week under
  `.local/newsletter-studio/automation/weeks/` and does not rewrite it when
  nothing changed.

Automation may prepare drafts, refresh local evidence, run validations, create
readiness reports, and surface warnings. It may not approve content, grant live
authorization, publish, announce, roll back, or modify protected policies.

Scheduling is opt-in:

```bash
python3 -m scripts.newsletter_studio.automation --enable
python3 -m scripts.newsletter_studio.automation --run-scheduled
python3 -m scripts.newsletter_studio.automation --disable
```

No launchd job or background daemon is installed by this phase. An existing
scheduler may call `--run-scheduled`; `--disable` turns it off.

## 11. Studio interface

The **Production readiness** panel shows six areas: weekly preparation, design
certification, Canvas target, approval, release, and audit. It also exposes:

- an operation selector with approve/revoke/preflight/release controls;
- an explicit confirmation phrase per operation;
- recovery state, rollback preparation, and simulated rollback;
- ledger health and recent events.

Language rules: simulated results read `SIMULATED VERIFIED`; the mode banner
reads `SIMULATION / LIVE DISABLED`. There is no functional live Publish button,
and no simulated release is labelled `LIVE PUBLISHED`.

## 12. Certification evidence

| Evidence | Location |
| --- | --- |
| Python tests | `tests/newsletter_studio/test_ns3e.py` |
| Browser QA | `tests/newsletter_studio/ns3e_qa.cjs` |
| Print certification | `tests/newsletter_studio/ns3e_print_certify.cjs` (synthetic fixtures, US Letter PDFs) |
| QA report + screenshots | `.local/newsletter-studio/qa/ns3e/` (untracked) |
| Status proof | `bash scripts/newsletter-studio-status.sh` |
| Audit proof | `bin/chief-of-staff --newsletter-studio-ledger-status` |
| Weekly prep proof | `bin/chief-of-staff --newsletter-weekly-prep-status` |

Browser QA covers Chromium, Firefox, and WebKit at desktop, tablet, and mobile
widths, plus keyboard focus visibility, labelled controls, 200% zoom reflow,
reduced-motion styling, and the source-unavailable state. It runs locally; the
bounded CI suite runs the deterministic Python and status tests.

## 13. Owner operating guide

1. Open the studio and confirm the mode banner reads `SIMULATION / LIVE DISABLED`.
2. Run weekly preparation and read the next teacher action.
3. Check the Canvas target. `SOURCE UNAVAILABLE` means no authorized read-only
   connection was opened; it does not mean the page is missing.
4. Freeze a candidate. Approve only the operation you actually intend.
5. Run the operation preflight; read every FAIL/WARN line.
6. Run the simulated release with the exact confirmation phrase.
7. Read the release record, recovery state, and audit ledger.
8. For recovery, evaluate the release state, prepare a rollback plan and
   approval, then simulate the rollback.

Any real Canvas mutation requires a separate owner-authorized production
mission. This phase does not grant it.

## 14. Deferred activation work

The following remain deliberately unimplemented and are documented, not hidden:

- setting `BUILD_SUPPORTS_LIVE_WRITES` to `True` in a reviewed change;
- a live mission authorization with live credential presence;
- live announcement update support in the live client (the protocol has no live
  editing method yet, so accidental live editing fails closed);
- a real live rollback execution path;
- live read-only certification against the production Homeroom page;
- a real-world Canvas sanitizer comparison against a published page.

## 15. Q2W8/Q2W9 posture

- Q2W8 remains the accepted historical baseline and is read-only.
- Q2W9 remains local and unpublished.
- No Canvas page, front page, announcement, or rollback was written in this
  phase. Live Canvas write count: **ZERO**.
