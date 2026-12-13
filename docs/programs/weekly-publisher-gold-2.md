# NS3 GOLD 2.0 — reusable weekly publisher and prompt-free Keychain

```text
Status: implemented and tested; live school certification is separate
Scope: scripts/newsletter_studio/publishing/{weekly_runner,weekly_plan,keychain_claims}.py
Authority: explicit NS3 GOLD 2.0 mission prompt
Runtime activation: none (no live Canvas write is performed by this change)
```

## What this is

One pipeline for a school week of Canvas publishing:

- reads an owner-authored week plan and the canonical instructional calendar;
- freezes the exact payloads and manifest for one release epoch;
- performs a full read-only preflight against live Canvas;
- writes backups of every mutable object;
- produces an owner-readable preview;
- executes only behind a signed activation, an owner-approved plan and a
  conflict-free preflight;
- verifies the live result independently;
- writes a GOLD packet with receipts, ledger snapshot, timing and Keychain
  evidence.

It reuses the Q2W9 executor primitives unchanged: `ReleaseLedger`,
`Week9LiveRelease`, `Week9LiveCanvas`, `ReleaseScope`, Ed25519 capabilities and
`week9_recovery`. No Q2W9-covered file was modified.

## What this is not

- It does not author curriculum. Stage B *freezes* the payloads that the
  existing Newsletter Studio / canonical plan workflow produced; the runner
  hashes, validates and deploys them. Content generation stays with the owner
  and the existing tools, which is what keeps "no invented curriculum" true.
- It does not update existing assignments. The approved scope vocabulary has
  `ASSIGNMENT_CREATE` only; an assignment update would need a new signed scope.
- It does not invent curriculum, dates, pages, courses or assets.
- It does not publish on behalf of the owner. `--publish` requires a plan the
  owner marked `APPROVED` with a fingerprint of the exact content, plus a signed
  activation record.
- It does not host new Canvas illustrations yet (see *Remaining limitations*).
- It does not make the legacy Q2W9 replay authority prompt-free. That file is
  frozen by its signature; see *Keychain root cause*.

## Keychain root cause

### Evidence

Measured on this machine with an **isolated temporary keychain** (never the login
Keychain):

| Operation | Result | Prompt possible |
| --- | --- | --- |
| `find-generic-password` **without** `-w`/`-g`, keychain unlocked | rc 0, attributes printed | no |
| `find-generic-password` **without** `-w`/`-g`, keychain **locked** | rc 0, attributes printed | no |
| `find-generic-password -w`, keychain locked | rc 128 "User canceled" | yes (interactive) |
| `add-generic-password` (create only, no `-U`), unlocked | rc 0, or 45 if present | no |
| `add-generic-password` on a **locked** keychain | blocks on a dialog (measured 15 s timeout) | **yes** — pre-checked now |
| `delete-generic-password` | rc 0/44, works while locked | no |

A single metadata read of the real login Keychain item
`com.teacher-ai-workstation.newsletter.release-authority` returned rc 0 with its
attributes (including an empty `icmt` comment) and no dialog.

### Cause

The Q2W9 replay authority (`scripts/newsletter_studio/publishing/replay_authority.py`)
reads each claim with `security find-generic-password … -w`. That is an
ACL-gated **secret-data** access, the only Keychain operation that can raise the
"wants to use your confidential information" dialog. `consume()` issued four to
six such reads per operation (`_find` for the candidate, the authorization, and
two readback comparisons). Each read is an independent ACL evaluation, so a
release with dozens of operations performed dozens to hundreds of secret reads.

macOS attributes that access to the *responsible process* chain. The interpreter
path, the harness that spawned it, and the ad-hoc/unsigned helper identities can
change between sessions, so "Always Allow" does not become a durable decision
for every caller. The result is the same item re-prompting across runs.

Contributing factors found in the code:

1. **Secret reads for state** — replay state was stored only in the password
   payload, so every check needed `-w`.
2. **Readback used secret data** — verification re-read the payload instead of
   an attribute.
3. **Payload in argv** — the claim payload, including the bearer claim token,
   was passed as `-w <json>` and was visible in `ps`.
4. **No attribute channel** — the item comment was unused, so nothing could be
   checked without secret access.

### Python version

Python version is **not** a cause. The Keychain access is performed by
`/usr/bin/security`; the interpreter only participates as the responsible
process for attribution. Changing from Homebrew Python 3.14 to 3.12 or the
system Python changes the responsible-process identity, which is why an
"Always Allow" choice can fail to stick — but it does not itself create the
prompt. Canvas credentials are unrelated: they come from the environment or a
`0600` file (`scripts/canvas_llm_phase22/canvas_credentials.py`), never from the
Keychain.

### Permanent correction

New module `scripts/newsletter_studio/publishing/keychain_claims.py`:

- claim state (authorization id, signed binding hash, claim-token hash) is
  stored in the item **comment attribute**;
- `consume`, `release_candidate`, `claim_state` and `status` use **attribute
  reads only** — no `-w`, no `-g`;
- the claim token is never stored or passed in argv — only `sha256(token)`;
- the one secret-read helper (`read_payload`) is refused for the login Keychain
  unless an explicit owner diagnostic switch is set;
- the keychain lock state is read with `SecKeychainGetStatus` (ctypes) before
  creating an item, so a locked keychain fails immediately (`reason="locked"`)
  instead of blocking on a dialog;
- `-A` (any application) and `-U` (update) are never used; only
  `/usr/bin/security` is trusted for the item;
- legacy items with no claim comment fail closed and are preserved.

Why this is a real fix rather than prompt suppression: the release path no
longer contains any Keychain operation that is allowed to prompt. There is
nothing to suppress. Keychain ACLs, SIP, the login Keychain's lock policy and
the item access controls are unchanged.

### Legacy boundary

`replay_authority.py` is one of the files hashed by the signed Q2W9 activation
record (`week9_artifact.COVERED_FILES`). Editing it invalidates that signature;
the repository's own test proves it (`test_ns3v1_nonce_and_scope.py` asserts the
checked-in activation verifies). The mission forbids modifying the completed
Q2W9 release, so the legacy module is frozen and the new architecture lives in
new files. Q2W9 remains verifiable; future weeks use the prompt-free path.

## Operator commands

```bash
# Owner ceremony: sign the exact plan content and mark it APPROVED.
# Requires the owner release private key; run it yourself, not an agent.
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --approve --plan .local/newsletter-studio/week-plans/Q3W1.json \
  --approved-by "Owen Reagan"

# What is this week, is a plan present, is the activation signed?
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --status [--activation PATH] [--plan PATH]

# Read-only: freeze payloads, full Canvas preflight, PASS/WARN/FAIL
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --preflight

# Read-only: preflight + backups + human-readable preview and summary
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --preview

# Publish an owner-approved plan through every gate
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --publish

# Independent read-only verification of live Canvas state
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --verify --expect-published

# Report in-doubt operations after an interruption (never retries)
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --reconcile-unknown
```

Defaults and safety:

- no mode, or `--preflight`, is read-only;
- `--preflight` and `--preview` write to `<week>/preview/`, so exploring a draft
  never locks a release epoch; only `--publish` creates `<week>/epoch-<n>/`;
- `--publish` still refuses without an APPROVED plan, a signed activation, a
  conflict-free preflight and no blocked operations;
- `--allow-past-partial` is the only way to publish a subset when a schedule is
  past, and the blocked descriptor is never written;
- `--epoch N` selects a distinct release epoch; a different plan in an existing
  epoch is refused (`EPOCH_FROZEN_MANIFEST_CONFLICT`);
- `--activation PATH` selects a week-specific signed activation without editing
  any covered module (the record is still signature-verified).

Evidence is written under
`.local/newsletter-studio/publishing/weekly/<week>/epoch-<n>/`:
`frozen-content.json`, `payloads/`, `weekly-preflight.json`, `backups/`,
`preview.md`, `release-summary.json`, `execution-manifest.json`, `ledger/`,
`gold-packet.json`, `verification.json`, and `recovery-checkpoint.json` on a
stop.

## Week plan

Plan files live at `.local/newsletter-studio/week-plans/<WEEK>.json`
(override with `NS_WEEK_PLAN_ROOT`). The format is the proven Stage C content
manifest plus an approval envelope; `python3 -c` may be used to emit a skeleton:

```bash
python3 - <<'PY'
import json
from scripts.newsletter_studio.publishing import weekly_plan
print(json.dumps(weekly_plan.skeleton("Q3W1"), indent=2))
PY
```

Validation refuses:

- a week code absent from `instructional-weeks-2026-2027.json`
  (`WEEK_NOT_IN_CANONICAL_CALENDAR`) — **note `Q2W10` does not exist**; quarter 2
  ends at `Q2W9`, so the mission's example week is not a real school week;
- a page slug or title that is not the canonical slug/title for that week;
- a non-approved course, a non-content scope, duplicate descriptor ids;
- a naive (timezone-less) timestamp;
- a payload whose bytes do not match its recorded SHA-256;
- an `APPROVED` plan whose `ownerApproval.planSha256` does not match the exact
  current content (any edit invalidates the approval);
- a later epoch without recovery evidence.

## Authorization chain

1. **Activation** — signed by the pinned owner Ed25519 key, naming exactly the
   descriptors, courses and scopes (`config/curriculum/canvas/week9-production-activation.json`
   or a `--activation` record). Verified by `week9_artifact.verify_activation`.
2. **Plan approval** — `status: APPROVED` plus `ownerApproval` signed with the
   pinned owner Ed25519 key over
   `{week, planSha256, approvedBy, approvedAt, orchestratorSha256}`.
   `planSha256` covers the exact deployment content (status excluded), so the
   draft→approve transition works and any later edit invalidates the approval.
   `orchestratorSha256` binds the weekly publisher sources themselves. The
   signing command is `--approve`.
3. **Preflight** — no conflicts, before-states match, no duplicates.
4. **Release scope** — `authorize_release_scope` binds stage, courses, scopes,
   descriptor set, manifest SHA-256 and artifact identity to the activation.
5. **Capability** — one Ed25519 capability per operation, binding target,
   payload, before-state, schedule, manifest, scope fingerprint, epoch and a
   short TTL.
6. **Claim** — consumed through the prompt-free Keychain claim authority.

**Coverage boundary (important):** the signed activation hashes the 13 executor
components in `week9_artifact.COVERED_FILES`. It does **not** hash
`weekly_runner.py`, `weekly_plan.py`, `keychain_claims.py` or `weekly_build.py`,
because adding them would change the covered set and require re-signing the Q2W9
record.

That gap is closed at the approval layer instead: `--approve` signs
`orchestratorSha256` over those four files, and `verify_approval` recomputes it.
Any edit to the orchestrator invalidates the owner approval, and publish refuses
until the owner re-approves. `--status` and the GOLD packet report
`orchestratorCertified` (whether the current sources match the signed approval)
with `orchestratorBinding: signed-plan-approval`.

The activation still constrains the *operation classes* (scopes, courses,
descriptor ids), and every capability binds the exact payload and target. What
remains outside both signatures is a malicious edit that also rewrites the hash
function — the same class of local tampering that could rewrite any check. The
signed approval makes ordinary drift and unreviewed orchestration changes fail
closed.

## Scheduling semantics

- `SCHEDULED_PENDING` — scheduled in the future, **not delivered**; the preview
  and verify output say so explicitly.
- `POSTED` — Canvas has a `posted_at` for the announcement.
- `PUBLISH_NOW` — no schedule and published.
- `MISSED_SCHEDULE` / `SCHEDULE_IN_PAST` — the time passed without a post. The
  operation is **blocked**, never posted automatically. Publishing the rest
  requires `--allow-past-partial`.
- The schedule is re-checked at publish time. If a window closed after
  preflight, the release stops before the loop with `SCHEDULE_WINDOW_CLOSED`
  (or drops that operation when `--allow-past-partial` was explicitly given).
- All timestamps must be timezone-aware; the plan timezone is
  `America/New_York`.

## Idempotency and recovery

- Exact object identity: page slug/title/published plus body hash or semantic
  match; assignment unique title plus settings equality; announcement title plus
  message plus schedule plus published; front page current id.
- A conflict is never overwritten; it blocks the whole release before any write.
- Every mutation is preceded by an immutable backup: page bodies and Front Page
  selection state in `backups/index.json`, Front Page restore state in
  `backups/frontPages/`, and a timestamped snapshot (never overwritten) of the
  title/message/schedule of every announcement this run can mutate in
  `backups/announcements/`.
- A failure that provably sent no write releases the claim and records `FAILED`.
- A failure after a write may have applied is recorded `UNKNOWN`, a
  `recovery-checkpoint.json` is written, and the operation is never retried
  automatically.
- Concurrent publishers are serialized by the capability claim (atomic
  create-if-absent); a second publisher cannot consume the same authorization.
- The execution manifest is authorized as exact bytes *before* it is created
  (exclusive create), so a rejected release cannot poison the epoch.
- `--publish` finishes with its own read-only post-write check; a mismatch marks
  the packet `FAIL` even if every receipt was `VERIFIED`.

## Performance (measured)

Fake Canvas loopback server, 16 operations (5 pages, 5 assignments,
5 announcements, 1 Front Page), isolated Keychain claim authority:

| Stage | Seconds |
| --- | --- |
| freeze + manifest | 0.011 |
| preflight | 0.006 |
| preview + backups | 0.013 |
| execute (16 mutations) | 1.919 |
| independent verify | 0.012 |
| **total** | **2.01** |

HTTP requests 152 (16 mutating, the rest reads incl. the post-write check),
Keychain invocations 97, **secret reads 0**. Per-operation cost is dominated by the six Keychain CLI invocations
(attribute reads and atomic adds), roughly 110 ms per operation including
Canvas I/O on loopback.

These numbers exclude real Canvas network latency and any model call. The
pipeline makes **no model calls**: content comes from the frozen plan, and all
validation is deterministic.

## Tests

```bash
python3 tests/newsletter_studio/test_ns3gold2_keychain.py   # 18 tests
python3 tests/newsletter_studio/test_ns3gold2_weekly.py     # 37 tests
for f in tests/newsletter_studio/test_*.py; do python3 "$f" || break; done
bash scripts/weekly-publisher-status.sh
```

Keychain suite proves: zero secret reads on consume/status/claim-state; a
locked keychain is detected without interaction and refused in under a second; one
attribute read for replay detection; one winner across concurrent consumers with
independent locks; wrong claim token cannot release; locked Keychain fails closed;
legacy items fail closed and are preserved; the claim token and Canvas token
never appear in stored data, status or errors; every invocation targets the
isolated keychain; `-A`/`-U` are absent; the Q2W9 activation still verifies.

Weekly suite proves: full publish + independent verify; second publish performs
zero mutations; draft and stale approvals refused; unauthorized course, wrong
week identity, corrupt payload and invalid signing key refused with no writes;
duplicate assignment/announcement, changed before-state and moved Front Page
block every write; past schedule blocked and never posted; paginated assignment
lists handled; ambiguous response after a write becomes `UNKNOWN` and is not
retried; two concurrent publishers produce exactly one announcement; plan with
assets fails closed; epoch 2 without recovery evidence refused; one end-to-end
publish through a real isolated Keychain with zero secret reads.

## Remaining limitations

1. **The orchestrator is bound by the plan approval, not the activation.** The
   signed activation certifies the executor components; the four weekly modules
   are bound by the owner-signed approval instead. Adding them to
   `COVERED_FILES` would change the Q2W9 trust anchor and remains an owner
   decision. If a deployment needs one signature to cover executor and
   orchestrator together, that is a future re-certification.
2. **Generic asset hosting is not enabled.** `week9_stage_a.py` pins the five
   Q2W9 illustrations and is covered by the Q2W9 signature. Supporting new
   weekly illustrations requires a new owner-signed assets activation and a
   code change to the covered Stage A policy — a separate, owner-approved trust
   action. A plan that declares assets fails closed today with
   `ASSET_STAGE_REQUIRES_OWNER_CERTIFICATION`.
3. **The legacy Q2W9 path still uses `-w`.** It is frozen by signature. If Q2W9
   recovery is ever re-run, its popups will return. Re-certifying a prompt-free
   replay authority for Q2W9 requires the owner key and a decision to re-sign the
   Stage A activation; it is not performed here.
4. **Production popup elimination is not claimed.** The isolated evidence
   proves the code issues no secret reads. A live run against the login
   Keychain is an owner-mediated action and was not performed. Run
   `--status` and `--preflight` first: both are attribute-only and cannot prompt.
5. **One activation record per stage.** The shipped loader is single-path; use
   `--activation` to point at a week-specific record. Preparing that record is an
   owner ceremony with the release key.
6. **Assignment updates** are not an approved operation scope. Creating
   assignments is supported; changing an existing one requires a new scope and
   a re-signed activation.
7. **An activation must list exactly the executable descriptor set.** A blocked
   operation is removed from the release, so a plan-wide activation no longer
   matches. Re-sign after any schedule blocks, or publish before the first
   schedule window closes. A later epoch also needs `recoveryDir` in the plan.
8. **Recovery of `UNKNOWN` operations** reuses the proven `week9_recovery`
   classification and requires a new epoch with sealed evidence; the runner does
   not auto-reconcile.

## Owner procedures (not executed by this change)

**Prepare a week activation (owner key required):**

```bash
python3 -m scripts.newsletter_studio.publishing.week9_artifact build \
  --source-revision "$(git rev-parse HEAD)" \
  --stage content \
  --descriptor-id <each descriptor id from the approved plan> \
  --path .local/newsletter-studio/publishing/weekly/<week>/activation.json
```

Then pass `--activation` to the runner. The descriptor set must equal the
executable descriptor set exactly.

**Re-certify a prompt-free Q2W9 (separate decision):** edit the legacy authority,
rebuild the Stage A activation with the owner key, and run the NS3-V.1
certification. Until then, treat Q2W9 as immutable history.
