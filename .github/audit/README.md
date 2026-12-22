# Independent audit (advisory)

Every pull request to `main` gets a review from a model of a different vendor (D-010), posted as one comment that is updated on each push.

**One-time setup:** repository Settings, Secrets and variables, Actions, New repository secret: `DEEPSEEK_API_KEY`. Optional repository variables: `AUDIT_MODEL` (default `deepseek-reasoner`), `AUDIT_BASE_URL` (default `https://api.deepseek.com`). Without the secret the workflow posts a "not run" notice and does nothing else.

**How it is kept safe**
- It runs under `pull_request_target`: the workflow, script and prompt come from `main`, so a pull request cannot change how it is audited or read the key. The pull request head is fetched as data and diffed; nothing from it is executed. Fork pull requests are refused.
- Added lines are scanned for secret-shaped strings first. If any is found, nothing is sent and the comment says where (never the value).
- Spreadsheets, pdf, images, archives, databases, lock files and paths that look like student records (`roster`, `gradebook`) are never sent. Large diffs are split into batches; anything beyond the limit is listed as not reviewed.
- The model has no tools. Its output is sanitized (no @mentions, no images) before it is posted.
- The audit is advisory and never blocks a merge. It sees only the diff, not the repository or the test results. A person decides.

**Run it by hand:** Actions tab, Independent audit, Run workflow, enter the pull request number. A manual run from a branch uses that branch's copy of the script.

**Change what it looks for:** edit `.github/audit/independent-audit-prompt.md` in a pull request. The new prompt takes effect once that pull request is merged.

Tests: `python3 -m unittest discover -s tests/ci_audit`
