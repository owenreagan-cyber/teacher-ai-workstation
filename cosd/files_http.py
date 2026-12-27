"""HTTP handlers for /v1/files/*. The caller has already been checked to be the local owner."""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlparse

from cos.files import journal as J
from cos.files.engine import NotApplicable

from .files_bridge import BridgeError, FilesBridge
from .httputil import BadContentLength, content_length

LOG = logging.getLogger("cosd.files")
_BATCH = re.compile(r"^/v1/files/batches/([0-9]{14}-[0-9a-f]{8})(?:/(approve|reject|edit|undo))?$")


def _body(handler, max_bytes: int) -> dict:
    try:
        length = content_length(handler.headers)
    except BadContentLength:
        raise BridgeError(400, "usage", "invalid Content-Length")
    if length > max_bytes:
        raise BridgeError(413, "usage", "request too large")
    try:
        payload = json.loads(handler.rfile.read(length).decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        raise BridgeError(400, "usage", "invalid JSON")
    if not isinstance(payload, dict):
        raise BridgeError(400, "usage", "body must be an object")
    return payload


def _route(handler, bridge: FilesBridge, max_body: int):
    path, method = urlparse(handler.path).path, handler.command
    match = _BATCH.match(path)
    if method == "GET":
        if path == "/v1/files":
            return bridge.overview()
        if path == "/v1/files/storage":
            return bridge.storage()
        if path == "/v1/files/guardian":
            return bridge.guardian_status()
        if match and not match.group(2):
            return bridge.show(match.group(1))
    elif method == "POST":
        if path == "/v1/files/batches":
            body = _body(handler, max_body)
            return bridge.plan(body.get("kind"), body.get("items"))
        if path == "/v1/files/measure":
            _body(handler, max_body)
            return bridge.measure()
        if path == "/v1/files/propose":
            _body(handler, max_body)
            return bridge.propose()
        if path == "/v1/files/guardian":
            return bridge.guardian_settings(_body(handler, max_body))
        if path == "/v1/files/pause":
            paused = _body(handler, max_body).get("paused")
            if not isinstance(paused, bool):
                raise BridgeError(400, "usage", "paused must be true or false")
            return bridge.pause(paused)
        if match and match.group(2):
            batch_id, action = match.groups()
            body = _body(handler, max_body)
            if action == "undo":
                return bridge.undo(batch_id)
            if action == "edit":
                return bridge.edit(batch_id, body.get("plan_hash"), body.get("items"))
            decide = bridge.approve if action == "approve" else bridge.reject
            return decide(batch_id, body.get("plan_hash"))
    raise BridgeError(404, "not_found", "not found")


def dispatch_files_request(handler, *, bridge: FilesBridge, max_body: int, audit) -> tuple[int, dict]:
    path = urlparse(handler.path).path
    match = _BATCH.match(path)
    action = "unknown"
    if match and match.group(2):
        action = match.group(2)
    elif path.endswith(("/pause", "/batches", "/propose", "/measure", "/guardian")):
        action = "plan" if path.endswith("/batches") else path.rsplit("/", 1)[1]
    batch_id = match.group(1) if match else ""
    try:
        status, body = 200, _route(handler, bridge, max_body)
    except BridgeError as e:
        status, body = e.status, e.body()
    except NotApplicable as e:
        status, body = 409, {"ok": False, "error": str(e), "error_kind": "not_applicable", "blocked": e.blocked}
    except J.BatchFailed as e:
        status, body = 500, {"ok": False, "error": str(e), "error_kind": "batch_failed", "result": e.result}
    except J.Refused as e:          # stopped, paused, over a limit, busy
        status, body = 409, {"ok": False, "error": str(e), "error_kind": "refused"}
    except J.JournalCorrupt as e:
        status, body = 500, {"ok": False, "error": str(e), "error_kind": "journal_corrupt"}
    except OSError as e:
        LOG.warning("file request failed: %s", type(e).__name__)
        status, body = 500, {"ok": False, "error": type(e).__name__, "error_kind": "internal"}
    except Exception as e:          # noqa: BLE001 - always answer, and still audit the request
        LOG.error("file request failed: %s", type(e).__name__)       # never the message: it may name a file
        status, body = 500, {"ok": False, "error": "the file request failed", "error_kind": "internal"}
    if handler.command == "POST":     # never file names in the audit log
        try:
            audit("files." + action, batch_id=batch_id or (body.get("batch") or {}).get("batch_id", ""),
                  result="ok" if status == 200 else body.get("error_kind", "failed"))
        except Exception:  # noqa: BLE001 - the decision already happened; losing the line must not hide it
            LOG.error("could not audit a file decision")
    return status, body
