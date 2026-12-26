"""Who is asking: what a caller of /v1/ask may reach.

The owner and the owner's own (personal) devices get everything. A device that holds `ask` but not
`sessions.read` (school, partner) is a public-only caller: public-data tools only, no memory files in the
prompt, and its conversations live in a private namespace so it can never name, read or continue anyone
else's session.
"""

from __future__ import annotations

import hashlib

CLIENT_SESSION_MAX = 28  # 40-character session ids, minus a 12-character namespace prefix


class AskScopeError(ValueError):
    """The caller's session id cannot be placed in its namespace."""


def is_public_only(principal) -> bool:
    return not principal.is_local_owner and "sessions.read" not in principal.permissions


def scoped_session_id(principal, session_id: str | None) -> str | None:
    """The session id to actually use. Owners and personal devices keep theirs; a public-only caller's id
    is placed under a prefix derived from its own device id."""
    if session_id is None or not is_public_only(principal):
        return session_id
    if not isinstance(session_id, str) or not session_id or len(session_id) > CLIENT_SESSION_MAX:
        raise AskScopeError(f"session id must be 1-{CLIENT_SESSION_MAX} characters for this device")
    owner = principal.device_id or "unknown"
    prefix = "x" + hashlib.sha256(owner.encode("utf-8")).hexdigest()[:10] + "-"
    return prefix + session_id
