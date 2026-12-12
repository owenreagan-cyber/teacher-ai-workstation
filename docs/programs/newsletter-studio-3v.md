# Newsletter Studio 3.0 — Phase NS3-V: Stage A Live Homeroom Asset Hosting

```text
Status: STAGE A ENGINEERING / OWNER KEYCHAIN ACTION REQUIRED
Live Canvas mutations: 0
Login-Keychain prompts: 0
```

NS3-V is a bounded production checkpoint. It creates the two missing Homeroom
folders, uploads the five approved illustrations, verifies every Canvas file by
download hash, writes a completion packet, and stops. It does not touch pages,
assignments, announcements, or Front Pages.

## 1. Baseline

| Item | Value |
| --- | --- |
| Worktree | `~/Projects/taw-ns3s-q2w9` |
| HEAD / `origin/main` | `7b99fa8` |
| PR #492 / #493 | merged |
| Transport/authorization tests | 59 passed |
| Activation record | certified |

## 2. Stage A boundary (trusted layers, not CLI-only)

The command is `python3 .local/ns3v/run_stage_a.py --stage assets --execute`.
Two independent layers enforce the stage:

- `Week9LiveCanvas(allowed_scopes=...)` rejects `arm()` for any scope outside
  `{COURSE_FOLDER_CREATE, COURSE_FILE_UPLOAD}` before a network request.
- `Week9LiveRelease(allowed_scopes=...)` rejects any operation outside the same
  set in `_check_manifest`, before reconcile, capability issuance, or I/O.

The assets branch builds only folder/upload operations and returns after the
readback. There is no call into Stage C and no auto-continue.

Tests prove both layers:
`test_stage_a_executor_rejects_page_scope` and
`test_stage_a_transport_rejects_page_capability`.

## 2a. Pinned asset bytes (security-critical)

`scripts/newsletter_studio/publishing/week9_stage_a.py` is part of the certified
artifact (9 covered files). It pins:

- course `26429`,
- the two allowed scopes,
- the five exact filenames, MIME types, sizes and SHA-256 digests.

`verify_asset_bytes()` runs before any capability is issued and raises
`ASSET_BYTES_CHANGED` if a file at rest differs by even one byte or has the
wrong size. Tests cover altered bytes and an extra asset. The rehearsal asserts
exactly 2 folder POSTs, 5 file initiations and 5 storage uploads.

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
| Return code | 0 |
| Mutations | 7 (2 folders + 5 uploads) |
| Files verified | 5 |
| Page/Front Page/assignment/announcement requests | 0 |
| Assignment objects | 0 |
| Announcement objects | 0 |
| Front Pages changed | no |
| Ledger statuses | all `VERIFIED` |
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
| Command | `python3 .local/ns3v/run_stage_a.py --stage assets --execute` |
| Nonce | prompted with no echo (or `--nonce-file`, mode 0600) |
| Stop condition | deny/cancel, any `security` failure, any readback mismatch |
| Recovery | ledger `ledger-a`, `stage-a-packet.json`, claim release only with `FAILED_NO_WRITE`; `UNKNOWN` requires manual reconciliation |

If folders already exist at execution time, the claim count drops accordingly.

## 7. Completion packet

`.local/ns3v/stage-a-packet.json` records: artifact identity, source commit,
course, parent and child folder IDs, five source hashes, five Canvas file IDs,
downloaded hashes and sizes, student-facing URLs, receipts, ledger, mutation
count, and any already-satisfied operations.

## 8. Hard stop

After the fifth verified download the controller returns. No page, assignment,
announcement, schedule, or Front Page operation exists in this branch.

## 9. Non-activation

Zero live Canvas mutations and zero login-Keychain accesses were performed while
building and certifying this stage.
