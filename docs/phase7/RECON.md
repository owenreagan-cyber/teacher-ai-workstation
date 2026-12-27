# Phase 7: Storage Guardian, recon and design

## Status on 2026-12-27

Written before the build. The policy core, cache cleaner, Downloads and unused-file proposals, offload
planner and executor, settings, scheduler and digest are now merged (#561 to #565). Still open:

- Trash emptying and Xcode build folders are not built (problem 2, and the engine has no delete).
- The NAS offload has no command or screen (problem 4).
- Quarantined files still free no space (problem 1).
- Nothing has run on the real Mac.

"What exists" below describes `main` as it was before those changes.

## What exists

| Piece | Where | Use in Phase 7 |
|---|---|---|
| Disk, swap, memory reading; VM volume | `cos/tools/storage.py`, `cos/files/storage_view.py` | Before and after checkpoints |
| Storage history and screen | `storage_view.py`, app `Storage.tsx` | Gains volumes and the digest |
| Stop, pause, batch caps, heartbeat | `cos/files/limits.py` | Apply to every run |
| Journaled engine: rename, move, quarantine, restore | `cos/files/engine.py` | All file changes |
| Dependency guard | `cos/files/guard.py` | Every move |
| Approval card | `cosd/files_bridge.py`, app `Files.tsx` | All proposals |
| Class hours, memory and call gate | `cos/files/schedule.py` | Base of the quiet-time rule |
| Cache command list (propose only) | `cos/tools/files.py` `cache.clean` | Replaced by the allowlist below |
| Read-only maps | Phase 6, `cos/files/mapping.py` (open PR) | Not required by Phase 7 |

Missing: a scheduler (cosd has none), per-volume readings, idle detection, a Trash, Downloads or old-file
proposer, an offload planner or executor, Guardian settings and a digest.

## Proposed cache allowlist

Fixed argument lists, no shell, run only if the tool is installed and switched on.

| Tool | Cleanup command | Size estimate before | Notes |
|---|---|---|---|
| Homebrew | `brew cleanup` | `brew cleanup --dry-run` (prints the total) | **Also removes old versions of installed formulae, not only downloads.** They can be fetched again, but not always the same version. Off unless Owen turns it on knowing this. |
| uv | `uv cache prune` | `uv cache size` (whole cache: an upper bound) | No dry run. Removes only unused entries. |
| pip | `pip3 cache purge` | `pip3 cache info` (whole cache) | Removes all of pip's cache; packages download again. |
| npm | `npm cache verify` | size of `npm config get cache` (upper bound) | Collects only unneeded content. |

Every run sets `HOMEBREW_NO_AUTO_UPDATE=1`. Freed space is the free-space difference between a reading
before and a reading after, never the estimate. `ollama rm`, `xcrun simctl delete` and `docker prune`
remove things someone chose to keep, so they are not on the automatic list.

### Rules for the automatic cleanup

- **Not journaled, not undoable.** It deletes outside the engine, so no journal entry, guard check or
  restore applies. That is why only regenerable caches are on the list.
- **Cache location is checked.** Each tool reports its cache folder; it must resolve to a folder under
  `~/Library/Caches`, `~/.cache` or `~/.npm` that is not a link and not inside a cloud or school folder.
  Anything else means the tool is skipped.
- **Fixed programs.** Each tool is run from an absolute path, as an argument list, with no shell, a minimal
  environment, a time limit, and offline settings where the tool has them.
- **Unknown size means no automatic run.** The estimate used for the byte cap is measured by walking the
  checked cache folder (bounded), not parsed from tool output. A cut-short walk counts as unknown.

## Design

- **Policy core (pure):** volumes, thresholds (amber under 15% free, red under 8%, critical under 2%),
  what each level asks for, weekly sweep due or not, quiet time, digest.
- **Volumes:** the Mac's data volume (`/System/Volumes/Data`, shown once; the sealed `/` is skipped) and
  each writable local volume under `/Volumes`. Network shares, disk images, Time Machine targets and other
  system volumes are left out.
- **Quiet time:** not Monday to Friday 7:30 to 15:30, at least 10 minutes without keyboard or mouse
  (`ioreg`), no call, normal memory pressure. Anything that cannot be told means wait. A missed sweep
  stays due and runs at the next quiet moment.
- **Scheduler:** a thread in cosd. No LaunchAgent.
- **Automatic:** only the allowlist, capped by number of tools and estimated bytes per run. Audit lines
  carry tool names and byte counts, never file names.
- **Proposals:** ordinary pending batches on the Files page.

## Problems with the decided design

1. **Quarantine frees no space, and nothing is allowed to empty it.** The only permitted deletes are a
   cache tool's own command and an approved Trash emptying. So a quarantined or offloaded file keeps
   taking space. Proposed: when the hold ends, offer an approval batch that moves it to the Trash, where
   the approved Trash emptying removes it.
2. **The engine moves single files, not folders.** Xcode build folders and large Downloads folders need
   either batches of at most 200 files or a folder operation in the engine. Proposed: a folder
   quarantine, built and tested as its own change before the Xcode proposer.
3. **The sweep runs only while cosd runs.** cosd was not running on the Mac on 2026-12-27. Turning the
   Guardian on must say so and show the last time it ran.
4. **Offload needs an existing Restic repository.** `restic init` is forbidden, so Owen must name an
   existing repository on the NAS. Its password stays in his backup setup; the Guardian is given a
   password file path and never reads the file.
5. **Offload frees space only after problem 1 is solved.** After the restore and hash check the local copy
   goes to quarantine, not straight to deletion.
6. **Spotlight often has no last-used date.** Such files are listed as "unknown", never as old.
7. **The Trash is protected by macOS.** Reading it needs Full Disk Access for the app; without it the
   Guardian reports "could not verify" and proposes nothing.

## Order of work

Policy core, cache cleaner, proposal builders, offload (synthetic NAS only), settings (everything off by
default). Real cache cleanup waits for Owen's go after a dry run; Downloads, Desktop, Documents, iCloud
and Google wait for the Phase 5 pilot; a real NAS write waits for his go at home.
