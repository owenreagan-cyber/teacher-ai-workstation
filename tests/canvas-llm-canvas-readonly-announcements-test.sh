#!/usr/bin/env bash
# Offline regression tests for the read-only announcement transport contract.
# A successful empty listing means "zero duplicates". An HTTP or transport
# failure must raise CanvasTransportError and must never become an empty list.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

echo "Running read-only announcement transport contract tests..."
PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile scripts/canvas_llm_intake/canvas_readonly.py

python3 - <<'PY'
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path('.').resolve()))
from scripts.canvas_llm_intake import canvas_readonly as cr

REAL_OPEN = cr.safe_http.open_authenticated


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode('utf-8')
        self.headers = {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def ok(payload):
    def _open(req, timeout=30):
        return FakeResponse(payload)
    return _open


def http_error(code):
    def _open(req, timeout=30):
        raise urllib.error.HTTPError(req.full_url, code, 'simulated', {}, None)
    return _open


def url_error(reason):
    def _open(req, timeout=30):
        raise urllib.error.URLError(reason)
    return _open


client = cr.CanvasReadOnly('https://canvas.example', 'test-token-not-real')

try:
    # 200 with an actual empty list means zero duplicates.
    cr.safe_http.open_authenticated = ok([])
    assert client.list_announcements(26404) == []

    # 200 with announcements returns them unchanged.
    cr.safe_http.open_authenticated = ok([{'id': 168497, 'title': 'Math'}])
    assert client.list_announcements(26404) == [{'id': 168497, 'title': 'Math'}]

    # HTTP 403 is a transport error, never an empty list.
    cr.safe_http.open_authenticated = http_error(403)
    try:
        client.list_announcements(26404)
        raise AssertionError('403 must raise CanvasTransportError')
    except cr.CanvasTransportError as exc:
        assert exc.status == 403, exc

    # HTTP 500 is a transport error, never an empty list.
    cr.safe_http.open_authenticated = http_error(500)
    try:
        client.list_announcements(26404)
        raise AssertionError('500 must raise CanvasTransportError')
    except cr.CanvasTransportError as exc:
        assert exc.status == 500, exc

    # Network failure is a transport error, never an empty list.
    cr.safe_http.open_authenticated = url_error('connection refused')
    try:
        client.list_announcements(26404)
        raise AssertionError('network failure must raise CanvasTransportError')
    except cr.CanvasTransportError as exc:
        assert exc.status is None, exc

    # Malformed payload is a transport error, not zero duplicates.
    cr.safe_http.open_authenticated = ok({'unexpected': True})
    try:
        client.list_announcements(26404)
        raise AssertionError('non-list payload must raise CanvasTransportError')
    except cr.CanvasTransportError:
        pass

    # Single-announcement read: 404 means genuinely absent; 500 raises.
    cr.safe_http.open_authenticated = http_error(404)
    assert client.get_announcement(26404, 168497) is None
    cr.safe_http.open_authenticated = http_error(500)
    try:
        client.get_announcement(26404, 168497)
        raise AssertionError('500 must raise CanvasTransportError')
    except cr.CanvasTransportError as exc:
        assert exc.status == 500, exc

    # The exception never embeds a credential.
    cr.safe_http.open_authenticated = http_error(500)
    try:
        client.list_announcements(26404)
    except cr.CanvasTransportError as exc:
        assert 'test-token-not-real' not in str(exc), exc
finally:
    cr.safe_http.open_authenticated = REAL_OPEN

# No write methods or write verbs were introduced in the transport module.
source = Path('scripts/canvas_llm_intake/canvas_readonly.py').read_text()
for token in ('.post(', '.put(', '.patch(', '.delete(',
              'method="POST"', 'method="PUT"', 'method="PATCH"',
              'method="DELETE"'):
    assert token not in source, token

print('PASS empty listing means zero duplicates')
print('PASS HTTP 403 raises CanvasTransportError')
print('PASS HTTP 500 raises CanvasTransportError')
print('PASS network failure raises CanvasTransportError')
print('PASS malformed payload raises CanvasTransportError')
print('PASS announcement 404 is missing, 500 is transport error')
print('PASS no credential leakage in transport error')
print('PASS no Canvas write methods')
PY

echo "PASS read-only announcement transport contract tests complete"
