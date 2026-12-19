"""Fingerprint of the weekly orchestration sources.

The signed activation record covers the executor components only. To bind the
orchestrator without changing that signed record, the owner-signed plan approval
includes this fingerprint: `--approve` signs it, and publish refuses unless the
running sources still match. Any edit to the orchestrator therefore invalidates
the approval and requires the owner to re-approve.

This is evidence binding, not a self-enforcing sandbox: a malicious edit could
also change this function. It makes accidental or unreviewed drift fail closed
and records exactly which orchestrator the owner approved.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ORCHESTRATOR_FILES = (
    "weekly_runner.py", "weekly_plan.py", "keychain_claims.py", "weekly_build.py",
    "front_page_release.py",
)


def orchestrator_sha256(directory: str | Path | None = None) -> str:
    base = Path(directory) if directory else Path(__file__).parent
    digest = hashlib.sha256()
    for name in ORCHESTRATOR_FILES:
        digest.update(name.encode("utf-8"))
        digest.update((base / name).read_bytes())
    return digest.hexdigest()
