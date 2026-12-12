# Newsletter Studio 3.0 — Phase NS3-V.2: Folder Recovery and Verification Repair

```text
Status: ENGINEERING REPAIR / STAGE A SCOPE UNCHANGED
Live Canvas mutations during engineering: 0
Login-Keychain accesses during engineering: 0
Misplaced folder 463256: preserved, not deleted or relocated
```

NS3-V.2 repairs the NS3-V Stage A production failure at operation
`folder:top`. It does not redesign Newsletter Studio and does not alter
approved Q2W9 content.

## 1. Confirmed failure

| Item | Value |
| --- | --- |
| Homeroom course | `26429` |
| Failed operation | `folder:top` (`COURSE_FOLDER_CREATE`) |
| Ledger status | `UNKNOWN` |
| Recorded error | `FOLDER_COURSE_MISMATCH` |
| Write attempted | `true` |
| Folder created | `463256` |
| Actual location | `course files/unfiled/Q2W9 Newsletter` |
| Existing unfiled parent | `463255` |
| Required Course Files root | `430392` |
| Verified image uploads | none |

Two independent defects were confirmed.

### Root cause 1 — wrong ownership field

Canvas course folders identify ownership with `context_type: "Course"` and
`context_id`, not with a top-level `course_id`. The transport compared
`int(folder.get("course_id") or 0)` to the course id. A real Canvas folder
therefore always produced `0 != 26429` and failed with
`FOLDER_COURSE_MISMATCH` even when the folder belonged to the correct course.

### Root cause 2 — no explicit Course Files parent

The `folder:top` operation sent only `name` in the `POST /folders` form. Canvas
applied its default placement and created the folder under
`course files/unfiled`, not directly under the Course Files root `430392`. The
readback then compared only the last folder name, which is not enough to detect
a correct name in the wrong parent chain.

The failure sequence was: Canvas accepted the write, the response was not
trusted, the independent readback raised `FOLDER_COURSE_MISMATCH`, and the
executor correctly recorded `UNKNOWN` instead of retrying.

## 2. Correction

`week9_live_transport.py` now:

- resolves ownership from `context_type` + `context_id`, also accepting a
  top-level `course_id` when present;
- fails closed with `FOLDER_OWNERSHIP_UNKNOWN` when no ownership field exists,
  `FOLDER_OWNERSHIP_CONFLICT` when fields disagree or the context is not a
  course, and `FOLDER_COURSE_MISMATCH` when the owner id is another course;
- requires an explicit parent for every folder create and refuses Canvas's
  default location with `FOLDER_PARENT_REQUIRED`;
- resolves the parent by id and/or path, requires both to identify the same
  folder, and verifies the parent's own chain to the course root;
- verifies the created folder's full path from the complete parent chain, not
  the last name alone;
- treats an existing same-name folder in a different location as
  `FOLDER_LOCATION_CONFLICT`, never `ALREADY_SATISFIED`;
- rejects duplicate identical full paths as `FOLDER_AMBIGUOUS`.

`week9_stage_a.py` pins the Course Files root:

```text
COURSE_FILES_ROOT_PATH = "Course Files"
COURSE_FILES_ROOT_ID   = "430392"
```

The `folder:top` target now includes both `parentFolderPath = "Course Files"`
and `parentFolderId = "430392"`. The Stage A policy rejects any target that
omits or changes them. Scope remains course `26429`, two folders, five PNGs, and
no page, Front Page, assignment, announcement, or schedule operation.

## 3. Recovery of the UNKNOWN operation

`week9_recovery.py` is a read-only reconciliation module.

1. It reads `ledger-a/ledger.json` and `audit.jsonl` without writing them and
   records their SHA-256 values, line count, and audit tail hash.
2. It reads current Canvas folders through a **read-only transport** that
   cannot arm a capability and therefore cannot write.
3. It classifies the intended path:
   - `ALREADY_SATISFIED_VERIFIED` — the exact nested folder exists;
   - `NOT_APPLIED_ARTIFACT_PRESERVED` — the intended path is absent and only
     unrelated same-name artifacts exist;
   - `BLOCKED_CONFLICT` — ownership is missing/contradictory, the path is
     ambiguous, or a same-name folder sits at a conflicting location.
4. It writes a sealed recovery report under `recovery/` and appends a
   hash-chained line to `recovery/audit.jsonl`. The original ledger and audit
   chain are never rewritten.
5. Folder `463256` is listed in `preservedArtifacts`. The action record sets
   `deleteOrRelocateMisplaced: false`.

A corrected run is refused unless:

- a recovery record exists for the `UNKNOWN` descriptor;
- the record hash verifies;
- the original ledger and audit hashes still match;
- the decision is `NOT_APPLIED_ARTIFACT_PRESERVED` or
  `ALREADY_SATISFIED_VERIFIED`;
- current Canvas folder state still has the same observed-state SHA-256; and
- the run uses a higher release epoch, so a fresh capability is issued and the
  consumed capability is never reused.

## 4. Safe Stage A resume

Prerequisite: the source change invalidates the previous signed activation
record. The owner must re-certify the Stage A record from the merged commit
with the existing owner signing key (the normal deliberate build step):

```bash
cd ~/Projects/taw-ns3s-q2w9
git switch main && git pull --ff-only origin main
python3 -m scripts.newsletter_studio.publishing.week9_artifact build \
  --source-revision "$(git rev-parse --short HEAD)+ns3v2-recovery" \
  --stage assets
python3 -m scripts.newsletter_studio.publishing.week9_artifact status
```

Then reconcile Canvas read-only and resume in a new epoch:

```bash
python3 -m scripts.newsletter_studio.publishing.week9_stage_a_runner \
  --reconcile-unknown

python3 -m scripts.newsletter_studio.publishing.week9_stage_a_runner \
  --stage preflight

python3 -m scripts.newsletter_studio.publishing.week9_stage_a_runner \
  --stage assets --execute --epoch 2
```

`--reconcile-unknown` exits `0` when there is nothing to reconcile or when the
decision allows a corrected run, and `2` for a blocked or unsupported decision.
It writes no Canvas state. `--stage assets --execute --epoch 2` writes the new
manifest (`release-manifest-a-r2.json`), new ledger (`ledger-a-r2/`), and a
completion packet. The original `ledger-a/` stays intact.

Stage A is **not** live verified until two correctly nested folders and all five
files pass independent Canvas readback.

## 5. Non-activation

No live Canvas write, no login-Keychain access, and no mutation of folder
`463256` occurred while building, testing, committing, or merging this repair.
