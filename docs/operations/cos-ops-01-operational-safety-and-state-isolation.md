# COS-OPS-01 — Operational Safety and State Isolation Record

```text
Status: operational safety record + engineering repair record
Mission: COS-OPS-01
Date: 2026-12-20
Repository: ~/Projects/taw-canvas-announcements (worktree of /Users/owen/Projects/teacher-ai-workstation/.git)
Canonical branch: main
Baseline HEAD: 2695d2dd88eeda47c3519774ec5fae4746784f80
Implementation approval: owner-approved mission COS-OPS-01 only
Runtime activation: none
Live Canvas / email / publishing: none
```

This is the canonical operational record for the COS-OPS-01 mission. It does not
authorize new runtime behavior, Live Canvas writes, production registry writes,
or changes to the old checkout.

---

## 1. Checkout inventory and ownership

| Field | Canonical checkout (worktree) | Old checkout (preserved) |
| --- | --- | --- |
| Path | `/Users/owen/Projects/taw-canvas-announcements` | `/Users/owen/Projects/teacher-ai-workstation` |
| Git common dir | `/Users/owen/Projects/teacher-ai-workstation/.git` | same repository |
| Current branch | `main` | `wip/canvas-announcements-20261219` |
| HEAD SHA | `2695d2dd88eeda47c3519774ec5fae4746784f80` | `03356954d608da724a3952a936a01cd4ade8912a` |
| Relationship to `origin/main` | `0` ahead / `0` behind (identical) | `2` commits ahead / `134` behind; not an ancestor of `main` |
| Tracked modifications | none | none (`git diff` empty, staged empty) |
| Untracked files | `session-803d2986-206a-402a-896e-5ea7420ce7de.md` (preserved) | 177 files under 3 paths: `apps/chief-desktop/build/runtime/`, `assets/audio-clips/` (507 MB), `assistant.zip` (496 KB) |
| Unique commits / work | none beyond `origin/main` | `be5eec5` (homeroom newsletter standard v2.0), `0335695` (wip announcement monitor / write ledger / assignment policy) |
| Canonical? | **Yes — approved canonical repository / `main` worktree** | **No — preserved WIP checkout; do not delete, reset, clean, stash, or replace** |

- The old checkout is a **primary checkout** on a WIP branch; the canonical
  `main` branch is checked out in the `taw-canvas-announcements` worktree.
- 25 git worktrees are registered in the shared repository (`.git/worktrees`).
  Other worktrees share the git object store but do not depend on the old
  checkout's working tree or untracked files.
- Preservation proof: before and after this mission, the old checkout branch,
  HEAD, 177 untracked entries, empty tracked diff, and untracked tree hash
  (`6418572ee52e64245e7e45bd23b99d85ae04ef58c9a14a43e57a1fec3bf8449c`) were
  unchanged. No branch switch, reset, clean, stash, or write occurred there.

### Runtime path implication (unchanged in this mission)

Installed runtime entrypoints still default to the old checkout path
(`apps/chief-desktop/src/main/config.ts` `DEFAULT_COS_PATH`, Raycast default,
`scripts/canvas_planner/state_root.py` default, and other scripts). This mission
paused the two scheduled LaunchAgents that execute from the old WIP checkout
(§2) and did not rewrite runtime paths or the old checkout. Owner decision on
canonical-path alignment remains open.

---

## 2. LaunchAgent operational verification and temporary pause

Verified with read-only `launchctl list`, `launchctl print gui/$(id -u)/<label>`,
`launchctl print-disabled gui/$(id -u)`, `pgrep`, and plist inspection. No
credentials or environment secrets were printed. No job was executed or
triggered (`kickstart` was never used).

### Before pause (verified 2026-12-20)

| Field | `com.teacher-ai-workstation.canvas-friday` | `com.teacher-ai-workstation.grade-check` |
| --- | --- | --- |
| Installed | yes — `~/Library/LaunchAgents/com.teacher-ai-workstation.canvas-friday.plist` | yes — `~/Library/LaunchAgents/com.teacher-ai-workstation.grade-check.plist` |
| Plist SHA-256 (preserved) | `91b4a6cc9fb5f1d5bd0bed38217bfb64f50950241f3e4f47d48026a7c9a40e48` | `152429fa156102f741c1d0ab806708e95c569fae11c4fe0a475c59a95e02d455` |
| Loaded | **yes** (`launchctl list` present; `launchctl print` resolved) | **yes** |
| Enabled | **yes** (no disabled override) | **yes** (no disabled override) |
| Running | **no** (`state = not running`, `active count = 0`; no matching process) | **no** (`state = not running`, `active count = 0`; no matching process) |
| Last exit code / runs | `2` / `3` | `1` / `4` |
| Program | `/bin/bash /Users/owen/Projects/teacher-ai-workstation/bin/weekly-planner-friday --scheduled` | `/bin/bash /Users/owen/Projects/teacher-ai-workstation/bin/grade-check --send` |
| WorkingDirectory | `/Users/owen/Projects/teacher-ai-workstation` | `/Users/owen/Projects/teacher-ai-workstation` |
| Schedule (`StartCalendarInterval`) | Friday 15:00, 15:30, 16:00 | Monday–Friday 16:15 |
| `RunAtLoad` / `KeepAlive` | absent / absent | absent / absent |
| Executes from old WIP checkout? | **yes** | **yes** |
| Consequential outbound workflow? | weekly planner Friday dispatch | **yes — `--send` with send-approved and SMTP-enabled environment flags** |

### Pause actions (owner-approved conditional pause satisfied)

Both jobs satisfied all conditions: loaded, plist points to the old WIP
checkout, future execution is not intended from that checkout, not currently
running, and identity/rollback verified. Applied narrow per-label operations:

```bash
uid="$(id -u)"
launchctl disable "gui/${uid}/com.teacher-ai-workstation.canvas-friday"
launchctl bootout  "gui/${uid}/com.teacher-ai-workstation.canvas-friday"
launchctl disable "gui/${uid}/com.teacher-ai-workstation.grade-check"
launchctl bootout  "gui/${uid}/com.teacher-ai-workstation.grade-check"
```

Result: both jobs are **PAUSED** — disabled overrides present, unloaded from
`gui/501`, not running, not eligible for automatic execution at login or on
schedule. Plists are byte-identical (SHA-256 unchanged above). No plist was
modified, no other job was touched.

| Job | State after mission |
| --- | --- |
| `com.teacher-ai-workstation.canvas-friday` | **PAUSED** (installed; plist preserved; disabled; not loaded; not running) |
| `com.teacher-ai-workstation.grade-check` | **PAUSED** (installed; plist preserved; disabled; not loaded; not running) |

### Exact reversible reactivation commands (owner approval required)

Do **not** reactivate until the runtime path / checkout decision is resolved.
The plists are preserved unchanged and the disabled overrides are persistent.
Re-enabling makes the job eligible again (next login loads it from
`~/Library/LaunchAgents` if still enabled).

```bash
uid="$(id -u)"

# Reactivate canvas-friday (owner-approved after path remediation):
launchctl enable    "gui/${uid}/com.teacher-ai-workstation.canvas-friday"
launchctl bootstrap "gui/${uid}" "$HOME/Library/LaunchAgents/com.teacher-ai-workstation.canvas-friday.plist"

# Reactivate grade-check (consequential outbound send; never automatic):
launchctl enable    "gui/${uid}/com.teacher-ai-workstation.grade-check"
launchctl bootstrap "gui/${uid}" "$HOME/Library/LaunchAgents/com.teacher-ai-workstation.grade-check.plist"

# Verification:
launchctl print "gui/${uid}/com.teacher-ai-workstation.canvas-friday"
launchctl print "gui/${uid}/com.teacher-ai-workstation.grade-check"
launchctl print-disabled "gui/${uid}" | grep 'teacher-ai-workstation'
```

**Reactivation hazard:** neither plist has `RunAtLoad`, so `bootstrap` does not
immediately execute them; however, the next calendar trigger will run the
configured command from the old checkout unless paths are remediated first. The
grade-check job is a sending workflow (`--send`, SMTP enabled); never bootstrap
or resume it automatically.

---

## 3. State isolation defects and fixes

### D-027 state-root contract used

`TAW_STATE_ROOT` is the single canonical state root. Existing phase-specific
overrides (`PHASE26_LOCAL_ROOT`, `PHASE23_LOCAL_ROOT`) remain supported for
backward compatibility, with precedence: phase-specific override, then
`TAW_STATE_ROOT`-derived path, then historical default. Explicitly configured
roots are validated; invalid/empty/relative/unwritable configurations fail
clearly with no silent fallback to another persistent directory. Unset defaults
are unchanged (`/Users/owen/Projects/teacher-ai-workstation/.local` for Canvas
Planner; checkout-relative `.local` for Phase 23/26 and Teacher Knowledge Vault
prototypes as before).

### Defect 1 — Chief dashboard wrote `.local/teacher-knowledge-vault/`

**Call chain found:** `bin/chief-of-staff --dashboard` →
`scripts/chief-of-staff-dashboard.sh` → `scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-status.sh`
(also M2b/M2d status chains). Those scripts hardcoded
`.local/teacher-knowledge-vault/...`, ignored `TAW_STATE_ROOT`, and ran
import/backup/cleanup proof cycles that created
`.local/teacher-knowledge-vault/working-catalog/working-catalog.sqlite` and
`.local/teacher-knowledge-vault/working-catalog-rollback-log.json` in the
checkout.

**Fix:**
- Added `scripts/state-root.sh` (sourced shell resolver) implementing the
  `TAW_STATE_ROOT` contract with clear validation errors and no fallback.
- Updated every TKV prototype script in the dashboard/status call chain
  (M7g status/import/backup/cleanup, M2b status/discovery/import/cleanup,
  M2d status/preflight/scan/preview/cleanup) to resolve generated paths under
  `TAW_STATE_ROOT/teacher-knowledge-vault` when `TAW_STATE_ROOT` is set, while
  keeping the historical `.local/teacher-knowledge-vault` default when unset.
- Fixed repo-relative/absolute path joins in cleanup helpers and M2d preflight
  report path; removed `|| true` concealment around cleanup calls in the three
  status scripts so cleanup failures surface as FAIL.
- Updated the affected TKV tests to resolve expected output paths from
  `TAW_STATE_ROOT` (or repo `.local` default).

### Defect 2 — Phase 26 test quarantine escaped to repository `.local/`

**Call chain found:** `tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh`
set `PHASE26_LOCAL_ROOT` only on the `build-demo` invocation. A later inline
`python3` block imported `scripts.canvas_llm_phase26.storage` with no inherited
root; module-level `LOCAL_ROOT` resolved to the checkout default and
`quarantine_db()` created a quarantine artifact under repo `.local/`. The status
script used the same one-shot pattern; `storage.resolve_local_root()` also
silently fell back to a persistent `/tmp/teacher-ai-workstation/...` directory
on write failure.

**Fix:**
- `scripts/canvas_planner/state_root.py`: added shared
  `StateRootError`/`validate_explicit_state_root()`; `state_root()` validates
  explicit `TAW_STATE_ROOT` and keeps the production default unchanged.
- `scripts/canvas_llm_phase26/storage.py`: `resolve_local_root()` precedence
  `PHASE26_LOCAL_ROOT` → `TAW_STATE_ROOT/canvas-llm/phase-26-unified-weekly-production`
  → historical default; validates explicit roots; removed silent temp fallback
  (quarantine directory failure now raises `StateRootError`).
- `scripts/canvas_llm_phase26/phase26_workstation.py` and
  `validate_phase26_state.py`: catch `StateRootError` and emit
  `FAIL: ...` with exit code 2.
- `scripts/canvas_llm_phase23/phase23_content_engine.py`: same precedence
  (`PHASE23_LOCAL_ROOT` → `TAW_STATE_ROOT/canvas-llm/phase-23-weekly-content-production`
  → historical default).
- `tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh`:
  exports `PHASE26_LOCAL_ROOT` for the whole script (honoring an external value
  if provided, otherwise its temp root), asserts `storage.LOCAL_ROOT` equals
  the injected root, and snapshots repository `.local` file hashes before/after.
- `scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh`:
  exports `PHASE26_LOCAL_ROOT` for all children (honoring an external value).

### Files modified

| File | Change |
| --- | --- |
| `scripts/state-root.sh` | New shared shell state-root resolver (D-027 contract) |
| `scripts/canvas_planner/state_root.py` | Shared validation helpers; explicit override validation |
| `scripts/canvas_llm_phase26/storage.py` | Root precedence, validation, no silent fallback |
| `scripts/canvas_llm_phase26/phase26_workstation.py` | Clear StateRootError handling |
| `scripts/canvas_llm_phase26/validate_phase26_state.py` | Clear StateRootError handling |
| `scripts/canvas_llm_phase23/phase23_content_engine.py` | Root precedence + validation |
| `scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh` | Export state root for all children |
| `scripts/teacher-knowledge-vault-m7g-persistent-working-catalog-{status,import,backup,cleanup}.sh` | Resolve TKV root from TAW_STATE_ROOT |
| `scripts/teacher-knowledge-vault-m2b-repo-staging-metadata-{status,discovery,import,cleanup}.sh` | Resolve TKV root; absolute path joins; surface cleanup failure |
| `scripts/teacher-knowledge-vault-m2d-selected-folder-{status,preflight,metadata-scan,metadata-preview,cleanup}.sh` | Resolve TKV root; absolute path joins; dynamic preview path; surface cleanup failure |
| `tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh` | Full-script root export, inline-Python root assertion, `.local` manifest check |
| `tests/teacher-knowledge-vault-m7g-persistent-working-catalog-import-test.sh`, `tests/teacher-knowledge-vault-m2b-repo-staging-metadata-discovery-test.sh`, `tests/teacher-knowledge-vault-m2d-selected-folder-preflight-test.sh`, `tests/teacher-knowledge-vault-m2d-selected-folder-metadata-scan-test.sh` | Expected output paths honor TAW_STATE_ROOT |
| `tests/state_root_contract_test.py` | New Python contract/validation tests |
| `tests/chief-state-isolation-test.sh` | New integration/isolation regression suite |
| `docs/operations/cos-ops-01-operational-safety-and-state-isolation.md` | This operational record |
| `docs/proposals/index.md` | Phase 26 isolation proposal marked implemented with COS-OPS-01 reference |

No changes were made to `bin/chief-of-staff`, `cos/`, `cosd/`, or
`.github/workflows/ci.yml`.

---

## 4. Regression tests

- `tests/state_root_contract_test.py` (12 tests): default unchanged, valid
  override creation, empty/relative/filesystem-root/file/path-under-file
  rejection, Phase 26 precedence/defaults/errors, quarantine confinement.
- `tests/chief-state-isolation-test.sh`: shell helper contract and negative
  cases; Python contract tests; Phase 23/26 default and override resolution;
  Phase 26 CLI under `TAW_STATE_ROOT`; empty/relative/unwritable Phase 26 roots;
  TKV status/cleanup negative cases; nested TKV subprocess propagation; repeated
  execution; cleanup failure surfaced (exit non-zero + `FAIL:`); full Phase 26
  test with quarantine inside temp root and `.local` unchanged; Phase 26/23
  status with temporary roots; full dashboard with temporary `TAW_STATE_ROOT`
  creating state only under that root; final `.local` byte-identical proof.

### Validation commands and results (2026-12-20)

| Command | Exit | Result |
| --- | ---: | --- |
| `python3 tests/state_root_contract_test.py` | 0 | 12 tests OK |
| `bash tests/chief-state-isolation-test.sh` | 0 | all isolation checks PASS |
| `python3 -m unittest discover -s tests/canvas_planner -p 'test_*.py'` | 0 | 39 tests OK |
| All `tests/teacher-knowledge-vault-*-test.sh` (with temp `TAW_STATE_ROOT`) | 0 | 22/22 PASS (one m7b rerun due to a pre-existing `--help`/`pipefail` SIGPIPE flake; direct rerun PASS) |
| `bash tests/chief-of-staff-dashboard-hardening-test.sh` | 0 | PASS |
| `bash tests/smoke-chief-of-staff-cli.sh` | 0 | PASS |
| `bash tests/smoke-chief-of-staff-cli-boundary-test.sh` | 0 | PASS |
| `bash tests/canvas-llm-phase-26-unified-weekly-production-workstation-test.sh` (isolated roots) | 0 | PASS incl. quarantine recovery and `.local` unchanged |
| `bash scripts/canvas-llm-phase-26-unified-weekly-production-workstation-status.sh` | 0 | PASS 41 / WARN 0 / FAIL 0 |
| `bash tests/canvas-llm-phase-23-weekly-content-production-engine-test.sh` | 0 | PASS |
| `bash scripts/canvas-llm-phase-23-weekly-content-production-engine-status.sh` | 0 | PASS 28 / WARN 0 / FAIL 0 |
| `bash tests/canvas-llm-pr507-final-remediation-test.sh` | 0 | PASS |
| `TAW_STATE_ROOT=<temp> bin/chief-of-staff --dashboard` | 0 | PASS 160 / WARN 0 / FAIL 0; temp state under temp root; repo `.local` unchanged |

### `.local/` before/after SHA-256 proof

- Baseline manifest (10 files) captured before mission and after every test
  batch; final manifest identical: `diff` empty, 10 files before / 10 files
  after. Existing quarantine artifacts were not deleted or changed.
- Dashboard audit reproduction: temp state created at
  `<temp>/teacher-knowledge-vault/working-catalog-rollback-log.json` and
  `<temp>/teacher-knowledge-vault/working-catalog/working-catalog.sqlite`;
  repository `.local/` identical.
- Phase 26 audit reproduction: quarantine artifact created at
  `<temp>/p26-root/quarantine/<timestamp>/workstation-corrupt-db.sqlite3`;
  repository `.local/` identical in both `TAW_STATE_ROOT`-only and
  `PHASE26_LOCAL_ROOT`-only runs.

---

## 5. Production behavior preservation and boundaries

- Production defaults unchanged: Canvas Planner default state root still
  `/Users/owen/Projects/teacher-ai-workstation/.local`; Phase 26 default still
  `<checkout>/.local/canvas-llm/phase-26-unified-weekly-production`; TKV default
  still `<checkout>/.local/teacher-knowledge-vault/...`.
- Existing `.local/` data and quarantine files preserved byte-identically; no
  migration or deletion performed.
- No LaunchAgent plist modified (hash proof); only the two approved pauses.
- Old checkout preserved untouched (branch, HEAD, 177 untracked entries,
  tracked diff, untracked tree hash identical).
- No live Canvas calls, no Canvas mutations, no email or messaging sent, no
  credentials/tokens accessed or printed, no package installs, no Mac system
  changes outside the approved LaunchAgent disable/bootout.
- PASS/WARN/FAIL semantics preserved; no tests skipped or weakened; no
  `|| true` added to conceal cleanup failures.

### Remaining warnings

- The two scheduled LaunchAgents remain paused until the owner decides canonical
  checkout/runtime path remediation.
- Runtime code paths that default to the old checkout (Chief.app `cos` default,
  Raycast default, `canvas_planner` state default) are intentionally unchanged
  in this mission.
- Pre-existing `tests/teacher-knowledge-vault-m7b-manual-source-inventory-status-test.sh`
  occasionally reports `--help missing M7b command` under `set -o pipefail`
  because `bin/chief-of-staff --help | grep -q` can SIGPIPE the help process;
  direct rerun passes. Not modified in this mission.
- `cos`/`cosd` suites were not rerun because this mission changed only
  `scripts/` state-root logic and tests, not `cos/` or `cosd/`.

---

## 6. Non-activation

This record is documentation only. It does not activate runtime behavior,
resume LaunchAgents, publish to Canvas, send messages, or write production
registries.
