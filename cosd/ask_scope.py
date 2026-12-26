"""Who is asking: what a caller of /v1/ask may reach.

The owner and the owner's own (personal) devices get everything. Every other device that holds `ask`
(school, partner, and any profile added later) is a public-only caller: public-data tools only, no memory
files in the prompt, and its conversations live in a private namespace so it can never name, read or
continue anyone else's session. A new profile therefore starts restricted and has to be listed here to
get more.
"""

from __future__ import annotations

import hashlib
import re

CLIENT_SESSION_MAX = 28  # 40-character session ids, minus a 12-character namespace prefix
FULL_ACCESS_PROFILES = frozenset({"owner", "personal"})
_NAMESPACED = re.compile(r"^x[0-9a-f]{10}-")


class AskScopeError(ValueError):
    """The caller's session id cannot be placed in its namespace."""


def is_public_only(principal) -> bool:
    return not principal.is_local_owner and principal.profile not in FULL_ACCESS_PROFILES


def scoped_session_id(principal, session_id: str | None) -> str | None:
    """The session id to actually use. Owners and personal devices keep theirs (but cannot take a name inside
    a device namespace); a public-only caller's id is placed under a prefix derived from its own device id."""
    if session_id is None:
        return None
    if not is_public_only(principal):
        if isinstance(session_id, str) and _NAMESPACED.match(session_id):
            raise AskScopeError("that session name is reserved for devices")
        return session_id
    if not isinstance(session_id, str) or not session_id or len(session_id) > CLIENT_SESSION_MAX:
        raise AskScopeError(f"session id must be 1-{CLIENT_SESSION_MAX} characters for this device")
    if not principal.device_id:
        raise AskScopeError("this device cannot keep a session")
    prefix = "x" + hashlib.sha256(principal.device_id.encode("utf-8")).hexdigest()[:10] + "-"
    return prefix + session_id
