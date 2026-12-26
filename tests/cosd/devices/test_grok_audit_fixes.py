"""Regression tests for the Grok audit fixes: queue permissions, strict Content-Length, stream keep-alive."""
from __future__ import annotations

import http.client
import socket
import threading
import unittest

from device_support import DeviceStateTest, http_json_auth

from cosd.httputil import BadContentLength, content_length


class _Headers(dict):
    def get_all(self, key):
        return [v for k, v in self.items() if k.lower() == key.lower()]

    def get(self, key, default=None):  # case-insensitive like http.client's message
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


class ContentLengthParsing(unittest.TestCase):
    def test_missing_and_empty_mean_zero(self):
        self.assertEqual(content_length(_Headers()), 0)
        self.assertEqual(content_length(_Headers({"Content-Length": ""})), 0)

    def test_plain_numbers_pass(self):
        self.assertEqual(content_length(_Headers({"Content-Length": "17"})), 17)
        self.assertEqual(content_length(_Headers({"Content-Length": " 17 "})), 17)

    def test_two_content_length_headers_are_refused(self):
        class Doubled:
            def get_all(self, key):
                return ["0", "50"]

            def get(self, key, default=None):
                return "0"

        with self.assertRaises(BadContentLength):
            content_length(Doubled())

    def test_bad_values_are_refused(self):
        for bad in ("-1", "abc", "1.5", "+5", "0x10", "1" * 40, "١٢٣"):
            with self.assertRaises(BadContentLength, msg=bad):
                content_length(_Headers({"Content-Length": bad}))


class QueueControlNeedsAdministration(DeviceStateTest):
    PROFILES = ("personal", "partner", "school", "read_only", "capture_only")

    def setUp(self):
        super().setUp()
        self.srv = self.start_server()

    def tearDown(self):
        self.srv.stop()
        super().tearDown()

    def _call(self, token, path, method="POST", scheme="Chief-Device"):
        return http_json_auth(self.srv.port, path, authorization=f"{scheme} {token}", method=method, body={} if method == "POST" else None)

    def test_only_the_owner_can_pause_or_resume(self):
        for profile in self.PROFILES:
            _, issued = self.make_device(device_profile=profile, display_name=f"dev-{profile}")
            for path in ("/v1/queue/pause", "/v1/queue/resume", "/v1/queue/anything-new"):
                status, _ = self._call(issued.token, path)
                self.assertEqual(status, 403, f"{profile} {path}")
        status, body = self._call(self.srv.token, "/v1/queue/pause", scheme="Bearer")
        self.assertEqual(status, 200, body)
        status, body = self._call(self.srv.token, "/v1/queue/resume", scheme="Bearer")
        self.assertEqual(status, 200, body)

    def test_reading_the_queue_is_still_allowed_for_readers(self):
        _, issued = self.make_device(device_profile="read_only", display_name="reader")
        status, _ = self._call(issued.token, "/v1/queue", method="GET")
        self.assertEqual(status, 200)

    def test_unknown_non_get_actions_are_not_plain_reads(self):
        _, issued = self.make_device(device_profile="read_only", display_name="reader2")
        status, _ = self._call(issued.token, "/v1/tasks/" + "a" * 32 + "/mystery")
        self.assertEqual(status, 403)


class BadContentLengthIsRefusedFast(DeviceStateTest):
    def setUp(self):
        super().setUp()
        self.srv = self.start_server()

    def tearDown(self):
        self.srv.stop()
        super().tearDown()

    def _raw(self, path, length_value):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=4)
        conn.putrequest("POST", path)
        conn.putheader("Authorization", f"Bearer {self.srv.token}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", length_value)
        conn.endheaders()
        try:
            resp = conn.getresponse()
            return resp.status
        finally:
            conn.close()

    def test_negative_and_garbage_lengths_get_400_not_a_hang(self):
        for path in ("/v1/ask", "/v1/ask/stream", "/v1/tasks", "/v1/devices"):
            for bad in ("-1", "abc"):
                self.assertEqual(self._raw(path, bad), 400, f"{path} {bad}")


class EventStreamKeepAlive(DeviceStateTest):
    def test_idle_stream_sends_a_ping_and_frees_its_slot_when_the_client_vanishes(self):
        import cosd.server as server

        old = (server.SSE_TICK_S, server.SSE_HEARTBEAT_S)
        server.SSE_TICK_S, server.SSE_HEARTBEAT_S = 0.05, 0.1
        self.addCleanup(lambda: setattr(server, "SSE_TICK_S", old[0]) or setattr(server, "SSE_HEARTBEAT_S", old[1]))
        srv = self.start_server()
        self.addCleanup(srv.stop)

        sock = socket.create_connection(("127.0.0.1", srv.port), timeout=4)
        sock.sendall(f"GET /v1/events HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {srv.token}\r\n\r\n".encode())
        seen = b""
        while b": ping" not in seen:
            chunk = sock.recv(4096)
            self.assertTrue(chunk, "stream closed before any ping")
            seen += chunk
        # Vanish without a goodbye (reset), then the server must notice on a later ping and free the slot.
        import struct

        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()
        httpd = None
        for obj in __import__("gc").get_objects():
            if isinstance(obj, server.ThreadingHTTPServer) and getattr(obj, "_sse_clients", None) is not None:
                if obj.server_address[1] == srv.port:
                    httpd = obj
        self.assertIsNotNone(httpd)
        deadline = __import__("time").monotonic() + 4
        while __import__("time").monotonic() < deadline and httpd._sse_clients != 0:
            __import__("time").sleep(0.05)
        self.assertEqual(httpd._sse_clients, 0)


if __name__ == "__main__":
    unittest.main()
