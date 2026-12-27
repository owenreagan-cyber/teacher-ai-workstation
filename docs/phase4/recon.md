# Phase 4 recon: file operation engine and Master Chief bridge

Base: `f3b6d71` (main after #548). Scope: Phase 4 only. No real user file or folder is scanned or changed.

## Baseline

With `HOME` set to an empty temp folder: `tests/cos` 531 passed, `tests/cosd` 646 passed. CI runs both suites.

## What exists

| Area | Where | State |
|---|---|---|
| Disk, swap, memory reading | `cos/tools/storage.py`, `cos/tools/mac_status.py` | Read-only. Data volume only. Thresholds already match (15 / 8 / 2 %). |
| Tool registry | `cos/registry.py` | `side_effect`, `data_class`, `timeout_s` up to 120, `fast_path_only`. |
| Approval storage | `cosd/approvals_storage.py` | Sealed packet, SHA-256 hash, expiry, append-only events, single use. |
| Kill switch | `cos/policy.py` (`STOP` flag file) | Fails closed if it cannot be read. |
| Mission limits and usage ledger | `cosd/usage.py`, `cosd/limit_enforcement.py`, `cosd/pause_card.py` | Built around model and API cost (D-031). |
| Lease heartbeat | `cosd/execution/leases.py`, `worker.py` | For persistent tasks. |

## What is missing

* **No approval HTTP route and no approval card.** `ApprovalRepository` is storage only; I found no route or app code that creates, approves or consumes a packet.
* No file index, classifier, planner, guard, journal, engine or quarantine.
* No container or VM volume in the storage reading; no trend history.
* No limit on file operations. The usage ledger counts money and tokens, not files.
* No "stop word": none found in `cos` or `cosd`. The stop that exists is the `STOP` flag.
* `cosd/monitor.py` reports daemon runtime state. It is not a storage monitor.

## Problems found with the design or the sources

1. **Cloud rule, settled by the owner on 2026-12-27.** D-022 stays exactly as recorded: cloud models may use non-student school files with no per-task approval, and no login, OAuth or MFA step is added. This replaces the brief's per-task cloud approval. Student-identifiable records still go to local models only, so Phase 4 classifies them locally.
2. **"Only the owner approves" is not enforceable against a same-user process.** The `cosd` master token is a file, and its holder is the local owner. Phase 4 will: offer no approve or apply tool to any model, require a native dialog in the app's main process, and record the actor. It will not stop another program running as the owner from calling the API. A hardware-backed signature (Touch ID) over the plan hash would; that is not in Phase 4.
3. **Guard gap.** If `lsof` exits non-zero with no output, the source guard records no warning and can still answer ALLOW. The port treats it as an incomplete scan (REVIEW). Only ALLOW is ever applied: REVIEW and BLOCK both stop the move.
4. **Guard scope.** Git worktrees are found only under `~/Projects`, two levels deep. The nested-git check inside the moved path covers part of the rest.
5. **Guard defaults are machine-specific.** The source hard-codes private project paths. This repository is public, so the port ships generic defaults and reads extra protected paths from the state folder.
6. **Offload (Red tier) needs a cross-volume copy**, which the engine rules forbid for moves. It is not a Phase 4 operation and needs its own design.
7. **MFI is marked private and unlicensed.** It is the owner's own project, and the owner's Phase 4 brief directs folding it into this public repository, so the ported code becomes public. Test fixtures are synthetic. Its data files and the modules to port contain no owner, school or town names; test fixtures will be screened before they are added.

## How MFI folds in

The source is about 12,500 lines. Only what Phase 4 calls is ported, each file with a provenance header (source path, MFI 0.2.6, commit `2cf51e6`).

```
cos/files/
  guard.py        <- cleanup36/dependency_guard.py
  journal.py      new: write-ahead journal, rollback, crash recovery
  engine.py       new: rename, same-volume move, quarantine, restore
  limits.py       new: per-batch cap, heartbeat, stop, pause
  reader/         <- mfi: safety.py, inventory/, extractors/
  classify/       <- mfi: classification/, privacy*.py, content_policy.py
  plan/           <- mfi: planning/
cos/tools/files.py   fixed commands
```

Left out of Phase 4: MFI's CLI, dashboard, review server, evaluation tools and its `MutationDisabled` executor. OCR is ported only if the classifier slice needs it.

## Dependencies the packaged app can rely on

* The app stages `cos` and `cosd` sources and uses an external Python 3.12. It bundles no third-party file tools.
* MFI's ported code is standard library only.
* Poppler, ExifTool and Tesseract are present in `/opt/homebrew/bin` on this Mac. They are **optional**: resolve by absolute path (a Dock-launched app has a short `PATH`), and report "not read" when absent.
* `textutil` and `sips` ship with macOS. MFI's Vision helper needs `swiftc`, so it is not relied on.

## Commands

| Command | Tier | Offered to a model |
|---|---|---|
| `files.index`, `files.classify`, `files.plan`, `backup.status` | Green (read-only) | May be |
| `files.apply`, `files.quarantine`, `files.restore` | Amber or Red, approved batch only | Never |
| `cache.clean` | Propose only in Phase 4 | Never |

A write command takes a batch id and plan hash, never a path.

Index, classify and plan results carry file names and text. Classification runs on local models only, each tool declares a `data_class`, and student-identifiable results are P0, so they never reach a cloud model. External extractors are started from argument lists with a minimal environment, a timeout and an output cap.

## Approval path and the card

1. `files.plan` builds a batch: items, guard verdicts, plan hash.
2. `cosd` seals an approval packet (`write_action`, subject `action`, `plan_hash`).
3. New `cosd` routes list batches and record Approve or Not now. Edit makes a new batch with a new hash; the old one is revoked.
4. The app's main process fetches batches and passes them to the window. The pill shows a count; the card opens in the main window.
5. Approve opens a native dialog. Apply re-runs the guard on every item first; if any is not ALLOW, nothing moves and the approval is not spent. It then consumes the packet with the expected hash, journals, and moves, running the guard again before each item. A later failure reverses the whole batch; a crash after consumption is reversed by recovery and needs a new approval.

The new routes keep the daemon's existing loopback binding and token check. Paths are accepted only as batch items; they must be absolute and normalised, and can be moved only inside a folder the owner listed by hand.

To verify in slice (e): that an existing state database gets the approval tables without a manual migration.

## Slices

(a) guard, (b) journal and recovery, (c) engine on synthetic workspaces, (d) limits, heartbeat, stop, (e) bridge and card, (f) Storage screen, (g) memory-aware classifier scheduling. Each is a draft PR with tests, and each safeguard gets a break-it check.

## Not verified on a real Mac

Nothing in this report exercises file operations. Behaviour with iCloud placeholders, TCC-protected folders and a live restic manifest is untested.

## Owner rules that still apply (2026-12-27)

- Student-identifiable records stay on local models.
- File moves, renames and deletions need the owner's approval, and nothing is deleted directly.
- No real folder is worked on until the repository backups and one verified backup retry are done, or the owner says otherwise.
- OAuth and credential rotation no longer gate Phase 5.
