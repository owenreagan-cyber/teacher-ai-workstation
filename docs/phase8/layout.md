# Phase 8 layout plan (proposal)

Nothing here has been applied. Counts come from the read-only map of 2026-12-28. No file or folder
names are recorded in this repository.

## What the map says

| Place | Files | Size | Note |
|---|---|---|---|
| iCloud, with synced Desktop and Documents | 125,891 | 34.0 GB | 72,554 files (13.0 GB) are cloud-only; 2.4 GB of duplicate copies |
| Personal Google Drive | 2,983 | 6.2 GB | 2,552 files are cloud-only |
| NAS | 36,320 | 24.4 GB | **partial** (time limit), so these are lower bounds; about 783 GiB free |

- **Most of iCloud is not documents.** 64,699 files are code and 38,574 are of other types; 118,939 sit six
  or more levels deep. This looks like software projects and their dependencies, so they are left alone.
- **The real tidying is small.** 788 iCloud files sit at the top two levels. Drive has 374 at its top levels.
- **Dates cannot be trusted for age.** Almost every iCloud and NAS file shows a change within a year, which
  points to copying or syncing. Do not archive or delete by date from these numbers.
- **Names:** Drive has 2,273 names with spaces and 323 copy markers; iCloud 4,061 and 174.

## Folder tree

Local Mac and iCloud Documents (the same tree, under one approved folder):

    00_Inbox
    10_Teaching/Grade4
    20_School-Admin
    30_Personal
    40_Media/Images
    40_Media/Audio-Video
    50_Projects          (never sorted automatically)
    90_Archive

Personal Google Drive (`My Drive`): `00_Inbox`, `10_Teaching`, `30_Personal`, `40_Media`, `90_Archive`.

NAS: `Archive/<year>`, `Media`, `Backups` (backup repositories are never reorganized), `Inbox`.

Thales teaching library (school Drive): **design only, never touched**:
`Grade4/<subject>/Unit_NN/{Slides,Student,Teacher,Assessments}`.

## Names

- ASCII letters, digits, `-`, `_` and `.` only; no spaces.
- Pattern: `Subject_Topic-words_YYYY-MM-DD_v2.ext`. A date or version appears only if the old name had one.
- `(2)` becomes `_copy2`. Extensions are lower case.
- A name in another script, or with nothing left to keep, is not changed.

## Duplicates and the NAS

- Same content twice: keep the copy in the layout; set the other aside (quarantine, 14 days; 90 for school
  files), one approved batch at a time. Never in Google Drive. Never inside projects.
- To the NAS: large finished media, archives and past school years. Offload needs a verified backup first and
  is not built into this planner.

## How it becomes batches

You write `files/layout.json` in Master Chief's state folder. Nothing else writes it.

    {
      "root": "/absolute/path/of/an/approved/folder",
      "sort_from": [".", "00_Inbox"],
      "folders": {
        "10_Teaching/Grade4": ["pptx", "docx"],
        "30_Personal": ["pdf"],
        "40_Media/Images": ["jpg", "jpeg", "png", "heic"],
        "40_Media/Audio-Video": ["mp4", "mov", "m4a", "mp3"]
      }
    }

"Look for things to file" then offers one batch at a time, at most 20 items: missing folders first, then
renames, then moves. Each shows the exact source and destination and waits for your approval.

Limits: sorting is by file type, so review each card; subject folders need your own moves. Only files directly
in `sort_from` and layout folders are looked at. Because file types cannot tell school from personal work,
start with a test folder.
