"""mail.unread: recent unread (and flagged) mail from the Mail app, headers only. Read-only.

It is off until Owen turns it on ("mail_enabled": true). It reads Mail's own inbox through a fixed
JavaScript-for-Automation script run by /usr/bin/osascript (fixed argv, never a shell). The script
reads only sender, subject, received time and the flag, never a message body or an attachment, and never opens Mail if it is not already running. the first read makes macOS ask
once for permission ("control Mail"); after that, or if it was refused, this tool only reports the state.

Mail headers can name students and parents, so the tool is labelled data class P0 (local models only,
D-020, D-022). Today what keeps it local is that cos only ever talks to local models (cos/model.py
refuses cloud models); the P0 label is there so any future router keeps it that way. The script returns
the full "Name <address>" sender; the address is dropped here and never reaches a result, the cache or
a prompt. Senders keep their display name only.
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timedelta

from cos.registry import Tool

OSASCRIPT = "/usr/bin/osascript"
WINDOW_HOURS = 48
MAX_ITEMS = 8
SUBJECT_CAP = 100
SENDER_CAP = 60
SCRIPT_CAP = 100  # the script stops collecting here, so a flooded inbox cannot overflow the output limit
CLOCK_SKEW = timedelta(minutes=5)
KEYWORDS = ("mail", "email", "emails", "inbox", "unread", "message from", "messages")
OFF_HINT = ("mail is off: turn it on by running  cos config set mail_enabled true  in Terminal "
            "(Master Chief reads headers only, on this Mac)")
PERMISSION_HINT = ("Master Chief is not allowed to read Mail: open System Settings, Privacy & Security, "
                   "Automation, and allow Master Chief to control Mail")

# Fixed text. Property arrays are read in one batch each, which is fast even for a large inbox.
SCRIPT = """
var mail = Application("Mail");
if (!mail.running()) { JSON.stringify({status: "not_running"}); }
else {
  var msgs = mail.inbox.messages.whose({readStatus: false});
  var senders = msgs.sender(), subjects = msgs.subject(), dates = msgs.dateReceived(), flags = msgs.flaggedStatus();
  var cutoff = new Date().getTime() - %d * 3600 * 1000, out = [];
  for (var i = 0; i < subjects.length && out.length < %d; i++) {
    var d = dates[i];
    var t = (d instanceof Date) ? d.getTime() : NaN;
    if (t >= cutoff) out.push({sender: String(senders[i]), subject: String(subjects[i]), received: d.toISOString(), flagged: !!flags[i]});
  }
  JSON.stringify({status: "ok", items: out});
}
""" % (WINDOW_HOURS, SCRIPT_CAP)

# Control characters, escape sequences and bidi overrides that a sender could hide in text.
UNSAFE_RE = re.compile("[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\ufe00-\ufe0f\U000e0000-\U000e007f]")


def clean(text) -> str:
    """One line of plain text: unsafe characters become spaces, runs of space collapse."""
    return " ".join(UNSAFE_RE.sub(" ", str(text or "")).split())


NAME_RE = re.compile(r'^\s*"?([^"<]*?)"?\s*<[^>]*>\s*$')


def display_name(sender: str) -> str:
    """"Jane Parent <jane@example.com>" -> "Jane Parent"; a bare address becomes "(sender)"."""
    text = clean(sender)
    m = NAME_RE.match(text)
    name = clean(m.group(1) if m else text)
    if not name or "@" in name:
        return "(sender)"
    return name[:SENDER_CAP]


def normalize(items: list, now: datetime) -> list[dict]:
    out = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        try:
            got = datetime.fromisoformat(str(raw.get("received")).replace("Z", "+00:00")).astimezone(now.tzinfo)
        except ValueError:
            continue
        if now - got > timedelta(hours=WINDOW_HOURS) + CLOCK_SKEW or got > now + CLOCK_SKEW:
            continue
        subject = clean(raw.get("subject"))[:SUBJECT_CAP] or "(no subject)"
        out.append({"sender": display_name(raw.get("sender")), "subject": subject,
                    "received": got.strftime("%a %I:%M %p").replace(" 0", " "), "flagged": raw.get("flagged") is True,
                    "_sort": got.timestamp()})
    out.sort(key=lambda m: (not m["flagged"], -m["_sort"]))  # flagged first, then newest
    return out


def result_from(data: dict, now: datetime) -> dict:
    """The tool result for the script's output (also used by fixture mode)."""
    if not isinstance(data, dict):
        return {"error": "Mail returned an unexpected answer"}
    if data.get("status") == "not_running":
        return {"error": "Mail is not open. Open the Mail app and Master Chief will read it"}
    if data.get("status") != "ok" or not isinstance(data.get("items"), list):
        return {"error": "Mail returned an unexpected answer"}
    items = normalize(data["items"], now)
    shown = [{k: v for k, v in m.items() if k != "_sort"} for m in items[:MAX_ITEMS]]
    return {"unread_count": len(items), "capped": len(data["items"]) >= SCRIPT_CAP, "flagged_count": sum(1 for m in items if m["flagged"]),
            "window_hours": WINDOW_HOURS, "items": shown, "as_of": now.strftime("%I:%M %p").lstrip("0")}


def unread(ctx, args: dict) -> dict:
    if not ctx.config.mail_enabled:
        return {"error": OFF_HINT}
    try:
        res = ctx.run([OSASCRIPT, "-l", "JavaScript", "-e", SCRIPT], timeout=20)
    except (OSError, subprocess.SubprocessError) as e:  # not FixtureError or a bug: those must surface
        return {"error": f"Mail could not be read ({type(e).__name__})"}
    if res.returncode != 0:
        # -1743 is "not authorized to send Apple events". Say what to do, never echo Mail's own text.
        return {"error": PERMISSION_HINT if "-1743" in (res.stderr or "") else "Mail could not be read"}
    try:
        data = json.loads(res.stdout)
    except ValueError:
        return {"error": "Mail returned an unexpected answer"}
    return result_from(data, ctx.clock())


def one_line(m: dict) -> str:
    n, f = m.get("unread_count", 0), m.get("flagged_count", 0)
    if n == 0:
        return "No unread mail in the last 2 days"
    shown = f"{n}+" if m.get("capped") else str(n)
    return f"{shown} unread in the last 2 days" + (f", {f} flagged" if f else "")


def tools(ctx):
    return [Tool(
        name="mail.unread",
        description="Recent unread mail from the Mail app: sender names and subjects only, never the "
                    "message text. Off until turned on. Read-only.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        side_effect="none", data_class="P0", timeout_s=25,
        func=lambda args: unread(ctx, args), keywords=KEYWORDS,
    )]
