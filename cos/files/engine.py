"""The operation engine: plan a batch, show it, apply it only with the owner's approval, undo it.

Four operations, all of them one no-overwrite rename through cos.files.journal: rename, move,
quarantine and restore. There is no delete in this module.

What may be touched is opt-in. With no approved roots configured, every item is blocked. An approved
batch is applied only if every item is still ALLOW; REVIEW and BLOCK both mean nothing moves. The
engine never approves anything: `apply` takes a `consume` callable that spends the owner's approval of
this exact plan hash, and raises if there is none.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import secrets
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from cos.files import journal as J
from cos.files.guard import SECRET_NAME, Guard, GuardConfig, relation
from cos.files.limits import JobControl, Limits

KINDS = ("rename", "move", "quarantine", "restore")
ALLOW, REVIEW, BLOCK = "ALLOW", "REVIEW", "BLOCK"
QUARANTINE_FOLDER = "99 - Potential Deletion Review"
HOLD_DAYS, SCHOOL_HOLD_DAYS = 14, 90
# Folders that sync to a cloud account: the Red tier, which this engine does not do.
CLOUD_PARTS = ("Library/Mobile Documents", "Library/CloudStorage")


class NotApplicable(J.Refused):
    """The batch cannot be applied as it stands. Nothing moved and no approval was spent."""

    def __init__(self, message: str, blocked: Optional[list] = None):
        super().__init__(message)
        self.blocked = blocked or []


@dataclasses.dataclass(frozen=True)
class EngineConfig:
    state_dir: str                       # batches and journals live under <state_dir>/files
    roots: tuple = ()                    # folders whose files may be moved; none = nothing may
    quarantine_root: str = ""            # where the quarantine folder is made
    guard: GuardConfig = dataclasses.field(default_factory=GuardConfig)
    limits: Limits = dataclasses.field(default_factory=Limits)

    @property
    def batches(self) -> str:
        return os.path.join(self.state_dir, "files", "batches")

    @property
    def journals(self) -> str:
        return os.path.join(self.state_dir, "files", "journal")


def open_files(path: str, lsof: str = "/usr/sbin/lsof") -> Optional[bool]:
    """True if some process has the file open, False if none, None if that cannot be told."""
    try:
        res = subprocess.run([lsof, "-w", "-Fp", "--", path], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if any(line.startswith("p") for line in res.stdout.splitlines()):
        return True
    # lsof exits 1 and says nothing when no process has the file open
    return False if res.returncode in (0, 1) and not res.stderr.strip() else None


def plan_hash(kind: str, items: list) -> str:
    """Binds what the owner sees to what is moved."""
    body = [kind] + [[i["src"], i["dst"], i["sha256"], i["reason"], i["hold_days"]] for i in items]
    return hashlib.sha256(json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _inside(path: str, folder: str) -> bool:
    return relation(path, folder) == "DESCENDANT"


class Engine:
    def __init__(self, cfg: EngineConfig, *, is_open: Callable[[str], Optional[bool]] = open_files,
                 clock: Callable[[], datetime] = _now):
        self.cfg, self.is_open, self.clock = cfg, is_open, clock
        self.control = JobControl(cfg.state_dir, cfg.limits)

    # ---- where things may be -------------------------------------------------------------------
    def _roots(self) -> list[str]:
        home = os.path.realpath(self.cfg.guard.home)
        good = []
        for root in self.cfg.roots:
            real = os.path.realpath(root)
            # never the whole home folder, or anything that contains it
            if real == root and os.path.isdir(real) and relation(real, home) not in ("EXACT", "ANCESTOR"):
                good.append(real)
        return good

    def quarantine_dir(self) -> str:
        if not self.cfg.quarantine_root:
            raise NotApplicable("no quarantine folder is configured")
        return os.path.join(os.path.realpath(self.cfg.quarantine_root), QUARANTINE_FOLDER)

    def _place_refusals(self, kind: str, src: str, dst: str) -> list[str]:
        """Rules of this engine, on top of the dependency guard."""
        why, roots = [], self._roots()
        in_roots = lambda p: any(_inside(p, r) for r in roots)  # noqa: E731
        held = self.quarantine_dir() if self.cfg.quarantine_root else None
        in_held = lambda p: bool(held) and _inside(p, held)  # noqa: E731
        src_ok = in_held(src) if kind == "restore" else in_roots(src) and not in_held(src)
        dst_ok = in_held(dst) if kind == "quarantine" else in_roots(dst) and not in_held(dst)
        if not src_ok:
            why.append("OUTSIDE_APPROVED_ROOTS: source")
        if not dst_ok:
            why.append("OUTSIDE_APPROVED_ROOTS: destination")
        if kind == "rename" and os.path.dirname(src) != os.path.dirname(dst):
            why.append("NOT_A_RENAME: the folder changes")
        for label, p in (("source", src), ("destination", dst)):
            if any(SECRET_NAME.search(part) for part in p.split(os.sep)):
                why.append(f"SECRET_NAMED: {label} goes to protected review, never moved")
            if any(f"/{c}/".casefold() in f"{p}/".casefold() for c in CLOUD_PARTS):
                why.append(f"CLOUD_FOLDER: {label} syncs to a cloud account")
            d = os.path.dirname(p)
            while d != os.path.dirname(d):
                if os.path.lexists(os.path.join(d, ".git")):
                    why.append(f"INSIDE_REPOSITORY: {label}")
                    break
                d = os.path.dirname(d)
        return why

    def _verdict(self, guard: Guard, kind: str, src: str, dst: str) -> tuple[str, list[str]]:
        refusals = self._place_refusals(kind, src, dst)
        dec = guard.check("move", src, dst)
        verdict = BLOCK if refusals else dec.verdict
        return verdict, refusals + list(dec.reasons)

    def preview(self, guard: Guard, kind: str, src: str, dst: str) -> tuple[str, list[str]]:
        """The verdict a batch item would get. Writes nothing."""
        return self._verdict(guard, kind, src, dst)

    # ---- plan ------------------------------------------------------------------------------------
    def plan(self, kind: str, requests: list[dict]) -> dict:
        """Build and store a batch. Each request: src, dst (not for quarantine), reason, evidence,
        school. Reads files; moves nothing."""
        if kind not in KINDS:
            raise NotApplicable(f"unknown operation: {kind}")
        if not requests:
            raise NotApplicable("empty batch")
        self.control.check_size(len(requests), 0)      # before reading any file
        now = self.clock()
        batch_id = f"{now:%Y%m%d%H%M%S}-{secrets.token_hex(4)}"
        guard = Guard(self.cfg.guard)
        items = []
        for req in requests:
            src = req["src"]
            hold = (SCHOOL_HOLD_DAYS if req.get("school") else HOLD_DAYS) if kind == "quarantine" else 0
            if kind == "quarantine":
                root = next((r for r in self._roots() if _inside(src, r)), None)
                tail = os.path.relpath(src, os.path.dirname(root)) if root else os.path.basename(src)
                dst = os.path.join(self.quarantine_dir(), f"{now:%Y-%m}", batch_id, tail)
            else:
                dst = req["dst"]
            try:
                before = J.snapshot(src)
            except J.Refused as e:
                items.append({"src": src, "dst": dst, "sha256": "", "size": 0, "hold_days": hold,
                              "reason": req.get("reason", ""), "evidence": req.get("evidence", ""),
                              "verdict": BLOCK, "guard": [str(e)]})
                continue
            verdict, why = self._verdict(guard, kind, src, dst)
            items.append({"src": src, "dst": dst, "sha256": before["sha256"], "size": before["size"],
                          "hold_days": hold, "reason": req.get("reason", ""),
                          "evidence": req.get("evidence", ""), "verdict": verdict, "guard": why})
        self.control.check_size(len(items), sum(i["size"] for i in items))
        batch = {"batch_id": batch_id, "kind": kind, "created_at": now.isoformat(timespec="seconds"),
                 "items": items, "plan_hash": plan_hash(kind, items)}
        os.makedirs(self.cfg.batches, mode=0o700, exist_ok=True)
        fd = os.open(self._batch_path(batch_id), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(batch, f)
        return batch

    def _batch_path(self, batch_id: str) -> str:
        J.journal_path(self.cfg.journals, batch_id)   # same id rules
        return os.path.join(self.cfg.batches, batch_id + ".json")

    def load(self, batch_id: str) -> dict:
        try:
            with open(self._batch_path(batch_id), encoding="utf-8") as f:
                batch = json.load(f)
            if batch["batch_id"] != batch_id or plan_hash(batch["kind"], batch["items"]) != batch["plan_hash"]:
                raise NotApplicable("the stored batch does not match its plan hash")
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise NotApplicable(f"batch cannot be read: {type(e).__name__}")
        return batch

    # ---- apply -----------------------------------------------------------------------------------
    def _check_item(self, guard: Guard, kind: str, item: dict) -> list[str]:
        """Everything that must still be true right before this item moves. Empty = go."""
        verdict, why = self._verdict(guard, kind, item["src"], item["dst"])
        if verdict != ALLOW:
            return [f"{verdict}: " + "; ".join(why)]
        busy = self.is_open(item["src"])
        if busy is None:
            return ["cannot tell whether the file is in use"]
        if busy:
            return ["the file is open in another program"]
        try:
            if J.snapshot(item["src"])["sha256"] != item["sha256"]:
                return ["the file changed after the batch was planned"]
        except J.Refused as e:
            return [str(e)]
        return []

    def apply(self, batch_id: str, consume: Callable[[str], None], *, check: Optional[Callable] = None,
              fault: Optional[Callable] = None) -> dict:
        """`consume(plan_hash)` must spend the owner's approval or raise. `check()` runs before each move
        and stops the batch by raising (stop, pause and limits plug in here)."""
        batch = self.load(batch_id)
        stuck = [r for r in J.recover(self.cfg.journals) if r["status"] == J.STUCK]
        if stuck:
            raise NotApplicable(f"an earlier batch needs attention first: {stuck[0]['batch_id']}")
        kind, items = batch["kind"], batch["items"]
        self.control.may_run()
        self.control.check_size(len(items), sum(i["size"] for i in items))
        if os.path.lexists(J.journal_path(self.cfg.journals, batch_id)):
            raise NotApplicable("this batch was already applied")
        guard = Guard(self.cfg.guard)               # loaded now, not when the batch was planned
        blocked = [{"src": i["src"], "why": why} for i in items if (why := self._check_item(guard, kind, i))]
        if blocked:
            raise NotApplicable(f"{len(blocked)} item(s) cannot be applied", blocked)
        self.control.may_run()              # again: the checks above can take a while
        consume(batch["plan_hash"])

        with self.control.job(batch_id, len(items)) as beat:
            def before_each(n, src, dst):
                if check:
                    check()
                beat()
                why = self._check_item(guard, kind, items[n])
                if why:
                    raise NotApplicable(why[0])

            return J.apply(self.cfg.journals, batch_id, [(i["src"], i["dst"]) for i in items], kind=kind,
                           plan_hash=batch["plan_hash"], at=self.clock().isoformat(timespec="seconds"),
                           check=before_each, fault=fault)

    def undo(self, batch_id: str) -> dict:
        """One click: put an applied batch back. It only reverses an approved move."""
        self.control.may_run()
        # putting a file back is a move too: something may depend on where it is now
        guard, blocked = Guard(self.cfg.guard), []
        for item in self.load(batch_id)["items"]:
            now_at, back_to = item["dst"], item["src"]
            if not os.path.lexists(now_at):
                continue                     # the journal refuses and says so
            dec = guard.check("move", now_at, back_to)
            why = list(dec.reasons) if dec.verdict != ALLOW else []
            if self.is_open(now_at) is not False:
                why.append("the file is open, or that cannot be told")
            if why:
                blocked.append({"src": now_at, "why": why})
        if blocked:
            raise NotApplicable(f"{len(blocked)} item(s) cannot be put back", blocked)
        return J.undo(self.cfg.journals, batch_id)

    # ---- quarantine ------------------------------------------------------------------------------
    def quarantined(self) -> list[dict]:
        """What is being held, with days left. Read from the journals and the files themselves."""
        out = []
        if not os.path.isdir(self.cfg.journals):
            return out
        for name in sorted(os.listdir(self.cfg.journals)):
            if not name.endswith(".journal"):
                continue
            try:
                records = J.read(os.path.join(self.cfg.journals, name))
                header = records[0]
                if header["kind"] != "quarantine" or J.status(records) != J.APPLIED:
                    continue
                batch = self.load(header["batch_id"])
                since = datetime.fromisoformat(header["at"])
            except (J.JournalCorrupt, NotApplicable, OSError, KeyError, ValueError, TypeError):
                out.append({"batch_id": name[:-len(".journal")], "problem": "cannot be read"})
                continue
            for item in batch["items"]:
                if os.path.lexists(item["dst"]):      # restored files are no longer listed
                    left = since + timedelta(days=item["hold_days"]) - self.clock()
                    out.append({"batch_id": batch["batch_id"], "held": item["dst"], "origin": item["src"],
                                "size": item["size"], "days_left": max(0, left.days)})
        return out

    def plan_restore(self, held_paths: list[str]) -> dict:
        origins = {e["held"]: e["origin"] for e in self.quarantined() if "held" in e}
        unknown = [p for p in held_paths if p not in origins]
        if unknown:
            raise NotApplicable(f"not in quarantine: {unknown[0]}")
        return self.plan("restore", [{"src": p, "dst": origins[p], "reason": "restore"} for p in held_paths])
