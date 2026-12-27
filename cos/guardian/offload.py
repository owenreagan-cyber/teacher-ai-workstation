"""Copy cold files to a Restic repository on the NAS and prove they can be restored.

The repository must already exist: this code never creates, forgets or prunes one. The only Restic verbs
it can run are backup and restore. It removes nothing, here or on the NAS. When every restored file
matches its source, the caller gets the list to offer as an ordinary quarantine batch, which Owen
approves separately. The password file is named to Restic and never read here.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from typing import Callable, Optional

from cos.config import ensure_private_dir, open_private
from cos.files import journal as J
from cos.files.guard import SECRET_NAME
from cos.files.index import save_json
from cos.guardian.cleaner import run_tool_process

VERBS = ("backup", "restore")
MARGIN = 5 * 1024 ** 3
MAX_ITEMS = 200
RESTIC = "/opt/homebrew/bin/restic"
TIMEOUT = 4 * 3600.0


class OffloadRefused(Exception):
    pass


def _hash(items: list, repo: str, staging: str) -> str:
    body = [repo, staging] + [[i["path"], i["size"], i["sha256"]] for i in items]
    return hashlib.sha256(json.dumps(body, separators=(",", ":")).encode()).hexdigest()


def plan(paths: list, *, repo: str, staging: str, free_bytes: Callable[[str], int]) -> dict:
    """What would be copied, and whether there is room. Reads files; writes nothing."""
    if not paths or len(paths) > MAX_ITEMS:
        raise OffloadRefused(f"an offload holds 1 to {MAX_ITEMS} files")
    if not os.path.isfile(os.path.join(repo, "config")):
        raise OffloadRefused("there is no Restic repository there, and one is never created")
    items = []
    for path in paths:
        if "\n" in path or SECRET_NAME.search(os.path.basename(path)):
            raise OffloadRefused("a file in the list cannot be offloaded")
        try:
            before = J.snapshot(path)
        except J.Refused:
            raise OffloadRefused("a file in the list cannot be read") from None
        items.append({"path": path, "size": before["size"], "sha256": before["sha256"]})
    total = sum(i["size"] for i in items)
    needed = 2 * total + MARGIN                 # the snapshot and the restore to check it
    free = free_bytes(os.path.dirname(staging.rstrip("/")))
    if free < needed:
        raise OffloadRefused("not enough room on the NAS for the copy and its check")
    return {"items": items, "total_bytes": total, "needed_bytes": needed, "free_bytes": free,
            "repo": repo, "staging": staging, "plan_hash": _hash(items, repo, staging)}


class Offload:
    def __init__(self, state_dir: str, *, password_file: str, run: Callable = run_tool_process,
                 may_run: Callable[[], None] = lambda: None, audit: Optional[Callable] = None,
                 restic: str = RESTIC, home: Optional[str] = None):
        self.dir = os.path.join(state_dir, "guardian", "offload")
        self.password_file, self.run, self.may_run, self.audit = password_file, run, may_run, audit
        self.restic, self.home = restic, home or os.path.expanduser("~")

    def _restic(self, repo: str, verb: str, *args: str) -> str:
        if verb not in VERBS:
            raise OffloadRefused("that Restic command is not allowed")
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin", "LANG": "en_US.UTF-8",
               "HOME": self.home}
        argv = [self.restic, "-r", repo, "--password-file", self.password_file, "--json", "--quiet", verb, *args]
        code, out = self.run(argv, env, TIMEOUT, self.may_run)
        if code != 0:
            raise OffloadRefused(f"restic {verb} failed (exit {code}); the local files were not touched")
        return out

    def copy_and_verify(self, proposal: dict, consume: Callable[[str], None]) -> dict:
        """`consume(plan_hash)` must spend Owen's approval of this exact list, or raise."""
        items, repo, staging = proposal["items"], proposal["repo"], proposal["staging"]
        if _hash(items, repo, staging) != proposal["plan_hash"]:
            raise OffloadRefused("the list changed after it was shown")
        if os.path.lexists(staging):
            raise OffloadRefused("the staging folder already exists")
        self.may_run()
        consume(proposal["plan_hash"])
        run_id = secrets.token_hex(6)
        ensure_private_dir(self.dir)
        manifest = os.path.join(self.dir, f"{run_id}.manifest")
        with open_private(manifest, "w") as f:
            f.write("".join(i["path"] + "\n" for i in items))
        record = {"run": run_id, "stage": "backup", **proposal}
        save = lambda: save_json(os.path.join(self.dir, f"{run_id}.json"), record)   # noqa: E731
        save()
        summary = self._restic(repo, "backup", "--files-from-verbatim", manifest, "--tag", f"guardian-{run_id}")
        record["snapshot"] = self._snapshot_id(summary)
        record["stage"] = "restore"
        save()
        os.makedirs(staging, mode=0o700)
        self._restic(repo, "restore", record["snapshot"], "--target", staging)
        record["stage"] = "verify"
        save()
        bad = 0
        for item in items:
            self.may_run()
            restored = os.path.join(staging, item["path"].lstrip("/"))
            try:
                same = J.snapshot(restored)["sha256"] == item["sha256"] \
                    and J.snapshot(item["path"])["sha256"] == item["sha256"]     # still what was copied
            except J.Refused:
                same = False
            bad += not same
        record["stage"] = "failed" if bad else "verified"
        save()
        if self.audit:
            self.audit("guardian_offload", files=len(items), bytes=proposal["total_bytes"], ok=not bad)
        if bad:
            raise OffloadRefused(f"{bad} file(s) did not match after restore; nothing local may be removed")
        return {"run": run_id, "snapshot": record["snapshot"],
                "quarantine": [{"src": i["path"], "reason": "Copied to the NAS and checked",
                                "evidence": f"Restic snapshot {record['snapshot'][:8]}, SHA-256 matched"}
                               for i in items]}

    @staticmethod
    def _snapshot_id(output: str) -> str:
        for line in output.splitlines():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            found = message.get("snapshot_id") if isinstance(message, dict) else None
            if isinstance(found, str) and found.isalnum():
                return found
        raise OffloadRefused("restic did not say which snapshot it made")
