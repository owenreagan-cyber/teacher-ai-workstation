"""The bridge between the file operation engine and the owner: plan, show, approve, undo.

Only the local owner reaches this (the HTTP layer checks). No model is offered any of it.

* A plan moves nothing. It is stored with its plan hash and a sealed approval packet.
* "Approve" must quote the plan hash the owner was shown. The approval is recorded and spent inside
  that one request, after every pre-check has passed, so none is ever left lying around.
* Which folders may be touched comes from <state>/files/config.json, which the owner edits by hand.
  Nothing here writes it. No file, or a file that cannot be read, means nothing may be touched.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from cos.config import state_dir
from cos.files import engine as E
from cos.files import journal as J
from cos.files import layout as L
from cos.files.guard import GuardConfig
from cos.files import propose as P
from cos.files import storage_view as S
from cos.files.limits import JobControl
from cos.files.schedule import Gate
from cos.guardian import proposals as G
from cos.guardian.cleaner import Cleaner
from cos.guardian.service import Guardian, SettingsError
from cos.guardian.volumes import list_volumes
from cos.files.config import load_config, load_personal_drive
from cos.files.index import IndexRefused, save_json
from cos.files.limits import Limits

from .approvals_storage import ApprovalRepository

APPROVAL_HOURS = 24
LIST_LIMIT = 50
ACTOR = "local_owner"
_BATCH_ID = re.compile(r"^[0-9]{14}-[0-9a-f]{8}$")


class BridgeError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra

    def body(self) -> dict:
        return {"ok": False, "error": self.message, "error_kind": self.code, **self.extra}


class FilesBridge:
    def __init__(self, db, state_base=None, *, guard: Optional[GuardConfig] = None,
                 limits: Optional[Limits] = None, is_open: Callable = E.open_files,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 gate: Callable[..., Gate] = Gate, volumes: Callable[[], list] = list_volumes):
        self.gate, self.volumes = gate, volumes
        self.state = os.path.realpath(state_base if state_base is not None else state_dir())
        self.files_dir = os.path.join(self.state, "files")
        self.approvals = ApprovalRepository(db, clock=clock)
        self.guard, self.limits = guard or GuardConfig(), limits or Limits()
        self.is_open, self.clock = is_open, clock

    def engine(self) -> tuple[E.Engine, str]:
        """Built per request, so a change to the config or protected list applies at once."""
        roots, held, problem = load_config(self.files_dir)
        guard = dataclasses.replace(
            self.guard,
            protected=tuple(self.guard.protected) + (self.state,),
            extra_protected_file=os.path.join(self.files_dir, "protected-paths.txt"),
        )
        cfg = E.EngineConfig(state_dir=self.state, roots=roots, quarantine_root=held, guard=guard,
                             personal_drive=load_personal_drive(self.files_dir),
                             limits=self.limits)
        return E.Engine(cfg, is_open=self.is_open, clock=self.clock), problem

    # ---- approval records ------------------------------------------------------------------------
    def _sidecar(self, batch_id: str) -> Path:
        return Path(self.files_dir) / "batches" / f"{batch_id}.approval"

    @staticmethod
    def _checked(result: dict) -> dict:
        """The approval store never raises; a refusal is a value. Turn it into an error."""
        if not result.get("ok"):
            error = result.get("error")
            code = error.get("error") if isinstance(error, dict) else result.get("reason")
            message = error.get("message") if isinstance(error, dict) else "the approval store is unavailable"
            raise BridgeError(409, code or "approval_unavailable", message or "approval refused")
        return result

    def _approval(self, batch_id: str) -> dict:
        try:
            approval_id = self._sidecar(batch_id).read_text(encoding="utf-8").strip()
        except OSError:
            raise BridgeError(409, "no_approval_request", "this batch has no approval request")
        record = self._checked(self.approvals.get_approval(approval_id))["approval"]
        if record["subject_type"] != "action" or record["subject_id"] != batch_id:
            raise BridgeError(409, "approval_mismatch", "the approval request belongs to another batch")
        return record

    # ---- reading ---------------------------------------------------------------------------------
    def _load(self, engine: E.Engine, batch_id: str) -> dict:
        if not _BATCH_ID.match(batch_id or ""):
            raise BridgeError(404, "not_found", "no such batch")
        if not os.path.isfile(os.path.join(engine.cfg.batches, batch_id + ".json")):
            raise BridgeError(404, "not_found", "no such batch")
        return engine.load(batch_id)

    def _view(self, engine: E.Engine, batch: dict) -> dict:
        batch_id = batch["batch_id"]
        journal = J.journal_path(engine.cfg.journals, batch_id)
        approval_id = ""
        if os.path.lexists(journal):
            status = J.status(J.read(journal))
        else:
            try:
                record = self._approval(batch_id)
                status, approval_id = record["effective_status"], record["approval_id"]
            except BridgeError:
                status = "NO_APPROVAL_REQUEST"
        return {**batch, "status": status, "approval_id": approval_id,
                "can_approve": status == "PENDING" and all(i["verdict"] == E.ALLOW for i in batch["items"])}

    def show(self, batch_id: str) -> dict:
        engine, _ = self.engine()
        return {"ok": True, "batch": self._view(engine, self._load(engine, batch_id))}

    def overview(self) -> dict:
        engine, problem = self.engine()
        batches, unreadable = [], []
        try:
            names = sorted(os.listdir(engine.cfg.batches), reverse=True)
        except OSError:
            names = []
        for name in [n for n in names if n.endswith(".json")][:LIST_LIMIT]:
            try:
                batches.append(self._view(engine, self._load(engine, name[:-len(".json")])))
            except (BridgeError, J.Refused, J.JournalCorrupt, OSError):
                unreadable.append(name)
        held = engine.quarantined() if engine.cfg.quarantine_root else []
        return {"ok": True, "batches": batches, "unreadable": unreadable, "quarantine": held,
                "control": engine.control.status(), "roots": list(engine.cfg.roots),
                "config_problem": problem}

    # ---- the Storage screen ----------------------------------------------------------------------
    def storage(self) -> dict:
        overview = self.overview()
        return {"ok": True, **S.summary(self.files_dir), "quarantine": overview["quarantine"],
                "pending": [{"batch_id": b["batch_id"], "kind": b["kind"], "files": len(b["items"])}
                            for b in overview["batches"] if b["status"] == "PENDING"],
                "unreadable": len(overview["unreadable"]), "control": overview["control"],
                "config_problem": overview["config_problem"]}

    def measure(self) -> dict:
        engine, _ = self.engine()
        engine.control.may_run()
        taken = S.measure(list(engine.cfg.roots), self.files_dir, beat=engine.control.may_run)
        return {**self.storage(), "problem": taken["problem"]}

    # ---- planning --------------------------------------------------------------------------------
    def _request_approval(self, batch: dict) -> None:
        expires = (self.clock() + timedelta(hours=APPROVAL_HOURS)).isoformat(timespec="seconds")
        record = self._checked(self.approvals.create_packet(
            kind="write_action", subject_type="action", subject_id=batch["batch_id"],
            created_by="files.plan", expires_at=expires, plan_hash=batch["plan_hash"],
            scope={"operation": batch["kind"], "items": len(batch["items"])},
        ))["approval"]
        fd = os.open(self._sidecar(batch["batch_id"]), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(record["approval_id"])

    def plan(self, kind: str, requests) -> dict:
        if kind not in E.KINDS:
            raise BridgeError(400, "usage", "unknown operation")
        if not (isinstance(requests, list) and requests):
            raise BridgeError(400, "usage", "items required")
        clean = []
        for req in requests:
            if not isinstance(req, dict):
                raise BridgeError(400, "usage", "each item must be an object")
            keys = {"quarantine": ("src",), "restore": ("src",), "make_folder": ("dst",)}.get(kind, ("src", "dst"))
            for key in keys:
                value = req.get(key)
                if not (isinstance(value, str) and os.path.isabs(value) and os.path.normpath(value) == value):
                    raise BridgeError(400, "usage", f"each item needs an absolute {key}")
            item = {k: req[k] for k in keys}
            item["reason"] = str(req.get("reason", ""))[:300]
            item["evidence"] = str(req.get("evidence", ""))[:600]
            item["school"] = req.get("school") is True
            clean.append(item)
        engine, _ = self.engine()
        if kind == "restore":
            batch = engine.plan_restore([r["src"] for r in clean])
        else:
            batch = engine.plan(kind, clean)
        self._request_approval(batch)
        return {"ok": True, "batch": self._view(engine, batch)}

    def propose(self) -> dict:
        """Look through the approved folders and ask for approval of what could be filed. One
        batch at most; nothing moves until it is approved."""
        engine, problem = self.engine()
        if not engine.cfg.roots:
            raise BridgeError(409, "no_folders", problem or "no folders are approved yet")
        engine.control.may_run()
        try:
            layout = L.load(self.files_dir)
            if layout is not None:
                return self._propose_layout(engine, layout)
        except L.LayoutError as exc:
            raise BridgeError(409, "not_applicable", str(exc))
        try:
            found = P.run(engine.cfg.roots, files_dir=self.files_dir, gate=self.gate(may_run=engine.control.may_run))
        except IndexRefused as exc:
            raise BridgeError(409, "not_applicable", str(exc))
        save_json(os.path.join(self.files_dir, "protected-review.json"), found["protected"])
        requests = found["requests"][:self.limits.max_items]
        counts = {"complete": found["complete"], "proposed": len(requests),
                  "left_for_later": len(found["requests"]) - len(requests), "held": len(found["held"]),
                  "protected": len(found["protected"])}
        if not requests:
            return {"ok": True, "batch": None, **counts}
        return {**self.plan("move", requests), **counts}

    def _propose_layout(self, engine: E.Engine, layout: dict) -> dict:
        """The next batch the owner's layout calls for. Nothing is added while another is waiting."""
        if any(b.get("status") == "PENDING" for b in self.overview().get("batches", [])):
            return {"ok": True, "batch": None, "waiting": True}
        kind, requests, counts = L.next_batch(engine, layout)
        counts = {**counts, "proposed": len(requests)}
        if not requests:
            return {"ok": True, "batch": None, **counts}
        return {**self.plan(kind, requests), **counts}

    def propose_cleanup(self, downloads: str, *, now: float, last_used: Callable = G.spotlight_last_used) -> dict:
        """The Guardian's proposals as one approval batch, inside the approved folders only. Nothing
        is added while another batch is waiting."""
        engine, problem = self.engine()
        roots = engine._roots()
        if not roots:
            raise BridgeError(409, "no_folders", problem or "no folders are approved yet")
        engine.control.may_run()
        if any(b.get("status") == "PENDING" for b in self.overview().get("batches", [])):
            return {"ok": True, "batch": None, "waiting": True}
        # judged on where the folder really is: neither a link nor ".." may lead outside
        inside = os.path.realpath(downloads) == downloads \
            and any(downloads == r or downloads.startswith(r + os.sep) for r in roots)
        found = G.downloads(downloads, now) if inside else []
        old, notes = G.old_files(roots, now, last_used=last_used, skip=(downloads,))
        found += old
        chosen = G.fit(found, self.limits.max_items, self.limits.max_bytes)
        counts = {**notes, "proposed": len(chosen), "left_for_later": len(found) - len(chosen)}
        if not chosen:
            return {"ok": True, "batch": None, **counts}
        return {**self.plan("quarantine", chosen), **counts}

    # ---- the Storage Guardian --------------------------------------------------------------------
    def guardian(self, audit: Optional[Callable] = None) -> Guardian:
        control = JobControl(self.state, self.limits)

        def propose() -> dict:
            try:
                return self.propose_cleanup(os.path.expanduser("~/Downloads"), now=self.clock().timestamp())
            except BridgeError as exc:
                if exc.code != "no_folders":      # anything else is a failure worth logging
                    raise
                return {}

        def waiting() -> int:
            return sum(1 for b in self.overview().get("batches", []) if b.get("status") == "PENDING")

        return Guardian(self.state, volumes=self.volumes, may_run=control.may_run, propose=propose, waiting_batches=waiting,
                        cleaner=Cleaner(self.state, may_run=control.may_run, audit=audit))

    def guardian_status(self) -> dict:
        return {"ok": True, **self.guardian().status()}

    def guardian_settings(self, patch) -> dict:
        if not isinstance(patch, dict) or not patch:
            raise BridgeError(400, "usage", "settings required")
        try:
            self.guardian().change(patch)
        except SettingsError as exc:
            raise BridgeError(400, "usage", str(exc))
        return self.guardian_status()

    # ---- the owner's decisions -------------------------------------------------------------------
    def _decidable(self, engine: E.Engine, batch_id: str, plan_hash) -> tuple[dict, dict]:
        batch = self._load(engine, batch_id)
        if plan_hash != batch["plan_hash"]:
            raise BridgeError(409, "plan_changed", "what was shown is not what is stored; reload the batch")
        record = self._approval(batch_id)
        if record["plan_hash"] != batch["plan_hash"]:
            raise BridgeError(409, "approval_mismatch", "the approval request does not match this plan")
        if record["effective_status"] != "PENDING":
            raise BridgeError(409, "not_pending", f"this batch is {record['effective_status'].lower()}")
        return batch, record

    def approve(self, batch_id: str, plan_hash) -> dict:
        engine, _ = self.engine()
        batch, record = self._decidable(engine, batch_id, plan_hash)
        approval_id = record["approval_id"]

        def consume(applying_hash: str) -> None:
            if applying_hash != plan_hash:
                raise BridgeError(409, "plan_changed", "the batch changed while it was being approved")
            self._checked(self.approvals.record_event(approval_id, "approved", ACTOR, actor_kind="local_owner"))
            try:
                self._checked(self.approvals.consume(
                    approval_id, "action", batch_id, ACTOR, expected_hash=record["canonical_hash"]))
            except BridgeError:      # never leave a live "approved" record that nothing used
                self.approvals.record_event(approval_id, "revoked", ACTOR, actor_kind="local_owner")
                raise

        result = engine.apply(batch_id, consume)
        return {"ok": True, "result": result, "batch": self._view(engine, batch)}

    def reject(self, batch_id: str, plan_hash) -> dict:
        engine, _ = self.engine()
        batch, record = self._decidable(engine, batch_id, plan_hash)
        self._checked(self.approvals.record_event(
            record["approval_id"], "rejected", ACTOR, actor_kind="local_owner"))
        return {"ok": True, "batch": self._view(engine, batch)}

    def edit(self, batch_id: str, plan_hash, items) -> dict:
        """Keep some of the items, optionally with new destinations. Makes a new batch to approve."""
        engine, _ = self.engine()
        batch, _record = self._decidable(engine, batch_id, plan_hash)
        if not (isinstance(items, list) and items and all(isinstance(i, dict) for i in items)):
            raise BridgeError(400, "usage", "keep at least one item")
        original = {i["src"]: i for i in batch["items"]}
        requests = []
        for wanted in items:
            old = original.pop(wanted.get("src"), None) if isinstance(wanted.get("src"), str) else None
            if old is None:
                raise BridgeError(400, "usage", "an edit can only keep files that were in the batch, once each")
            dst = old["dst"] if batch["kind"] in ("quarantine", "restore", "make_folder") else wanted.get("dst", old["dst"])
            requests.append({"src": old["src"], "dst": dst, "reason": old["reason"],
                             "evidence": old["evidence"], "school": old["hold_days"] == E.SCHOOL_HOLD_DAYS})
        new = self.plan(batch["kind"], requests)
        try:
            self.reject(batch_id, plan_hash)
        except BridgeError:          # decided meanwhile: the replacement must not be left waiting
            self.reject(new["batch"]["batch_id"], new["batch"]["plan_hash"])
            raise
        return new

    def undo(self, batch_id: str) -> dict:
        engine, _ = self.engine()
        batch = self._load(engine, batch_id)
        if not os.path.lexists(J.journal_path(engine.cfg.journals, batch_id)):
            raise BridgeError(409, "not_applied", "nothing to undo")
        result = engine.undo(batch_id)
        return {"ok": True, "result": result, "batch": self._view(engine, batch)}

    def pause(self, paused: bool) -> dict:
        engine, _ = self.engine()
        engine.control.pause() if paused else engine.control.unpause()
        return {"ok": True, "control": engine.control.status()}
