# Newsletter Studio 3.0 — Phase NS3-Q: Week 9 Production Capability Expansion

```text
Status: ENGINEERING GOLD / RELEASE READY FOR OWNER REVIEW
Live Canvas publication: NOT AUTHORIZED
Live Canvas mutations: ZERO
Real capabilities issued: ZERO
Keychain access: NONE
```

NS3-Q extends the publishing architecture from a single `PAGE_BODY_UPDATE`
allowlist to seven independently scoped, operation-bound capabilities for the
complete Week 9 release. It does not activate live writes.

## Scopes

| Scope | Operation | Target binding |
| --- | --- | --- |
| `PAGE_BODY_UPDATE` | `UPDATE_PAGE_BODY` | course, page id, slug, title, published/front-page state, before-state, candidate body hash |
| `COURSE_FILE_UPLOAD` | `UPLOAD_COURSE_FILE` | course, filename, MIME, byte size, SHA-256, folder, candidate |
| `COURSE_FOLDER_CREATE` | `CREATE_COURSE_FOLDER` | exact course and folder path |
| `ASSIGNMENT_CREATE` | `CREATE_ASSIGNMENT` | course, title, group, points, grading, submission, due, final-grade inclusion, description |
| `ANNOUNCEMENT_CREATE` | `CREATE_ANNOUNCEMENT` | course, title, message hash, schedule, candidate/package |
| `ANNOUNCEMENT_UPDATE` | `UPDATE_ANNOUNCEMENT` | announcement id, before-message hash, title, message hash |
| `ANNOUNCEMENT_SCHEDULE` | `SCHEDULE_ANNOUNCEMENT` | announcement id, before-schedule, exact schedule |

The existing `PAGE_BODY_UPDATE` writer and `COURSE_FILE_UPLOAD` module are
preserved. `week9_release.py` is additive and does not widen either control.

## Implementation

- `scripts/newsletter_studio/publishing/week9_release.py` — signed one-use
  authorizations, durable replay markers, exact descriptor/payload/before-state
  binding, in-memory fake Canvas, readback, audit, and adversarial rejection.
- `scripts/newsletter_studio/publishing/file_uploads.py` — NS3-P upload
  boundary, retained.
- `tests/newsletter_studio/test_ns3q_week9_release.py` — 36 tests covering the
  full 24-operation sequence and adversarial cases.
- `tests/newsletter_studio/test_ns3p_file_uploads.py` — 19 upload tests.

## Week 9 package

| Object | Quantity |
| --- | ---: |
| Existing page updates | 5 |
| File uploads | 4 |
| Folder creations | 1 |
| Gradebook assignments | 8 |
| Announcements | 6 |

The fake-transport release executes all 24 operations and reports:
`SIMULATED VERIFIED`, zero live writes.

## Artifact

`ns3q-prod-<source-revision>-capability-1` is a staged capability artifact with
all seven scopes and live writes compiled disabled. The build refuses a dirty
tree and records the exact source revision and component hashes. Its certification covers
import, scope separation, one-use execution, and the full 24-operation fake
release. Activation requires a separate reviewed build, owner-signed
capabilities, the pinned trust anchor/Keychain replay authority, and a fresh
read-only preflight.

## Week 9 content

- Four academic page candidates use the canonical agenda layout with the
  approved At Home sections and Power Up D resource.
- Eight assignment settings are derived from the owner-approved routing
  contract and live assignment groups.
- Six announcements use the complete verified page HTML (weekly objects), the
  exact holiday closing, and the Week 9 spelling exception: Reading/Spelling
  gets the Test 65 announcement only; Language Arts gets the Test 65 assessment
  only.
- Homeroom uses the preserved r5 → canonical r6 → simulated r7 lineage. r7 is
  certification evidence only; a real r7 requires the four actual uploads.

## Independent review

An independent read-only reviewer found no CRITICAL or HIGH issue after fixes.
The capability layer is certified with live writes disabled; residual
defense-in-depth advisories are recorded in the private release packet.

## Boundaries

- No live Canvas upload, page, assignment, announcement, folder, or front-page
  mutation.
- No real capability signed.
- No Keychain probe, unlock, read, or write.
- No owner checkout modification.
- No private packet or credential committed.
