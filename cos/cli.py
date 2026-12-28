"""cos: the Chief of Staff command line (M1, read-only, local models only).

  cos ask [--session ID] [--json] "question"
                                one-shot answer; --session adds prior turns of that
                                session as history and appends the new turn
  cos history --session ID [--json]   turns of a session (read-only)
  cos status [--json]           kill switch, models, Ollama, audit, auto search (read-only,
                                no model call)
  cos auto-search on|off|status [--json]
                                automatic web search for questions that need it (config.json
                                auto_search; the desktop tray toggle runs this)
  cos config get [--json] / cos config set KEY JSON [--json]
                                settings in config.json (the Settings screen uses these);
                                set takes places, auto_search, model, model_keep_alive
  cos warm [--json]             load the configured model and keep it loaded (keep_alive)
  cos chat                      multi-turn; history saved in the state directory
  cos brief [--json]            deterministic daily brief (no model); --json adds the
                                home card's structured fields ("card")
  cos home [--json] [--cached] [--only a,b]
                                Today page snapshot: weather, calendar, reminders, mac,
                                needs, builds, agents, each with its own freshness;
                                --cached reads the cache only (no model, ever)
  cos needs [--json]            decisions, suggestions, and notes from the providers in
                                cos/needs.py (config, needs.json, Canvas planner, harness)
  cos stop [reason] / resume    kill switch
  cos tools                     registered tools and their modes
  cos audit verify              check the audit hash chain
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from cos import VERSION, egress, fixture, home, needs
from cos.agent import Agent, Stopped, build_system_prompt
from cos.audit import AuditLog, verify
from cos.brief import format_brief, gather, home_card
from cos.config import (DEFAULTS, SETTABLE, CloudModelError, Config, ConfigError, config_values,
                        ensure_private_subdir, load_config, open_private, write_config_value)
from cos.executor import run_tool
from cos.fastpath import FastPath
from cos.memory import load_identity, load_memory, load_personality
from cos.model import CloudModelRefused, ModelClient, ModelError, ModelRefused
from cos.policy import KillSwitch, PolicyGate
from cos.registry import Registry
from cos.respond import Responder
from cos.sessions import (SessionIdError, SessionReadError, TurnError, append_turn, check_session_id,
                          history_messages, read_session, read_turns)
from cos.tools import ToolContext, build_registry

EXIT_OK, EXIT_INTERNAL, EXIT_USAGE, EXIT_STOPPED, EXIT_MODEL = 0, 1, 2, 3, 4
CHAT_CONTEXT_MESSAGES = 12
STATUS_TIMEOUT_S = 2


@dataclass
class Runtime:
    config: Config
    audit: AuditLog
    kill_switch: KillSwitch
    model: ModelClient
    registry: Registry
    gate: PolicyGate
    ctx: ToolContext


def build_runtime() -> Runtime:
    cfg = load_config()
    audit = AuditLog(cfg.audit_path, extra={"fixture": True} if cfg.fixture_dir else None)
    kill_switch = KillSwitch(cfg.state_dir)
    model = ModelClient(cfg.ollama_url, cfg.model, cfg.fallback_model, cfg.model_timeout_s, audit=audit,
                        think=cfg.model_think, num_ctx=cfg.model_num_ctx,
                        keep_alive=cfg.model_keep_alive)
    if cfg.fixture_dir:
        ctx = fixture.fixture_context(cfg, audit=audit)
        registry = fixture.build_fixture_registry(ctx)
    else:
        ctx = ToolContext(config=cfg, audit=audit, loaded_models=model.loaded_models)
        registry = build_registry(ctx)
    gate = PolicyGate(registry, kill_switch, audit=audit)
    return Runtime(cfg, audit, kill_switch, model, registry, gate, ctx)


def make_fastpath(rt: Runtime, include_memory: bool = True) -> FastPath:
    def summarize(question, result, timing):  # the agent (and its memory files) only when searching
        return make_agent(rt, include_memory).answer_from_search(question, result, timing)
    return FastPath(rt.registry, rt.gate, rt.ctx.clock, audit=rt.audit, summarize=summarize)


def loaded_models(rt: Runtime) -> list[str] | None:
    """Models loaded right now (ollama ps, via mac.status through the gate), or None if unknown."""
    decision = rt.gate.decide("mac.status", {}, subject="guard")
    tool = rt.registry.get("mac.status")
    if not decision.allowed or tool is None:
        return None
    loaded = run_tool(tool, {}, decision, audit=rt.audit).get("ollama_loaded")
    return [str(m) for m in loaded] if isinstance(loaded, list) else None


def make_agent(rt: Runtime, include_memory: bool = True) -> Agent:
    memory = load_memory(rt.config.repo_root)[0] if include_memory else ""
    prompt = build_system_prompt(load_identity(), memory, load_personality())
    return Agent(rt.model, rt.registry, rt.gate, prompt, audit=rt.audit,
                 loaded_models=lambda: loaded_models(rt))


def make_responder(rt: Runtime) -> Responder:
    return Responder(rt, make_fastpath, make_agent)


def make_public_responder(rt: Runtime) -> Responder:
    """For a caller who may ask but may not see Owen's private data: only the public tools, and none
    of the assistant's memory files in the prompt."""
    return Responder(rt, lambda r: make_fastpath(r, include_memory=False),
                     lambda r: make_agent(r, include_memory=False))


def _emit_error(as_json: bool, message: str, kind: str) -> None:
    """kind is one of: usage, stopped, model_unavailable, internal."""
    if as_json:
        print(json.dumps({"ok": False, "error": message, "error_kind": kind}))
    else:
        print(f"cos: {message}", file=sys.stderr)


def _now_stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def cmd_ask(rt: Runtime, args) -> int:
    from cos.service import run_ask

    question = " ".join(args.question).strip()
    session_id = args.session
    code, body = run_ask(rt, question=question, session_id=session_id)
    if not body.get("ok"):
        _emit_error(args.json, body.get("error", "ask failed"), body.get("error_kind", "internal"))
        return code
    if args.json:
        print(json.dumps(body))
        return EXIT_OK
    print(body.get("text") or body.get("answer", ""))
    if body.get("session_warning"):
        print(f"cos: {body['session_warning']}", file=sys.stderr)
    return EXIT_OK


def cmd_chat(rt: Runtime, args) -> int:
    responder = make_responder(rt)
    previous: dict | None = None
    hist_dir = ensure_private_subdir("history", rt.config.state_dir)
    hist_path = hist_dir / f"chat-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    history: list[dict] = []
    print("Chief of Staff chat (local model). Type /exit or Ctrl-D to quit.")
    with open_private(hist_path, "a") as log:
        while True:
            try:
                line = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if line in ("/exit", "/quit"):
                break
            if not line:
                continue
            try:
                result = responder.answer(line, previous=previous, history=history[-CHAT_CONTEXT_MESSAGES:],
                                          mode="chat")
            except Stopped:
                print("Stopped by kill switch; run cos resume.")
                return EXIT_STOPPED
            except ModelError as e:
                print(f"Local model unavailable: {e}")
                continue
            except CloudModelRefused as e:
                print(f"Refused: {e}")
                return EXIT_INTERNAL
            print(f"chief> {result.text()}\n")
            previous = {"question": line, "intent": result.intent, "search_query": result.search_query}
            stamp = datetime.now().astimezone().isoformat(timespec="seconds")
            for role, content in (("user", line), ("assistant", result.answer)):
                history.append({"role": role, "content": content})
                log.write(json.dumps({"ts": stamp, "role": role, "content": content,
                                      **({"tools_used": result.tools_used} if role == "assistant" else {})}) + "\n")
            log.flush()
    print(f"History saved: {hist_path}")
    return EXIT_OK


def cmd_brief(rt: Runtime, args) -> int:
    if rt.kill_switch.is_set():
        _emit_error(args.json, f"stopped by kill switch ({rt.kill_switch.reason()}); run cos resume",
                    "stopped")
        return EXIT_STOPPED
    started = time.monotonic()
    timing = {"tool_ms": 0}
    rt.audit("request", mode="brief")
    results = gather(rt.registry, rt.gate, audit=rt.audit, timing=timing)
    total_ms = int((time.monotonic() - started) * 1000)
    if rt.kill_switch.is_set():
        # Set while the brief was being gathered: show nothing from it.
        rt.audit("request_stopped", mode="brief", reason="kill_switch", model_ms=0,
                 tool_ms=timing["tool_ms"], total_ms=total_ms)
        _emit_error(args.json, f"stopped by kill switch ({rt.kill_switch.reason()}); run cos resume",
                    "stopped")
        return EXIT_STOPPED
    lines = format_brief(results)
    rt.audit("answer", mode="brief", model_ms=0, tool_ms=timing["tool_ms"],
             total_ms=total_ms, lines=len(lines))
    if args.json:
        print(json.dumps({"ok": True, "lines": lines, "card": home_card(results, rt.ctx.clock())}))
    else:
        print("\n".join(lines))
    return EXIT_OK


def cmd_home(rt: Runtime, args) -> int:
    """The Today page snapshot (cos/home.py). Polled by the window, so it is quiet: no gate
    decision records, and the loaded-model check is not audited (like cos status)."""
    only = None
    if args.only:
        only = {s.strip() for s in args.only.split(",") if s.strip()}
        unknown = only - set(home.SECTIONS)
        if unknown:
            _emit_error(args.json, f"unknown home sections: {', '.join(sorted(unknown))}", "usage")
            return EXIT_USAGE
    quiet = Runtime(rt.config, rt.audit, rt.kill_switch, rt.model, rt.registry,
                    PolicyGate(rt.registry, rt.kill_switch, audit=None), rt.ctx)
    if not rt.config.fixture_dir:
        client = ModelClient(rt.config.ollama_url, rt.config.model, rt.config.fallback_model)
        rt.ctx.loaded_models = lambda: client.loaded_models(timeout_s=STATUS_TIMEOUT_S)
    if not rt.config.mail_enabled:
        # Whatever switched mail off (Settings, cos config set, or a hand edit), old headers never show.
        with contextlib.suppress(OSError):
            home.drop_cached(rt.config.state_dir, "mail")
    snap = home.snapshot(rt.config.state_dir, home.default_sources(quiet), rt.ctx.clock(),
                         place=home.home_place(rt.config), cached_only=args.cached, only=only,
                         stopped=rt.kill_switch.is_set(), audit=rt.audit)
    if not rt.config.mail_enabled:
        # Even if the cache could not be cleaned, mail that is switched off shows as off, never old headers.
        now = rt.ctx.clock()
        snap["mail"] = {"status": "current", "generated_at": home._iso(now), "interval_s": home.INTERVALS["mail"],
                        "reason": None, "data": {"enabled": False}}
    if args.json:
        print(json.dumps(snap))
        return EXIT_OK
    print(f"{snap['greeting']} · {snap['date']}" + (f" · {snap['place']}" if snap["place"] else ""))
    for name in home.SECTIONS:
        s = snap[name]
        print(f"  {name:<10} {s['status']}" + (f" ({s['reason']})" if s["reason"] else ""))
    return EXIT_OK


def cmd_needs(rt: Runtime, args) -> int:
    """What needs Owen, from the providers in cos/needs.py (never the model). Read-only."""
    if rt.kill_switch.is_set():
        _emit_error(args.json, f"stopped by kill switch ({rt.kill_switch.reason()}); run cos resume",
                    "stopped")
        return EXIT_STOPPED
    now = rt.ctx.clock()
    got = needs.gather(rt.config, rt.ctx, now)
    if args.json:
        print(json.dumps({"ok": True, "generated_at": now.isoformat(timespec="seconds"), **got}))
        return EXIT_OK
    if not got["items"]:
        print("Nothing needs your decision.")
    for it in got["items"]:
        print(f"[{it['kind']}] {it['title']} — {it['reason']} ({it['source']})")
    return EXIT_OK


def cmd_stop(rt: Runtime, args) -> int:
    reason = " ".join(args.reason)
    rt.kill_switch.stop(reason)
    rt.audit("kill_switch", action="stop", reason=reason)
    print("Kill switch set. Every model and tool call is denied until: cos resume")
    return EXIT_OK


def cmd_resume(rt: Runtime, args) -> int:
    cleared = rt.kill_switch.resume()
    rt.audit("kill_switch", action="resume", was_set=cleared)
    print("Kill switch cleared." if cleared else "Kill switch was not set.")
    return EXIT_OK


def cmd_files(rt, args) -> int:
    from cos.tools import files
    if rt.kill_switch.is_set():
        _emit_error(True, f"stopped by kill switch ({rt.kill_switch.reason()}); run cos resume", "stopped")
        return EXIT_STOPPED
    if args.action == "map":
        return _files_map(rt, args)
    if args.place or args.account:
        _emit_error(True, "a place and --account belong to 'files map' only", "usage")
        return EXIT_USAGE
    rt.audit("request", mode="files", action=args.action)      # never file names
    name = {"index": "files.index", "classify": "files.classify", "plan": "files.plan",
            "backup": "backup.status", "cache": "cache.clean"}[args.action]
    out = next(t for t in files.tools(None) if t.name == name).func({})
    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


def _files_map(rt, args) -> int:
    """Read-only map of one place. Prints counts and sizes; names go only to ~/ChiefReports."""
    from cos.files import mapping
    from cos.files.limits import Halted, JobControl
    place = args.place if args.place in mapping.PLACES else "unknown"
    rt.audit("request", mode="files", action="map", place=place)
    control = JobControl(str(rt.config.state_dir))
    try:
        out = mapping.run(place, home=os.path.expanduser("~"), beat=control.may_run, account=args.account)
    except (mapping.MapError, Halted) as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001 - a traceback could print file names
        out = {"ok": False, "error": f"the map failed ({type(e).__name__}); nothing was changed"}
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


def cmd_guardian(rt: Runtime, args) -> int:
    """What a cache cleanup would touch. Runs no cleanup."""
    from cos.files.limits import Halted, JobControl
    from cos.guardian.cleaner import Cleaner
    control = JobControl(str(rt.config.state_dir))
    rt.audit("request", mode="guardian", action=args.action)
    try:
        control.may_run()
        print(json.dumps({"ok": True, "caches": Cleaner(str(rt.config.state_dir), may_run=control.may_run).dry_run()},
                         indent=2))
    except Halted as e:
        _emit_error(True, str(e), "stopped")
        return EXIT_STOPPED
    return 0


def cmd_tools(rt: Runtime, args) -> int:
    for t in rt.registry.all():
        print(f"{t.name:<20} side_effect={t.side_effect:<5} data_class={t.data_class} "
              f"timeout={t.timeout_s:g}s  {t.description}")
    for name, reason in sorted(rt.registry.disabled.items()):
        print(f"{name:<20} DISABLED  {reason}")
    state = "STOPPED (kill switch set)" if rt.kill_switch.is_set() else "active"
    print(f"\n{len(rt.registry.all())} tools · mode: read-only · model: {rt.config.model} "
          f"(fallback {rt.config.fallback_model}) at {rt.model.base_url} · {state}"
          + (" · FIXTURE MODE (synthetic data)" if rt.config.fixture_dir else ""))
    return EXIT_OK


def cmd_history(cfg: Config, args) -> int:
    """Read-only: no audit record, nothing created.

    --json prints the array of valid turns on stdout (unchanged shape) and one JSON
    note on stderr, {"skipped_lines": N}, counting lines that were not valid turns.
    A session path that is a directory, a symlink, or unreadable gets the same refusal
    as ask (error_kind "internal", exit 1), never a traceback."""
    try:
        turns, skipped = read_session(cfg.state_dir, args.session)
    except SessionReadError as e:
        _emit_error(args.json, str(e), "internal")
        return EXIT_INTERNAL
    if args.json:
        print(json.dumps(turns))
        print(json.dumps({"skipped_lines": skipped}), file=sys.stderr)
        return EXIT_OK
    if skipped:
        print(f"cos: skipped {skipped} invalid line(s) in session {args.session}", file=sys.stderr)
    for t in turns:
        print(f"[{t['ts']}] you> {t['question']}\nchief> {t['answer']}\n")
    return EXIT_OK


def status_report(cfg: Config, http=None) -> dict:
    """Read-only health snapshot. No model call and no audit write (surfaces poll this)."""
    http = http or egress.request
    kill_switch = KillSwitch(cfg.state_dir)
    stopped = kill_switch.is_set()
    try:
        client = ModelClient(cfg.ollama_url, cfg.model, cfg.fallback_model, http=http)
        loaded, reachable = client.loaded_models(timeout_s=STATUS_TIMEOUT_S), True
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        loaded, reachable = [], False
    audit_status = verify(cfg.audit_path).status
    extra = {"fixture": True} if cfg.fixture_dir else {}  # key present only in fixture mode
    return {
        "ok": True,
        "kill_switch": stopped,
        "kill_switch_reason": kill_switch.reason() if stopped else None,
        "model": cfg.model,
        "fallback_model": cfg.fallback_model,
        "ollama_reachable": reachable,
        "loaded_models": loaded,
        "audit": {"ok": "ok", "uninitialized": "empty", "fail": "fail"}[audit_status],
        "version": VERSION,
        "auto_search": cfg.auto_search,
        **extra,
    }


def cmd_status(cfg: Config, args) -> int:
    report = status_report(cfg)
    if args.json:
        print(json.dumps(report))
        return EXIT_OK
    state = f"STOPPED ({report['kill_switch_reason']})" if report["kill_switch"] else "active"
    ollama = "reachable" if report["ollama_reachable"] else "unreachable"
    loaded = ", ".join(report["loaded_models"]) or "none"
    print(f"cos {report['version']} · {state} · model {report['model']} "
          f"(fallback {report['fallback_model']}) · Ollama {ollama}, loaded: {loaded} "
          f"· audit {report['audit']}"
          + (" · FIXTURE MODE (synthetic data)" if report.get("fixture") else ""))
    return EXIT_OK


def cmd_auto_search(cfg: Config, args) -> int:
    """Turn automatic web search on or off (config.json auto_search), or report it. Audited."""
    if args.action != "status":
        enabled = args.action == "on"
        try:
            write_config_value("auto_search", enabled, cfg.state_dir)
        except ConfigError as e:
            _emit_error(args.json, str(e), "usage")
            return EXIT_USAGE
        AuditLog(cfg.audit_path, extra={"fixture": True} if cfg.fixture_dir else None)(
            "config_change", key="auto_search", value=enabled)
        cfg = load_config(cfg.state_dir)
    if args.json:
        print(json.dumps({"ok": True, "auto_search": cfg.auto_search}))
    else:
        print(f"Auto web search: {'on' if cfg.auto_search else 'off'}")
    return EXIT_OK


def cmd_sites(cfg: Config, args) -> int:
    """List, approve or revoke the websites Master Chief may read (web.fetch). Audited."""
    from cos.approved_sites import ApprovedSites, SitesError
    sites = ApprovedSites(cfg.state_dir)
    audit = AuditLog(cfg.audit_path, extra={"fixture": True} if cfg.fixture_dir else None)
    try:
        if args.action == "list":
            rows = sites.list()
            if args.json:
                print(json.dumps({"ok": True, "sites": rows}))
            elif rows:
                for r in rows:
                    print(f"{r['host']}  (approved {r['approved_at'][:10]})" + (f"  {r['note']}" if r["note"] else ""))
            else:
                print("No sites approved yet. Master Chief reads web pages only on sites you approve: "
                      "cos sites approve <site>")
            return EXIT_OK
        if not args.site:
            _emit_error(args.json, f"cos sites {args.action} needs a site name, such as espn.com", "usage")
            return EXIT_USAGE
        if args.action == "approve":
            host, changed = sites.approve(args.site, args.note or "")
        else:
            host, changed = sites.revoke(args.site)
    except SitesError as e:
        _emit_error(args.json, str(e), "usage")
        return EXIT_USAGE
    if changed:
        audit("sites_change", action=args.action, host=host)
    if args.json:
        print(json.dumps({"ok": True, "action": args.action, "host": host, "changed": changed}))
    elif args.action == "approve":
        print(f"{host} is approved: Master Chief can read pages on {host} (and only that exact name)."
              if changed else f"{host} was already approved.")
    else:
        print(f"{host} is no longer approved." if changed else f"{host} was not on the list.")
    return EXIT_OK


def _config_report(cfg: Config) -> dict:
    from cos.capabilities import home_relative
    return {"ok": True, "path": home_relative(cfg.state_dir / "config.json"), "values": config_values(cfg),
            "settable": list(SETTABLE)}


def cmd_config(cfg: Config, args) -> int:
    """cos config get / set: what the Settings screen reads and writes. set validates the whole
    result against the config schema, refuses unknown and non-settable keys, writes config.json
    atomically (0600), and records the change in the audit log."""
    if args.action == "set":
        if args.key is None or args.value is None:
            _emit_error(args.json, "config set needs a key and a JSON value", "usage")
            return EXIT_USAGE
        if args.key not in DEFAULTS:
            _emit_error(args.json, f"unknown config key {args.key!r}", "usage")
            return EXIT_USAGE
        if args.key not in SETTABLE:
            _emit_error(args.json, f"{args.key} can't be changed here; edit config.json", "usage")
            return EXIT_USAGE
        try:
            value = json.loads(args.value)
        except json.JSONDecodeError:
            _emit_error(args.json, f"{args.key}: the value must be JSON (for example true, \"2h\", or an object)", "usage")
            return EXIT_USAGE
        try:
            write_config_value(args.key, value, cfg.state_dir)
        except ConfigError as e:
            _emit_error(args.json, str(e), "usage")
            return EXIT_USAGE
        # Places are logged by key only: coordinates stay in config.json.
        logged = sorted(value) if args.key == "places" and isinstance(value, dict) else value
        AuditLog(cfg.audit_path, extra={"fixture": True} if cfg.fixture_dir else None)(
            "config_change", key=args.key, value=logged, source="cos config set")
        if args.key == "mail_enabled" and value is False:
            with contextlib.suppress(OSError):  # a cache problem must not fail a saved setting
                home.drop_cached(cfg.state_dir, "mail")  # switching mail off also forgets the cached headers
        cfg = load_config(cfg.state_dir)
    report = _config_report(cfg)
    if args.json:
        print(json.dumps(report))
    else:
        print(f"Settings ({report['path']}):")
        for key, value in report["values"].items():
            print(f"  {key}: {json.dumps(value)}")
    return EXIT_OK


def cmd_warm(rt: Runtime, args) -> int:
    """Load the configured model with the configured keep_alive (one empty-prompt request,
    one model_warm audit record). Refused while the kill switch is set."""
    if rt.kill_switch.is_set():
        _emit_error(args.json, f"stopped by kill switch ({rt.kill_switch.reason()}); run cos resume",
                    "stopped")
        return EXIT_STOPPED
    try:
        result = rt.model.warm()
    except ModelError as e:
        _emit_error(args.json, f"local model unavailable: {e}", "model_unavailable")
        return EXIT_MODEL
    except CloudModelRefused as e:
        _emit_error(args.json, str(e), "internal")
        return EXIT_INTERNAL
    report = {"ok": True, "model": rt.config.model, "loaded": result["loaded"],
              "keep_alive": rt.model.keep_alive, "load_ms": result["load_ms"]}
    if args.json:
        print(json.dumps(report))
    else:
        state = "loaded" if report["loaded"] else "not loaded"
        print(f"{report['model']}: {state} (keep_alive {report['keep_alive']}, {report['load_ms']} ms)")
    return EXIT_OK


def cmd_audit(rt: Runtime, args) -> int:
    result = verify(rt.config.audit_path)
    label = {"ok": "OK", "uninitialized": "EMPTY", "fail": "FAIL"}[result.status]
    print(f"{label}: {result.message} — {rt.config.audit_path}")
    return EXIT_OK if result.ok else 1


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cos", description="Chief of Staff (M1: local, read-only)")
    p.add_argument("--version", action="version", version=f"cos {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)
    ask = sub.add_parser("ask", help="one-shot question")
    ask.add_argument("--json", action="store_true", help="machine output for Raycast")
    ask.add_argument("--session", help="session id ([a-z0-9-]{1,40})")
    ask.add_argument("question", nargs="*")
    ask.set_defaults(func=cmd_ask)
    history = sub.add_parser("history", help="turns of a session (read-only)")
    history.add_argument("--session", required=True, help="session id ([a-z0-9-]{1,40})")
    history.add_argument("--json", action="store_true")
    history.set_defaults(func=cmd_history, config_only=True)
    status = sub.add_parser("status", help="health snapshot (read-only, no model call)")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status, config_only=True)
    auto = sub.add_parser("auto-search", help="automatic web search on, off, or status")
    auto.add_argument("action", choices=["on", "off", "status"])
    auto.add_argument("--json", action="store_true")
    auto.set_defaults(func=cmd_auto_search, config_only=True)
    sites_p = sub.add_parser("sites", help="websites Master Chief may read: list, approve, revoke")
    sites_p.add_argument("action", choices=["list", "approve", "revoke"])
    sites_p.add_argument("site", nargs="?", help="a website name such as espn.com")
    sites_p.add_argument("--note", help="why (shown in the list)")
    sites_p.add_argument("--json", action="store_true")
    sites_p.set_defaults(func=cmd_sites, config_only=True)
    conf = sub.add_parser("config", help="read or change settings in config.json (validated, audited)")
    conf.add_argument("action", choices=["get", "set"])
    conf.add_argument("key", nargs="?")
    conf.add_argument("value", nargs="?", help="a JSON value")
    conf.add_argument("--json", action="store_true")
    conf.set_defaults(func=cmd_config, config_only=True)
    warm = sub.add_parser("warm", help="load the configured model and keep it loaded")
    warm.add_argument("--json", action="store_true")
    warm.set_defaults(func=cmd_warm)
    sub.add_parser("chat", help="multi-turn chat").set_defaults(func=cmd_chat)
    brief = sub.add_parser("brief", help="daily brief")
    brief.add_argument("--json", action="store_true")
    brief.set_defaults(func=cmd_brief)
    home_p = sub.add_parser("home", help="Today page snapshot (cache first, per-section freshness)")
    home_p.add_argument("--json", action="store_true")
    home_p.add_argument("--cached", action="store_true", help="read the cache only; refresh nothing")
    home_p.add_argument("--only", help="comma-separated sections to refresh (default: all that are due)")
    home_p.set_defaults(func=cmd_home)
    needs_p = sub.add_parser("needs", help="decisions and suggestions from the providers (no model)")
    needs_p.add_argument("--json", action="store_true")
    needs_p.set_defaults(func=cmd_needs)
    stop = sub.add_parser("stop", help="set the kill switch")
    stop.add_argument("reason", nargs="*")
    stop.set_defaults(func=cmd_stop)
    sub.add_parser("resume", help="clear the kill switch").set_defaults(func=cmd_resume)
    sub.add_parser("tools", help="list registered tools").set_defaults(func=cmd_tools)
    files_p = sub.add_parser("files", help="read-only file commands on the approved folders")
    files_p.add_argument("action", choices=("index", "classify", "plan", "backup", "cache", "map"))
    files_p.add_argument("place", nargs="?", help="for map: icloud, gdrive or nas")
    files_p.add_argument("--account", help="for map gdrive: which Google Drive mount is the personal one")
    files_p.set_defaults(func=cmd_files)
    guardian_p = sub.add_parser("guardian", help="Storage Guardian")
    guardian_p.add_argument("action", choices=("dry-run",))
    guardian_p.set_defaults(func=cmd_guardian)

    audit = sub.add_parser("audit", help="audit log commands")
    audit.add_argument("action", choices=["verify"])
    audit.set_defaults(func=cmd_audit)
    return p


def main(argv: list[str]) -> int:
    if sys.version_info < (3, 12):
        print("cos: Python 3.12+ required", file=sys.stderr)
        return EXIT_USAGE
    args = parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    if getattr(args, "session", None) is not None:
        try:
            check_session_id(args.session)
        except SessionIdError as e:
            _emit_error(as_json, str(e), "usage")
            return EXIT_USAGE
    from cos.daemon_client import dispatch_daemon_command

    routed = dispatch_daemon_command(args)
    if routed is not None:
        return routed
    try:
        if getattr(args, "config_only", False):
            return args.func(load_config(), args)
        rt = build_runtime()
    except CloudModelError as e:
        AuditLog(e.state_dir / "audit.jsonl", extra={"fixture": True} if e.fixture else None)(
            "model_refused", model=e.model, field=e.field_name, reason="cloud model name in config")
        _emit_error(as_json, str(e), "internal")
        return EXIT_INTERNAL
    except (ConfigError, ModelRefused) as e:
        _emit_error(as_json, str(e), "usage")
        return EXIT_USAGE
    return args.func(rt, args)
