# Independent audit (advisory)

Every pull request to `main` gets a review from a model of a different vendor (D-010), posted as one comment that is updated on each push.

**One-time setup:** repository Settings, Secrets and variables, Actions, New repository secret: `DEEPSEEK_API_KEY`. Optional repository variables: `AUDIT_MODEL` (default `deepseek-flash`), `AUDIT_BASE_URL` (default `https://api.deepseek.com`). Without the secret, a run on a branch of this repository posts a "not run" notice and does nothing else.

**How it is kept safe**
- It runs under `pull_request`. GitHub's own documentation says its default event policy blocks `pull_request_target` in public repositories, so that design could not start here. The audit script and prompt are checked out from `main` (the `trusted` folder), so a pull request cannot change the rules it is judged by before a person merges that change. The audit script diffs the pull request as data and runs none of its code. The workflow file, however, comes from the pull request and is executed, so a pull request that edits `independent-audit.yml` can disable the audit or change what runs.
- **What this does not protect:** anyone who can push a branch to this repository controls the whole audit job. They can edit the workflow file, read `DEEPSEEK_API_KEY`, and post comments with the job's token. The same goes for anyone who can start a manual run (the branch they pick is treated as trusted). The key unlocks the whole DeepSeek account. Keep write access to people you trust, use a key made only for this audit, keep only a small prepaid balance on the DeepSeek account (DeepSeek bills from a topped-up balance, and its public pricing page documents no per-key or per-project spend limit), and revoke the key if in doubt.
- Fork pull requests get no key from GitHub. The job-level `if:` skips them, but that line lives in the pull request's copy of the workflow, so it is a convenience and not a security control; if it were removed, the script refuses the fork and the check fails. Dependabot pull requests are skipped, because Dependabot gets neither this secret nor a commenting token. A pull request with merge conflicts has no merge commit, so GitHub does not start the audit for it. Resolve the conflict, or run it by hand.
- Added lines are scanned for secret-shaped strings first. If any is found, nothing is sent and the comment says where (never the value).
- Spreadsheets, pdf, images, archives, databases, lock files and paths that look like student records (`roster`, `gradebook`) are never sent. Large diffs are split into batches; anything beyond the limit is listed as not reviewed.
- The model has no tools. Its output is sanitized (no @mentions, no images) before it is posted.
- The audit is advisory and never blocks a merge. It sees only the diff, not the repository or the test results. A person decides.

**Run it by hand:** Actions tab, Independent audit, Run workflow, enter the pull request number. A manual run from a branch uses that branch's copy of the script.

**Change what it looks for:** edit `.github/audit/independent-audit-prompt.md` in a pull request. The new prompt takes effect once that pull request is merged, because the audit reads it from `main`.

Tests: `python3 -m unittest discover -s tests/ci_audit`
