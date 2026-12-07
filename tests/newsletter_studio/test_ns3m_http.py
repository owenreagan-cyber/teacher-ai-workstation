#!/usr/bin/env python3
"""NS3-M authenticated Canvas HTTP redirect and token-safety tests.

Local loopback mock servers only. No Canvas contact, no live mutation, no
bearer-token printing.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import traceback
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.canvas_llm_phase22 import canvas_connection_manager as live_client_module  # noqa: E402
from scripts.canvas_llm_phase22 import canvas_live_inventory as live_inventory  # noqa: E402
from scripts.newsletter_studio.publishing import write_capability  # noqa: E402
from scripts.canvas_llm_phase22 import safe_http  # noqa: E402
from scripts.canvas_llm_intake.canvas_readonly import CanvasReadOnly, CanvasTransportError  # noqa: E402

TOKEN = "ns3m-synthetic-token-not-real-7f3a9c"
FAILURES: list[str] = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args) -> None:  # noqa: D401 - silence test server logs
        return

    def _record(self) -> None:
        self.server.records.append({  # type: ignore[attr-defined]
            "method": self.command,
            "path": self.path,
            "authorization": self.headers.get("Authorization", ""),
        })

    def _json(self, code: int, payload, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, code: int, location: str | None) -> None:
        self.send_response(code)
        if location is not None:
            self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle(self) -> None:
        self._record()
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        target = self.server.target_base  # type: ignore[attr-defined]

        if path == "/ok":
            self._json(200, {"id": 26429, "name": "Synthetic"})
        elif path == "/api/v1/courses/26429":
            self._json(200, {"id": 26429, "name": "Synthetic"})
        elif path == "/api/v1/courses/26429/pages/redirect-me":
            self._redirect(302, f"{target}/ok")
        elif path == "/api/v1/courses/26429/pages" and self.command == "POST":
            self._redirect(307, f"{target}/ok")
        elif path == "/api/v1/courses/26429/pages/page_id:798104" and self.command == "PUT":
            self._redirect(307, f"{target}/ok")
        elif path.startswith("/redirect/"):
            code = int(path.rsplit("/", 1)[1])
            self._redirect(code, query.get("to", ["/ok"])[0])
        elif path == "/no-location":
            self._redirect(302, None)
        elif path == "/loop":
            self._redirect(302, "/loop")
        elif path == "/relative":
            self._redirect(302, "/ok")
        elif path == "/malformed":
            self._redirect(302, "http://[::1")
        elif path == "/head-sensitive":
            self._json(200, {"ok": True}, {
                "Set-Cookie": "session=synthetic-cookie",
                "Authorization": f"Bearer {TOKEN}",
                "X-Safe": "visible",
            })
        elif path == "/auth-fail":
            self._json(401, {"error": "unauthorized"})
        elif path == "/echo-token":
            auth = self.headers.get("Authorization", "Bearer missing")
            self.send_response(500, auth)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path == "/drop":
            try:
                self.connection.close()
            except OSError:
                pass
        elif path == "/api/v1/courses/26429/assignments":
            if query.get("page") == ["2"]:
                self._json(200, [{"id": 2}])
            else:
                if self.server.cross_link:  # type: ignore[attr-defined]
                    link = f'<{target}/api/v1/courses/26429/assignments?page=2>; rel="next"'
                else:
                    link = '</api/v1/courses/26429/assignments?page=2>; rel="next"'
                self._json(200, [{"id": 1}], {"Link": link})
        else:
            self._json(404, {"error": "not found"})

    do_GET = _handle
    do_HEAD = _handle
    do_POST = _handle
    do_PUT = _handle


class MockServer:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.records = []  # type: ignore[attr-defined]
        self.httpd.target_base = ""  # type: ignore[attr-defined]
        self.httpd.cross_link = False  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_port}"

    @property
    def records(self) -> list[dict[str, str]]:
        return self.httpd.records  # type: ignore[attr-defined]

    def set_target(self, target: "MockServer") -> None:
        self.httpd.target_base = target.base  # type: ignore[attr-defined]

    def set_cross_link(self, enabled: bool) -> None:
        self.httpd.cross_link = enabled  # type: ignore[attr-defined]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    def __enter__(self) -> "MockServer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def ok(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _client(server: MockServer) -> CanvasReadOnly:
    return CanvasReadOnly(server.base, TOKEN)


def _expect_transport_error(func, *, status: int | None = None) -> Exception:
    try:
        func()
    except CanvasTransportError as exc:
        if status is not None:
            ok(exc.status == status, f"expected status {status}, got {exc.status}")
        ok(TOKEN not in str(exc), "token leaked into exception text")
        chain = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        ok(TOKEN not in chain, "token leaked into chained traceback")
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"expected CanvasTransportError, got {type(exc).__name__}: {exc}") from exc
    raise AssertionError("expected CanvasTransportError, request succeeded")


def test_get_success_sends_token_only_to_origin() -> None:
    with MockServer() as server:
        response = _client(server)._get_strict("/api/v1/courses/26429")
        ok(response["id"] == 26429, "GET response body mismatch")
        ok(len(server.records) == 1, "GET made more than one request")
        ok(server.records[0]["authorization"] == f"Bearer {TOKEN}", "GET did not send bearer token to origin")


def test_head_success_sends_token_only_to_origin() -> None:
    with MockServer() as server:
        response = _client(server).head("/api/v1/courses/26429")
        ok(response["status"] == 200, "HEAD status mismatch")
        ok(len(server.records) == 1, "HEAD made more than one request")
        ok(server.records[0]["method"] == "HEAD", "HEAD method mismatch")
        ok(server.records[0]["authorization"] == f"Bearer {TOKEN}", "HEAD did not send bearer token to origin")


def test_head_response_headers_redact_credentials() -> None:
    with MockServer() as server:
        response = _client(server).head("/head-sensitive")
        headers = {key.lower() for key in response["headers"]}
        ok("set-cookie" not in headers, "HEAD leaked Set-Cookie")
        ok("authorization" not in headers, "HEAD leaked Authorization response header")
        ok("x-safe" in headers, "HEAD dropped a safe header")


def test_same_origin_redirects_are_refused_without_a_second_request() -> None:
    for code in (301, 302, 307, 308):
        with MockServer() as server:
            _expect_transport_error(lambda: _client(server)._get_strict(f"/redirect/{code}?to=/ok"), status=code)
            ok(len(server.records) == 1, f"{code} made a follow-up request")
            ok(not any(record["path"] == "/ok" for record in server.records), f"{code} reached /ok")


def test_cross_origin_redirects_never_receive_the_token() -> None:
    for code in (301, 302, 307, 308):
        with MockServer() as origin, MockServer() as target:
            origin.set_target(target)
            _expect_transport_error(
                lambda: _client(origin)._get_strict(f"/redirect/{code}?to={urllib.parse.quote(target.base + '/ok')}"),
                status=code,
            )
            ok(target.records == [], f"{code} delivered a request to another origin")
            ok(not any(TOKEN in record["authorization"] for record in target.records), f"{code} leaked token")


def test_https_to_http_downgrade_is_refused() -> None:
    handler = safe_http._NoRedirect()
    req = urllib.request.Request("https://canvas.example/api/v1/courses/26429")
    try:
        handler.redirect_request(req, None, 302, "Found", {}, "http://canvas.example/api/v1/courses/26429")
        raise AssertionError("downgrade redirect was accepted")
    except safe_http.RedirectRefused as exc:
        ok(exc.code == 302, "downgrade refusal status mismatch")


def test_host_case_port_subdomain_and_relative_redirects_are_refused() -> None:
    cases = ("HTTP://example.invalid/ok", "http://sub.127.0.0.1/ok", "/relative")
    with MockServer() as server:
        for location in cases:
            _expect_transport_error(
                lambda: _client(server)._get_strict(f"/redirect/302?to={urllib.parse.quote(location)}")
            )
    with MockServer() as origin, MockServer() as target:
        origin.set_target(target)
        _expect_transport_error(
            lambda: _client(origin)._get_strict(
                f"/redirect/302?to={urllib.parse.quote('http://127.0.0.1:' + str(target.httpd.server_port) + '/ok')}"
            )
        )
        ok(target.records == [], "port variation delivered a request")


def test_malformed_missing_relative_and_loop_redirects_are_refused() -> None:
    with MockServer() as server:
        for route in ("/malformed", "/no-location", "/relative", "/loop"):
            _expect_transport_error(lambda: _client(server)._get_strict(route))
            ok(len(server.records) >= 1, f"{route} was not attempted")


def test_environment_proxy_is_ignored_for_authenticated_canvas_requests() -> None:
    with MockServer() as proxy:
        env = {"HTTP_PROXY": proxy.base, "HTTPS_PROXY": proxy.base, "http_proxy": proxy.base, "https_proxy": proxy.base}
        with mock.patch.dict(os.environ, env, clear=False):
            client = CanvasReadOnly("http://127.0.0.1:1", TOKEN)
            _expect_transport_error(lambda: client._get_strict("/ok"))
        ok(proxy.records == [], "environment proxy received an authenticated Canvas request")


def test_authentication_failure_is_redacted() -> None:
    with MockServer() as server:
        exc = _expect_transport_error(lambda: _client(server)._get_strict("/auth-fail"), status=401)
        ok(TOKEN not in str(exc), "token leaked in auth failure")


def test_server_echoed_token_is_redacted() -> None:
    with MockServer() as server:
        exc = _expect_transport_error(lambda: _client(server)._get_strict("/echo-token"), status=500)
        ok(TOKEN not in str(exc), "token echoed by server leaked into exception")
        ok("[REDACTED]" in str(exc), "redaction marker is absent")


def test_connection_loss_fails_closed_without_retry() -> None:
    with MockServer() as server:
        _expect_transport_error(lambda: _client(server)._get_strict("/drop"))
        ok(len(server.records) == 1, "connection loss triggered a retry")


def test_same_origin_pagination_still_works() -> None:
    with MockServer() as server:
        items = _client(server).list_assignments(26429)
        ok([item["id"] for item in items] == [1, 2], "same-origin pagination failed")
        ok(len(server.records) == 2, "pagination request count mismatch")
        ok(all(record["authorization"] == f"Bearer {TOKEN}" for record in server.records), "pagination lost the token")


def test_cross_origin_pagination_link_is_refused() -> None:
    with MockServer() as origin, MockServer() as target:
        origin.set_target(target)
        origin.set_cross_link(True)
        _expect_transport_error(lambda: _client(origin).list_assignments(26429))
        ok(target.records == [], "cross-origin pagination link delivered a request")


def test_canonical_live_client_refuses_get_redirect() -> None:
    with MockServer() as origin, MockServer() as target:
        origin.set_target(target)
        with mock.patch.object(live_client_module, "_validate_course", lambda *args, **kwargs: None):
            client = live_client_module.Phase22LiveCanvasClient(origin.base, TOKEN)
            try:
                client.request("GET", "/api/v1/courses/26429/pages/redirect-me")
                raise AssertionError("canonical client followed a GET redirect")
            except live_client_module.CanvasTransportError as exc:
                ok(exc.status == 302, f"canonical client status mismatch: {exc.status}")
                ok(TOKEN not in str(exc), "canonical client leaked token in error")
                chain = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                ok(TOKEN not in chain, "canonical client leaked token in chained traceback")
        ok(target.records == [], "canonical client delivered a redirected GET")


def test_canonical_live_client_refuses_mutation_redirect() -> None:
    with MockServer() as origin, MockServer() as target:
        origin.set_target(target)
        with mock.patch.object(live_client_module, "_validate_course", lambda *args, **kwargs: None):
            client = live_client_module.Phase22LiveCanvasClient(origin.base, TOKEN)
            write_capability._mint(
                {"authorizationId": "rel-auth-" + "9" * 32},
                operation="UPDATE_PAGE_BODY", course_id=26429, page_id="798104",
                page_slug="q2w9-december-14-18-2026", before_state_sha256="0" * 64,
                html_sha256=hashlib.sha256(b"synthetic").hexdigest(),
                expected_published=True, expected_front_page=False,
                _token=write_capability._MINT_TOKEN,
            )
            write_capability.require_writer(
                course_id=26429, page_id="798104", before_state_sha256="0" * 64,
                expected_published=True, expected_front_page=False,
            )
            try:
                client.request("PUT", "/api/v1/courses/26429/pages/page_id:798104", {"wiki_page[body]": "synthetic"})
                raise AssertionError("canonical client followed a PUT redirect")
            except live_client_module.CanvasTransportError as exc:
                ok(exc.status == 307, f"canonical mutation status mismatch: {exc.status}")
            finally:
                write_capability.clear()
        ok(target.records == [], "canonical client delivered a redirected PUT")


def test_canonical_live_client_allows_head_without_body() -> None:
    with MockServer() as server:
        with mock.patch.object(live_client_module, "_validate_course", lambda *args, **kwargs: None):
            client = live_client_module.Phase22LiveCanvasClient(server.base, TOKEN)
            result = client.request("HEAD", "/api/v1/courses/26429")
        ok(result == {}, "HEAD response should be empty")
        ok(server.records[0]["method"] == "HEAD", "canonical HEAD method mismatch")


def test_live_inventory_refuses_redirect_and_cross_origin_pagination() -> None:
    with MockServer() as origin, MockServer() as target:
        origin.set_target(target)
        url = f"{origin.base}/redirect/302?to={urllib.parse.quote(target.base + '/ok')}"
        try:
            live_inventory._get_raw(origin.base, TOKEN, url)
            raise AssertionError("live inventory followed a redirect")
        except live_inventory.InventoryError as exc:
            chain = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            ok(TOKEN not in chain, "live inventory leaked token in traceback")
        ok(target.records == [], "live inventory delivered a redirected request")

    with MockServer() as origin, MockServer() as target:
        origin.set_target(target)
        origin.set_cross_link(True)
        try:
            live_inventory._paginate(origin.base, TOKEN, "/api/v1/courses/26429/assignments")
            raise AssertionError("live inventory followed a cross-origin pagination link")
        except live_inventory.InventoryError:
            pass
        ok(target.records == [], "live inventory delivered a cross-origin pagination request")


def test_url_and_secret_redaction_helpers() -> None:
    redacted = safe_http.redact_url("https://user:pass@canvas.example/api/v1/courses?access_token=secret#frag")
    ok("user" not in redacted and "pass" not in redacted, "userinfo survived URL redaction")
    ok("access_token" not in redacted and "secret" not in redacted, "query token survived URL redaction")
    ok(safe_http.redact_secret("Bearer " + TOKEN + " failed", TOKEN) == "Bearer [REDACTED] failed", "secret redaction failed")


def test_client_sources_do_not_print_authorization_or_tokens() -> None:
    paths = (
        REPO_ROOT / "scripts/canvas_llm_phase22/safe_http.py",
        REPO_ROOT / "scripts/canvas_llm_phase22/canvas_connection_manager.py",
        REPO_ROOT / "scripts/canvas_llm_intake/canvas_readonly.py",
    )
    offenders = []
    for path in paths:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if ("print(" in line or "logger." in line) and ("Authorization" in line or "self.token" in line or "Bearer" in line):
                offenders.append(f"{path.name}:{number}")
    ok(not offenders, f"token-bearing logging/printing found: {offenders}")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-M authenticated HTTP tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
