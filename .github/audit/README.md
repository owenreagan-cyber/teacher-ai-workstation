# Independent audit (advisory)

Every pull request to `main` gets a review from a model of a different vendor (D-010), posted as one comment that is updated on each push.

**One-time setup:** repository Settings, Secrets and variables, Actions, New repository secret: `DEEPSEEK_API_KEY`. Optional repository variables: `AUDIT_MODEL` (default `deepseek-flash`), `AUDIT_BASE_URL` (default `https://api.deepseek.com`). Without the secret the workflow posts a "not run" notice and does nothing else.

**How it is kept safe**
- It runs under `pull_request`. GitHub blocks `pull_request_target` by default in public repositories, so that design could not start. Under `pull_request`, branches of this repository get the key and can comment; fork pull requests get no key and are skipped (the script also refuses them). That means anyone who can push a branch here can change the workflow and read the key, so keep write access to this repository to people you trust. The script diffs the pull request as data and executes nothing from it.
- Added lines are scanned for secret-shaped strings first. If any is found, nothing is sent and the comment says where (never the value).
- Spreadsheets, pdf, images, archives, databases, lock files and paths that look like student records (`roster`, `gradebook`) are never sent. Large diffs are split into batches; anything beyond the limit is listed as not reviewed.
- The model has no tools. Its output is sanitized (no @mentions, no images) before it is posted.
- The audit is advisory and never blocks a merge. It sees only the diff, not the repository or the test results. A person decides.

**Run it by hand:** Actions tab, Independent audit, Run workflow, enter the pull request number. A manual run from a branch uses that branch's copy of the script.

**Change what it looks for:** edit `.github/audit/independent-audit-prompt.md` in a pull request. The new prompt applies to that pull request's own audit as soon as it is pushed, since the run uses the pull request's merge commit.

Tests: `python3 -m unittest discover -s tests/ci_audit`
