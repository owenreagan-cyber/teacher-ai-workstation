#!/usr/bin/env python3
"""NS3-T live transport and production authorization tests.

These tests drive the *actual* ``Week9LiveCanvas`` production transport against
an isolated local HTTP server that emulates the Canvas endpoints. They assert
HTTP method, path, form fields, and headers, so a passing run is evidence that
the production transport serializes real Canvas traffic correctly — not merely
that an in-memory model works.

The pinned-key verification path is exercised by redirecting the module's
``PUBLIC_KEY_PATH`` to a synthetic key for the duration of a test. Production
code has no parameter that can make that substitution.

No real Canvas endpoint is contacted and no owner key or Keychain item is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

(REPO / ".local" / "tmp").mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="ns3t-test-", dir=str(REPO / ".local" / "tmp")))
os.environ["NEWSLETTER_STUDIO_HOME"] = str(WORK / "studio")

from scripts.newsletter_studio.publishing import (  # noqa: E402
    release_scope as scope_module,
    replay_authority,
    week9_artifact,
    week9_live_authority as auth,
    week9_live_release as release,
    week9_live_transport as live,
    week9_stage_a as stage_a_policy,
)
from scripts.newsletter_studio.publishing.models import sha_payload, sha_text  # noqa: E402

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
COURSE = 26404
NONCE = "owner-approval-nonce-0123456789"
REAL_PUBLIC = REPO / "config/curriculum/canvas/production-release-authorization-public-key.pem"
PNG = b"\x89PNG\r\n\x1a\n" + b"approved-image-bytes" * 8


def _json_bytes(payload) -> bytes:
    return json.dumps(payload).encode("utf-8")


class FakeCanvasState:
    def __init__(self) -> None:
        self.pages: dict[int, dict[str, dict]] = {}
        self.front_pages: dict[int, str] = {}
        self.folders: dict[int, list[dict]] = {}
        self.files: dict[int, dict[str, dict]] = {}
        self.file_bytes: dict[str, bytes] = {}
        self.assignments: dict[int, list[dict]] = {}
        self.groups: dict[int, list[dict]] = {}
        self.topics: dict[int, dict[str, dict]] = {}
        self.requests: list[dict] = []
        self.behaviors: dict[str, object] = {}
        self._next_file = 7001
        self._next_assignment = 5001
        self._next_folder = 9001
        self._next_topic = 4001
        self._pending_uploads: dict[str, dict] = {}

    def seed_page(self, course: int, page_id: str, *, slug: str, title: str, body: str,
                  published: bool = True, front_page: bool = False,
                  locked_for_user: bool = False,
                  updated_at: str | None = "2026-12-12T11:00:00Z") -> None:
        self.pages.setdefault(course, {})[page_id] = {
            "page_id": page_id, "url": slug, "title": title, "body": body,
            "published": published, "front_page": front_page,
            "locked_for_user": locked_for_user,
            "updated_at": updated_at,
        }
        if front_page:
            self.front_pages[course] = page_id

    def seed_folder(self, course: int, folder_id: int, full_name: str, parent_id: int | None = None) -> None:
        self.folders.setdefault(course, []).append(
            {"id": folder_id, "course_id": course, "full_name": full_name, "parent_folder_id": parent_id}
        )

    def seed_group(self, course: int, group_id: int, name: str) -> None:
        self.groups.setdefault(course, []).append({"id": group_id, "name": name})


class FakeCanvasHandler(BaseHTTPRequestHandler):
    state: FakeCanvasState
    base_url = ""

    def setup(self):  # noqa: D401
        super().setup()
        self.state = self.server.state

    def log_message(self, *args):  # noqa: ANN002
        return

    # ---- helpers ------------------------------------------------------
    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _send(self, status: int, payload=None, *, raw: bytes | None = None,
              headers: dict[str, str] | None = None) -> None:
        body = raw if raw is not None else _json_bytes(payload if payload is not None else {})
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self, body: bytes) -> None:
        self.state.requests.append({
            "method": self.command,
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "body": body,
        })

    # ---- routing ------------------------------------------------------
    def do_GET(self):  # noqa: N802
        self._record(b"")
        path = urllib.parse.urlsplit(self.path).path
        for pattern, handler in self._gets():
            match = re.match(pattern, path)
            if match:
                return handler(match)
        self._send(404, {"error": "not found", "path": path})

    def do_POST(self):  # noqa: N802
        body = self._read_body()
        self._record(body)
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/upload/"):
            return self._complete_upload(path, body)
        for pattern, handler in self._posts():
            match = re.match(pattern, path)
            if match:
                return handler(match, body)
        self._send(404, {"error": "not found", "path": path})

    def do_PUT(self):  # noqa: N802
        body = self._read_body()
        self._record(body)
        path = urllib.parse.urlsplit(self.path).path
        for pattern, handler in self._puts():
            match = re.match(pattern, path)
            if match:
                return handler(match, body)
        self._send(404, {"error": "not found", "path": path})

    def _gets(self):
        return [
            (r"^/api/v1/courses/(\d+)/pages/page_id:(\d+)$", self._get_page),
            (r"^/api/v1/courses/(\d+)/front_page$", self._get_front_page),
            (r"^/api/v1/courses/(\d+)/folders$", self._list_folders),
            (r"^/api/v1/courses/(\d+)/files$", self._list_files),
            (r"^/api/v1/courses/(\d+)/files/(\d+)/download$", self._download_file),
            (r"^/api/v1/courses/(\d+)/files/(\d+)$", self._get_file),
            (r"^/api/v1/courses/(\d+)/assignment_groups$", self._groups),
            (r"^/api/v1/courses/(\d+)/assignments/(\d+)$", self._get_assignment),
            (r"^/api/v1/courses/(\d+)/assignments$", self._list_assignments),
            (r"^/api/v1/courses/(\d+)/discussion_topics/(\d+)$", self._get_topic),
            (r"^/api/v1/courses/(\d+)/discussion_topics$", self._list_topics),
            (r"^/signed/(\d+)$", self._signed_file),
            (r"^/files/(\d+)$", self._file_url_download),
        ]

    def _posts(self):
        return [
            (r"^/api/v1/courses/(\d+)/folders$", self._create_folder),
            (r"^/api/v1/courses/(\d+)/files$", self._initiate_upload),
            (r"^/api/v1/courses/(\d+)/assignments$", self._create_assignment),
            (r"^/api/v1/courses/(\d+)/discussion_topics$", self._create_topic),
        ]

    def _puts(self):
        return [
            (r"^/api/v1/courses/(\d+)/pages/page_id:(\d+)$", self._put_page),
            (r"^/api/v1/courses/(\d+)/discussion_topics/(\d+)$", self._put_topic),
        ]

    # ---- pages --------------------------------------------------------
    def _get_page(self, match):
        course, page_id = int(match.group(1)), match.group(2)
        page = self.state.pages.get(course, {}).get(page_id)
        if not page:
            return self._send(404, {"error": "page not found"})
        self._send(200, page)

    def _put_page(self, match, body):
        course, page_id = int(match.group(1)), match.group(2)
        page = self.state.pages.get(course, {}).get(page_id)
        if not page:
            return self._send(404, {"error": "page not found"})
        fields = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
        if self.state.behaviors.get("fail_page_put_before_apply"):
            return self._send(500, {"error": "request interrupted"})
        if "wiki_page[body]" in fields:
            page["body"] = fields["wiki_page[body]"][0]
            if self.state.behaviors.get("sanitize_page_body"):
                page["body"] = (
                    '<link rel="stylesheet" href="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.css">'
                    + page["body"].replace("-webkit-text-size-adjust:100%;", "")
                    .replace(";break-inside:avoid;page-break-inside:avoid", "")
                    .replace("opacity:0.75;", "")
                )
                page["body"] = page["body"].replace(
                    "/files/", f"/courses/{course}/files/"
                )
            if self.state.behaviors.get("corrupt_page_body"):
                page["body"] = page["body"].replace("approved", "different")
            before = str(page.get("updated_at") or "")
            current = datetime.now(timezone.utc)
            try:
                before_dt = datetime.fromisoformat(before.replace("Z", "+00:00"))
            except ValueError:
                before_dt = None
            if before_dt is not None and current <= before_dt:
                current = before_dt + timedelta(seconds=1)
            page["updated_at"] = current.strftime("%Y-%m-%dT%H:%M:%SZ")
            if self.state.behaviors.get("lock_page_after_put"):
                page["locked_for_user"] = True
            if self.state.behaviors.get("clear_updated_at_after_put"):
                page["updated_at"] = None
            if self.state.behaviors.get("rewind_timestamp_after_put"):
                page["updated_at"] = "2026-12-12T10:00:00Z"
        if fields.get("wiki_page[front_page]", ["false"])[0] == "true":
            for other in self.state.pages[course].values():
                other["front_page"] = other["page_id"] == page_id
            self.state.front_pages[course] = page_id
        if self.state.behaviors.get("move_front_page_after_put"):
            other_id = next(
                (pid for pid in self.state.pages.get(course, {}) if pid != page_id), None
            )
            if other_id:
                for other in self.state.pages[course].values():
                    other["front_page"] = other["page_id"] == other_id
                self.state.front_pages[course] = other_id
        if self.state.behaviors.get("mutate_then_fail"):
            return self._send(500, {"error": "ambiguous"})
        self._send(200, page)

    def _get_front_page(self, match):
        course = int(match.group(1))
        page = self.state.pages.get(course, {}).get(self.state.front_pages.get(course, ""))
        if not page:
            return self._send(404, {"error": "no front page"})
        self._send(200, page)

    # ---- folders ------------------------------------------------------
    def _list_folders(self, match):
        self._send(200, self.state.folders.get(int(match.group(1)), []))

    def _create_folder(self, match, body):
        course = int(match.group(1))
        fields = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
        parent = fields.get("parent_folder_id", [None])[0]
        name = fields["name"][0]
        ignored = self.state.behaviors.get("ignore_parent_for") or []
        if name in ignored:
            parent = None
        parent_name = ""
        if parent:
            for folder in self.state.folders.get(course, []):
                if str(folder["id"]) == str(parent):
                    parent_name = folder["full_name"] + "/"
        elif name in ignored:
            # Emulate Canvas silently placing the folder under "unfiled".
            unfiled = next(
                (f for f in self.state.folders.get(course, [])
                 if str(f.get("full_name", "")).lower().endswith("/unfiled")
                 or str(f.get("full_name", "")).lower() == "course files/unfiled"),
                None,
            )
            if unfiled:
                parent = unfiled["id"]
                parent_name = unfiled["full_name"] + "/"
        folder = {"id": self.state._next_folder, "course_id": course,
                  "full_name": f"{parent_name}{name}", "parent_folder_id": parent}
        mode = self.state.behaviors.get("folder_response")
        if mode == "context":
            folder.pop("course_id", None)
            folder["context_id"] = course
            folder["context_type"] = "Course"
        elif mode == "omit_owner":
            folder.pop("course_id", None)
        elif mode == "wrong_context":
            folder["context_id"] = course + 1
            folder["context_type"] = "Course"
        elif mode == "wrong_context_only":
            folder.pop("course_id", None)
            folder["context_id"] = course + 1
            folder["context_type"] = "Course"
        elif mode == "conflicting_context":
            folder["context_id"] = course + 1
            folder["context_type"] = "Course"
        elif mode == "group_context":
            folder["context_type"] = "Group"
        self.state._next_folder += 1
        self.state.folders.setdefault(course, []).append(folder)
        if self.state.behaviors.get("folder_mutate_then_fail"):
            return self._send(500, {"error": "ambiguous folder write"})
        self._send(201, folder)

    # ---- files --------------------------------------------------------
    def _initiate_upload(self, match, body):
        course = int(match.group(1))
        fields = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
        token = f"tok{self.state._next_file}"
        self.state._pending_uploads[token] = {
            "course": course,
            "name": fields["name"][0],
            "size": int(fields["size"][0]),
            "mime": fields["content_type"][0],
            "folder_id": fields.get("parent_folder_id", [None])[0],
        }
        if self.state.behaviors.get("upload_redirect_evil"):
            return self._send(201, {
                "id": None,
                "upload_url": "https://evil.example.com/steal",
                "upload_params": {"token": token},
            })
        self._send(201, {
            "id": None,
            "upload_url": f"{self.base_url}/upload/{token}",
            "upload_params": {"token": token, "policy": "signed"},
        })

    def _complete_upload(self, path, body):
        token = path.rsplit("/", 1)[-1]
        pending = self.state._pending_uploads.get(token)
        if not pending:
            return self._send(404, {"error": "unknown upload token"})
        if self.state.behaviors.get("interrupt_upload"):
            return self._send(500, {"error": "storage failed"})
        boundary = self.headers.get("Content-Type", "").split("boundary=", 1)[-1]
        file_data = b""
        for part in body.split(b"--" + boundary.encode()):
            if b'name="file"' in part:
                file_data = part.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0]
        recorded = self.state.requests[-1]
        if "authorization" in recorded["headers"]:
            return self._send(400, {"error": "token leaked to storage"})
        file_id = str(self.state._next_file)
        self.state._next_file += 1
        stored = file_data + b"x" if self.state.behaviors.get("corrupt_download") else file_data
        self.state.file_bytes[file_id] = stored
        record = {
            "id": file_id,
            "display_name": pending["name"],
            "filename": pending["name"],
            "content_type": pending["mime"],
            "size": len(file_data),
            "folder_id": pending["folder_id"],
            "url": f"{self.base_url}/files/{file_id}",
        }
        self.state.files.setdefault(pending["course"], {})[file_id] = record
        if self.state.behaviors.get("upload_redirect_signed"):
            return self._send(302, {}, headers={"Location": f"{self.base_url}/signed/{file_id}"})
        self._send(201, record)

    def _signed_file(self, match):
        file_id = match.group(1)
        for course_files in self.state.files.values():
            if file_id in course_files:
                return self._send(201, course_files[file_id])
        self._send(404, {"error": "file not found"})

    def _get_file(self, match):
        course, file_id = int(match.group(1)), match.group(2)
        record = self.state.files.get(course, {}).get(file_id)
        if not record:
            return self._send(404, {"error": "file not found"})
        self._send(200, record)

    def _file_url_download(self, match):
        file_id = match.group(1)
        data = self.state.file_bytes.get(file_id)
        if data is None:
            return self._send(404, {"error": "file not found"})
        self._send(200, raw=data, headers={"Content-Type": "application/octet-stream"})

    def _list_files(self, match):
        self._send(200, list(self.state.files.get(int(match.group(1)), {}).values()))

    def _download_file(self, match):
        file_id = match.group(2)
        data = self.state.file_bytes.get(file_id)
        if data is None:
            return self._send(404, {"error": "file not found"})
        self._send(200, raw=data, headers={"Content-Type": "application/octet-stream"})

    # ---- assignments --------------------------------------------------
    def _groups(self, match):
        self._send(200, self.state.groups.get(int(match.group(1)), []))

    def _list_assignments(self, match):
        course = int(match.group(1))
        items = self.state.assignments.get(course, [])
        if self.state.behaviors.get("paginate_assignments"):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            page = int(query.get("page", ["1"])[0])
            per_page = 2
            chunk = items[(page - 1) * per_page: page * per_page]
            headers = {}
            if page * per_page < len(items):
                headers["Link"] = (
                    f'<{self.base_url}/api/v1/courses/{course}/assignments'
                    f'?page={page + 1}&per_page={per_page}>; rel="next"'
                )
            return self._send(200, chunk, headers=headers)
        self._send(200, items)

    def _get_assignment(self, match):
        course, assignment_id = int(match.group(1)), match.group(2)
        for item in self.state.assignments.get(course, []):
            if str(item["id"]) == assignment_id:
                return self._send(200, item)
        self._send(404, {"error": "assignment not found"})

    def _create_assignment(self, match, body):
        course = int(match.group(1))
        fields = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
        record = {
            "id": self.state._next_assignment,
            "name": fields["assignment[name]"][0],
            "description": fields.get("assignment[description]", [""])[0],
            "assignment_group_id": int(fields["assignment[assignment_group_id]"][0]),
            "points_possible": float(fields["assignment[points_possible]"][0]),
            "grading_type": fields["assignment[grading_type]"][0],
            "submission_types": fields.get("assignment[submission_types][]", []),
            "due_at": fields.get("assignment[due_at]", [""])[0],
            "published": fields.get("assignment[published]", ["false"])[0] == "true",
            "omit_from_final_grade": fields.get("assignment[omit_from_final_grade]", ["false"])[0] == "true",
        }
        if self.state.behaviors.get("sanitize_assignment_description"):
            record["description"] = (
                '<link rel="stylesheet" href="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.css">'
                + record["description"]
                + '<script src="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.js"></script>'
            )
        if self.state.behaviors.get("corrupt_assignment_description"):
            record["description"] = "<p>Different instructions.</p>"
        self.state._next_assignment += 1
        self.state.assignments.setdefault(course, []).append(record)
        self._send(201, record)

    # ---- discussions --------------------------------------------------
    def _list_topics(self, match):
        self._send(200, list(self.state.topics.get(int(match.group(1)), {}).values()))

    def _get_topic(self, match):
        course, topic_id = int(match.group(1)), match.group(2)
        topic = self.state.topics.get(course, {}).get(topic_id)
        if not topic:
            return self._send(404, {"error": "topic not found"})
        self._send(200, topic)

    def _create_topic(self, match, body):
        course = int(match.group(1))
        fields = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
        topic_id = str(self.state._next_topic)
        self.state._next_topic += 1
        topic = {
            "id": topic_id,
            "course_id": course,
            "title": fields["title"][0],
            "message": fields.get("message", [""])[0],
            "is_announcement": True,
            "published": fields.get("published", ["true"])[0] == "true",
            "delayed_post_at": fields.get("delayed_post_at", [None])[0],
            "posted_at": (
                NOW.isoformat()
                if fields.get("delayed_post_at", [None])[0] is None
                or self.state.behaviors.get("canvas_sets_posted_at_for_delayed")
                else None
            ),
        }
        if self.state.behaviors.get("sanitize_announcement_message"):
            topic["message"] = (
                '<link rel="stylesheet" href="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.css">'
                + topic["message"]
            )
        self.state.topics.setdefault(course, {})[topic_id] = topic
        if self.state.behaviors.get("mutate_then_fail"):
            return self._send(500, {"error": "ambiguous"})
        self._send(201, topic)

    def _put_topic(self, match, body):
        course, topic_id = int(match.group(1)), match.group(2)
        topic = self.state.topics.get(course, {}).get(topic_id)
        if not topic:
            return self._send(404, {"error": "topic not found"})
        fields = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
        if "title" in fields:
            topic["title"] = fields["title"][0]
        if "message" in fields:
            topic["message"] = fields["message"][0]
        if "delayed_post_at" in fields:
            value = fields["delayed_post_at"][0]
            topic["delayed_post_at"] = value
            topic["posted_at"] = None if value else NOW.isoformat()
        if "published" in fields:
            topic["published"] = fields["published"][0] == "true"
        self._send(200, topic)


class FakeCanvasServer:
    def __init__(self) -> None:
        self.state = FakeCanvasState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeCanvasHandler)
        self.httpd.state = self.state
        port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        FakeCanvasHandler.base_url = self.base_url
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "FakeCanvasServer":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class NS3TBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ns3t-", dir=str(WORK)))
        self.permissive_activation = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-test",
            "releaseStage": scope_module.CONTENT,
            "allowedScopes": sorted(auth.ALLOWED_SCOPES),
            "allowedCourseIds": sorted(auth.APPROVED_COURSE_IDS),
            "allowedDescriptorIds": [
                "op-1", "op-2", "folder:child", "u2", "page:Math",
                "page:not-in-manifest", "upload:x", "ann:create", "ann:update",
                "page:ns3v1",
            ],
        })
        activation_patch = mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.permissive_activation,
        )
        activation_patch.start()
        self.addCleanup(activation_patch.stop)
        self.keypair = auth.ed25519.generate_keypair(self.tmp / "private.pem", self.tmp / "public.pem")
        self.private = Path(self.keypair["privateKeyPath"])
        self.public = Path(self.keypair["publicKeyPath"])
        self._pin = mock.patch.object(auth.ed25519, "PUBLIC_KEY_PATH", self.public)
        self._pin.start()
        self.replay = replay_authority.FileReplayAuthority(self.tmp / "replay")
        self.server = FakeCanvasServer()
        self.server.__enter__()
        state = self.server.state
        state.seed_page(
            COURSE, "798083", slug="q2w9-december-14-18-2026",
            title="Q2W9 - December 14–18, 2026", body="<p>placeholder</p>",
        )
        state.seed_page(
            COURSE, "798081", slug="q2w8-december-7-11-2026",
            title="Q2W8", body="<p>old</p>", front_page=True,
        )
        state.seed_group(COURSE, 60321, "Math 5")
        state.seed_folder(COURSE, 8001, "course files")
        state.seed_folder(COURSE, 8002, "course files/Q2W9 Newsletter", 8001)
        state.seed_folder(COURSE, 8003, "course files/Q2W9 Newsletter/Spirit Week", 8002)
        self.client = live.Week9LiveCanvas(
            base_url=self.server.base_url,
            token="SECRET-TOKEN",
            api_host="127.0.0.1",
            allow_loopback=True,
            clock=lambda: NOW,
        )

    def tearDown(self) -> None:
        self.server.__exit__(None, None, None)
        self._pin.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- helpers ------------------------------------------------------
    def fake_activation(self, *, stage, descriptor_ids, course_ids=None,
                        artifact="artifact-test"):
        return week9_artifact._verified_activation_for_tests({
            "artifactIdentity": artifact,
            "releaseStage": stage,
            "allowedScopes": sorted(scope_module.STAGE_SCOPES[stage]),
            "allowedCourseIds": sorted(
                course_ids if course_ids is not None else scope_module.STAGE_COURSES[stage]
            ),
            "allowedDescriptorIds": sorted(str(item) for item in descriptor_ids),
        })

    def issue(self, *, scope, target, payload_sha256, before=None, schedule=None,
              course=COURSE, descriptor="op-1", confirmation=None, ttl=300, nonce=NONCE):
        phrase = confirmation or auth.confirm_phrase(scope, course, target, nonce)
        return auth.issue_capability(
            scope=scope,
            course_id=course,
            descriptor_id=descriptor,
            target=target,
            payload_sha256=payload_sha256,
            release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test",
            approval_nonce=nonce,
            confirmation=phrase,
            before_state_sha256=before,
            schedule_utc=schedule,
            ttl_seconds=ttl,
            private_key_path=self.private,
            public_key_path=self.public,
            now=NOW,
        )

    def make_scope(self, *, stage, descriptor_ids, manifest_sha256="a" * 64,
                   artifact="artifact-test", course_ids=None):
        with mock.patch.object(
            week9_artifact, "assert_activated",
            return_value=self.fake_activation(
                stage=stage, descriptor_ids=descriptor_ids,
                course_ids=course_ids or scope_module.STAGE_COURSES[stage],
                artifact=artifact,
            ),
        ):
            return scope_module.authorize_release_scope(
                stage=stage,
                course_ids=course_ids or scope_module.STAGE_COURSES[stage],
                allowed_scopes=scope_module.STAGE_SCOPES[stage],
                descriptor_ids=descriptor_ids,
                release_manifest_sha256=manifest_sha256,
                artifact_identity=artifact,
                now=NOW,
            )

    def page_target(self, *, published=True):
        return {"pageId": "798083", "slug": "q2w9-december-14-18-2026",
                "title": "Q2W9 - December 14–18, 2026", "published": published, "frontPage": False}

    def upload_target(self, filename="spirit-twinkle-tuesday.png", data=PNG):
        return {"filename": filename, "mime": "image/png", "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "folderPath": "Course Files / Q2W9 Newsletter / Spirit Week",
                "parentFolderPath": "Course Files / Q2W9 Newsletter / Spirit Week"}

    def assignment_settings(self, title="Saxon Math 5: Lesson 60", group_id=60321, group="Math 5",
                            description="<p>Lesson 60</p>"):
        return {"courseId": COURSE, "title": title, "assignmentGroupId": group_id,
                "assignmentGroup": group, "pointsPossible": 100, "gradingType": "percent",
                "submissionTypes": ["on_paper"], "dueAt": "2026-12-15T04:59:00Z",
                "published": True, "omitFromFinalGrade": False, "description": description}

    def assignment_target(self, settings):
        return {"title": settings["title"], "assignmentGroupId": settings["assignmentGroupId"],
                "assignmentGroup": settings["assignmentGroup"],
                "settingsSha256": sha_payload(settings), "settings": settings}

    def arm(self, record):
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        return self.client.arm(record)


class TestProductionTransport(NS3TBase):
    def test_page_body_update_serializes_put_and_reads_back(self):
        body = "<h1>Week 9</h1><p>approved</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        self.arm(record)
        receipt = self.client.update_page_body(COURSE, "798083", body)
        self.assertEqual(receipt["bodySha256"], sha_text(body))
        put = [r for r in self.server.state.requests if r["method"] == "PUT"]
        self.assertEqual(put[0]["path"], f"/api/v1/courses/{COURSE}/pages/page_id:798083")
        fields = urllib.parse.parse_qs(put[0]["body"].decode())
        self.assertEqual(fields["wiki_page[body]"][0], body)
        self.assertEqual(fields["wiki_page[published]"][0], "true")
        self.assertIn("authorization", put[0]["headers"])

    def test_page_readback_accepts_canvas_sanitization_of_decoration(self):
        body = (
            '<div style="opacity:0.75;-webkit-text-size-adjust:100%;">'
            '<h1>Week 9</h1><p>approved</p></div>'
        )
        self.server.state.behaviors["sanitize_page_body"] = True
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        self.arm(record)
        receipt = self.client.update_page_body(COURSE, "798083", body)
        self.assertEqual(receipt["readbackMode"], "semantic")
        self.assertNotEqual(receipt["bodySha256"], sha_text(body))

    def test_page_readback_rejects_a_semantic_content_change(self):
        body = "<h1>Week 9</h1><p>approved</p>"
        self.server.state.behaviors["corrupt_page_body"] = True
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_page_body(COURSE, "798083", body)
        self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")
        self.assertTrue(self.client.write_attempted())

    def test_page_update_without_capability_makes_no_request(self):
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_page_body(COURSE, "798083", "<p>x</p>")
        self.assertEqual(ctx.exception.code, "CAPABILITY_REQUIRED")
        self.assertEqual(self.server.state.requests, [])

    def test_page_update_rejects_wrong_before_state(self):
        body = "<p>new</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before="b" * 64)
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_page_body(COURSE, "798083", body)
        self.assertEqual(ctx.exception.code, "BEFORE_STATE_CHANGED")
        self.assertFalse([r for r in self.server.state.requests if r["method"] == "PUT"])

    def test_page_update_wrong_course_is_refused(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"),
                            course=26442)
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_page_body(COURSE, "798083", body)
        self.assertEqual(ctx.exception.code, "TARGET_MISMATCH")

    def test_front_page_selection_and_restore(self):
        target = {"pageId": "798083", "slug": "q2w9-december-14-18-2026",
                  "title": "Q2W9 - December 14–18, 2026", "previousFrontPageId": "798081"}
        record = self.issue(scope=live.FRONT_PAGE_SELECTION, target=target,
                            payload_sha256=sha_payload({"x": 1}), before=sha_text("798081"))
        self.arm(record)
        receipt = self.client.select_front_page(COURSE, "798083", expected_previous_id="798081")
        self.assertEqual(receipt["pageId"], "798083")
        self.assertEqual(self.server.state.front_pages[COURSE], "798083")

        restore_target = {"pageId": "798081", "slug": "q2w8-december-7-11-2026",
                          "title": "Q2W8", "currentFrontPageId": "798083"}
        r2 = self.issue(scope=live.FRONT_PAGE_RESTORE, target=restore_target,
                        payload_sha256=sha_payload({"x": 2}), before=sha_text("798083"), descriptor="op-2")
        self.arm(r2)
        restored = self.client.restore_front_page(COURSE, "798081", expected_current_id="798083")
        self.assertEqual(restored["pageId"], "798081")
        self.assertEqual(self.server.state.front_pages[COURSE], "798081")

    def test_front_page_rejects_moved_previous(self):
        target = {"pageId": "798083", "slug": "q2w9-december-14-18-2026",
                  "title": "Q2W9 - December 14–18, 2026", "previousFrontPageId": "798003"}
        record = self.issue(scope=live.FRONT_PAGE_SELECTION, target=target,
                            payload_sha256=sha_payload({"x": 1}), before=sha_text("798003"))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.select_front_page(COURSE, "798083", expected_previous_id="798003")
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_BEFORE_STATE")

    def test_folder_create_binds_parent_and_is_idempotent(self):
        target = {"folderPath": "Course Files / A New Folder"}
        record = self.issue(scope=live.COURSE_FOLDER_CREATE, target=target,
                            payload_sha256=sha_payload({"f": 1}))
        self.arm(record)
        first = self.client.create_folder(COURSE, target["folderPath"], parent_folder_id="8001")
        self.assertFalse(first["alreadySatisfied"])
        self.assertEqual(first["parentFolderId"], "8001")
        # Idempotency requires a fresh capability because arming is one-use.
        record2 = self.issue(scope=live.COURSE_FOLDER_CREATE, target=target,
                             payload_sha256=sha_payload({"f": 2}), descriptor="op-2")
        self.arm(record2)
        again = self.client.create_folder(COURSE, target["folderPath"], parent_folder_id="8001")
        self.assertTrue(again["alreadySatisfied"])
        posts = [r for r in self.server.state.requests if r["method"] == "POST" and "/folders" in r["path"]]
        self.assertEqual(len(posts), 1)

    def test_nested_folder_resolves_parent_path(self):
        # Remove the seeded child so the create path is exercised.
        self.server.state.folders[COURSE] = [
            f for f in self.server.state.folders[COURSE] if f["id"] != 8003
        ]
        target = {"folderPath": "Course Files / Q2W9 Newsletter / Spirit Week",
                  "parentFolderPath": "Course Files / Q2W9 Newsletter"}
        record = self.issue(scope=live.COURSE_FOLDER_CREATE, target=target,
                            payload_sha256=sha_payload({"t": 2}), descriptor="folder:child")
        self.arm(record)
        child = self.client.create_folder(COURSE, target["folderPath"],
                                          parent_folder_path=target["parentFolderPath"])
        self.assertEqual(child["parentFolderId"], "8002")
        self.assertEqual(live.Week9LiveCanvas.normalize_folder_name(child["fullName"]),
                         "Q2W9 Newsletter/Spirit Week")

    def test_file_upload_never_forwards_token_and_verifies_hash(self):
        target = self.upload_target()
        record = self.issue(scope=live.COURSE_FILE_UPLOAD, target=target,
                            payload_sha256=hashlib.sha256(PNG).hexdigest())
        self.arm(record)
        receipt = self.client.upload_file(
            COURSE, filename=target["filename"], mime=target["mime"], data=PNG,
            folder_path=target["folderPath"],
        )
        self.assertEqual(receipt["sha256"], hashlib.sha256(PNG).hexdigest())
        self.assertEqual(receipt["folderId"], "8003")
        uploads = [r for r in self.server.state.requests if r["path"].startswith("/upload/")]
        self.assertEqual(len(uploads), 1)
        self.assertNotIn("authorization", uploads[0]["headers"])

    def test_upload_refuses_untrusted_destination(self):
        target = self.upload_target()
        self.server.state.behaviors["upload_redirect_evil"] = True
        record = self.issue(scope=live.COURSE_FILE_UPLOAD, target=target,
                            payload_sha256=hashlib.sha256(PNG).hexdigest())
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.upload_file(COURSE, filename=target["filename"], mime="image/png",
                                    data=PNG, folder_path=target["folderPath"])
        self.assertEqual(ctx.exception.code, "UPLOAD_HOST_REFUSED")

    def test_upload_follows_signed_redirect_without_token(self):
        target = self.upload_target(filename="b.png")
        self.server.state.behaviors["upload_redirect_signed"] = True
        record = self.issue(scope=live.COURSE_FILE_UPLOAD, target=target,
                            payload_sha256=hashlib.sha256(PNG).hexdigest())
        self.arm(record)
        receipt = self.client.upload_file(COURSE, filename="b.png", mime="image/png",
                                          data=PNG, folder_path=target["folderPath"])
        self.assertEqual(receipt["filename"], "b.png")
        redirected = [r for r in self.server.state.requests if r["path"].startswith("/signed/")]
        self.assertEqual(len(redirected), 1)
        self.assertNotIn("authorization", redirected[0]["headers"])

    def test_upload_download_hash_mismatch_fails(self):
        target = self.upload_target(filename="c.png")
        self.server.state.behaviors["corrupt_download"] = True
        record = self.issue(scope=live.COURSE_FILE_UPLOAD, target=target,
                            payload_sha256=hashlib.sha256(PNG).hexdigest())
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.upload_file(COURSE, filename="c.png", mime="image/png",
                                    data=PNG, folder_path=target["folderPath"])
        self.assertEqual(ctx.exception.code, "HASH_MISMATCH")

    def test_upload_wrong_bytes_and_folder_are_refused(self):
        target = self.upload_target(filename="d.png")
        record = self.issue(scope=live.COURSE_FILE_UPLOAD, target=target,
                            payload_sha256=hashlib.sha256(PNG).hexdigest())
        self.arm(record)
        tampered = PNG[:-1] + bytes([PNG[-1] ^ 0xFF])
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.upload_file(COURSE, filename="d.png", mime="image/png",
                                    data=tampered, folder_path=target["folderPath"])
        self.assertIn(ctx.exception.code, ("PAYLOAD_MISMATCH", "FILE_SIZE_MISMATCH"))

        record2 = self.issue(scope=live.COURSE_FILE_UPLOAD, target=target,
                             payload_sha256=hashlib.sha256(PNG).hexdigest(), descriptor="u2")
        self.arm(record2)
        with self.assertRaises(live.Week9LiveError) as ctx2:
            self.client.upload_file(COURSE, filename="d.png", mime="image/png",
                                    data=PNG, folder_path="Course Files / Wrong")
        self.assertEqual(ctx2.exception.code, "FOLDER_MISMATCH")

    def test_assignment_create_binds_group_and_settings(self):
        settings = self.assignment_settings()
        target = self.assignment_target(settings)
        record = self.issue(scope=live.ASSIGNMENT_CREATE, target=target,
                            payload_sha256=sha_payload(settings))
        self.arm(record)
        receipt = self.client.create_assignment(
            COURSE, title=settings["title"], description=settings["description"],
            assignment_group_id="60321", assignment_group="Math 5", points=100,
            grading_type="percent", submission_types=["on_paper"], due_at=settings["dueAt"],
            published=True, omit_from_final_grade=False,
        )
        self.assertEqual(receipt["assignmentGroupId"], "60321")
        self.assertEqual(receipt["points"], 100.0)
        posts = [r for r in self.server.state.requests if r["method"] == "POST" and r["path"].endswith("/assignments")]
        self.assertEqual(len(posts), 1)

    def test_assignment_readback_accepts_canvas_description_injection(self):
        settings = self.assignment_settings()
        target = self.assignment_target(settings)
        self.server.state.behaviors["sanitize_assignment_description"] = True
        record = self.issue(scope=live.ASSIGNMENT_CREATE, target=target,
                            payload_sha256=sha_payload(settings))
        self.arm(record)
        receipt = self.client.create_assignment(
            COURSE, title=settings["title"], description=settings["description"],
            assignment_group_id="60321", assignment_group="Math 5", points=100,
            grading_type="percent", submission_types=["on_paper"], due_at=settings["dueAt"],
            published=True, omit_from_final_grade=False,
        )
        self.assertEqual(receipt["title"], settings["title"])

    def test_assignment_readback_rejects_a_real_description_change(self):
        settings = self.assignment_settings()
        target = self.assignment_target(settings)
        self.server.state.behaviors["corrupt_assignment_description"] = True
        record = self.issue(scope=live.ASSIGNMENT_CREATE, target=target,
                            payload_sha256=sha_payload(settings))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.create_assignment(
                COURSE, title=settings["title"], description=settings["description"],
                assignment_group_id="60321", assignment_group="Math 5", points=100,
                grading_type="percent", submission_types=["on_paper"], due_at=settings["dueAt"],
                published=True, omit_from_final_grade=False,
            )
        self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")

    def test_assignment_wrong_group_fails_before_write(self):
        settings = self.assignment_settings(title="X", group_id=9999, description="")
        target = self.assignment_target(settings)
        record = self.issue(scope=live.ASSIGNMENT_CREATE, target=target,
                            payload_sha256=sha_payload(settings))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.create_assignment(
                COURSE, title="X", description="", assignment_group_id="9999",
                assignment_group="Math 5", points=100, grading_type="percent",
                submission_types=["on_paper"], due_at=settings["dueAt"],
                published=True, omit_from_final_grade=False,
            )
        self.assertEqual(ctx.exception.code, "WRONG_ASSIGNMENT_GROUP")

    def test_duplicate_assignment_conflict_is_not_overwritten(self):
        self.server.state.assignments[COURSE] = [{
            "id": 1, "name": "Saxon Math 5: Lesson 60", "description": "other",
            "assignment_group_id": 60321, "points_possible": 100.0, "grading_type": "percent",
            "submission_types": ["on_paper"], "due_at": "2026-12-15T04:59:00Z",
            "published": True, "omit_from_final_grade": False,
        }]
        settings = self.assignment_settings()
        target = self.assignment_target(settings)
        record = self.issue(scope=live.ASSIGNMENT_CREATE, target=target,
                            payload_sha256=sha_payload(settings))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.create_assignment(
                COURSE, title=settings["title"], description=settings["description"],
                assignment_group_id="60321", assignment_group="Math 5", points=100,
                grading_type="percent", submission_types=["on_paper"], due_at=settings["dueAt"],
                published=True, omit_from_final_grade=False,
            )
        self.assertEqual(ctx.exception.code, "ASSIGNMENT_CONFLICT")

    def test_announcement_create_and_schedule_semantics(self):
        message = "<p>Week 9</p>"
        schedule = "2026-12-14T13:00:00+00:00"
        target = {"title": "Math - Week 9", "messageSha256": sha_text(message),
                  "scheduleUtc": schedule, "published": True}
        record = self.issue(scope=live.ANNOUNCEMENT_CREATE, target=target,
                            payload_sha256=sha_text(message), schedule=schedule)
        self.arm(record)
        receipt = self.client.create_announcement(
            COURSE, title=target["title"], message=message, delayed_post_at=schedule, published=True,
        )
        self.assertEqual(receipt["delayedPostAt"], schedule)
        self.assertIsNone(receipt["postedAt"])

        new_schedule = "2026-12-15T13:00:00+00:00"
        sch_target = {"announcementId": receipt["announcementId"], "beforeSchedule": schedule,
                      "scheduleUtc": new_schedule}
        r2 = self.issue(scope=live.ANNOUNCEMENT_SCHEDULE, target=sch_target,
                        payload_sha256=sha_payload({"s": 1}), schedule=new_schedule, descriptor="op-2")
        self.arm(r2)
        scheduled = self.client.schedule_announcement(COURSE, receipt["announcementId"], new_schedule)
        self.assertEqual(scheduled["delayedPostAt"], new_schedule)

    def test_announcement_readback_accepts_canvas_stylesheet_injection(self):
        message = "<p>Week 9</p>"
        target = {"title": "Math - Week 9", "messageSha256": sha_text(message), "published": True}
        self.server.state.behaviors["sanitize_announcement_message"] = True
        record = self.issue(scope=live.ANNOUNCEMENT_CREATE, target=target,
                            payload_sha256=sha_text(message))
        self.arm(record)
        receipt = self.client.create_announcement(
            COURSE, title=target["title"], message=message, delayed_post_at=None, published=True,
        )
        self.assertEqual(receipt["title"], target["title"])
        self.assertIsNotNone(receipt["postedAt"])

    def test_scheduled_announcement_with_canvas_posted_at_is_accepted(self):
        message = "<p>Future reminder</p>"
        schedule = "2026-12-14T21:00:00+00:00"
        target = {"title": "Future Reminder", "messageSha256": sha_text(message),
                  "scheduleUtc": schedule, "published": True}
        self.server.state.behaviors["canvas_sets_posted_at_for_delayed"] = True
        record = self.issue(scope=live.ANNOUNCEMENT_CREATE, target=target,
                            payload_sha256=sha_text(message), schedule=schedule)
        self.arm(record)
        receipt = self.client.create_announcement(
            COURSE, title=target["title"], message=message,
            delayed_post_at=schedule, published=True,
        )
        self.assertEqual(receipt["delayedPostAt"], schedule)
        self.assertIsNotNone(receipt["postedAt"])

    def test_announcement_schedule_in_past_is_rejected(self):
        self.server.state.topics.setdefault(COURSE, {})["4001"] = {
            "id": "4001", "course_id": COURSE, "title": "T", "message": "m",
            "is_announcement": True, "published": True, "delayed_post_at": None, "posted_at": None,
        }
        past = "2026-12-01T13:00:00+00:00"
        target = {"announcementId": "4001", "beforeSchedule": None, "scheduleUtc": past}
        record = self.issue(scope=live.ANNOUNCEMENT_SCHEDULE, target=target,
                            payload_sha256=sha_payload({"s": 1}), schedule=past)
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.schedule_announcement(COURSE, "4001", past)
        self.assertEqual(ctx.exception.code, "SCHEDULE_IN_PAST")

    def test_announcement_update_binds_before_state(self):
        self.server.state.topics.setdefault(COURSE, {})["4001"] = {
            "id": "4001", "course_id": COURSE, "title": "Old", "message": "old body",
            "is_announcement": True, "published": True, "delayed_post_at": None, "posted_at": None,
        }
        message = "new body"
        target = {"announcementId": "4001", "title": "New", "beforeTitle": "Old",
                  "beforeMessageSha256": sha_text("old body"), "messageSha256": sha_text(message)}
        record = self.issue(scope=live.ANNOUNCEMENT_UPDATE, target=target,
                            payload_sha256=sha_text(message), before=sha_text("old body"))
        self.arm(record)
        receipt = self.client.update_announcement(COURSE, "4001", title="New", message=message)
        self.assertEqual(receipt["title"], "New")

    def test_announcement_update_refuses_non_announcement_topic(self):
        self.server.state.topics.setdefault(COURSE, {})["4001"] = {
            "id": "4001", "course_id": COURSE, "title": "Old", "message": "old body",
            "is_announcement": False, "published": True, "delayed_post_at": None, "posted_at": None,
        }
        message = "new body"
        target = {"announcementId": "4001", "title": "New", "beforeTitle": "Old",
                  "beforeMessageSha256": sha_text("old body"), "messageSha256": sha_text(message)}
        record = self.issue(scope=live.ANNOUNCEMENT_UPDATE, target=target,
                            payload_sha256=sha_text(message), before=sha_text("old body"))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_announcement(COURSE, "4001", title="New", message=message)
        self.assertEqual(ctx.exception.code, "NOT_AN_ANNOUNCEMENT")

    def test_duplicate_announcement_conflict_is_not_overwritten(self):
        self.server.state.topics[COURSE] = {"9": {
            "id": "9", "course_id": COURSE, "title": "Math - Week 9", "message": "different",
            "is_announcement": True, "published": True, "delayed_post_at": None, "posted_at": None,
        }}
        message = "approved"
        target = {"title": "Math - Week 9", "messageSha256": sha_text(message), "published": True}
        record = self.issue(scope=live.ANNOUNCEMENT_CREATE, target=target,
                            payload_sha256=sha_text(message))
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.create_announcement(COURSE, title=target["title"], message=message,
                                            delayed_post_at=None, published=True)
        self.assertEqual(ctx.exception.code, "ANNOUNCEMENT_CONFLICT")

    def test_pagination_follows_link_header(self):
        self.server.state.behaviors["paginate_assignments"] = True
        items = [{"id": 10 + i, "name": f"Filler {i}", "assignment_group_id": 60321,
                  "points_possible": 1.0, "grading_type": "percent",
                  "submission_types": ["on_paper"], "due_at": "", "published": True,
                  "omit_from_final_grade": False, "description": ""} for i in range(2)]
        items.append({
            "id": 99, "name": "Saxon Math 5: Lesson 60", "description": "<p>Lesson 60</p>",
            "assignment_group_id": 60321, "points_possible": 100.0, "grading_type": "percent",
            "submission_types": ["on_paper"], "due_at": "2026-12-15T04:59:00Z",
            "published": True, "omit_from_final_grade": False,
        })
        self.server.state.assignments[COURSE] = items
        listed = self.client.list_assignments(COURSE)
        self.assertEqual(len(listed), 3)
        self.assertTrue(any(a["name"] == "Saxon Math 5: Lesson 60" for a in listed))
        requested = [r["path"] for r in self.server.state.requests if "/assignments" in r["path"]]
        self.assertTrue(any("page=2" in path for path in requested), requested)


    def test_download_token_is_scoped_to_the_canvas_api_host(self):
        api = f"https://{self.client.api_host}/files/1/download"
        storage = "https://a11151-6214873.cluster319.canvas-user-content.com/files/1/download"
        inscloud = "https://inst-fs-iad-prod.inscloudgate.net/files"
        self.assertIn("Authorization", self.client._download_headers(api))
        self.assertEqual(self.client._download_headers(storage), {})
        self.assertEqual(self.client._download_headers(inscloud), {})

    def test_aria_hidden_visible_content_is_still_compared(self):
        approved = '<p>Approved</p><div aria-hidden="true">Actually do nothing.</div>'
        changed = '<p>Approved</p><div aria-hidden="true">Something different.</div>'
        self.assertFalse(live.semantic_page_match(approved, changed))

    def test_canvas_file_refs_canonicalize_only_for_instructure_hosts(self):
        canvas_a = live.semantic_html_fingerprint(
            '<a href="https://thalesacademy.instructure.com/courses/1/files/123">x</a>'
        )
        canvas_b = live.semantic_html_fingerprint(
            '<a href="https://thalesacademy.instructure.com/files/123/download?verifier=z">x</a>'
        )
        self.assertEqual(canvas_a, canvas_b)
        evil = live.semantic_html_fingerprint(
            '<a href="https://evil.example/collect/files/123">x</a>'
        )
        self.assertNotEqual(canvas_a, evil)
        query_only = live.semantic_html_fingerprint(
            '<a href="https://evil.example/collect?next=/files/123">x</a>'
        )
        self.assertNotEqual(canvas_a, query_only)

    def test_download_verification_uses_the_file_object_url(self):
        data = b"\x89PNG\r\n\x1a\n" + b"canonical-url-bytes"
        self.server.state.file_bytes["7777"] = data
        self.server.state.files[COURSE] = {
            "7777": {
                "id": "7777", "display_name": "x.png", "filename": "x.png",
                "content_type": "image/png", "size": len(data), "folder_id": "8003",
                "url": f"{self.server.base_url}/files/7777",
            },
        }
        digest, size = self.client.download_file_sha256(COURSE, "7777")
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        self.assertEqual(size, len(data))
        paths = [request["path"] for request in self.server.state.requests]
        self.assertTrue(any(path == "/files/7777" for path in paths), paths)


class TestAuthorization(NS3TBase):
    def test_wrong_scope_for_operation_is_rejected(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        record["scope"] = live.FRONT_PAGE_SELECTION
        reasons = auth.verify_capability(record, now=NOW)
        self.assertTrue(any("operation" in reason or "scope" in reason for reason in reasons))

    def test_tampered_target_is_rejected(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        record["target"]["pageId"] = "999999"
        reasons = auth.verify_capability(record, now=NOW)
        self.assertTrue(any("target" in reason for reason in reasons))

    def test_tampered_signature_is_rejected(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        record["payloadSha256"] = "c" * 64
        reasons = auth.verify_capability(record, now=NOW)
        self.assertTrue(reasons)

    def test_expired_capability_is_rejected(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        later = NOW + timedelta(seconds=1000)
        reasons = auth.verify_capability(record, now=later)
        self.assertIn("capability has expired", reasons)

    def test_replay_is_rejected(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.consume_capability(record, replay_authority=self.replay,
                                    public_key_path=self.public, now=NOW)
        self.assertIn("consumed", str(ctx.exception).lower())

    def test_confirmation_phrase_requires_approval_nonce(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                       payload_sha256=sha_text("<p>x</p>"), before=sha_text("<p>placeholder</p>"),
                       confirmation="yes please")
        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")

    def test_short_approval_nonce_is_rejected(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                       payload_sha256=sha_text("<p>x</p>"), before=sha_text("<p>placeholder</p>"),
                       nonce="short")
        self.assertEqual(ctx.exception.code, "APPROVAL_NONCE_REQUIRED")

    def test_string_false_published_is_rejected(self):
        target = self.page_target()
        target["published"] = "false"
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue(scope=live.PAGE_BODY_UPDATE, target=target,
                       payload_sha256=sha_text("<p>x</p>"), before=sha_text("<p>placeholder</p>"))
        self.assertEqual(ctx.exception.code, "TARGET_INVALID")

    def test_synthetic_key_does_not_verify_against_pinned_key(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        with mock.patch.object(auth.ed25519, "PUBLIC_KEY_PATH", REAL_PUBLIC):
            reasons = auth.verify_capability(record, now=NOW)
        self.assertTrue(reasons)

    def test_arming_requires_a_consumption_marker(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.arm(record)
        self.assertEqual(ctx.exception.code, "CAPABILITY_NOT_CONSUMED")


class TestExecutor(NS3TBase):
    def _executor(self, suffix: str = "", ops=None):
        ops = list(ops) if ops is not None else [self._page_op()]
        manifest = self.tmp / "manifest.json"
        manifest.write_text(
            json.dumps({"release": "test",
                        "descriptors": [release.Week9LiveRelease.manifest_entry(op) for op in ops]}),
            encoding="utf-8",
        )
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        ledger = release.ReleaseLedger(
            self.tmp / f"ledger{suffix}", release_id="test",
            manifest_sha256=manifest_sha, artifact_identity="artifact-test",
        )
        patcher = mock.patch.object(
            release.week9_artifact, "assert_activated",
            return_value=self.fake_activation(
                stage=scope_module.CONTENT,
                descriptor_ids=[op.descriptorId for op in ops],
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        release_scope = self.make_scope(
            stage=scope_module.CONTENT,
            descriptor_ids=[op.descriptorId for op in ops],
            manifest_sha256=manifest_sha,
            artifact="artifact-test",
        )
        return release.Week9LiveRelease(
            canvas=self.client,
            ledger=ledger,
            release_manifest_path=manifest,
            artifact_identity="artifact-test",
            allowed_scopes=scope_module.CONTENT_SCOPES,
            release_scope=release_scope,
            private_key_path=self.private,
            public_key_path=self.public,
            replay_authority=self.replay,
            clock=lambda: NOW,
        )

    def _page_op(self, body="<p>new body</p>", descriptor="page:Math"):
        return release.Operation(
            descriptorId=descriptor, scope=live.PAGE_BODY_UPDATE, courseId=COURSE,
            target=self.page_target(), payload=body, payloadSha256=sha_text(body),
        )

    @staticmethod
    def _stage_a_manifest_ops():
        ops = []
        for descriptor in sorted(stage_a_policy.STAGE_A_DESCRIPTOR_IDS):
            if descriptor.startswith("folder:"):
                ops.append(release.Operation(
                    descriptorId=descriptor, scope=live.COURSE_FOLDER_CREATE,
                    courseId=26429, target={"folderPath": f"Course Files / {descriptor}"},
                    payload=None, payloadSha256=sha_payload({"descriptor": descriptor}),
                ))
            else:
                data = b"x"
                ops.append(release.Operation(
                    descriptorId=descriptor, scope=live.COURSE_FILE_UPLOAD,
                    courseId=26429,
                    target={
                        "filename": f"{descriptor.split(':', 1)[1]}.png", "mime": "image/png",
                        "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                        "folderPath": "Course Files / Q2W9 Newsletter / Spirit Week",
                        "parentFolderPath": "Course Files / Q2W9 Newsletter / Spirit Week",
                    },
                    payload=data, payloadSha256=hashlib.sha256(data).hexdigest(),
                ))
        return ops

    def test_executor_verifies_and_ledgers(self):
        executor = self._executor()
        result = executor.execute(self._page_op())
        self.assertEqual(result["status"], release.VERIFIED)
        self.assertEqual(executor.ledger.status("page:Math"), release.VERIFIED)

    def test_executor_marks_already_satisfied_on_fresh_ledger(self):
        executor = self._executor()
        executor.execute(self._page_op())
        executor2 = self._executor("-fresh")
        result = executor2.execute(self._page_op())
        self.assertEqual(result["status"], release.ALREADY_SATISFIED)

    def test_executor_blocks_when_dependency_missing(self):
        op = self._page_op()
        op.requires = ("upload:missing",)
        executor = self._executor(ops=[op])
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(op)
        self.assertEqual(ctx.exception.code, "DEPENDENCY_NOT_SATISFIED")

    def test_executor_releases_claim_when_no_write_was_attempted(self):
        executor = self._executor()
        op = self._page_op()
        # Wrong before-state: the transport fails before any mutating request.
        executor.canvas.get_page = lambda *a, **k: {
            "page_id": "798083", "url": "q2w9-WRONG-SLUG",
            "title": "Q2W9 - December 14–18, 2026", "published": True,
            "front_page": False, "body": "<p>changed</p>",
        }
        with self.assertRaises(live.Week9LiveError):
            executor.execute(op)
        self.assertEqual(executor.ledger.status("page:Math"), release.FAILED)
        # The capability claim was released, so a corrected attempt can consume.
        record = auth.issue_capability(
            scope=live.PAGE_BODY_UPDATE, course_id=COURSE, descriptor_id="page:Math",
            target=self.page_target(), payload_sha256=sha_text("<p>new body</p>"),
            release_manifest_sha256=executor.release_manifest_sha256,
            artifact_identity="artifact-test", approval_nonce=NONCE,
            confirmation=auth.confirm_phrase(live.PAGE_BODY_UPDATE, COURSE, self.page_target(), NONCE),
            before_state_sha256=sha_text("<p>changed</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)

    def test_executor_marks_unknown_when_write_is_ambiguous(self):
        self.server.state.behaviors["mutate_then_fail"] = True
        executor = self._executor()
        with self.assertRaises(live.Week9LiveError):
            executor.execute(self._page_op())
        self.assertEqual(executor.ledger.status("page:Math"), release.UNKNOWN)

    def test_reconcile_upload_requires_the_destination_folder(self):
        data = b"\x89PNG\r\n\x1a\n" + b"good" * 3
        record = {"id": "78", "display_name": "x.png", "filename": "x.png",
                  "content_type": "image/png", "size": len(data), "folder_id": "9999", "url": ""}
        self.server.state.files[COURSE] = {"78": record}
        self.server.state.file_bytes["78"] = data
        executor = self._executor()
        op = release.Operation(
            descriptorId="upload:x", scope=live.COURSE_FILE_UPLOAD, courseId=COURSE,
            target=self.upload_target(filename="x.png", data=data),
            payload=data, payloadSha256=hashlib.sha256(data).hexdigest(),
        )
        self.assertEqual(executor.reconcile(op), release.PENDING)

    def test_arming_rejects_a_wrong_marker_binding(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        marker_path = auth.consumed_path(record["capabilityId"])
        marker = json.loads(marker_path.read_text())
        marker["bindingSha256"] = "0" * 64
        marker_path.write_text(json.dumps(marker))
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.arm(record)
        self.assertEqual(ctx.exception.code, "CAPABILITY_NOT_CONSUMED")

    def test_reconcile_upload_compares_content_hash(self):
        data = b"\x89PNG\r\n\x1a\n" + b"good" * 3
        record = {"id": "77", "display_name": "x.png", "filename": "x.png",
                  "content_type": "image/png", "size": len(data), "folder_id": "8003", "url": ""}
        self.server.state.files[COURSE] = {"77": record}
        self.server.state.file_bytes["77"] = b"\x89PNG\r\n\x1a\n" + b"evil" * 3
        executor = self._executor()
        op = release.Operation(
            descriptorId="upload:x", scope=live.COURSE_FILE_UPLOAD, courseId=COURSE,
            target=self.upload_target(filename="x.png", data=data),
            payload=data, payloadSha256=hashlib.sha256(data).hexdigest(),
        )
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.reconcile(op)
        self.assertEqual(ctx.exception.code, "FILE_CONFLICT")

    def test_reconcile_announcement_create_requires_schedule_match(self):
        message = "same body"
        self.server.state.topics[COURSE] = {"9": {
            "id": "9", "course_id": COURSE, "title": "Math - Week 9", "message": message,
            "is_announcement": True, "published": True,
            "delayed_post_at": "2026-12-13T13:00:00+00:00", "posted_at": None,
        }}
        executor = self._executor()
        op = release.Operation(
            descriptorId="ann:create", scope=live.ANNOUNCEMENT_CREATE, courseId=COURSE,
            target={"title": "Math - Week 9", "messageSha256": sha_text(message), "published": True},
            payload=message, payloadSha256=sha_text(message),
            scheduleUtc="2026-12-14T13:00:00+00:00",
        )
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.reconcile(op)
        self.assertEqual(ctx.exception.code, "ANNOUNCEMENT_CONFLICT")

    def test_reconcile_announcement_update_requires_title_match(self):
        message = "same body"
        self.server.state.topics[COURSE] = {"9": {
            "id": "9", "course_id": COURSE, "title": "Old title", "message": message,
            "is_announcement": True, "published": True, "delayed_post_at": None, "posted_at": None,
        }}
        executor = self._executor()
        op = release.Operation(
            descriptorId="ann:update", scope=live.ANNOUNCEMENT_UPDATE, courseId=COURSE,
            target={"announcementId": "9", "title": "New title"},
            payload=message, payloadSha256=sha_text(message),
        )
        self.assertEqual(executor.reconcile(op), release.PENDING)

    def test_marker_failure_releases_the_replay_claim(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        with mock.patch.object(auth, "durable_exclusive_write", side_effect=OSError("disk full")):
            with self.assertRaises(auth.Week9AuthorityError) as ctx:
                auth.consume_capability(record, replay_authority=self.replay,
                                        public_key_path=self.public, now=NOW)
        self.assertEqual(ctx.exception.code, "REPLAY_MARKER_FAILED")
        # The candidate claim was released, so a fresh capability for the same
        # descriptor can still be consumed.
        record2 = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                             payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"),
                             descriptor="op-1")
        auth.consume_capability(record2, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)

    def test_capability_is_archived_after_consumption(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        self.assertFalse(auth.capability_path(record["capabilityId"]).exists())

    def test_audit_log_is_hash_chained(self):
        executor = self._executor()
        executor.execute(self._page_op())
        lines = [json.loads(line) for line in executor.ledger.audit_path.read_text().splitlines()]
        self.assertGreaterEqual(len(lines), 2)
        previous = "0" * 64
        for line in lines:
            self.assertEqual(line["prev"], previous)
            expected = hashlib.sha256(
                (previous + json.dumps(line["entry"], sort_keys=True)).encode()
            ).hexdigest()
            self.assertEqual(line["hash"], expected)
            previous = line["hash"]

    def test_executor_requires_a_manifest_entry(self):
        executor = self._executor()
        op = self._page_op(descriptor="page:not-in-manifest")
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(op)
        self.assertEqual(ctx.exception.code, "MANIFEST_DESCRIPTOR_MISSING")

    def test_executor_rejects_a_manifest_mismatch(self):
        executor = self._executor()
        op = self._page_op(body="<p>different body</p>")
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(op)
        self.assertEqual(ctx.exception.code, "MANIFEST_DESCRIPTOR_MISMATCH")

    def test_executor_rejects_a_manifest_schedule_mismatch(self):
        op = self._page_op()
        op.scheduleUtc = "2026-12-13T13:00:00+00:00"
        executor = self._executor(ops=[self._page_op()])
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(op)
        self.assertEqual(ctx.exception.code, "MANIFEST_DESCRIPTOR_MISMATCH")

    def test_stage_a_executor_rejects_page_scope(self):
        approved_ops = self._stage_a_manifest_ops()
        manifest = self.tmp / "manifest-stage-a.json"
        manifest.write_text(json.dumps({"release": "test",
                                        "descriptors": [release.Week9LiveRelease.manifest_entry(op)
                                                        for op in approved_ops]}))
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        ledger = release.ReleaseLedger(self.tmp / "ledger-stage-a", release_id="a",
                                       manifest_sha256=manifest_sha,
                                       artifact_identity="artifact-test")
        patcher = mock.patch.object(release.week9_artifact, "assert_activated",
                                    return_value=self.fake_activation(
                                        stage=scope_module.ASSETS,
                                        descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
                                        course_ids={26429},
                                    ))
        patcher.start()
        self.addCleanup(patcher.stop)
        release_scope = self.make_scope(
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            manifest_sha256=manifest_sha,
            artifact="artifact-test",
            course_ids={26429},
        )
        executor = release.Week9LiveRelease(
            canvas=self.client, ledger=ledger, release_manifest_path=manifest,
            artifact_identity="artifact-test",
            allowed_scopes=scope_module.ASSET_SCOPES,
            release_scope=release_scope,
            private_key_path=self.private, public_key_path=self.public,
            replay_authority=self.replay, clock=lambda: NOW,
        )
        stage_c_op = release.Operation(
            descriptorId="folder:top", scope=live.PAGE_BODY_UPDATE, courseId=26429,
            target=self.page_target(), payload="<p>stage c</p>", payloadSha256=sha_text("<p>stage c</p>"),
        )
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(stage_c_op)
        self.assertEqual(ctx.exception.code, "SCOPE_NOT_ALLOWED_FOR_STAGE")
        self.assertEqual(self.server.state.requests, [])

    def test_stage_a_transport_rejects_page_capability(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        staged = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN", api_host="127.0.0.1",
            allow_loopback=True, clock=lambda: NOW,
            allowed_scopes=frozenset({live.COURSE_FOLDER_CREATE, live.COURSE_FILE_UPLOAD}),
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            staged.arm(record)
        self.assertEqual(ctx.exception.code, "SCOPE_NOT_ALLOWED_FOR_STAGE")

    def test_executor_does_not_retry_unknown(self):
        executor = self._executor()
        executor.ledger.record("page:Math", release.UNKNOWN)
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(self._page_op())
        self.assertEqual(ctx.exception.code, "MANUAL_RECONCILIATION_REQUIRED")

    def test_ledger_rejects_a_different_release_binding(self):
        manifest = self.tmp / "manifest.json"
        manifest.write_text(json.dumps({"release": "test"}), encoding="utf-8")
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        first = release.ReleaseLedger(self.tmp / "bound", release_id="a",
                                       manifest_sha256=digest, artifact_identity="artifact-test")
        first.record("op", release.PENDING)
        with self.assertRaises(release.ReleaseBlocked):
            release.ReleaseLedger(self.tmp / "bound", release_id="b",
                                  manifest_sha256=digest, artifact_identity="artifact-test")

    def test_concurrent_consumption_only_one_wins(self):
        body = "<p>x</p>"
        record = self.issue(scope=live.PAGE_BODY_UPDATE, target=self.page_target(),
                            payload_sha256=sha_text(body), before=sha_text("<p>placeholder</p>"))
        outcomes = []

        def attempt():
            try:
                auth.consume_capability(record, replay_authority=self.replay,
                                        public_key_path=self.public, now=NOW)
                outcomes.append("ok")
            except auth.Week9AuthorityError:
                outcomes.append("blocked")

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(outcomes), ["blocked", "ok"])


class TestStageAPolicy(NS3TBase):
    def test_stage_a_invariants(self):
        stage_a_policy.assert_invariants()
        self.assertEqual(stage_a_policy.COURSE_ID, 26429)
        self.assertEqual(
            stage_a_policy.STAGE_A_SCOPES,
            frozenset({live.COURSE_FOLDER_CREATE, live.COURSE_FILE_UPLOAD}),
        )
        self.assertEqual(len(stage_a_policy.PINNED_ASSETS), 5)

    def test_stage_a_rejects_altered_bytes(self):
        paths = {}
        for key, pin in stage_a_policy.PINNED_ASSETS.items():
            path = self.tmp / pin["filename"]
            path.write_bytes(b"x" * int(pin["size"]))
            paths[key] = path
        with self.assertRaises(stage_a_policy.StageAPolicyError) as ctx:
            stage_a_policy.verify_asset_bytes(paths)
        self.assertEqual(ctx.exception.code, "ASSET_BYTES_CHANGED")

    def test_stage_a_rejects_an_extra_asset(self):
        paths = {key: self.tmp / pin["filename"]
                 for key, pin in stage_a_policy.PINNED_ASSETS.items()}
        paths["unapproved.png"] = self.tmp / "unapproved.png"
        with self.assertRaises(stage_a_policy.StageAPolicyError):
            stage_a_policy.verify_asset_bytes(paths)


class TestActivation(NS3TBase):
    def test_activation_record_certifies_current_runtime(self):
        path = self.tmp / "activation.json"
        week9_artifact.write_activation_record(
            source_revision="test", path=path,
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            private_key_path=self.private, public_key_path=self.public,
        )
        self.assertEqual(week9_artifact.verify_activation(path, public_key_path=self.public), [])

    def test_missing_activation_fails_closed(self):
        reasons = week9_artifact.verify_activation(self.tmp / "absent.json", public_key_path=self.public)
        self.assertTrue(any("missing" in reason for reason in reasons))

    def test_tampered_component_hash_fails(self):
        path = self.tmp / "activation.json"
        week9_artifact.write_activation_record(
            source_revision="test", path=path,
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            private_key_path=self.private, public_key_path=self.public,
        )
        record = json.loads(path.read_text())
        record["componentSha256"]["scripts/newsletter_studio/publishing/week9_live_transport.py"] = "0" * 64
        record["artifactIdentity"] = "1" * 64
        path.write_text(json.dumps(record))
        reasons = week9_artifact.verify_activation(path, public_key_path=self.public)
        self.assertTrue(any("does not match" in reason for reason in reasons))

    def test_unsigned_activation_record_fails(self):
        path = self.tmp / "activation.json"
        week9_artifact.write_activation_record(
            source_revision="test", path=path,
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            private_key_path=self.private, public_key_path=self.public,
        )
        record = json.loads(path.read_text())
        record["signature"] = "AAAA"
        path.write_text(json.dumps(record))
        reasons = week9_artifact.verify_activation(path, public_key_path=self.public)
        self.assertTrue(any("signature" in reason for reason in reasons))

    def test_activation_lists_exact_stage_scope(self):
        record = week9_artifact.build_activation_record(
            source_revision="test",
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            private_key_path=self.private, public_key_path=self.public,
        )
        self.assertEqual(record["releaseStage"], scope_module.ASSETS)
        self.assertEqual(sorted(record["allowedScopes"]), sorted(scope_module.ASSET_SCOPES))
        self.assertEqual(record["allowedCourseIds"], [26429])
        self.assertEqual(sorted(record["allowedDescriptorIds"]),
                         sorted(stage_a_policy.STAGE_A_DESCRIPTOR_IDS))


class TestFileUrl(unittest.TestCase):
    def test_instructure_file_storage_host_is_allowed(self):
        for url in (
            "https://inst-fs-iad-prod.inscloudgate.net/files",
            "https://a11151-6214873.cluster319.canvas-user-content.com/files/11151~6214873/download",
        ):
            self.assertTrue(live.host_allowed(
                url, api_host=live.APPROVED_CANVAS_API_HOST,
            ), url)
        for url in (
            "https://inscloudgate.net.evil.example/files",
            "https://canvas-user-content.com.evil.example/files",
        ):
            self.assertFalse(live.host_allowed(
                url, api_host=live.APPROVED_CANVAS_API_HOST,
            ), url)

    def test_stable_file_url_prefers_preview_then_url_then_canonical(self):
        self.assertEqual(
            live.Week9LiveCanvas.stable_file_url(26429, {
                "id": 9001, "preview_url": "https://cdn.example/preview.png",
                "url": "https://cdn.example/download.png",
            }),
            "https://cdn.example/preview.png",
        )
        self.assertEqual(
            live.Week9LiveCanvas.stable_file_url(26429, {
                "id": 9001, "url": "https://cdn.example/download.png",
            }),
            "https://cdn.example/download.png",
        )
        self.assertEqual(
            live.Week9LiveCanvas.stable_file_url(26429, {"id": 9001}),
            "https://thalesacademy.instructure.com/courses/26429/files/9001",
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            live.Week9LiveCanvas.stable_file_url(26429, {})
        self.assertEqual(ctx.exception.code, "FILE_URL_MISSING")


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for case in (
        TestProductionTransport, TestAuthorization, TestExecutor, TestStageAPolicy,
        TestActivation, TestFileUrl,
    ):
        suite.addTests(loader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
