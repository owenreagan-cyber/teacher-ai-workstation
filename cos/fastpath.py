"""Deterministic fast path: answer a few exact questions from a tool, with no model call.

A question matches only if the WHOLE question (lowercased, apostrophes dropped,
other punctuation treated as spaces) fully matches one of the anchored patterns
below. A question that merely contains a keyword ("what time is my meeting")
does not match and goes to the agent loop unchanged. Two topics match anywhere
in the question instead, because their answer must come from code: "unload"
(Chief names only models that are loaded right now, from mac.status) and
"which models are loaded".

Social replies ("thanks", "thank you", "ok", "got it", "cool") get a fixed short
reply with no tool and no model, and never use Owen's name. A bare greeting
("hi", "good morning chief") gets the home card's time-of-day greeting, which is
the one place Owen's name is used.

On a match the tool runs through the same policy gate and executor as agent
tool calls. The gate decision is audited with subject=fast_path, the kill
switch is checked before the tool and again after it, and the request closes
with an answer record carrying model_ms=0, tool_ms, and total_ms. The answer
uses a fixed template and reports "Tools used: <tool> · fast path (no model)".

Web search (D-011) is matched separately, on the raw text: the whole trimmed
message must be "search <q>", "look up <q>", "google <q>", or "web search <q>"
(prefix case-insensitive, <q> one line). <q> goes to web.search exactly as
typed (trimmed, at most 200 characters; longer is refused, never cut), with
query_source "typed". The model never writes or edits it. The local model then
writes a 2-4 sentence answer from the results (Agent.answer_from_search), and
cos appends numbered sources. If the model is unavailable the answer is the raw
results list instead, still marked fast path (no model). A typed search whose
words are about Owen's files, mail, or calendar ("search my calendar") is not a
web search: it goes to the router, and those never reach web search.

Reading a page (web.fetch) is matched the same way: the whole trimmed message must be "read
<https address>" (or "open" / "fetch", optionally "the page"). The address goes to web.fetch exactly
as typed with url_source "typed". The page must be on a site Owen approved (cos sites approve);
for any other site nothing is contacted and the answer says how to approve it. The answer is the
page title and the start of its text, with no model call; links in the page are never followed.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from cos.agent import AgentResult, Stopped
from cos.audit import text_digest
from cos.brief import greeting
from cos.executor import run_tool
from cos.guards import strip_urls
from cos.intent import GREETING as GREETING_RE, SOCIAL as SOCIAL_RE, classify_rules, normalize
from cos.model import ModelError
from cos.policy import PolicyGate
from cos.registry import Registry
from cos.tools.mac_status import one_line
from cos.tools.web_search import MAX_QUERY_CHARS, QUERY_SOURCE

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NOW = r"(?: (?:now|right now|today))?"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _long_date(d: date) -> str:
    return d.strftime("%A, %B ") + str(d.day)


# ----------------------------------------------------------------------------- templates

def _fmt_time(r: dict) -> str:
    if "error" in r:
        return f"The time is unavailable: {r['error']}."
    return f"It's {r['time']} on {r['display']}."


def _fmt_date(r: dict) -> str:
    if "error" in r:
        return f"The date is unavailable: {r['error']}."
    return f"Today is {r['display']}."


def _fmt_days_until(r: dict) -> str:
    if "error" in r or "days_until" not in r:
        return f"I couldn't work that out: {r.get('error', 'no result')}."
    du = r["days_until"]
    target = date.fromisoformat(du["date"])
    return (f"{_plural(du['days'], 'day')} until {_long_date(target)} "
            f"({_plural(du['school_days'], 'weekday')}, holidays not counted).")


def _fmt_mac(r: dict) -> str:
    return f"Mac: {one_line(r)}."


def _loaded(r: dict) -> list[str] | None:
    loaded = r.get("ollama_loaded")
    return [str(m) for m in loaded] if isinstance(loaded, list) else None


def _fmt_models(r: dict) -> str:
    loaded = _loaded(r)
    if loaded is None:
        return "I couldn't check which models are loaded. Run `ollama ps` to see them."
    if not loaded:
        return "No model is loaded right now."
    return "Loaded right now: " + ", ".join(loaded) + "."


def _fmt_unload(r: dict) -> str:
    """Only models that are loaded right now are named (ollama ps, via mac.status)."""
    lead = "I can't unload models myself. "
    loaded = _loaded(r)
    if loaded is None:
        return (lead + "I couldn't check what's loaded: run `ollama ps` to see, then `ollama stop <model>` "
                "to unload one (it stays installed).")
    if not loaded:
        return (lead + "No model is loaded right now, so there's nothing to unload. When one is, "
                "`ollama stop <model>` unloads it (it stays installed).")
    cmds = "\n".join(f"`ollama stop {m}`" for m in loaded)
    return (lead + "To unload a model (it stays installed), run this in Terminal:\n" + cmds
            + "\n\nLoaded right now: " + ", ".join(loaded) + ".")


NEXT_ACTION_PREFIXES = ("Recommended daily focus:", "Next action:")


def _fmt_next_action(r: dict) -> str:
    """The next-action report's own lines, quoted as data (never rewritten by a model)."""
    if "error" in r:
        return f"The next-action report is unavailable: {r['error']}."
    lines = [line.strip() for line in str(r.get("output", "")).splitlines()]
    picked = [line for prefix in NEXT_ACTION_PREFIXES for line in lines if line.startswith(prefix)][:2]
    if not picked:
        return "The next-action report has no recommended focus right now."
    return "From the next-action report:\n" + "\n".join(picked)


SOCIAL_REPLIES = (("thanks", "You're welcome."), ("thank", "You're welcome."), ("thx", "You're welcome."))


def _fmt_social(question: str) -> str:
    q = normalize(question)
    for word, reply in SOCIAL_REPLIES:
        if word in q:
            return reply
    return "Sounds good."


# ----------------------------------------------------------------------------- intents

@dataclass(frozen=True)
class Intent:
    name: str
    tool: str
    pattern: re.Pattern
    args: Callable[[re.Match, date], dict]
    render: Callable[[dict], str]
    anywhere: bool = False  # match the pattern anywhere in the question, not the whole question


def _no_args(m, today):
    return {}


def _days_until_args(m, today):
    target = m.group("target")
    if target in WEEKDAYS:
        ahead = (WEEKDAYS.index(target) - today.weekday()) % 7 or 7  # next occurrence, never today
        return {"days_until": (today + timedelta(days=ahead)).isoformat()}
    return {"days_until": target}


def _p(body: str) -> re.Pattern:
    return re.compile(rf"(?:{body})")


INTENTS = (
    Intent("time", "time.now",
           _p(rf"what time is it{_NOW}|whats the time{_NOW}|what is the time{_NOW}|time|"
              r"the time|current time|whats the current time|what is the current time"),
           _no_args, _fmt_time),
    Intent("date", "time.now",
           _p(r"what day is it(?: today)?|what day is today|whats the date(?: today)?|"
              r"what is the date(?: today)?|whats todays date|what is todays date|todays date|"
              r"date|whats today|what is today"),
           _no_args, _fmt_date),
    Intent("days_until", "time.now",
           _p(r"(?:how many )?days (?:until|till|til|to|before) (?:next )?"
              rf"(?P<target>{'|'.join(WEEKDAYS)}|\d{{4}}-\d{{2}}-\d{{2}})"),
           _days_until_args, _fmt_days_until),
    Intent("mac", "mac.status",
           _p(r"hows my mac(?: doing)?|how is my mac(?: doing)?|mac status|my mac status|"
              r"whats my mac status|what is my mac status"),
           _no_args, _fmt_mac),
    Intent("next_action", "status.next_action",
           _p(r"what should i (?:work on|do|focus on)(?: next| today| now)?|whats next|what is next|"
              r"whats my focus(?: today)?|what is my focus(?: today)?|(?:whats )?(?:my |the )?next action"),
           _no_args, _fmt_next_action),
    Intent("unload", "mac.status", _p(r"\bunload(?:ing)?\b"), _no_args, _fmt_unload, anywhere=True),
    Intent("models", "mac.status",
           _p(r"\b(?:what|which)(?: ollama| local)? models? (?:are|is) (?:currently )?(?:loaded|running|in memory)\b|"
              r"\bloaded models?\b|\bmodels? (?:are |is )?(?:currently )?loaded\b"),
           _no_args, _fmt_models, anywhere=True),
)



SEARCH_TOOL = "web.search"
SEARCH_RE = re.compile(r"(?:web[ \t]+search|search|look[ \t]+up|google)[ \t]+(?P<q>[^\x00-\x1f\x7f]+)",
                       re.IGNORECASE)


def match_search(question: str) -> str | None:
    """The query if the whole message is a typed search command, else None. Not length-checked."""
    m = SEARCH_RE.fullmatch(question.strip())
    if not m:
        return None
    q = m.group("q").strip()
    return q or None


FETCH_TOOL = "web.fetch"
FETCH_RE = re.compile(r"(?:read|open|fetch)[ \t]+(?:the[ \t]+page[ \t]+)?(?P<u>https://[^\s\x00-\x1f\x7f]+)",
                      re.IGNORECASE)
FETCH_SHOW_CHARS = 1500


def match_fetch(question: str) -> str | None:
    """The web address if the whole message is "read <https address>", else None."""
    m = FETCH_RE.fullmatch(question.strip())
    return m.group("u") if m else None


# Questions about Owen's files, mail, and calendar never reach web search, even typed as
# "search …" ("search my calendar", "search my files for the field trip form"). Only rules that
# name his own data count: "search ny rangers schedule" is still a web search.
LOCAL_ONLY_RULES = frozenset({"calendar_named", "local_files", "mail", "mail_send"})


def local_only(query: str) -> bool:
    route = classify_rules(query)
    return route is not None and route.rule in LOCAL_ONLY_RULES


def _sources(results: list[dict]) -> str:
    return "Sources:\n" + "\n".join(f"{i}. {r['title']} — {r['url']}" for i, r in enumerate(results, 1))


def _raw_results(query: str, results: list[dict]) -> str:
    lines = [f'Web results for "{query}":']
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r['title']}" + (f" — {r['snippet']}" if r["snippet"] else ""))
        lines.append(f"   {r['url']}")
    return "\n".join(lines)


def searched_line(query: str) -> str:
    """Every searched answer shows the exact query that left the Mac."""
    return f"Searched: {query}"


# Fast-path intent -> the router label it answers (cos/intent.py LABELS).
INTENT_LABELS = {"time": "time", "date": "time", "days_until": "time", "mac": "mac_status",
                 "next_action": "general", "unload": "mac_status", "models": "mac_status"}


def _labeled(result: AgentResult, label: str) -> AgentResult:
    result.intent = label
    return result


def match(question: str) -> tuple[Intent, re.Match] | None:
    q = normalize(question)
    for intent in INTENTS:
        m = intent.pattern.search(q) if intent.anywhere else intent.pattern.fullmatch(q)
        if m:
            return intent, m
    return None


class FastPath:
    def __init__(self, registry: Registry, gate: PolicyGate, clock, audit=None, summarize=None):
        """summarize(question, result, timing) -> (answer, model) writes the search answer
        (normally Agent.answer_from_search); without it searches show the raw results."""
        self.registry = registry
        self.gate = gate
        self.clock = clock
        self.audit = audit or (lambda *a, **k: None)
        self.summarize = summarize

    def answer(self, question: str, mode: str = "ask") -> AgentResult | None:
        """Return a fast-path answer, None if the question does not match, or raise Stopped.
        The result carries the router label (cos/intent.py) of what it answered."""
        address = match_fetch(question)
        if address is not None:
            return _labeled(self.fetch(question, address, mode), "web_lookup")
        query = match_search(question)
        if query is not None and not local_only(query):
            return _labeled(self.search(question, query, mode), "web_lookup")
        if SOCIAL_RE.fullmatch(normalize(question)) or GREETING_RE.fullmatch(normalize(question)):
            return _labeled(self._social(question, mode), "social")
        hit = match(question)
        if hit is None:
            return None
        return _labeled(self._intent(question, hit, mode), INTENT_LABELS[hit[0].name])

    def _intent(self, question: str, hit: tuple[Intent, re.Match], mode: str) -> AgentResult:
        intent, m = hit
        started = time.monotonic()
        timing = {"tool_ms": 0}

        def close(kind, **fields):
            self.audit(kind, path="fast_path", intent=intent.name, model_ms=0,
                       tool_ms=timing["tool_ms"], total_ms=int((time.monotonic() - started) * 1000),
                       **fields)

        self.audit("request", mode=mode, path="fast_path", intent=intent.name,
                   prompt=text_digest(question), tools_offered=[intent.tool])
        args = intent.args(m, self.clock().date())
        decision = self.gate.decide(intent.tool, args, subject="fast_path")
        tool = self.registry.get(intent.tool)
        if not decision.allowed or tool is None:
            if decision.rule == "kill_switch":
                close("request_stopped", reason="kill_switch")
                raise Stopped("kill switch is set")
            close("answer", tools_used=[], denied=decision.rule)
            return AgentResult(f"I can't answer that right now ({decision.reason}).", [], None,
                               fast_path=True)
        tool_started = time.monotonic()
        result = run_tool(tool, args, decision, audit=self.audit)
        timing["tool_ms"] = int((time.monotonic() - tool_started) * 1000)
        if self.gate.kill_switch.is_set():
            close("request_stopped", reason="kill_switch")
            raise Stopped("kill switch was set during the fast-path tool call")
        text = intent.render(result)
        close("answer", tools_used=[tool.name], chars=len(text))
        return AgentResult(text, [tool.name], None, fast_path=True)

    def _social(self, question: str, mode: str) -> AgentResult:
        """A fixed short reply: no tool, no model, never Owen's name. The kill switch still applies."""
        started = time.monotonic()

        def close(kind, **fields):
            self.audit(kind, path="fast_path", intent="social", model_ms=0, tool_ms=0,
                       total_ms=int((time.monotonic() - started) * 1000), **fields)

        self.audit("request", mode=mode, path="fast_path", intent="social", prompt=text_digest(question),
                   tools_offered=[])
        if self.gate.kill_switch.is_set():
            close("request_stopped", reason="kill_switch")
            raise Stopped("kill switch is set")
        text = (f"{greeting(self.clock())}. What do you need?" if GREETING_RE.fullmatch(normalize(question))
                else _fmt_social(question))
        close("answer", tools_used=[], chars=len(text))
        return AgentResult(text, [], None, fast_path=True)

    def fetch(self, question: str, address: str, mode: str) -> AgentResult:
        """Read one page from an approved site, from a web address Owen typed. No model call."""
        started = time.monotonic()
        self.audit("request", mode=mode, path="fast_path", intent="web_fetch",
                   prompt=text_digest(question), tools_offered=[FETCH_TOOL], query_source="typed")

        def done(text, used, **extras):
            self.audit("answer", path="fast_path", intent="web_fetch", model_ms=0, tool_ms=0,
                       total_ms=int((time.monotonic() - started) * 1000), tools_used=used, chars=len(text))
            res = AgentResult(text, used, None, fast_path=True)
            res.extras.update(extras)
            return res

        args = {"url": address, "url_source": "typed"}
        decision = self.gate.decide(FETCH_TOOL, args, subject="fast_path")
        tool = self.registry.get(FETCH_TOOL)
        if not decision.allowed or tool is None:
            if decision.rule == "kill_switch":
                self.audit("request_stopped", path="fast_path", intent="web_fetch", reason="kill_switch")
                raise Stopped("kill switch is set")
            return done(f"I can't read pages right now ({decision.reason}).", [])
        result = run_tool(tool, args, decision, audit=self.audit)
        if self.gate.kill_switch.is_set():
            self.audit("request_stopped", path="fast_path", intent="web_fetch", reason="kill_switch")
            raise Stopped("kill switch was set during the page read")
        if result.get("approval_needed"):
            host = result["host"]
            return done(f"{host} is not an approved site yet, so I haven't contacted it. To allow it, "
                        f"run: cos sites approve {host}\nThen ask again. Approvals are one site at a "
                        "time, and you can remove one any time with cos sites revoke.",
                        [tool.name], approval_needed=host)
        if "error" in result:
            return done(f"{result['error']}", [tool.name])
        shown = result["text"][:FETCH_SHOW_CHARS].rstrip()
        more = "…" if len(result["text"]) > FETCH_SHOW_CHARS or result.get("truncated") else ""
        title = f"{result['title']}\n" if result.get("title") else ""
        return done(f"{title}{shown}{more}\n\nRead from {result['host']} (only that page; no links followed).",
                    [tool.name])

    def search(self, question: str, query: str, mode: str, source: str = QUERY_SOURCE) -> AgentResult:
        """One web search. source "typed": Owen's "search …" command, exactly as typed (fast path).
        source "auto": a web_lookup question, the query built by cos/search_query.py (router)."""
        started = time.monotonic()
        timing = {"tool_ms": 0, "model_ms": 0}
        path = "fast_path" if source == QUERY_SOURCE else "router"

        def close(kind, **fields):
            self.audit(kind, path=path, intent="web_search", model_ms=timing["model_ms"],
                       tool_ms=timing["tool_ms"], total_ms=int((time.monotonic() - started) * 1000),
                       **fields)

        def done(text, used, model=None, notices=(), fast=True, urls=(), results=None):
            res = AgentResult(text, used, model, list(notices), fast_path=fast)
            res.search_query, res.allowed_urls = query, list(urls)
            if results:
                res.extras["search"] = results
            return res

        self.audit("request", mode=mode, path=path, intent="web_search",
                   prompt=text_digest(question), tools_offered=[SEARCH_TOOL], query_source=source)
        if len(query) > MAX_QUERY_CHARS:
            close("answer", tools_used=[], denied="query_too_long")
            return done(f"That search is {len(query)} characters; the limit is {MAX_QUERY_CHARS}. "
                        "Shorten it and try again.", [])
        args = {"query": query, "query_source": source}
        decision = self.gate.decide(SEARCH_TOOL, args, subject=path)
        tool = self.registry.get(SEARCH_TOOL)
        if not decision.allowed or tool is None:
            if decision.rule == "kill_switch":
                close("request_stopped", reason="kill_switch")
                raise Stopped("kill switch is set")
            close("answer", tools_used=[], denied=decision.rule)
            return done(f"I can't search right now ({decision.reason}).", [])
        tool_started = time.monotonic()
        result = run_tool(tool, args, decision, audit=self.audit)
        timing["tool_ms"] = int((time.monotonic() - tool_started) * 1000)
        if self.gate.kill_switch.is_set():
            close("request_stopped", reason="kill_switch")
            raise Stopped("kill switch was set during the web search")
        if result.get("limit_reached"):
            text = result["error"]
            close("answer", tools_used=[tool.name], chars=len(text), denied="search_limit")
            return done(text, [tool.name])
        if "error" in result:
            text = f"Web search is unavailable: {result['error']}."
            close("answer", tools_used=[tool.name], chars=len(text))
            return done(text, [tool.name])
        results = result.get("results") or []
        if not results:
            text = f'No web results for "{query}".\n\n{searched_line(query)}'
            close("answer", tools_used=[tool.name], chars=len(text))
            return done(text, [tool.name])
        urls = [r["url"] for r in results]
        summary, model_used, notices = None, None, []
        if self.summarize is not None:
            try:
                summary, model_used = self.summarize(question, result, timing)
            except Stopped:
                close("request_stopped", reason="kill_switch")
                raise
            except ModelError as e:
                notices.append("The local model is unavailable, so these are the raw results.")
                self.audit("search_summary_failed", error=str(e)[:200])
        if summary:
            summary, _ = strip_urls(summary)  # the numbered sources list the links
        if summary:
            text = f"{summary}\n\n{searched_line(query)}\n\n{_sources(results)}"
            close("answer", tools_used=[tool.name], model=model_used, chars=len(text))
            return done(text, [tool.name], model_used, notices, fast=False, urls=urls, results=results)
        text = f"{_raw_results(query, results)}\n\n{searched_line(query)}"
        close("answer", tools_used=[tool.name], chars=len(text))
        return done(text, [tool.name], notices=notices, urls=urls, results=results)
