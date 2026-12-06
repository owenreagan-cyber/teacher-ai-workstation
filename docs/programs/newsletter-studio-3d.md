# Newsletter Studio 3.0 — Phase NS3-D

Status: implemented teacher approval and controlled-publication rehearsal
Owner: Owen Reagan
Canonical requirements: `docs/programs/homeroom-newsletter-standard-v2.md`
Foundation: `docs/programs/newsletter-studio-3a.md`, `newsletter-studio-3b.md`, `newsletter-studio-3c.md`

NS3-D adds the approval and release stage to Newsletter Studio 3.0. It freezes
the exact candidate that a teacher reviewed, records separate approvals for a
page update and an announcement, runs a read-only preflight, and rehearses the
release through the repository's existing guarded deployment boundary — using
only a fake transport. It adds no second Canvas client and no live write path.

Launch:

```bash
cd ~/Projects/teacher-ai-workstation
python3 -m scripts.teacher_workstation.server
# open http://127.0.0.1:4310/studio → Approval & release
```

Status: `bin/chief-of-staff --newsletter-studio-status`

## Hard boundary

- Live Canvas writes are disabled in this build. The service reports
  `liveWritesEnabled: false` and the release functions raise
  `LIVE_WRITES_DISABLED` if `live=True`.
- The publishing package constructs no `LiveDeployClient`. It reuses the
  existing `DeployClient` contract and `FakeDeployClient` from
  `scripts/canvas_llm_deploy/client.py`.
- A Git merge is not publication authorization. NS3-D evidence is rehearsal
  evidence, not a live deployment.
- No credentials, tokens, or student data are written under `.local`.

## Workflow

1. **Save the draft.** Freezing requires a saved draft so the candidate cannot
   drift from what the teacher reviewed.
2. **Freeze the candidate.** The studio writes immutable artifacts under
   `.local/newsletter-studio/publishing/candidates/<candidateId>/`:
   `manifest.json`, `newsletter.html`, `print.html`, `plan.json`, and, when a
   verified baseline exists, `baseline.html`.
3. **Approve the page** (`UPDATE_PAGE`). This is a separate scope from an
   announcement and is bound to the frozen candidate and its exact target.
4. **Run page preflight.** GET-only. It resolves the existing Homeroom page,
   checks candidate integrity, validation, required sections, family links,
   editorial verification, print document state, target identity, live baseline
   hash, approval validity, and the concurrency lock. It records
   `canvasWrites: 0`.
5. **Run the dry-run page release.** Requires the exact confirmation phrase
   `PUBLISH <WEEK> PAGE`. The release saves the before-state backup, verifies
   the live identity has not moved, writes through the fake transport, then
   reads back the page and verifies id, title, slug, published state, and body
   hash. No success is reported without a matching read-back.
6. **Reconcile or recover.** A partial/unknown result can be reconciled
   read-only. In a dry run, reconciliation starts its fake sandbox from the
   released candidate body so it audits the observed post-write state instead
   of the pre-write baseline. Recovery is prepared from the saved backup and is
   explicitly `liveWriteAuthorized: false`.
7. **Announcements are separate.** Save an announcement draft, approve it, run
   announcement preflight, and run its own dry-run release. Page approval never
   authorizes an announcement.

## Approval binding

Each approval record binds:

| Binding | Purpose |
| --- | --- |
| `candidateId` | One frozen candidate revision |
| `candidateManifestHash` | Manifest integrity |
| `candidateHtmlSha256` | Exact page body |
| `contentHash` | Normalized content fingerprint |
| `verificationHash` | Editorial verification state |
| `courseId`, `pageId`, `pageSlug` | Exact existing target |
| `operation` | `UPDATE_PAGE` or `CREATE_ANNOUNCEMENT` |
| `approvedBy`, `approvedAt`, `expiresAt` | Approver, time, expiry |
| `announcementHash` | Exact announcement title/body/schedule/policy |

A new candidate revision revokes prior approvals. Any change to the candidate,
verification state, target, or announcement draft invalidates the approval.
Approvals expire after 24 hours.

## Release status vocabulary

| Stored status | Display |
| --- | --- |
| `PUBLISHED_VERIFIED` | `PUBLISHED — READBACK VERIFIED` |
| `SCHEDULED_VERIFIED` | `SCHEDULED — READBACK VERIFIED` |
| `ALREADY_EXISTS` | `ALREADY EXISTS — NO WRITE` |
| `PARTIAL_UNKNOWN` | `PARTIAL / UNKNOWN` |
| `FAILED` | `FAILED` |

## Announcement duplicate handling

Announcement preflight classifies the existing course announcements:

- `NEW` — no same-title announcement; a create is allowed.
- `EXACT_MATCH` — one identical announcement exists; the release reports
  `ALREADY EXISTS — NO WRITE` and performs no write.
- `TITLE_CHANGED_BODY` — a same-title announcement has a different body; create
  is blocked unless the draft explicitly selects `reuse_existing`.
- `AMBIGUOUS` — two or more same-title announcements exist; blocked.
- `SOURCE_UNAVAILABLE` — the read-only lookup failed; blocked.

Scheduled announcements are verified as held from the active student feed until
their scheduled time.

## API

| Route | Purpose |
| --- | --- |
| `GET /api/newsletter/<week>/publish/state` | Current candidate, approvals, target, preflight, releases |
| `GET /api/newsletter/<week>/publish/history` | Release history |
| `POST /api/newsletter/publish/candidate` | Freeze a candidate |
| `POST /api/newsletter/publish/approval` | Approve or revoke a scope |
| `POST /api/newsletter/publish/announcement` | Save an announcement draft |
| `POST /api/newsletter/publish/preflight` | Run a read-only preflight |
| `POST /api/newsletter/publish/release` | Fake-transport release |
| `POST /api/newsletter/publish/reconcile` | Read-only reconciliation |
| `POST /api/newsletter/publish/recovery` | Prepare a recovery plan |

Every POST requires the workstation request token and same-origin guard used by
the existing local server.

## Testing

- `tests/newsletter_studio/test_publishing.py` — 20 offline tests: immutable
  freeze, tamper detection, approval binding/expiry, independent announcement
  approval, revision supersession, read-only preflight, baseline drift, page
  release read-back, duplicate release, live-disable, partial write and
  recovery, announcement post/schedule/duplicate/ambiguous handling, target
  duplication, and service integration.
- `tests/newsletter_studio/ns3d_qa.cjs` — 35 browser checks across Chromium,
  Firefox, and WebKit: live-disabled affordance, freeze, approval, preflight,
  page and announcement release, reconciliation, recovery, fake-transport
  enforcement, responsive layout, and baseline byte integrity.

Evidence: `.local/newsletter-studio/qa/ns3d/` (screenshots and
`ns3d-qa.json`).

## Current state

- Q2W8 remains the accepted, immutable baseline.
- Q2W9 remains local and unpublished.
- All NS3-D release tests and QA use the fake transport.
- Live Canvas write count for NS3-D: **ZERO**.

## Non-activation

This phase does not send a request to Canvas. It does not create, rename,
delete, or front a page. It does not create or schedule an announcement against
Canvas. It does not run a rollback. Any future live release requires a separate
owner authorization, a live transport gate that is not present in this build,
and a new approval bound to the exact candidate being released.
