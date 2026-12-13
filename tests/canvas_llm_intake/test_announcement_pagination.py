#!/usr/bin/env python3
"""Announcement pagination regression tests for the read-only Canvas client.

Covers the duplicate-reconciliation hazard directly: an announcement inventory
must never be silently truncated, and every ambiguous pagination shape must
fail closed instead of returning a partial list.

Local loopback mock server only. No Canvas contact, no live mutation, no
bearer-token printing.
"""
from __future__ import annotations

import json
import sys
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.canvas_llm_intake.canvas_readonly import (  # noqa: E402
    MAX_LIST_PAGES,
    CanvasReadOnly,
    CanvasTransportError,
)

TOKEN = "pagination-synthetic-token-not-real-4b81"
ANNOUNCEMENT_PATH = "/api/v1/courses/26429/discussion_topics"
FAILURES: list[str] = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args) -> None:  # noqa: D401 - silence test server logs
        return

    def _json(self, code: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        server = self.server
        server.requests.append(self.path)  # type: ignore[attr-defined]
        parsed = urllib.parse.urlsplit(self.path)
        page = urllib.parse.parse_qs(parsed.query).get("page", ["1"])[0]
        spec = server.pages.get(page)  # type: ignore[attr-defined]

        if spec is None:
            self._json(404, {"error": "not found"})
            return
        if isinstance(spec, int):
            self._json(spec, {"error": "synthetic failure"})
            return

        items, link = spec
        headers: dict[str, str] = {}
        if link is not None:
            if isinstance(link, (list, tuple)):
                headers["Link"] = ", ".join(
                    f'<{self._expand(value)}>; rel="next"' for value in link
                )
            elif "<" in link:
                headers["Link"] = link
            else:
                headers["Link"] = f'<{self._expand(link)}>; rel="next"'
        self._json(200, items, headers)

    def _expand(self, value: str) -> str:
        return value.replace("{BASE}", f"http://127.0.0.1:{self.server.server_port}")


class MockServer:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.pages = {}  # type: ignore[attr-defined]
        self.httpd.requests = []  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_port}"

    @property
    def requests(self) -> list[str]:
        return self.httpd.requests  # type: ignore[attr-defined]

    def page(self, number: str, items: Any, next_link: Any = None) -> None:
        self.httpd.pages[number] = (items, next_link)  # type: ignore[attr-defined]

    def fail(self, number: str, status: int) -> None:
        self.httpd.pages[number] = status  # type: ignore[attr-defined]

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


def _expect_transport_error(func, *, contains: str | None = None) -> CanvasTransportError:
    try:
        func()
    except CanvasTransportError as exc:
        ok(TOKEN not in str(exc), "token leaked into exception text")
        chain = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        ok(TOKEN not in chain, "token leaked into chained traceback")
        if contains is not None:
            ok(contains in str(exc).lower(), f"expected {contains!r} in {exc!s}")
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"expected CanvasTransportError, got {type(exc).__name__}: {exc}") from exc
    raise AssertionError("expected CanvasTransportError, request succeeded")


def _announcement(index: int) -> dict[str, Any]:
    return {
        "id": 100000 + index,
        "title": f"Announcement {index}",
        "message": f"body {index}",
        "posted_at": "2026-12-01T13:00:00Z",
        "delayed_post_at": None,
        "published": True,
    }


# ---------------------------------------------------------------------------
# Core contract
# ---------------------------------------------------------------------------

def test_single_page_returns_every_item() -> None:
    with MockServer() as server:
        server.page("1", [_announcement(i) for i in range(26)])
        result = _client(server).list_announcements(26429)
        ok(len(result) == 26, f"expected 26, got {len(result)}")
        ok(len(server.requests) == 1, f"expected 1 request, got {len(server.requests)}")


def test_26_announcements_across_three_pages_are_all_returned() -> None:
    """The regression that motivated this suite: 26+ records, multiple pages."""
    with MockServer() as server:
        server.page("1", [_announcement(i) for i in range(10)],
                    f"{ANNOUNCEMENT_PATH}?only_announcements=true&per_page=100&page=2")
        server.page("2", [_announcement(i) for i in range(10, 20)],
                    f"{ANNOUNCEMENT_PATH}?only_announcements=true&per_page=100&page=3")
        server.page("3", [_announcement(i) for i in range(20, 26)])
        result = _client(server).list_announcements(26429)
        ok(len(result) == 26, f"expected 26 across 3 pages, got {len(result)}")
        ok([r["id"] for r in result] == [100000 + i for i in range(26)],
           "order or contents changed across pages")
        ok(len(server.requests) == 3, f"expected 3 requests, got {len(server.requests)}")


def test_absolute_same_origin_next_link_is_followed() -> None:
    with MockServer() as server:
        server.page("1", [_announcement(0)], "{BASE}" + ANNOUNCEMENT_PATH + "?page=2")
        server.page("2", [_announcement(1)])
        result = _client(server).list_announcements(26429)
        ok(len(result) == 2, f"expected 2, got {len(result)}")


def test_duplicate_id_with_identical_content_is_deduped() -> None:
    """Overlapping pages must not inflate the inventory."""
    with MockServer() as server:
        shared = _announcement(5)
        server.page("1", [_announcement(0), shared],
                    f"{ANNOUNCEMENT_PATH}?page=2")
        server.page("2", [shared, _announcement(6)])
        result = _client(server).list_announcements(26429)
        ok(len(result) == 3, f"expected 3 unique, got {len(result)}")


def test_duplicate_id_with_conflicting_content_fails_closed() -> None:
    with MockServer() as server:
        first = _announcement(5)
        second = dict(first, title="Conflicting title")
        server.page("1", [_announcement(0), first], f"{ANNOUNCEMENT_PATH}?page=2")
        server.page("2", [second])
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="conflicting duplicate"
        )


# ---------------------------------------------------------------------------
# Fail-closed pagination
# ---------------------------------------------------------------------------

def test_pagination_loop_is_detected() -> None:
    with MockServer() as server:
        loop = f"{ANNOUNCEMENT_PATH}?only_announcements=true&per_page=100"
        server.page("1", [_announcement(0)], loop)
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="loop"
        )


def test_page_cap_refuses_truncated_inventory() -> None:
    with MockServer() as server:
        for index in range(1, MAX_LIST_PAGES + 2):
            server.page(str(index), [_announcement(index)],
                        f"{ANNOUNCEMENT_PATH}?page={index + 1}")
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="truncated"
        )


def test_cross_origin_next_link_is_rejected() -> None:
    with MockServer() as server:
        server.page("1", [_announcement(0)], "http://127.0.0.1:1/api/v1/courses/26429/discussion_topics?page=2")
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="origin"
        )


def test_ambiguous_next_links_are_rejected() -> None:
    with MockServer() as server:
        server.page("1", [_announcement(0)],
                    [f"{ANNOUNCEMENT_PATH}?page=2", f"{ANNOUNCEMENT_PATH}?page=3"])
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="ambiguous"
        )


def test_unparseable_next_link_is_rejected() -> None:
    with MockServer() as server:
        server.page("1", [_announcement(0)], 'rel="next"; <broken')
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="unparseable"
        )


def test_non_list_payload_is_rejected() -> None:
    with MockServer() as server:
        server.page("1", {"not": "a list"})
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="expected list"
        )


def test_failure_on_later_page_never_returns_a_partial_inventory() -> None:
    """A mid-walk failure must raise, not return page 1 as if it were complete."""
    with MockServer() as server:
        server.page("1", [_announcement(i) for i in range(10)], f"{ANNOUNCEMENT_PATH}?page=2")
        server.fail("2", 500)
        _expect_transport_error(lambda: _client(server).list_announcements(26429))


def test_missing_id_is_rejected() -> None:
    with MockServer() as server:
        server.page("1", [{"title": "no id here"}])
        _expect_transport_error(
            lambda: _client(server).list_announcements(26429), contains="without an id"
        )


def test_empty_first_page_is_genuinely_empty() -> None:
    with MockServer() as server:
        server.page("1", [])
        ok(_client(server).list_announcements(26429) == [], "expected empty list")


def main() -> int:
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} announcement pagination tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
