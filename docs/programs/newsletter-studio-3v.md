# Newsletter Studio 3.0 — Phase NS3-V: Stage A Live Homeroom Asset Hosting

```text
Status: STAGE A ENGINEERING / RELEASE SCOPE APPROVED / OWNER KEYCHAIN ACTION REMAINS
Live Canvas mutations: 0
Login-Keychain prompts: 0
Manual nonce prompts: 0
```

NS3-V is a bounded production checkpoint. It creates the two missing Homeroom
folders, uploads the five approved illustrations, verifies every Canvas file by
download hash, writes a completion packet, and stops. It does not touch pages,
assignments, announcements, or Front Pages.

NS3-V.1 simplifies the normal command without weakening authorization. The
owner approves the release scope by choosing Stage A; the tracked policy and
signed activation record enforce that scope. Capability nonces are generated
inside the trusted authority with `secrets`, so no user-entered nonce is read.
An automatically generated nonce is **not** treated as owner approval.

## 1. Baseline

| Item | Value |
| --- | --- |
| Worktree | `~/Projects/taw-ns3s-q2w9` |
| NS3-V baseline | `3c17c4d` (PR #494 merged) |
| NS3-V.1 branch | `feat/ns3v1-simplify-release-authorization` |
| Transport/authorization tests | 61 baseline + 29 NS3-V.1 |
| Activation record | stage-specific, owner-signed, regenerated after the change |

## 2. Stage A boundary (trusted layers, not CLI-only)

The normal command is:

```bash
python3 -m scripts.newsletter_studio.publishing.week9_stage_a_runner \
  --stage assets --execute
```

The local launcher `python3 .local/ns3v/run_stage_a.py --stage assets --execute`
delegates to the same tracked runner. There is no nonce prompt and no
`--nonce-file` option.

Four independent layers enforce the stage:

- The signed activation record pins `releaseStage = assets`, course `26429`,
  the exact two asset scopes, the exact seven descriptors, and is exposed only
  as an opaque `VerifiedActivation`.
- `ReleaseScope` (created by `week9_stage_a.stage_a_release_scope`) must match
  that signed stage/course/scope/descriptor allowlist.
- `Week9LiveCanvas(allowed_scopes=..., activation=...)` rejects `arm()` for any
  scope outside `{COURSE_FOLDER_CREATE, COURSE_FILE_UPLOAD}`, any capability
  without `releaseScopeSha256`, or any operation outside the signed activation
  record, before a network request.
- `Week9LiveRelease(allowed_scopes=..., release_scope=...)` rejects any
  operation outside the same set in `_check_manifest`, before reconcile,
  capability issuance, or I/O.
- The authority, executor, and transport all call
  `week9_stage_a.assert_operation_target_allowed()`, so an arbitrary Stage A
  folder path, filename, MIME type, size, or SHA-256 is rejected even if the
  descriptor name is approved.

The assets branch builds only folder/upload operations and returns after the
readback. There is no call into Stage C and no auto-continue.

Tests prove all layers:
`test_stage_a_executor_rejects_page_scope`,
`test_stage_a_transport_rejects_page_capability`, and
`test_stage_a_scope_cannot_execute_stage_c`.

## 2a. Pinned asset bytes (security-critical)

`scripts/newsletter_studio/publishing/week9_stage_a.py` is part of the certified
artifact (11 covered files, including `release_scope.py` and
`week9_stage_a_runner.py`). The verifier `week9_artifact.py` cannot hash itself;
it remains protected by the reviewed commit and pinned signature, the same
documented trust limit as NS3-K. It pins:

- course `26429`,
- the two allowed scopes,
- the five exact filenames, MIME types, sizes and SHA-256 digests.

`verify_asset_bytes()` runs before any capability is issued and raises
`ASSET_BYTES_CHANGED` if a file at rest differs by even one byte or has the
wrong size. Tests cover altered bytes and an extra asset. The rehearsal asserts
exactly 2 folder POSTs, 5 file initiations and 5 storage uploads.

## 2b. Nonce simplification (NS3-V.1)

| Control | Before | After |
| --- | --- | --- |
| Owner approval prompt | `Owner approval nonce (no echo)` | removed |
| Nonce source | owner-entered | `secrets.token_urlsafe(32)` inside `week9_live_authority` |
| Owner approval boundary | prompt + phrase + key | owner-signed, stage-specific activation record + key |
| Capability binding | nonce + phrase | same Ed25519 binding, internally generated nonce, plus `releaseScopeSha256` checked against the executing scope |
| Replay protection | Keychain + local marker | unchanged, now also binds `releaseScopeSha256` |
| Audit | ledger + `audit.jsonl` | unchanged, plus `releaseScope` in packet |

The automatic nonce is deliberately **not** accepted as proof of owner
approval. The owner-signed activation record is stage-specific: a Stage A record
lists only `COURSE_FOLDER_CREATE`, `COURSE_FILE_UPLOAD`, course `26429`, and the
seven Stage A descriptors. Capability issuance, `Week9LiveRelease`, and
`Week9LiveCanvas.arm()` all reject an operation outside that signed allowlist.
A Stage A record therefore cannot authorize Stage C. A random nonce without a
matching scope also cannot issue or execute a capability.

## 3. Exact scope

- Course `26429` (Homeroom).
- `Course Files / Q2W9 Newsletter`, then `Spirit Week` beneath it.
- Five approved PNGs, exact bytes, no substitution.
- Maximum 7 mutations (2 folders + 5 uploads); fewer if already satisfied.

## 4. Isolated Stage A rehearsal

`.local/ns3v/rehearse_stage_a.py` runs the actual controller against the fake
Canvas HTTP server with a synthetic key and file replay authority:

| Check | Result |
| --- | --- |
| First-pass verdict | `PASS` |
| Mutations | 7 (2 folders + 5 uploads) |
| Files verified by download hash | 5 |
| Second-pass verdict | `WARN` (idempotent, 0 new mutations) |
| Page/Front Page/assignment/announcement requests | 0 |
| Assignment objects | 0 |
| Announcement objects | 0 |
| Front Pages changed | no |
| Ledger statuses | all `VERIFIED`; second pass `ALREADY_SATISFIED` |
| Authorization mode | `release-scope` |
| Manual nonce in packet | no |
| Bearer token on storage POST | absent |

## 5. Fresh live read-only preflight (2026-12-12)

| Check | Result |
| --- | --- |
| Course | 26429 |
| Existing folders | `course files` (430392), `Uploaded Media`, `course_image` |
| `Q2W9 Newsletter` | absent |
| `Spirit Week` | absent |
| Existing files | 5, none matching the five approved names |
| Name conflicts | none |
| Asset hashes | recorded in `.local/ns3v/preflight.json` |
| Activation | certified |
| Public key id | `f9803812…2642b` |
| Replay authority | macOS Keychain, available |

Planned mutations: **7**.

## 6. Keychain ceremony (Stage A)

| Item | Value |
| --- | --- |
| Capabilities | 7 |
| Keychain items | 14 (candidate + authorization per mutation) |
| `/usr/bin/security` calls | ~42 |
| Visible dialog | may appear on the first login-Keychain write; isolated runs showed 0 |
| Command | `python3 -m scripts.newsletter_studio.publishing.week9_stage_a_runner --stage assets --execute` |
| Local alias | `python3 .local/ns3v/run_stage_a.py --stage assets --execute` |
| Nonce | generated internally per capability with `secrets`; never prompted or read from a file |
| Stop condition | deny/cancel, any `security` failure, any readback mismatch; no automatic retry |
| Recovery | ledger `ledger-a`, `stage-a-packet.json`, claim release only with `FAILED_NO_WRITE`; `UNKNOWN` requires read-only reconciliation and a new epoch (`--reconcile-unknown`, `--epoch 2`) per `docs/programs/newsletter-studio-3v2.md` |

If folders already exist at execution time, the claim count drops accordingly.

## 7. Completion packet

`.local/ns3v/stage-a-packet.json` records: verdict (`PASS`/`WARN`/`FAIL`),
artifact identity, source commit, course, release scope, authorization mode,
parent and child folder IDs, five source hashes, five Canvas file IDs,
downloaded hashes and sizes, student-facing URLs, receipts, ledger, mutation
count, and any already-satisfied operations.

## 8. Hard stop

After the fifth verified download the controller returns. No page, assignment,
announcement, schedule, or Front Page operation exists in this branch.

## 9. Regression coverage (NS3-V.1)

`tests/newsletter_studio/test_ns3v1_nonce_and_scope.py` proves:

- no user-entered nonce is required and the normal runner has no nonce prompt or
  nonce option,
- internal nonces are unpredictable and unique,
- a random nonce alone cannot issue or execute a capability,
- a missing trusted `ReleaseScope` fails closed before any network request,
- invalid signatures, replayed capabilities, and changed targets/payloads fail,
- Stage A cannot execute Stage C,
- Keychain cancellation is attempted once, writes nothing, and does not retry,
- a partial candidate Keychain claim is cleaned up instead of blocking retries,
- a Stage A activation cannot issue, execute, or arm Stage C content,
- caller-supplied activation dictionaries and production transports without a
  verified activation fail closed,
- arbitrary Stage A folder/file targets are rejected by issuance, the executor,
  and transport arming,
- a mismatched release-scope fingerprint is rejected,
- successful Stage A operations retain independent Canvas download-hash readback.

## 10. Non-activation

Zero live Canvas mutations and zero login-Keychain accesses were performed while
building and certifying this stage. NS3-V.1 changed code and tests only; it did
not execute a live Canvas write.

## 11. NS3-V.2 repair

The Stage A live run failed at `folder:top` with `FOLDER_COURSE_MISMATCH` after
Canvas created folder `463256` under `course files/unfiled`. Root cause,
correction, recovery procedure, and the safe resume command are recorded in
`docs/programs/newsletter-studio-3v2.md`. The Stage A scope is unchanged:
course `26429`, two folders, five PNGs, and no page, Front Page, assignment,
announcement, or scheduling operation.
