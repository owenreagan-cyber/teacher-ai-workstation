#!/usr/bin/env python3
"""NS3-O write-capability boundary tests.

No Canvas contact. The canonical client's network boundary is patched. These
tests prove a direct writer/client call cannot write with only environment
variables and a token; the executor's consumed signed capability is required.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.canvas_llm_deploy.client import LiveDeployClient
from scripts.canvas_llm_phase22 import canvas_connection_manager as transport
from scripts.canvas_llm_phase22 import safe_http
from scripts.newsletter_studio.publishing import models, production_release, write_capability

COURSE = 26429
PAGE_ID = "798104"
SLUG = "q2w9-december-14-18-2026"
BEFORE = "<p>synthetic before</p>"
HTML = "<p>signed candidate body</p>"
AUTH = {"authorizationId": "rel-auth-" + "e" * 32}


def ok(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def arm(*, course_id: int = COURSE, page_id: str = PAGE_ID, slug: str = SLUG, html: str = HTML) -> None:
    write_capability._mint(
        AUTH, operation="UPDATE_PAGE_BODY", course_id=course_id, page_id=page_id,
        page_slug=slug, before_state_sha256=models.sha_text(BEFORE),
        html_sha256=models.sha_text(html),
        expected_published=True, expected_front_page=False,
        _token=write_capability._MINT_TOKEN,
    )


def fake_network(*args, **kwargs):
    raise AssertionError("network must not be reached")


class FakeResponse:
    def __init__(self, payload: str):
        self._payload = payload.encode("utf-8")
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def read(self):
        return self._payload


def test_writer_requires_capability_context() -> None:
    class FakeClient:
        transport = "live"
        def __init__(self):
            self.puts = []
            self.body = BEFORE
        def get_page(self, course_id, page_id):
            return {"page_id": PAGE_ID, "url": SLUG, "title": "Synthetic", "body": self.body, "published": True, "front_page": False}
        def update_page(self, *args, **kwargs):
            self.puts.append(kwargs)
            self.body = kwargs.get("body")
            return {"page_id": PAGE_ID, "url": SLUG, "title": "Synthetic", "body": self.body, "published": True, "front_page": False}

    writer = object.__new__(production_release.TrustedLivePageBodyWriter)
    client = FakeClient()
    writer._client = client
    try:
        writer.update_page_body(COURSE, PAGE_ID, "<p>new</p>", expected_before_sha256=models.sha_text(BEFORE), expected_published=True)
        ok(False, "direct writer wrote without a capability")
    except write_capability.WriteCapabilityError as exc:
        ok(exc.code == "RELEASE_CAPABILITY_REQUIRED", f"writer refusal code: {exc.code}")
    ok(client.puts == [], "direct writer reached the fake client without capability")

    arm()
    try:
        writer.update_page_body(COURSE, PAGE_ID, "<p>new</p>", expected_before_sha256=models.sha_text(BEFORE), expected_published=True)
        ok(len(client.puts) == 1, "writer did not perform exactly one fake PUT with capability")
        try:
            writer.update_page_body(COURSE, PAGE_ID, "<p>newer</p>", expected_before_sha256=models.sha_text("<p>new</p>"), expected_published=True)
            ok(False, "writer reused a consumed capability")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "RELEASE_CAPABILITY_CONSUMED", f"writer reuse code: {exc.code}")
    finally:
        write_capability.clear()


def test_canonical_client_requires_writer_consumed_capability() -> None:
    client = transport.Phase22LiveCanvasClient("https://synthetic.invalid", "synthetic-token-not-real")
    with mock.patch.object(safe_http, "open_authenticated", fake_network):
        try:
            client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", {"wiki_page[body]": HTML})
            ok(False, "direct canonical client wrote without capability")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "RELEASE_CAPABILITY_REQUIRED", f"client refusal code: {exc.code}")

        arm()
        try:
            client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", {"wiki_page[body]": HTML})
            ok(False, "client accepted a minted context without the trusted writer")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "RELEASE_CAPABILITY_REQUIRED", f"client writer-required code: {exc.code}")
        finally:
            write_capability.clear()


def test_canonical_client_allows_exactly_one_writer_consumed_put() -> None:
    client = transport.Phase22LiveCanvasClient("https://synthetic.invalid", "synthetic-token-not-real")
    calls = []
    def fake_open(request, *, timeout=30):
        calls.append(request)
        return FakeResponse('{"id": "798104"}')
    arm()
    try:
        write_capability.require_writer(
            course_id=COURSE, page_id=PAGE_ID, before_state_sha256=models.sha_text(BEFORE),
            expected_published=True, expected_front_page=False,
        )
        with mock.patch.object(safe_http, "open_authenticated", fake_open):
            result = client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", {"wiki_page[body]": HTML})
            ok(result.get("id") == "798104", "canonical client did not return the fake response")
            ok(len(calls) == 1, "canonical client did not perform exactly one fake PUT")
            try:
                client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", {"wiki_page[body]": HTML})
                ok(False, "canonical client reused a consumed capability")
            except write_capability.WriteCapabilityError as exc:
                ok(exc.code == "RELEASE_CAPABILITY_CONSUMED", f"client reuse code: {exc.code}")
    finally:
        write_capability.clear()


def test_capability_rejects_wrong_course_page_and_operation() -> None:
    for label, course_id, page_id in (
        ("wrong course", 26404, PAGE_ID),
        ("wrong page", COURSE, "798102"),
    ):
        arm()
        try:
            write_capability.require_writer(
                course_id=course_id, page_id=page_id, before_state_sha256=models.sha_text(BEFORE),
                expected_published=True, expected_front_page=False,
            )
            ok(False, f"{label} was accepted")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "OPERATION_NOT_AUTHORIZED", f"{label} code: {exc.code}")
        finally:
            write_capability.clear()

    arm()
    try:
        write_capability.require_writer(
            course_id=COURSE, page_id=PAGE_ID, before_state_sha256=models.sha_text(BEFORE),
            expected_published=True, expected_front_page=False,
        )
        client = transport.Phase22LiveCanvasClient("https://synthetic.invalid", "synthetic-token-not-real")
        with mock.patch.object(safe_http, "open_authenticated", fake_network):
            try:
                client.request("PUT", f"/api/v1/courses/{COURSE}/front_page", {"wiki_page[front_page]": "true"})
                ok(False, "front-page PUT was accepted under PAGE_BODY_UPDATE")
            except write_capability.WriteCapabilityError as exc:
                ok(exc.code == "OPERATION_NOT_AUTHORIZED", f"front-page code: {exc.code}")
    finally:
        write_capability.clear()


def test_mint_is_not_public_and_unsigned_consume_cannot_arm() -> None:
    import inspect
    from scripts.newsletter_studio.publishing import production_release, release_authority

    ok(not hasattr(write_capability, "mint"), "write_capability exposes a public mint function")
    try:
        write_capability._mint(
            AUTH, operation="UPDATE_PAGE_BODY", course_id=COURSE, page_id=PAGE_ID,
            page_slug=SLUG, before_state_sha256=models.sha_text(BEFORE),
            expected_published=True, expected_front_page=False,
        )
        ok(False, "private mint accepted a caller without the module token")
    except write_capability.WriteCapabilityError:
        pass

    consume_params = inspect.signature(release_authority.consume_signed_authorization).parameters
    ok("arm_write_capability" not in consume_params, "public consume exposes capability arming")
    ok("public_key_path" not in consume_params, "public consume exposes a caller key")
    ok("replay_authority" not in consume_params, "public consume exposes a caller replay authority")

    executor_params = inspect.signature(production_release.execute_page_body_release).parameters
    ok("public_key_path" not in executor_params, "public executor exposes a caller key")
    ok("replay_authority" not in executor_params, "public executor exposes a caller replay authority")

    try:
        release_authority.consume_signed_authorization(
            {"authorizationId": "rel-auth-" + "f" * 32, "operation": "UPDATE_PAGE_BODY"},
        )
        ok(False, "unsigned public consume succeeded")
    except models.PublishingError as exc:
        ok(exc.code == "RELEASE_NOT_AUTHORIZED", f"unsigned consume code: {exc.code}")
    ok(write_capability.current_snapshot() is None, "unsigned consume left a capability context")


def test_page_put_cannot_change_title_or_published_state() -> None:
    client = transport.Phase22LiveCanvasClient("https://synthetic.invalid", "synthetic-token-not-real")
    for data, label in (
        ({"wiki_page[body]": HTML, "wiki_page[title]": "TITLE-CHANGED"}, "title"),
        ({"wiki_page[body]": HTML, "wiki_page[published]": "false"}, "published"),
        ({"wiki_page[body]": HTML, "wiki_page[front_page]": "true"}, "front-page field"),
    ):
        arm()
        try:
            write_capability.require_writer(
                course_id=COURSE, page_id=PAGE_ID, before_state_sha256=models.sha_text(BEFORE),
                expected_published=True, expected_front_page=False,
            )
            with mock.patch.object(safe_http, "open_authenticated", fake_network):
                try:
                    client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", data)
                    ok(False, f"page PUT changed {label}")
                except write_capability.WriteCapabilityError as exc:
                    ok(exc.code == "OPERATION_NOT_AUTHORIZED", f"{label} field code: {exc.code}")
        finally:
            write_capability.clear()


def test_capability_snapshot_is_immutable() -> None:
    arm()
    try:
        snapshot = write_capability.current_snapshot()
        snapshot["clientConsumed"] = True
        ok(write_capability.current_snapshot()["clientConsumed"] is False, "diagnostic snapshot mutated the capability")
        write_capability.require_writer(
            course_id=COURSE, page_id=PAGE_ID, before_state_sha256=models.sha_text(BEFORE),
            expected_published=True, expected_front_page=False,
        )
        ok(write_capability.current_snapshot()["writerConsumed"] is True, "writer did not consume the real context")
    finally:
        write_capability.clear()


def test_direct_live_deploy_client_update_is_blocked() -> None:
    env = {
        "CANVAS_LLM_DEPLOYMENT_MODE": "live",
        "CANVAS_LLM_LIVE_Q1W2_APPROVED": "1",
        "CANVAS_BASE_URL": "https://synthetic.invalid",
        "CANVAS_TOKEN": "synthetic-token-not-real",
    }
    with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(safe_http, "open_authenticated", fake_network):
        client = LiveDeployClient()
        try:
            client.update_page(COURSE, PAGE_ID, body="<p>direct</p>", published=True)
            ok(False, "direct LiveDeployClient page update wrote without capability")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "RELEASE_CAPABILITY_REQUIRED", f"direct client code: {exc.code}")


def test_capability_rejects_bare_numeric_path_and_unsigned_body() -> None:
    client = transport.Phase22LiveCanvasClient("https://synthetic.invalid", "synthetic-token-not-real")
    calls = []

    def fake_open(request, *, timeout=30):
        calls.append(request)
        return FakeResponse(f'{{"id": "{PAGE_ID}"}}')

    arm()
    try:
        write_capability.require_writer(
            course_id=COURSE, page_id=PAGE_ID, before_state_sha256=models.sha_text(BEFORE),
            expected_published=True, expected_front_page=False,
        )
        with mock.patch.object(safe_http, "open_authenticated", fake_open):
            try:
                client.request("PUT", f"/api/v1/courses/{COURSE}/pages/{PAGE_ID}", {"wiki_page[body]": HTML})
                ok(False, "bare numeric page path was accepted")
            except write_capability.WriteCapabilityError as exc:
                ok(exc.code == "OPERATION_NOT_AUTHORIZED", f"bare path code: {exc.code}")
            try:
                client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", {"wiki_page[body]": "<p>attacker</p>"})
                ok(False, "unsigned body was accepted")
            except write_capability.WriteCapabilityError as exc:
                ok(exc.code == "OPERATION_NOT_AUTHORIZED", f"unsigned body code: {exc.code}")
            result = client.request("PUT", f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}", {"wiki_page[body]": HTML})
            ok(result.get("id") == PAGE_ID, "explicit page_id path with the signed body was not accepted")
            ok(len(calls) == 1, "refused attempts reached the network")
    finally:
        write_capability.clear()


def test_require_writer_requires_the_signed_before_state() -> None:
    arm()
    try:
        try:
            write_capability.require_writer(
                course_id=COURSE, page_id=PAGE_ID,
                expected_published=True, expected_front_page=False,
            )
            ok(False, "require_writer accepted a missing before-state")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "OPERATION_NOT_AUTHORIZED", f"missing before-state code: {exc.code}")
    finally:
        write_capability.clear()


def test_aborted_write_does_not_unlock_client_put() -> None:
    class ChangingClient:
        transport = "live"
        def get_page(self, course_id, page_id):
            return {"page_id": PAGE_ID, "url": SLUG, "title": "Synthetic", "body": "<p>changed before write</p>", "published": True, "front_page": False}
        def update_page(self, *args, **kwargs):
            raise AssertionError("aborted write reached the client PUT")

    writer = object.__new__(production_release.TrustedLivePageBodyWriter)
    writer._client = ChangingClient()
    arm()
    try:
        try:
            writer.update_page_body(
                COURSE, PAGE_ID, HTML,
                expected_before_sha256=models.sha_text(BEFORE),
                expected_published=True, expected_front_page=False,
            )
            ok(False, "a changed live page was written")
        except production_release.BeforeStateChanged:
            pass
        snapshot = write_capability.current_snapshot()
        ok(snapshot is not None and snapshot["writerConsumed"] is False, "aborted write consumed the writer grant")
        try:
            write_capability.require_client(
                method="PUT", path=f"/api/v1/courses/{COURSE}/pages/page_id:{PAGE_ID}",
                data={"wiki_page[body]": HTML},
            )
            ok(False, "aborted write unlocked the client PUT")
        except write_capability.WriteCapabilityError as exc:
            ok(exc.code == "RELEASE_CAPABILITY_REQUIRED", f"aborted client code: {exc.code}")
    finally:
        write_capability.clear()


def test_mint_requires_candidate_html_hash() -> None:
    try:
        write_capability._mint(
            AUTH, operation="UPDATE_PAGE_BODY", course_id=COURSE, page_id=PAGE_ID,
            page_slug=SLUG, before_state_sha256=models.sha_text(BEFORE),
            expected_published=True, expected_front_page=False,
            _token=write_capability._MINT_TOKEN,
        )
        ok(False, "mint accepted a capability without a candidate HTML hash")
    except write_capability.WriteCapabilityError as exc:
        ok(exc.code == "RELEASE_CAPABILITY_REQUIRED", f"mint html code: {exc.code}")
    finally:
        write_capability.clear()


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    failures = []
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            import traceback
            failures.append(f"{test.__name__}: {type(exc).__name__}: {exc}")
            traceback.print_exc()
        finally:
            write_capability.clear()
    if failures:
        print(f"FAIL {len(failures)} issue(s):")
        for item in failures:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-O write-capability boundary tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
