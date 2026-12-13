# NS3 GOLD 2.1 — production popup validation runbook

```text
Status: operator procedure; NOT executed by any agent
Audience: Owen Reagan
Scope: bounded, single-run verification that normal publishing raises no
       macOS Keychain authorization dialog
Authority: requires an approved week plan and a signed activation
```

## Why this exists

Isolated certification proves the code issues **zero** ACL-gated secret reads and
only two non-secret Keychain writes per operation. It cannot prove what the
owner's login Keychain and macOS responsible-process policy will do. That last
step is a bounded, owner-mediated action and is the only thing separating
`PRODUCTION PENDING` from `PRODUCTION GOLD`.

Do not run this against Q2W9. Use the next approved week.

## Preconditions (all must be true)

- [ ] The week exists in the canonical calendar (`Q3W1`, not `Q2W10`).
- [ ] The owner authored and reviewed the week plan.
- [ ] A signed activation covers exactly the plan's descriptor set and stage.
- [ ] Canvas credentials are present in the environment or the `0600` file
      (never the Keychain).
- [ ] `--prepare` is PASS or WARN with no conflicts.
- [ ] You have ~30 minutes and can watch the screen for a single security dialog.

## Step 0 — record the starting state (read-only, no Keychain prompt)

```bash
cd ~/Projects/taw-ns3s-q2w9

# Revision and clean tree
git rev-parse HEAD && git status --porcelain

# Keychain lock state via SecKeychainGetStatus (no prompt, no secret data)
python3 -c "import sys;sys.path.insert(0,'.');\
from scripts.newsletter_studio.publishing.keychain_claims import keychain_lock_state;\
print('keychain:', keychain_lock_state())"
```

Expected: `keychain: unlocked`.

## Step 1 — prove status and prepare are Keychain-silent

```bash
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --status
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --prepare
```

Expected:

- `Claim authority: macos-keychain-attribute available=True secretReads=0`
- no dialog appears;
- neither command constructs a claim authority or reads a claim.

If a dialog appears here, **stop**. That would mean the popup is not from the
claim path; capture the command and the dialog text and report it.

## Step 2 — preview (read-only)

```bash
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --preview
```

Review the preview, schedule states and conflicts. No Keychain, no write.

## Step 3 — the single authorized publish

Have the screenshot/notification area visible. Note the wall-clock time.

```bash
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --publish
```

Expected:

- no "wants to use your confidential information" dialog at any point;
- the command prints `Verdict: PASS` (or `WARN` with an explained reason);
- `Claim authority secret reads: 0`.

Record: publish start time, whether any dialog appeared, the printed verdict and
the mutation count.

## Step 4 — independent verification

```bash
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --verify --expect-published
python3 -m scripts.newsletter_studio.publishing.weekly_runner --week Q3W1 --gold
```

Expected: verification `PASS`; GOLD shows `Execution manifest verified: True`,
`Claim authority secret reads: 0`, and `Production verdict: PENDING` (this
runbook is what upgrades it).

## Step 5 — record the result

Keep, under `.local/` (never in Git):

- revision, week, epoch, timestamps;
- the three command outputs;
- `gold-packet.json` and `verification.json`;
- number of dialogs observed (target 0);
- any dialog text and the operation it appeared during.

## Success criteria

| Criterion | Target |
| --- | --- |
| Dialogs during `--status` / `--prepare` | 0 |
| Dialogs during `--publish` | 0 |
| `secretReads` in the GOLD packet | 0 |
| Keychain CLI invocations | 2 per operation |
| Post-write verification | PASS |
| Independent verification | PASS |

## If a dialog appears

1. Do **not** click "Always Allow" and do not change any ACL.
2. Note which command and which operation was running.
3. Stop the run; do not retry the publish.
4. `--reconcile-unknown` to see whether a write may have landed.
5. Report the command, the operation, and the dialog text.

A dialog during `add-generic-password` on an unlocked login Keychain would mean a
pre-existing ACL/policy condition on that item's namespace, not a code path that
reads secret data. That requires a separate, narrowly scoped owner decision; it
is never fixed by weakening the Keychain.

## Explicitly out of scope

- Editing Keychain ACLs, adding "Always Allow", `-A`, or `-U`.
- Disabling SIP, FileVault, the firewall or TCC.
- Re-running Q2W9 or any historical release.
- Publishing a week without an approved plan and signed activation.
