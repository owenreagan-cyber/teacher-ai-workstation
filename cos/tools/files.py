"""Fixed file commands: files.index, files.classify, files.plan, backup.status, cache.clean.

All are read-only and take no path: the folders come from the owner's hand-written config. They
are run with `cos files ...` and are not in the model's tool registry. None of them moves or deletes anything, and
cache.clean only says which command the owning tool offers.
"""
from __future__ import annotations

import json
import os
import shutil

from cos.config import state_dir
from cos.files import classifier, layout, model_pass, propose
from cos.files.config import load_config, load_personal_drive
from cos.files.engine import Engine, EngineConfig
from cos.files.guard import Guard, GuardConfig
from cos.files.index import IndexRefused, build_index, save_json
from cos.files.journal import Refused
from cos.files.limits import JobControl
from cos.files.reader.limits import Limits
from cos.files.schedule import Gate
from cos.model import ModelClient
from cos.registry import Tool

LIST_CAP = 50
LIMITS = Limits(max_scan_seconds=90)
CLEANUPS = (("uv", "uv cache clean", "downloaded Python packages"),
            ("ollama", "ollama rm MODEL", "a local model you name"),
            ("xcrun", "xcrun simctl delete unavailable", "simulators for removed Xcode versions"),
            ("brew", "brew cleanup", "old Homebrew downloads and versions"))


def _roots() -> tuple:
    roots, _held, problem = load_config(os.path.join(state_dir(), "files"))
    if not roots:
        raise IndexRefused(problem or "no folder is approved")
    return roots


def _refused(exc: Exception) -> dict:
    return {"ok": False, "error": str(exc)}


def index_tool(ctx, args: dict) -> dict:
    try:
        index = build_index(list(_roots()), limits=LIMITS, beat=JobControl(str(state_dir())).may_run)
    except (ValueError, RuntimeError, Refused) as exc:
        return _refused(exc)
    return {"ok": True, "complete": index["complete"], "limits_reached": index["limits_reached"],
            "files": len(index["files"]), "bytes": sum(f["size"] for f in index["files"]),
            "hashed": index["hashed"], "reused": index["reused"], "skipped": index["skipped"],
            "protected": len(index["protected"])}


def _gate() -> Gate:
    return Gate(may_run=JobControl(str(state_dir())).may_run)


def _second_look(gate: Gate):
    client = ModelClient("http://127.0.0.1:11434", model_pass.MODEL, fallback_model=None, timeout_s=60,
                         keep_alive="5m")
    files_dir = os.path.join(state_dir(), "files")
    return lambda records: model_pass.suggest(records, client, gate, files_dir, loaded=client.loaded_models)


def _run(*, model: bool = False) -> dict:
    gate = _gate()
    result = propose.run(_roots(), limits=LIMITS, gate=gate, second_look=_second_look(gate) if model else None)
    save_json(os.path.join(state_dir(), "files", "protected-review.json"), result["protected"])
    return result


def classify_tool(ctx, args: dict) -> dict:
    try:
        result = _run(model=True)
    except (ValueError, RuntimeError, Refused) as exc:
        return _refused(exc)
    counts: dict = {}
    for rec in result["records"]:
        counts[rec["state"]] = counts.get(rec["state"], 0) + 1
    shown = [{k: r.get(k) for k in ("rel", "state", "folder", "proposed_name", "reason", "suggestion")}
             for r in result["records"] if r["state"] not in (classifier.PROTECTED, classifier.WITHHELD)]
    return {"ok": True, "complete": result["complete"], "counts": counts, "files": shown[:LIST_CAP],
            "truncated": len(shown) > LIST_CAP, "protected": len(result["protected"]), "note": result["note"]}


def plan_tool(ctx, args: dict) -> dict:
    """What a batch would hold, with the guard's verdict on each item. Writes no batch."""
    try:
        roots, held, _ = load_config(os.path.join(state_dir(), "files"))
        engine = Engine(EngineConfig(state_dir=str(state_dir()), roots=roots, quarantine_root=held,
                                     personal_drive=load_personal_drive(os.path.join(state_dir(), "files")),
                                     guard=_guard_config()))
        wanted = layout.load(os.path.join(state_dir(), "files"))
        if wanted is not None:
            kind, requests, counts = layout.next_batch(engine, wanted)
            return {"ok": True, "kind": kind, "items": requests, "proposed": len(requests), **counts,
                    "note": "nothing was changed; a move needs your approval in the app"}
        result = _run()
        guard = Guard(engine.cfg.guard)
        items = []
        for req in result["requests"][:LIST_CAP]:
            verdict, why = engine.preview(guard, "move", req["src"], req["dst"])
            items.append({**req, "verdict": verdict, "guard": why})
    except (ValueError, RuntimeError, Refused, layout.LayoutError) as exc:
        return _refused(exc)
    return {"ok": True, "complete": result["complete"], "items": items, "proposed": len(result["requests"]),
            "held": len(result["held"]), "note": "nothing was changed; a move needs your approval in the app"}


def _guard_config() -> GuardConfig:
    base = str(state_dir())
    cfg = GuardConfig()
    return GuardConfig(protected=tuple(cfg.protected) + (base,),
                       extra_protected_file=os.path.join(base, "files", "protected-paths.txt"))


def backup_status(ctx, args: dict, status_dir: str | None = None) -> dict:
    """What the backup scripts last recorded. Paths, logs and free-text reasons are not returned."""
    folder = status_dir or os.path.expanduser("~/.local/share/restic-nas/status")
    repos = []
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json") and n != "retry.json")[:20]
    except OSError:
        return {"ok": False, "error": "could not verify: no backup status is readable"}
    for name in names:
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                data = json.loads(f.read(20_000))
            missing = data.get("missing_sources") or []
            repos.append({"repo": name[:-5], "result": str(data.get("result", "unknown"))[:40],
                          "attempt_at": str(data.get("attempt_at") or data.get("time") or "")[:32],
                          "last_success_at": str(data.get("last_success_at") or "")[:32],
                          "verification": str(data.get("verification", ""))[:32],
                          "missing_sources": len(missing)})
        except (OSError, ValueError, AttributeError, TypeError):
            repos.append({"repo": name[:-5], "result": "unreadable"})
    if not repos:
        return {"ok": False, "error": "could not verify: no backup status is readable"}
    return {"ok": True, "repos": repos,
            "note": "as recorded by the backup scripts; a restore was not tested here"}


def cache_clean(ctx, args: dict) -> dict:
    """Propose only: names the owning tool's own cleanup command. Nothing is run."""
    path = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:" + os.path.expanduser("~/.local/bin")
    return {"ok": True, "ran": False,
            "proposals": [{"tool": tool, "command": command, "frees": what}
                          for tool, command, what in CLEANUPS if shutil.which(tool, path=path)],
            "note": "nothing was run; run a command yourself if you want it"}


def tools(ctx):
    none = {"type": "object", "properties": {}, "additionalProperties": False}
    spec = (("files.index", "Count the files in the approved folders.", index_tool, "P0"),
            ("files.classify", "Say what the files in the approved folders look like.", classify_tool, "P0"),
            ("files.plan", "Show the moves that could be proposed, with the guard's verdicts.", plan_tool, "P0"),
            ("backup.status", "Show what the backup scripts last recorded.", backup_status, "P1"),
            ("cache.clean", "List cache cleanup commands. Runs nothing.", cache_clean, "P1"))
    return [Tool(name=name, description=description, parameters=none, side_effect="none", data_class=data_class,
                 timeout_s=120, func=(lambda args, func=func: func(ctx, args)), fast_path_only=True)
            for name, description, func, data_class in spec]
