"""Shared request handlers for cos CLI and cosd HTTP API."""
from __future__ import annotations

import dataclasses
import time
from datetime import datetime

from cos.agent import Stopped
from cos.cli import (
    EXIT_INTERNAL,
    EXIT_MODEL,
    EXIT_OK,
    EXIT_STOPPED,
    EXIT_USAGE,
    make_public_responder,
    make_responder,
    status_report,
)
from cos.model import CloudModelRefused, ModelError
from cos.policy import PolicyGate
from cos.sessions import (
    SessionReadError,
    TurnError,
    append_turn,
    check_session_id,
    history_messages,
    read_turns,
)


# What a caller who is not the owner may use: tools that read only public data and send nothing out about the
# question. Web search and fetch are left out (a question could name a student and would leave the Mac), and
# commute is left out because it answers from Owen's saved home and work addresses.
PUBLIC_TOOLS = frozenset({"time.now", "weather.today"})


def public_runtime(rt):
    """A copy of the runtime that can only reach the public tools."""
    registry = rt.registry.limited_to(PUBLIC_TOOLS)
    return dataclasses.replace(rt, registry=registry, gate=PolicyGate(registry, rt.kill_switch, audit=rt.audit))


def run_ask(
    rt,
    *,
    question: str,
    session_id: str | None = None,
    public_only: bool = False,
) -> tuple[int, dict]:
    """Run one ask through the existing responder, session, and audit path.

    public_only: the caller may ask but is not the owner or one of the owner's own devices (a school or
    partner device). It gets only public-data tools and no memory files in the prompt."""
    question = (question or "").strip()
    if not question:
        return EXIT_USAGE, {"ok": False, "error": "ask needs a question", "error_kind": "usage"}
    if session_id is not None:
        try:
            check_session_id(session_id)
        except Exception as e:  # noqa: BLE001 — SessionIdError
            return EXIT_USAGE, {"ok": False, "error": str(e), "error_kind": "usage"}
    try:
        turns = read_turns(rt.config.state_dir, session_id) if session_id else []
        history = history_messages(turns) if session_id else None
        started = time.monotonic()
        responder = make_public_responder(public_runtime(rt)) if public_only else make_responder(rt)
        result = responder.answer(
            question,
            previous=turns[-1] if turns else None,
            history=history,
            mode="ask",
        )
        total_ms = int((time.monotonic() - started) * 1000)
    except Stopped:
        return EXIT_STOPPED, {
            "ok": False,
            "error": f"stopped by kill switch ({rt.kill_switch.reason()}); run cos resume",
            "error_kind": "stopped",
        }
    except ModelError as e:
        return EXIT_MODEL, {
            "ok": False,
            "error": f"local model unavailable: {e}",
            "error_kind": "model_unavailable",
        }
    except CloudModelRefused as e:
        return EXIT_INTERNAL, {"ok": False, "error": str(e), "error_kind": "internal"}
    except SessionReadError as e:
        return EXIT_INTERNAL, {"ok": False, "error": str(e), "error_kind": "internal"}
    except Exception as e:  # noqa: BLE001
        return EXIT_INTERNAL, {
            "ok": False,
            "error": f"internal error ({type(e).__name__})",
            "error_kind": "internal",
        }
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    session_warning = None
    if session_id:
        try:
            append_turn(
                rt.config.state_dir,
                session_id,
                {
                    "ts": stamp,
                    "question": question,
                    "answer": result.answer,
                    "tools_used": result.tools_used,
                    "fast_path": result.fast_path,
                    "model": result.model,
                    "notices": result.notices,
                    "total_ms": total_ms,
                    "intent": result.intent,
                    "search_query": result.search_query,
                    "blocks": result.blocks,
                    "resources": result.resources,
                },
            )
        except TurnError as e:
            session_warning = f"turn not recorded in session ({e})"
    body = {
        **result.as_json(),
        "ok": True,
        "text": result.text(),
        "session_id": session_id,
        "ts": stamp,
        "total_ms": total_ms,
    }
    if session_warning:
        body["session_warning"] = session_warning
    return EXIT_OK, body


def iter_ask_stream(
    rt,
    *,
    question: str,
    session_id: str | None = None,
    chunk_chars: int = 48,
    public_only: bool = False,
):
    """Yield NDJSON-ready dicts: chunk events then a final done or error event.

    Uses the existing run_ask path; chunks the final text for incremental UI delivery.
    True token streaming from Ollama is deferred (see docs/architecture/cosd-local-operations.md).
    """
    code, body = run_ask(rt, question=question, session_id=session_id, public_only=public_only)
    if not body.get("ok"):
        yield {"type": "error", "code": code, "body": body}
        return
    text = str(body.get("text") or body.get("answer") or "")
    pos = 0
    while pos < len(text):
        piece = text[pos : pos + chunk_chars]
        pos += chunk_chars
        if piece:
            yield {"type": "chunk", "text": piece}
    final = {k: v for k, v in body.items() if k not in ("text", "answer")}
    final["type"] = "done"
    final["text"] = text
    yield final


def run_status(cfg) -> dict:
    """Read-only status snapshot (same as cos status --json)."""
    report = status_report(cfg)
    report["service"] = "cos"
    return report
