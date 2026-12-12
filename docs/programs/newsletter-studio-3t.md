# Newsletter Studio 3.0 — Phase NS3-T: Production Transport Gold

```text
Status: ENGINEERING CERTIFIED AT THE PRODUCTION TRANSPORT LAYER
Live Canvas mutations: 0
Real capabilities consumed: 0
Keychain prompts: 0
Remaining dependency: one bounded owner-mediated Keychain authorization
```

NS3-S stopped at "the live transport does not exist." NS3-T implements it.
This document records exactly what is now real, what is certified, and what
still cannot happen without the owner.

## 1. Confirmed NS3-S findings

Each blocker was re-checked against source at `fadf911`, not accepted from the
report:

| Finding | Verified |
| --- | --- |
| `week9_release.py` fake transport only, `BUILD_SUPPORTS_LIVE_WEEK9_WRITES = False` | Yes |
| NS3-O Ed25519 authority bound to `PAGE_BODY_UPDATE` only | Yes |
| Week 9 HMAC authority is test-only (`Week9TestAuthority`) | Yes |
| Canonical client blocks `files` and `folders` markers and has no announcement update/schedule | Yes |
| NS3-R artifact is capability-only (`liveWritesCompiled: false`) | Yes |
| No real Homeroom asset URLs | Yes (folders contain only `Uploaded Media`, `course_image`) |
| No live operations | Yes |

## 2. What NS3-T adds

Four new production modules and one test module:

| File | Role |
| --- | --- |
| `week9_live_authority.py` | Ed25519 capabilities for all nine Week 9 scopes |
| `week9_live_transport.py` | Narrow live Canvas transport, multipart upload, readback |
| `week9_live_release.py` | Reconcile → authorize → write → read back, durable ledger |
| `week9_artifact.py` | Certified activation record; refuses an uncertified runtime |
| `tests/newsletter_studio/test_ns3t_live_transport.py` | HTTP-level certification and adversarial tests |

The existing NS3-O/Q/R modules are unchanged, so page-body security is not
weakened to support the new operations.

## 3. Operation allowlist

Nine scopes, each with its own exact path allowlist. There is no generic
mutation client and no method that accepts an arbitrary Canvas path.

| Scope | Operation | Canvas traffic |
| --- | --- | --- |
| `PAGE_BODY_UPDATE` | `UPDATE_PAGE_BODY` | `GET/PUT /courses/:id/pages/page_id::pid` |
| `FRONT_PAGE_SELECTION` | `SELECT_FRONT_PAGE` | `GET /front_page`, `PUT page_id::pid` |
| `FRONT_PAGE_RESTORE` | `RESTORE_FRONT_PAGE` | same, separate authority |
| `COURSE_FOLDER_CREATE` | `CREATE_COURSE_FOLDER` | `GET/POST /courses/:id/folders` |
| `COURSE_FILE_UPLOAD` | `UPLOAD_COURSE_FILE` | initiate, multipart, readback, download hash |
| `ASSIGNMENT_CREATE` | `CREATE_ASSIGNMENT` | groups, list, create, readback |
| `ANNOUNCEMENT_CREATE` | `CREATE_ANNOUNCEMENT` | list, create, readback |
| `ANNOUNCEMENT_UPDATE` | `UPDATE_ANNOUNCEMENT` | get, put, readback |
| `ANNOUNCEMENT_SCHEDULE` | `SCHEDULE_ANNOUNCEMENT` | get, put `delayed_post_at`, readback |

Blocked path markers (`grades`, `submissions`, `users`, `enrollments`,
`quizzes`, `modules`, `settings`, `conversations`, …) are refused before a
socket is opened, even if a future rule accidentally matched.

## 4. Authorization model

Every mutation requires an armed, already-consumed Ed25519 capability. The
capability binds:

- scope and operation (one-to-one, no aliases),
- exact course and exact Canvas target,
- descriptor id and release-manifest SHA-256,
- payload SHA-256,
- before-state SHA-256 (page, Front Page, announcement),
- schedule timestamp where relevant,
- issuer, nonce, issue time, expiry (max 900 s),
- an internally generated technical nonce (bound as `approvalNonceSha256`;
  NS3-V.1 removed the manual prompt, and the nonce is not owner-approval evidence),
- production artifact identity,
- key id of the pinned trust anchor.

The legacy capability path retains the explicit confirmation phrase for old
records. NS3-V.1 supersedes the manual nonce prompt for the normal release path:
the nonce and phrase are generated inside the trusted authority with `secrets`,
and a signed, stage-specific activation record is the owner-approval boundary.
An automatic nonce is never treated as approval.

Consumption goes through the existing NS3-N replay authority. In production
that is the macOS Keychain item; the local marker is secondary evidence. A
normal `.local` restore cannot replay a consumed capability.

`Week9LiveCanvas.arm()` has no verification override: it always verifies against
the pinned public key, then requires a durable consumption marker whose
capability id and approval-nonce hash match the record. A direct call such as
`update_page_body(...)` without an armed capability raises `CAPABILITY_REQUIRED`
before any network access. Arming is a capture-and-clear operation, so two
threads cannot use one capability twice.

## 5. File upload protocol

Real Canvas three-step upload:

1. `POST /api/v1/courses/:id/files` with name, size, MIME, parent folder.
2. Multipart `POST` to the returned `upload_url`, **without** the bearer token.
3. Completion response → `GET` the file → verify name, MIME, size, folder.
4. `GET .../files/:id/download` → SHA-256 must equal the authorized payload.

Host policy: HTTPS only, and only the approved Canvas host or allowlisted
storage suffixes (`amazonaws.com`, `instructure.com`, `instructuremedia.com`,
`cloudfront.net`). Redirects are followed only to allowlisted hosts, at most
three, and the `Authorization` header is stripped on every redirect. 301/302/303
become bodyless GETs; 307/308 preserve the request. An unapproved destination is
refused before the request is sent. Upload placement is bound by the signed
`parentFolderPath`, resolved from live Canvas folders; the readback rejects an
empty or mismatched folder id.

All list reads (`assignments`, `assignment_groups`, `announcements`, `folders`,
`files`) follow Canvas `Link: rel="next"` pagination with an origin check and a
page cap, so duplicate detection cannot miss an object beyond page one.

## 6. Certified activation

Live writes cannot be enabled by a boolean or an environment variable. The only
production entrypoint, `Week9LiveCanvas.from_env()`, calls
`week9_artifact.assert_activated()`, which requires
`config/curriculum/canvas/week9-production-activation.json` to:

- be `CERTIFIED`,
- list exactly the nine scopes (NS3-V.1 now signs a stage-specific subset of the
  nine; see `newsletter-studio-3v.md`),
- match the SHA-256 of the three runtime modules **and** their security-relevant
  dependencies (`models`, `replay_authority`, `release_authority`, `scopes`,
  `safe_http`),
- name the pinned public key id and source revision,
- carry a matching deterministic artifact identity that includes the revision,
- carry a valid Ed25519 signature over the record.

Editing any covered file after certification breaks the identity and fails
closed. `Week9LiveRelease` also refuses an `artifactIdentity` that does not match
the activation record, and binds its ledger to the manifest hash and identity.
Trust limit (same as NS3-K): an attacker who can rewrite the repository, the
pinned signature and the owner's git history can change the gate; commit review
and the pinned key remain the anchors. The legacy `BUILD_SUPPORTS_LIVE_WRITES`
constant governs the older page-body transport only; the Week 9 path is gated by
this signed record.

## 7. Release executor

`Week9LiveRelease` performs, per operation:

1. Read-only reconcile: `ALREADY_SATISFIED`, `PENDING`, or a hard conflict.
2. Conflict → stop. Duplicate assignment/announcement → never overwritten.
3. Issue one capability bound to the live before-state.
4. Consume it (owner Keychain in production) and arm the transport.
5. One write, then independent readback by the transport.
6. Durable ledger `PENDING/STARTED/VERIFIED/ALREADY_SATISFIED/FAILED/UNKNOWN`
   plus an append-only audit line, updated under an exclusive file lock and
   bound to the release id, manifest hash and artifact identity.

Dependency rule: an operation with unsatisfied `requires` is refused. If the
transport provably made no mutating request, the executor releases the replay
claim so a corrected attempt is possible and records `FAILED`. If a write was
attempted, it records `UNKNOWN` and never retries blindly. Front Page restore has
its own reconcile branch, so a retry after an applied restore is idempotent.

## 8. Test certification

`tests/newsletter_studio/test_ns3t_live_transport.py` drives the real
`Week9LiveCanvas` against an isolated local HTTP server that emulates Canvas.
It asserts HTTP method, path, form fields, and headers — not an in-memory model.

Covered:

- Page update serialization, readback, wrong before-state, wrong course, missing capability.
- Front Page select/restore, moved-previous refusal.
- Nested folder creation with parent-path resolution and idempotency.
- Upload: token absence on storage, signed-redirect follow, untrusted-host
  refusal, wrong bytes, wrong folder, download hash mismatch.
- Assignment group/settings binding, wrong group, duplicate/conflict.
- Announcement duplicate/conflict, non-announcement topic refusal, schedule
  held (posted_at null) semantics.
- Pagination of Canvas list endpoints.
- Claim release after a provable no-write failure; ledger release binding.
- Signed activation record, tampered component, forged signature.
- Announcement create/schedule semantics, past schedule, update before-state.
- Authorization: wrong scope, tampered target, tampered signature, expiry,
  replay, confirmation phrase, synthetic-key rejection.
- Executor: verify+ledger, already-satisfied, dependency refusal, ambiguous
  write → `UNKNOWN`, concurrent consumption (one winner).
- Activation: certified record, missing record, tampered component, exact scopes.

Result: **54 tests, 0 failures**.

## 9. Fresh live read-only preflight (2026-12-12)

Zero writes, zero Keychain access, zero errors.

| Course | Page | Body SHA-256 | Current Front Page |
| --- | ---: | --- | ---: |
| Math 26404 | 798083 | `fce415ea…e28143` | 798081 |
| Reading/Spelling 26442 | 798006 | `fce415ea…e28143` | 798003 |
| Language Arts 28171 | 876764 | `fce415ea…e28143` | 876762 |
| Science 28166 | 876791 | `fce415ea…e28143` | 876786 |
| Homeroom 26429 | 798104 | `fce415ea…e28143` | 798102 |

All five targets are published, slug `q2w9-december-14-18-2026`. The identical
placeholder body hash is the legitimate seed content; identity is bound per
course/page separately. Zero of the eight assignments and nine announcements
exist. Homeroom folders contain only `course files`, `Uploaded Media`,
`course_image` (root id `430392`). Power Up D file `6120828` is present,
`application/pdf`, 112,626 bytes. History front page is `876754`, untouched.

## 9a. Independent security review

A separate read-only reviewer inspected the production source and the tests.
The first pass returned **Critical 0 / High 8**. Every High was fixed and the
reviewer re-ran the review on the revised code:

```text
Verdict (blocking threshold): PASS
Critical findings = 0
High findings = 0
Medium = 7, Low = 7 (all fail closed)
```

The seven remaining Mediums are operability/defence-in-depth items, not
unintended-write or credential-egress paths. Notable ones: the local
consumption marker is unsigned (a `.local` writer could fabricate one for a
still-valid capability), the approval nonce is not recorded as used, and the
legacy `BUILD_SUPPORTS_LIVE_WRITES` status surface still describes only the older
page-body transport. These are recorded as residuals for the activation mission.

## 9b. Production artifact fingerprint

The signed activation record is
`config/curriculum/canvas/week9-production-activation.json`:

```text
status          CERTIFIED
sourceRevision  fadf911+ns3t
publicKeyId     f980381236bfaf08648779a766e25f6d8affdff735ea06d65c9590e42dc2642b
artifactIdentity 79ac12171508cb707dcb1742a2df22823cf44315c7dbe44d4eb45b2d51bb53bf
covered files   8 (runtime + replay + models + scopes + safe_http)
signature       Ed25519 over the record
```

`Week9LiveCanvas.from_env()` refuses to construct unless this record verifies.
The record must be regenerated after the reviewed commit is merged.

## 10. What remains: one owner action

The sole remaining dependency is the owner-mediated Keychain claim performed by
`authority.consume_capability()`. It is intentionally not executed unattended.
See the completion report for the exact bounded procedure.

## 11. Non-activation statement

No Canvas write, no folder creation, no upload, no assignment, no announcement,
no Front Page change, and no Keychain access occurred in this phase. The
production activation record is present only to certify the reviewed runtime,
not to execute a release.
