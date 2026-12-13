# NS3 GOLD 2.1 — permanent Keychain remediation and one canonical weekly publisher

```text
Status: engineering work implemented and tested; production popup verification separate
Scope: scripts/newsletter_studio/publishing/{keychain_claims,keychain_cf,legacy_paths,
       weekly_runner,weekly_plan,weekly_assets,assignment_updates,production_release}.py
Authority: explicit NS3 GOLD 2.1 mission prompt
Runtime activation: none (no live Canvas write is performed by this change)
```

## What changed

GOLD 2.0 proved the prompt-free claim authority worked and shipped a reusable
weekly publisher. GOLD 2.1 closes the gaps that kept publishing fragile:

1. the legacy `-w` claim path is **quarantined**, not merely unused;
2. the attribute channel runs **in-process** (no `security` spawn per read);
3. historical Q2W9 claims still block replay and fail closed, read through the
   attribute channel only;
4. one publisher is canonical and exposes the teacher-facing workflow;
5. generic, manifest-driven asset hosting is preflightable and verified;
6. assignment create/update reconciliation is implemented and fails closed;
7. the GOLD packet reports timings, claim counts and the certification boundary.

## Keychain migration

### Confirmed cause

The frozen Q2W9 authority (`replay_authority.KeychainReplayAuthority`) reads each
claim with `security find-generic-password … -w`. That is an ACL-gated
secret-data read and the only Keychain operation that can raise the "wants to use
your confidential information" dialog. `consume()` issued four to six such reads
per operation. Attribute reads (no `-w`/`-g`) do not prompt and work while the
keychain is locked.

Python version is **not** a cause. The interpreter is only the *responsible
process* for the `/usr/bin/security` call; changing interpreters changes the
identity macOS attributes access to, which is why "Always Allow" did not stick.
Canvas credentials never come from the Keychain (they are an env value or a
`0600` file).

### What GOLD 2.1 does

| Mechanism | Effect |
| --- | --- |
| `keychain_cf.py` | Attribute reads through `SecItemCopyMatching` with `kSecReturnAttributes` only. `kSecReturnData` is never set. A one-time in-process probe queries a service that cannot exist (so it cannot prompt) and disables the fast path if the C API misbehaves; the CLI attribute read is then used instead. `--status` and `--prepare` do not probe at all. |
| `keychain_claims._metadata` | Fast path first, `security find-generic-password` (no `-w`) fallback. |
| `keychain_claims._legacy_metadata` | Reads the frozen Q2W9 service through the attribute channel. Any hit fails closed; historical items are never deleted or rewritten. |
| `_describe` | Rejects incomplete claim comments (`ns3gold2|` prefix without a valid auth id, binding and token hash) as `REPLAY_AUTHORITY_CORRUPT`. |
| `legacy_paths.py` | Registry of frozen modules that still contain a legacy call site, plus `assert_canonical_authority` so an injected `macos-keychain` authority cannot re-enter the weekly path. |
| `production_release.py` | The live branch now requires the prompt-free authority (`macos-keychain-attribute`), not the legacy one. |

No Keychain ACL, SIP, FileVault, firewall or login-Keychain policy was changed.
`-A` (allow any application) and `-U` (update) are still never used.

### Measured effect (isolated temporary keychain, this machine)

| Metric | GOLD 2.0 | GOLD 2.1 |
| --- | --- | --- |
| Secret-data reads per consume | 0 | 0 |
| `security` process spawns per consume | 6 | **2** (the two atomic adds) |
| Attribute reads per consume | 4 (CLI) | 5 (in-process, free) |
| 16-operation fake release, Keychain CLI invocations | 97 | **32** |
| 16-operation fake release, execute stage | 1.92 s | **1.15 s median** (1.07 s best of 5) |
| 16-operation fake release, total wall time | 2.01 s | **~1.20 s median** |

The remaining two spawns are the atomic create-if-absent writes, which have no
prompt-free in-process equivalent that preserves the one-winner guarantee and the
`-T /usr/bin/security` ACL. They are not secret reads.

Timings vary with machine load (observed 1.07–1.85 s for the execute stage on an
otherwise busy Mac); the invocation count is deterministic at 2 per operation.

## Generic asset hosting

`weekly_assets.py` turns the pinned Q2W9 Stage A policy into a manifest contract.
An approved plan declares, per asset: course, destination folder, parent folder,
filename, MIME type, byte size, SHA-256, optional source artifact and
dependency.

It validates the manifest and local artifact bytes, then resolves against live
Canvas (read-only) to classify each asset as `MATCHING`, `ABSENT`,
`FOLDER_ABSENT`, `FOLDER_MISMATCH` or `CONFLICT`, including:

- duplicate filenames in the course;
- a same-named folder at a different path (split asset sets);
- wrong parent chain or wrong folder ownership;
- file present in the wrong folder;
- size or MIME mismatch;
- path escape in the local source reference.

`reconcile_after_failure` never retries blindly: it re-reads the destination and
returns `SAFE_TO_RETRY`, `COMPLETED_VERIFIED`, `FOLDER_MISSING_REPLAY_FROM_FOLDER_STAGE`
or `MANUAL_RECONCILIATION_REQUIRED`.

Publishing a plan whose assets are **already hosted** is allowed and verified.
An asset that would need an upload makes `--publish` fail closed with
`ASSET_HOSTING_LIVE_PENDING_CERTIFICATION` before the first mutation.

## Assignment updates

`assignment_updates.py` ships the full update contract and reconciliation:

- closed field vocabulary: title, assignment group, points, grading type,
  submission types, due date, published state, final-grade exclusion;
- explicit `beforeStateSha256`, recomputed from the live record;
- classification `ALREADY_CORRECT`, `NEEDS_UPDATE`, `STALE_LOCAL_STATE`,
  `AMBIGUOUS_DUPLICATE_TITLE`, `NOT_FOUND`;
- field-level diff and independent `verify_applied`;
- immutable before-state backup record.

A teacher edit after planning changes the before-state hash and blocks the
update (`STALE_LOCAL_STATE`) — stale local data never overwrites a live edit.
Existing assignments that are already correct are verified and allowed.
An assignment that needs a change makes `--publish` fail closed with
`ASSIGNMENT_UPDATE_LIVE_PENDING_CERTIFICATION`.

## Why live upload and live update are still gated

The Q2W9 activation signs the hashes of thirteen executor modules
(`week9_artifact.COVERED_FILES`). `ASSIGNMENT_UPDATE` is not in the frozen scope
vocabulary (`week9_live_authority.SCOPE_OPERATIONS`), the transport path
allowlist (`week9_live_transport.SCOPE_PATH_RULES`) or the release scope set
(`release_scope.CONTENT_SCOPES`). The `assets` stage additionally hard-pins the
Q2W9 illustration policy in `week9_stage_a.py`.

Adding any of those requires editing covered code and **re-signing the activation
with the owner key**. That is an owner-only credential ceremony and is
deliberately not performed by this mission. Fabricating a second live executor
around the signed boundary would be exactly the duplicated authorization
implementation GOLD 2.1 is meant to remove, so the publisher refuses instead.

To unblock:

1. owner signs a new activation covering the new scope set and descriptor ids;
2. a re-certification mission adds the scope to the covered transport, authority
   and release-scope modules and removes the Q2W9 asset pin;
3. the operator re-runs `--preflight` then `--publish`.

## Release instrumentation

Every publish records, in the GOLD packet:

| Measure | Source |
| --- | --- |
| `prepare`, `assetPreflight`, `assignmentPreflight`, `preflight`, `backup`, `execute`, `postWriteVerification`, `verify` | stage wall-clock seconds |
| `instrumentation.operationTimings[]` | per-descriptor seconds and terminal status |
| `instrumentation.capabilityIssuanceSeconds` / `Count` | timed around the authority call the executor uses, without editing the signed module |
| `instrumentation.keychainCliInvocations`, `keychainAttributeReadsCf`, `keychainLegacyReads`, `secretReads` | claim-authority counters |
| `instrumentation.canvasMutations` | verified, non-skipped receipts |
| `overallSeconds` | whole publish command |

`canvasReads` is deliberately reported as "counted by the transport HTTP layer,
not the orchestrator" rather than invented; the fake-server tests assert the
exact request totals.

## One canonical publisher

`weekly_runner` is the only supported production publishing entrypoint. The
frozen Q2W9 modules remain for historical verification and are registered as
`QUARANTINED` in `legacy_paths.py`; `--legacy-status` reports them and the
status script fails if a canonical module ever calls the legacy authority again.

## Operator commands

```bash
# What is this week, is a plan present, is the activation signed, is the
# Keychain path prompt-free?
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --status

# Read-only: validate plan, activation, claim authority, assets and updates.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --prepare

# Read-only: prepare + backups + human-readable preview.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --preview

# Owner ceremony: sign the exact plan content.
python3 -m scripts.newsletter_studio.publishing.weekly_runner \
  --week Q3W1 --approve --plan .local/newsletter-studio/week-plans/Q3W1.json \
  --approved-by "Owen Reagan"

# Publish an approved, conflict-free plan through every gate.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --publish

# Independent read-only verification of live Canvas.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --verify --expect-published

# Report in-doubt operations without retrying.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --reconcile-unknown

# Certification report for the epoch.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --gold

# Which paths are canonical and which frozen paths are quarantined.
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --legacy-status
```

Defaults stay read-only. Only `--publish` writes, and only behind an APPROVED
plan, a signed activation, a conflict-free preflight, backups and one-use
capabilities.

## Verification

```bash
python3 tests/newsletter_studio/test_ns3gold21_keychain.py
python3 tests/newsletter_studio/test_ns3gold21_assets.py
python3 tests/newsletter_studio/test_ns3gold21_assignments.py
python3 tests/newsletter_studio/test_ns3gold21_publisher.py
python3 tests/newsletter_studio/test_ns3gold2_keychain.py
python3 tests/newsletter_studio/test_ns3gold2_weekly.py
bash scripts/weekly-publisher-status.sh
```

The keychain suite proves zero secret reads, two process spawns per consume, the
in-process channel, legacy-claim blocking, malformed-claim rejection, one winner
across concurrent consumers, locked-Keychain single bounded failure and absence
of `-A`/`-U`. The asset and assignment suites prove every classification and the
fail-closed live gates. The publisher suite proves Q2W9 still verifies, the
quarantine is intact and the operator commands are read-only.

## Remaining limitations

1. **Production popup elimination is not claimed.** The isolated evidence proves
   the code issues no secret reads and only two non-secret writes per operation.
   A live run against the login Keychain is an owner-mediated action and was not
   performed. Run `--status` and `--prepare` first: both are attribute-only.
2. **Live asset upload and live assignment update need owner re-signing**, as
   described above. Planning, verification and recovery are available now.
   The bounded production popup validation is written up in
   `docs/programs/weekly-publisher-gold-21-production-validation.md`; run it
   against the next approved week, never Q2W9.
3. **Q2W9 history is immutable.** The frozen modules are byte-identical and the
   signed activation still verifies.
4. **One signed activation shape per stage.** The runner still selects a single
   activation record via `--activation`; preparing a week-specific record is an
   owner ceremony.
5. **The two claim registries are not merged by writing into history.**
   `keychain_claims` *reads* the frozen Q2W9 service (so historical claims still
   block replay) but writes only its own `weekly-claims.v2` service. Writing new
   items into the frozen Q2W9 evidence store would pollute signed historical
   evidence, so it is deliberately not done. A weekly capability is one-use
   inside the v2 registry, is bound to a single release manifest and artifact
   identity, and the frozen legacy executors are quarantined and require their
   own signed activation; the execution ledger records every consumption.
6. **The in-process read channel is positively controlled.** On the login
   Keychain the first attribute read is compared with the `security` attribute
   read; any disagreement permanently disables the fast path for the process and
   the CLI path is used. The query also pins
   `kSecUseDataProtectionKeychain = false` so it resolves to the same legacy
   login store the writes use.
