"""NS3-T live Canvas transport for the exact Week 9 operation set.

This is the missing live production transport. It is deliberately *not* a
general Canvas client:

* Only the nine approved operations have named methods.
* Every mutating method requires an armed, already-consumed Ed25519 capability
  that binds the exact operation, course, target, payload hash, before-state,
  and (where relevant) schedule. A mutation without an armed capability fails
  before any network access.
* Arming verifies the capability against the pinned public key. There is no
  constructor parameter that replaces or disables that verification.
* The authenticated API path allowlist is exact and every list read follows
  Canvas pagination to exhaustion, so duplicate detection is complete.
* File uploads use the real Canvas initiate → multipart → complete → readback
  protocol. The Canvas bearer token is never attached to a storage host, and
  every redirect is checked against a narrow host policy.
* Every write reads back independent Canvas state.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any, Callable

from scripts.canvas_llm_phase22 import safe_http
from scripts.newsletter_studio.publishing import replay_authority as replay_authority_module
from scripts.newsletter_studio.publishing import week9_live_authority as authority
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload, sha_text

APPROVED_CANVAS_API_HOST = "thalesacademy.instructure.com"
STORAGE_HOST_SUFFIXES = (
    "amazonaws.com",
    "canvas-user-content.com",
    "inscloudgate.net",
    "instructure.com",
    "instructuremedia.com",
    "cloudfront.net",
)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_ASSET_BYTES = 2_000_000
MAX_DOWNLOAD_BYTES = 8_000_000
MAX_REDIRECTS = 3
MAX_LIST_PAGES = 50
BLOCKED_PATH_MARKERS = (
    "grades",
    "gradebook",
    "submissions",
    "analytics",
    "student",
    "users",
    "people",
    "enrollments",
    "settings",
    "rubrics",
    "outcomes",
    "quizzes",
    "modules",
    "conversations",
)

PAGE_BODY_UPDATE = authority.PAGE_BODY_UPDATE
FRONT_PAGE_BODY_UPDATE = authority.FRONT_PAGE_BODY_UPDATE
FRONT_PAGE_SELECTION = authority.FRONT_PAGE_SELECTION
FRONT_PAGE_RESTORE = authority.FRONT_PAGE_RESTORE
COURSE_FOLDER_CREATE = authority.COURSE_FOLDER_CREATE
COURSE_FILE_UPLOAD = authority.COURSE_FILE_UPLOAD
ASSIGNMENT_CREATE = authority.ASSIGNMENT_CREATE
ANNOUNCEMENT_CREATE = authority.ANNOUNCEMENT_CREATE
ANNOUNCEMENT_UPDATE = authority.ANNOUNCEMENT_UPDATE
ANNOUNCEMENT_SCHEDULE = authority.ANNOUNCEMENT_SCHEDULE


class Week9LiveError(PublishingError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "WEEK9_LIVE_ERROR",
        status: int = 409,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message, code=code, status=status)
        self.http_status = http_status


class PostWriteVerificationError(Week9LiveError):
    """A write request was transmitted and the readback definitely disagreed.

    Unlike an ambiguous transport failure (HTTP error, timeout), this is a
    definitive post-write invariant failure and must be reported as FAILED,
    never silently retried or auto-repaired.
    """

    definitive_post_write = True


@dataclass(frozen=True)
class PathRule:
    method: str
    pattern: re.Pattern[str]
    mutating: bool = False


def _rule(method: str, pattern: str, *, mutating: bool) -> PathRule:
    return PathRule(method=method, pattern=re.compile(pattern), mutating=mutating)


# Exact allowlist. Each scope may only reach the endpoints it needs.
SCOPE_PATH_RULES: dict[str, tuple[PathRule, ...]] = {
    PAGE_BODY_UPDATE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/front_page$", mutating=False),
        _rule("PUT", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=True),
    ),
    FRONT_PAGE_BODY_UPDATE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/front_page$", mutating=False),
        _rule("PUT", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=True),
    ),
    FRONT_PAGE_SELECTION: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/front_page$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=False),
        _rule("PUT", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=True),
    ),
    FRONT_PAGE_RESTORE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/front_page$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=False),
        _rule("PUT", r"^/api/v1/courses/(?P<cid>\d+)/pages/page_id:(?P<pid>\d+)$", mutating=True),
    ),
    COURSE_FOLDER_CREATE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/folders$", mutating=False),
        _rule("POST", r"^/api/v1/courses/(?P<cid>\d+)/folders$", mutating=True),
    ),
    COURSE_FILE_UPLOAD: (
        _rule("POST", r"^/api/v1/courses/(?P<cid>\d+)/files$", mutating=True),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/files$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/files/(?P<fid>\d+)$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/files/(?P<fid>\d+)/download$", mutating=False),
    ),
    ASSIGNMENT_CREATE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/assignment_groups$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/assignments$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/assignments/(?P<aid>\d+)$", mutating=False),
        _rule("POST", r"^/api/v1/courses/(?P<cid>\d+)/assignments$", mutating=True),
    ),
    ANNOUNCEMENT_CREATE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics$", mutating=False),
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics/(?P<tid>\d+)$", mutating=False),
        _rule("POST", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics$", mutating=True),
    ),
    ANNOUNCEMENT_UPDATE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics/(?P<tid>\d+)$", mutating=False),
        _rule("PUT", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics/(?P<tid>\d+)$", mutating=True),
    ),
    ANNOUNCEMENT_SCHEDULE: (
        _rule("GET", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics/(?P<tid>\d+)$", mutating=False),
        _rule("PUT", r"^/api/v1/courses/(?P<cid>\d+)/discussion_topics/(?P<tid>\d+)$", mutating=True),
    ),
}


def _host_is_https(url: str, *, allow_loopback: bool) -> bool:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https":
        return True
    return bool(allow_loopback and parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS)


def host_allowed(url: str, *, api_host: str, allow_loopback: bool = False) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if not _host_is_https(url, allow_loopback=allow_loopback):
        return False
    if host == api_host.lower():
        return True
    if allow_loopback and host in LOOPBACK_HOSTS:
        return True
    return any(host == suffix or host.endswith("." + suffix) for suffix in STORAGE_HOST_SUFFIXES)


class _RedirectPolicy(urllib.request.HTTPRedirectHandler):
    """Follow only allowlisted redirects and never forward Authorization."""

    def __init__(self, *, api_host: str, allow_loopback: bool) -> None:
        self.api_host = api_host
        self.allow_loopback = allow_loopback
        self.max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        try:
            fp.close()
        except Exception:  # noqa: BLE001
            pass
        absolute = urllib.parse.urljoin(req.full_url, newurl)
        if not host_allowed(absolute, api_host=self.api_host, allow_loopback=self.allow_loopback):
            raise Week9LiveError(
                f"redirect to a non-allowlisted host was refused: {safe_http.redact_url(absolute)}",
                code="REDIRECT_REFUSED",
                status=403,
            )
        stripped = {key: value for key, value in req.headers.items() if key.lower() != "authorization"}
        if code in (301, 302, 303):
            for key in list(stripped):
                if key.lower() == "content-type":
                    stripped.pop(key)
            return urllib.request.Request(absolute, headers=stripped, method="GET")
        return urllib.request.Request(
            absolute,
            data=req.data if req.get_method() == "POST" else None,
            headers=stripped,
            method=req.get_method(),
        )


@dataclass
class ArmedCapability:
    record: dict[str, Any]
    scope: str
    courseId: int
    descriptorId: str
    releaseManifestSha256: str
    payloadSha256: str
    beforeStateSha256: str | None
    scheduleUtc: str | None
    target: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "ArmedCapability":
        return cls(
            record=record,
            scope=str(record["scope"]),
            courseId=int(record["courseId"]),
            descriptorId=str(record.get("descriptorId") or ""),
            releaseManifestSha256=str(record.get("releaseManifestSha256") or ""),
            payloadSha256=str(record["payloadSha256"]),
            beforeStateSha256=record.get("beforeStateSha256"),
            scheduleUtc=record.get("scheduleUtc"),
            target=dict(record.get("target") or {}),
        )


def _body_hash(body: Any) -> str:
    return sha_text("" if body is None else str(body))


_SKIP_TAGS = frozenset({"script", "style", "link", "meta", "noscript", "template"})
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})
_FILE_REF_RE = re.compile(r"^/(?:courses/\d+/)?files/(\d+)(?:/|$)")
_CANVAS_FILE_HOST_SUFFIXES = (
    "amazonaws.com",
    "canvas-user-content.com",
    "inscloudgate.net",
    "instructure.com",
    "instructuremedia.com",
    "cloudfront.net",
)


def _canonical_ref(value: Any) -> str:
    """Canonical Canvas file reference, ignoring URL decoration.

    Only an Instructure-owned host with a real Canvas file path is collapsed to
    ``file:<id>``. A foreign host or a ``/files/<id>`` fragment inside a query
    string stays intact, so a changed link destination cannot masquerade as the
    approved file.
    """
    text = str(value or "")
    parts = urllib.parse.urlsplit(text)
    host = (parts.hostname or "").lower()
    if host and not any(
        host == suffix or host.endswith("." + suffix)
        for suffix in _CANVAS_FILE_HOST_SUFFIXES
    ):
        return text
    match = _FILE_REF_RE.match(parts.path)
    if match:
        return f"file:{match.group(1)}"
    return text


def _normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("\u00a0", " ")).strip()


class _SemanticHTMLParser(HTMLParser):
    """Extract the user-visible content Canvas must preserve on readback."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self._skip = 0
        self.text: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.images: list[tuple[str, str]] = []
        self.headings: list[tuple[str, str]] = []
        self.sections: list[str] = []
        self._heading: tuple[str, list[str]] | None = None
        self._anchor: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {name.lower(): (value or "") for name, value in attrs}
        # Do not exclude aria-hidden subtrees: aria-hidden hides content from
        # assistive technology, not from sighted readers. Divergent visible text
        # must remain part of the integrity comparison.
        hidden = False
        section_id = values.get("data-hn-section")
        if section_id:
            self.sections.append(section_id)
        if tag not in _VOID_TAGS:
            self._stack.append((tag, hidden))
        if tag in _SKIP_TAGS and tag not in _VOID_TAGS:
            self._skip += 1
        if self._skip:
            return
        if tag == "a":
            self._anchor = (_canonical_ref(values.get("href", "")), [])
        elif tag == "img":
            self.images.append((_canonical_ref(values.get("src", "")), _normalize_text(values.get("alt", ""))))
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = (tag, [])

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "a" and self._anchor is not None:
            href, parts = self._anchor
            self.links.append((href, _normalize_text("".join(parts))))
            self._anchor = None
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._heading is not None:
            heading, parts = self._heading
            self.headings.append((heading, _normalize_text("".join(parts))))
            self._heading = None
        for index in range(len(self._stack) - 1, -1, -1):
            open_tag, hidden = self._stack[index]
            if open_tag != tag:
                continue
            del self._stack[index:]
            if hidden or tag in _SKIP_TAGS:
                self._skip = max(0, self._skip - 1)
            return

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.text.append(data)
        if self._anchor is not None:
            self._anchor[1].append(data)
        if self._heading is not None:
            self._heading[1].append(data)


def semantic_html_fingerprint(fragment: Any) -> dict[str, Any]:
    """Stable content fingerprint tolerant of Canvas sanitization.

    Canvas injects its global stylesheet, strips some CSS declarations, and
    rewrites file URLs to the course-scoped form. Those transformations do not
    change the instructions a family reads. The fingerprint therefore compares
    normalized visible text, headings, anchors, image file ids/alt text and
    section identity, while ignoring decoration, scripts, styles and URL
    decoration.
    """
    parser = _SemanticHTMLParser()
    parser.feed("" if fragment is None else str(fragment))
    parser.close()
    return {
        "text": _normalize_text("".join(parser.text)),
        "headings": parser.headings,
        "links": sorted(parser.links, key=lambda item: (item[1], item[0])),
        "images": sorted(parser.images, key=lambda item: (item[0], item[1])),
        "sections": parser.sections,
    }


def semantic_page_match(left: Any, right: Any) -> bool:
    """True when two page bodies carry the same visible content."""
    return semantic_html_fingerprint(left) == semantic_html_fingerprint(right)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _same_instant(left: Any, right: Any) -> bool:
    """Compare two Canvas timestamps as instants, not as strings.

    Canvas normalizes timestamps (for example ``+00:00`` to ``Z``), so an exact
    string comparison would reject a correct write.
    """
    left_empty = left in (None, "")
    right_empty = right in (None, "")
    if left_empty or right_empty:
        return left_empty and right_empty
    left_ts = _parse_ts(left)
    right_ts = _parse_ts(right)
    if left_ts is not None and right_ts is not None:
        return left_ts == right_ts
    return str(left) == str(right)


_PARAM_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-\[\]]+$")


def _multipart(fields: dict[str, Any], *, filename: str, mime: str, data: bytes) -> tuple[bytes, str]:
    for value in (filename, mime):
        if any(ch in str(value) for ch in ('"', "\r", "\n")):
            raise Week9LiveError("upload filename or MIME contains an illegal character", code="UPLOAD_FIELD_INVALID", status=403)
    boundary = "----NS3TBoundary" + secrets.token_hex(16)
    head: list[bytes] = []
    for key, value in fields.items():
        if not _PARAM_KEY_RE.fullmatch(str(key)) or any(ch in str(value) for ch in ("\r", "\n")):
            raise Week9LiveError("Canvas returned an unsafe upload parameter", code="UPLOAD_FIELD_INVALID", status=502)
        head.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    file_head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return b"".join(head) + file_head + data + tail, f"multipart/form-data; boundary={boundary}"


class Week9LiveCanvas:
    """Narrow live Canvas transport for the approved Week 9 operations."""

    is_fake = False
    transport = "live"

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        api_host: str = APPROVED_CANVAS_API_HOST,
        allow_loopback: bool = False,
        timeout: int = 30,
        clock: Callable[[], datetime] | None = None,
        allowed_scopes: frozenset[str] | None = None,
        activation: Any | None = None,
        production: bool = False,
        read_only: bool = False,
    ) -> None:
        if not base_url or not token:
            raise Week9LiveError("live Canvas requires a base URL and token", code="CREDENTIALS_REQUIRED", status=403)
        parsed = urllib.parse.urlsplit(base_url.rstrip("/"))
        if not _host_is_https(base_url, allow_loopback=allow_loopback):
            raise Week9LiveError("live Canvas base URL must be HTTPS", code="INSECURE_BASE_URL", status=403)
        if (parsed.hostname or "").lower() != api_host.lower() and not (allow_loopback and (parsed.hostname or "") in LOOPBACK_HOSTS):
            raise Week9LiveError(
                f"live Canvas base URL host {(parsed.hostname or '').lower()} is not the approved host {api_host}",
                code="WRONG_CANVAS_HOST",
                status=403,
            )
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.api_host = api_host
        self.allow_loopback = bool(allow_loopback)
        self.timeout = int(timeout)
        self._clock = clock or _utc_now
        self.allowed_scopes = (
            frozenset(allowed_scopes) if allowed_scopes is not None
            else frozenset(authority.ALLOWED_SCOPES)
        )
        self._activation = activation
        self._production = bool(production)
        self._read_only = bool(read_only)
        if self._read_only and self._production:
            raise Week9LiveError(
                "a read-only transport cannot be a production write transport",
                code="TRANSPORT_MODE_INVALID",
                status=403,
            )
        unknown = self.allowed_scopes - frozenset(authority.ALLOWED_SCOPES)
        if unknown:
            raise Week9LiveError(f"unknown stage scopes: {sorted(unknown)}", code="STAGE_SCOPE_INVALID", status=403)
        if not self.allowed_scopes:
            raise Week9LiveError("a live transport needs at least one allowed scope", code="STAGE_SCOPE_INVALID", status=403)
        self._armed: ArmedCapability | None = None
        self._write_attempted = False
        self._audit: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Capability gate
    # ------------------------------------------------------------------
    def arm(self, record: dict[str, Any], *, expected_scope_sha256: str | None = None) -> ArmedCapability:
        """Verify and arm exactly one consumed capability.

        Verification always uses the pinned public key; there is no override.
        The capability must already carry a durable consumption marker whose
        binding matches this exact record.
        """
        reasons = authority.verify_capability(record, require_unused=False, now=self._clock())
        if reasons:
            raise Week9LiveError("; ".join(reasons), code="CAPABILITY_INVALID", status=403)
        if self._read_only:
            raise Week9LiveError(
                "a read-only transport cannot arm a write capability",
                code="READ_ONLY_TRANSPORT",
                status=403,
            )
        if str(record.get("scope")) not in self.allowed_scopes:
            raise Week9LiveError(
                f"scope {record.get('scope')} is not allowed for this transport stage",
                code="SCOPE_NOT_ALLOWED_FOR_STAGE",
                status=403,
            )
        if self._production and self._activation is None:
            raise Week9LiveError(
                "production transport requires a verified activation record",
                code="ACTIVATION_REQUIRED",
                status=403,
            )
        if self._activation is not None:
            from scripts.newsletter_studio.publishing import week9_artifact

            if not isinstance(self._activation, week9_artifact.VerifiedActivation):
                raise Week9LiveError(
                    "activation record is not verified",
                    code="ACTIVATION_UNVERIFIED",
                    status=403,
                )
            if not record.get("releaseScopeSha256"):
                raise Week9LiveError(
                    "production capability is not bound to an approved release scope",
                    code="RELEASE_SCOPE_REQUIRED",
                    status=403,
                )
            if expected_scope_sha256 is not None and record.get("releaseScopeSha256") != expected_scope_sha256:
                raise Week9LiveError(
                    "capability release-scope fingerprint does not match the executing release",
                    code="RELEASE_SCOPE_FINGERPRINT_MISMATCH",
                    status=403,
                )
            if record.get("artifactIdentity") != self._activation.get("artifactIdentity"):
                raise Week9LiveError(
                    "capability artifact identity does not match the activation record",
                    code="CAPABILITY_ARTIFACT_MISMATCH",
                    status=403,
                )
            try:
                week9_artifact.assert_operation_allowed(
                    self._activation,
                    scope=str(record.get("scope") or ""),
                    course_id=int(record.get("courseId") or 0),
                    descriptor_id=str(record.get("descriptorId") or ""),
                )
            except week9_artifact.ActivationError as exc:
                raise Week9LiveError(str(exc), code=exc.code, status=403) from exc
            if self._activation.get("releaseStage") == "assets":
                from scripts.newsletter_studio.publishing import week9_stage_a

                try:
                    week9_stage_a.assert_operation_target_allowed(
                        descriptor_id=str(record.get("descriptorId") or ""),
                        scope=str(record.get("scope") or ""),
                        target=dict(record.get("target") or {}),
                        payload_sha256=str(record.get("payloadSha256") or ""),
                    )
                except week9_stage_a.StageAPolicyError as exc:
                    raise Week9LiveError(str(exc), code=exc.code, status=403) from exc
        capability_id = str(record.get("capabilityId") or "")
        marker = authority.consume_marker(capability_id)
        expected_binding = replay_authority_module.binding_sha256(record)
        if (
            not marker
            or marker.get("capabilityId") != capability_id
            or marker.get("approvalNonceSha256") != record.get("approvalNonceSha256")
            or marker.get("bindingSha256") != expected_binding
        ):
            raise Week9LiveError(
                "capability must be consumed through the replay authority before arming",
                code="CAPABILITY_NOT_CONSUMED",
                status=403,
            )
        self._armed = ArmedCapability.from_record(record)
        self._write_attempted = False
        return self._armed

    def disarm(self) -> None:
        self._armed = None

    def armed(self) -> ArmedCapability | None:
        return self._armed

    def write_attempted(self) -> bool:
        """True when the last armed operation issued a mutating request."""
        return self._write_attempted

    def _require(self, scope: str) -> ArmedCapability:
        # Capture-and-clear is atomic with respect to this object, so two
        # threads sharing a client cannot both use one capability.
        armed, self._armed = self._armed, None
        if armed is None:
            raise Week9LiveError(
                f"{scope} requires an armed one-use capability; no network request was made",
                code="CAPABILITY_REQUIRED",
                status=403,
            )
        if armed.scope != scope:
            raise Week9LiveError(
                f"armed capability covers {armed.scope}, not {scope}",
                code="CAPABILITY_SCOPE_MISMATCH",
                status=403,
            )
        return armed

    # ------------------------------------------------------------------
    # HTTP primitives
    # ------------------------------------------------------------------
    def _validate_path(self, scope: str, method: str, path: str) -> None:
        split = urllib.parse.urlsplit(path)
        clean = split.path
        lowered = path.lower()
        if any(marker in lowered for marker in BLOCKED_PATH_MARKERS):
            raise Week9LiveError(
                f"endpoint touches a blocked Canvas area: {safe_http.redact_url(clean)}",
                code="BLOCKED_PATH",
                status=403,
            )
        allowed_query = {"page", "per_page", "only_announcements"}
        for key in urllib.parse.parse_qs(split.query, keep_blank_values=True):
            if key not in allowed_query:
                raise Week9LiveError(
                    f"query parameter {key!r} is not allowed for {scope}",
                    code="QUERY_NOT_ALLOWED",
                    status=403,
                )
        for rule in SCOPE_PATH_RULES.get(scope, ()):
            if rule.method == method.upper() and rule.pattern.match(clean):
                return
        raise Week9LiveError(
            f"{method.upper()} {safe_http.redact_url(clean)} is not allowlisted for {scope}",
            code="PATH_NOT_ALLOWLISTED",
            status=403,
        )

    def _api_response(self, scope: str, method: str, path: str, data: dict[str, Any] | None = None):
        if self._read_only and method.upper() != "GET":
            raise Week9LiveError(
                "a read-only transport refused a mutating API request",
                code="READ_ONLY_TRANSPORT",
                status=403,
            )
        self._validate_path(scope, method, path)
        url = f"{self.base_url}{path}"
        body = None
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
        try:
            with safe_http.open_authenticated(request, timeout=self.timeout) as response:
                text = response.read().decode("utf-8")
                payload = json.loads(text) if text else {}
                return payload, dict(response.headers.items())
        except Week9LiveError:
            raise
        except urllib.error.HTTPError as exc:
            safe_http.sanitize_exception(exc, self.token)
            detail = ""
            try:
                detail = (exc.read() or b"").decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                detail = ""
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(path)} failed with HTTP {exc.code}: "
                f"{safe_http.redact_secret(detail or exc.reason, self.token)}",
                code="CANVAS_HTTP_ERROR",
                status=502,
                http_status=exc.code,
            ) from exc
        except urllib.error.URLError as exc:
            safe_http.sanitize_exception(exc, self.token)
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(path)} transport failure: "
                f"{safe_http.redact_secret(exc.reason, self.token)}",
                code="CANVAS_TRANSPORT_ERROR",
                status=502,
            ) from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(path)} returned a non-JSON response",
                code="CANVAS_BAD_RESPONSE",
                status=502,
            ) from exc
        except OSError as exc:
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(path)} transport failure",
                code="CANVAS_TRANSPORT_ERROR",
                status=502,
            ) from exc

    def _api_json(self, scope: str, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        payload, _headers = self._api_response(scope, method, path, data)
        return payload

    def _api_list(self, scope: str, path: str) -> list[dict[str, Any]]:
        """GET every page of a Canvas list endpoint using ``Link: rel=next``."""
        items: list[dict[str, Any]] = []
        next_path: str | None = path
        seen: set[str] = set()
        pages = 0
        while next_path:
            if next_path in seen:
                raise Week9LiveError(
                    "Canvas pagination loop detected", code="PAGINATION_LOOP", status=502,
                )
            seen.add(next_path)
            pages += 1
            if pages > MAX_LIST_PAGES:
                raise Week9LiveError(
                    "Canvas pagination exceeded the page cap; refusing a truncated list",
                    code="PAGINATION_INCOMPLETE",
                    status=502,
                )
            payload, headers = self._api_response(scope, "GET", next_path)
            if isinstance(payload, list):
                items.extend(item for item in payload if isinstance(item, dict))
            elif isinstance(payload, dict):
                items.append(payload)
            # Header lookup is case-insensitive across implementations.
            link = next((value for key, value in headers.items() if key.lower() == "link"), "")
            next_url = None
            for part in str(link).split(","):
                if re.search(r'rel\s*=\s*"?next"?', part):
                    start, end = part.find("<"), part.find(">")
                    if 0 <= start < end:
                        next_url = part[start + 1:end]
            if not next_url:
                next_path = None
                break
            absolute = urllib.parse.urljoin(f"{self.base_url}{next_path}", next_url)
            origin = urllib.parse.urlsplit(self.base_url)
            candidate = urllib.parse.urlsplit(absolute)
            if (origin.scheme, origin.netloc) != (candidate.scheme, candidate.netloc):
                raise Week9LiveError("pagination origin mismatch", code="PAGINATION_ORIGIN_MISMATCH", status=502)
            next_path = candidate.path + (f"?{candidate.query}" if candidate.query else "")
        return items

    def _opener(self) -> urllib.request.OpenerDirector:
        return urllib.request.build_opener(
            _RedirectPolicy(api_host=self.api_host, allow_loopback=self.allow_loopback),
            urllib.request.ProxyHandler({}),
        )

    def _open_bytes(
        self,
        url: str,
        *,
        method: str = "GET",
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes, str]:
        if self._read_only and method.upper() != "GET":
            raise Week9LiveError(
                "a read-only transport refused a mutating download/upload request",
                code="READ_ONLY_TRANSPORT",
                status=403,
            )
        if not host_allowed(url, api_host=self.api_host, allow_loopback=self.allow_loopback):
            raise Week9LiveError(
                f"refused non-allowlisted destination {safe_http.redact_url(url)}",
                code="HOST_REFUSED",
                status=403,
            )
        request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with self._opener().open(request, timeout=max(self.timeout, 60)) as response:
                payload = response.read(MAX_DOWNLOAD_BYTES + 1)
                if len(payload) > MAX_DOWNLOAD_BYTES:
                    raise Week9LiveError("download exceeded the size limit", code="DOWNLOAD_TOO_LARGE", status=413)
                return response.status, dict(response.headers.items()), payload, response.geturl()
        except Week9LiveError:
            raise
        except urllib.error.HTTPError as exc:
            safe_http.sanitize_exception(exc, self.token)
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(url)} failed with HTTP {exc.code}",
                code="CANVAS_HTTP_ERROR",
                status=502,
            ) from exc
        except urllib.error.URLError as exc:
            safe_http.sanitize_exception(exc, self.token)
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(url)} transport failure: "
                f"{safe_http.redact_secret(exc.reason, self.token)}",
                code="CANVAS_TRANSPORT_ERROR",
                status=502,
            ) from exc
        except OSError as exc:
            raise Week9LiveError(
                f"{method.upper()} {safe_http.redact_url(url)} transport failure",
                code="CANVAS_TRANSPORT_ERROR",
                status=502,
            ) from exc

    # ------------------------------------------------------------------
    # Read-only primitives (no capability needed)
    # ------------------------------------------------------------------
    def get_page(self, course_id: int, page_id: str) -> dict[str, Any]:
        return self._api_json(PAGE_BODY_UPDATE, "GET", f"/api/v1/courses/{course_id}/pages/page_id:{page_id}")

    def get_front_page(self, course_id: int) -> dict[str, Any]:
        return self._api_json(FRONT_PAGE_SELECTION, "GET", f"/api/v1/courses/{course_id}/front_page")

    def _get_front_page_optional(self, course_id: int, scope: str) -> dict[str, Any] | None:
        try:
            return self._api_json(scope, "GET", f"/api/v1/courses/{course_id}/front_page")
        except Week9LiveError as exc:
            if exc.code == "CANVAS_HTTP_ERROR" and exc.http_status == 404:
                return None
            raise

    def get_assignment(self, course_id: int, assignment_id: str) -> dict[str, Any]:
        return self._api_json(ASSIGNMENT_CREATE, "GET", f"/api/v1/courses/{course_id}/assignments/{assignment_id}")

    def list_assignments(self, course_id: int) -> list[dict[str, Any]]:
        return self._api_list(ASSIGNMENT_CREATE, f"/api/v1/courses/{course_id}/assignments?per_page=100")

    def list_assignment_groups(self, course_id: int) -> list[dict[str, Any]]:
        return self._api_list(ASSIGNMENT_CREATE, f"/api/v1/courses/{course_id}/assignment_groups?per_page=100")

    def get_announcement(self, course_id: int, topic_id: str) -> dict[str, Any]:
        return self._api_json(ANNOUNCEMENT_CREATE, "GET", f"/api/v1/courses/{course_id}/discussion_topics/{topic_id}")

    def list_announcements(self, course_id: int) -> list[dict[str, Any]]:
        items = self._api_list(
            ANNOUNCEMENT_CREATE,
            f"/api/v1/courses/{course_id}/discussion_topics?only_announcements=true&per_page=100",
        )
        return [item for item in items if item.get("is_announcement") or item.get("announcement_id")]

    def list_folders(self, course_id: int) -> list[dict[str, Any]]:
        return self._api_list(COURSE_FOLDER_CREATE, f"/api/v1/courses/{course_id}/folders?per_page=100")

    def get_file(self, course_id: int, file_id: str) -> dict[str, Any]:
        return self._api_json(COURSE_FILE_UPLOAD, "GET", f"/api/v1/courses/{course_id}/files/{file_id}")

    @staticmethod
    def stable_file_url(course_id: int, record: dict[str, Any]) -> str:
        """Return the most stable Canvas-hosted URL for an uploaded file.

        Canvas file objects expose ``preview_url`` for embeddable images and a
        verifier-bearing ``url`` for direct download. Falling back to the
        canonical course file page keeps the newsletter bound to a stable
        Canvas object even if one optional field is absent.
        """
        for key in ("preview_url", "url"):
            value = str(record.get(key) or "").strip()
            if value:
                return value
        file_id = str(record.get("id") or "")
        if not file_id:
            raise Week9LiveError("file record has no id or URL", code="FILE_URL_MISSING", status=502)
        return f"https://{APPROVED_CANVAS_API_HOST}/courses/{int(course_id)}/files/{file_id}"

    def _readback_retry(self, callback, *, attempts: int = 4, delay: float = 0.25):
        """Retry only a bounded, read-only Canvas readback.

        Canvas can briefly lag after a successful write. Retrying the read is
        safe; the write is never repeated. Any non-transient error or the final
        attempt is raised unchanged.
        """
        retryable = frozenset({"READBACK_MISSING", "UPLOAD_IDENTITY_UNKNOWN", "CANVAS_HTTP_ERROR"})
        last: Week9LiveError | None = None
        for index in range(max(1, int(attempts))):
            try:
                return callback()
            except Week9LiveError as exc:
                last = exc
                if exc.code not in retryable or index + 1 >= attempts:
                    raise
                time.sleep(max(0.0, float(delay)))
        if last is not None:
            raise last
        raise Week9LiveError("readback did not run", code="READBACK_MISSING", status=502)

    def list_files(self, course_id: int) -> list[dict[str, Any]]:
        return self._api_list(COURSE_FILE_UPLOAD, f"/api/v1/courses/{course_id}/files?per_page=100")

    def _download_headers(self, url: str) -> dict[str, str]:
        """Send the bearer token only to the Canvas API host, never storage.

        Canvas file objects can point directly at ``canvas-user-content.com`` or
        ``inscloudgate.net``. Those hosts must receive the verifier URL, not the
        owner's Canvas token. Redirects already strip Authorization; this closes
        the first-hop case as well.
        """
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host == self.api_host.lower() or (self.allow_loopback and host in LOOPBACK_HOSTS):
            return {"Authorization": f"Bearer {self.token}"}
        return {}

    def download_file_sha256(self, course_id: int, file_id: str) -> tuple[str, int]:
        """Download a course file and return (sha256, size).

        Canvas returns the canonical download URL on the file object, usually as
        ``/files/{id}/download?download_frd=1&verifier=...`` rather than a
        course-scoped API path. Try that first, then the documented fallbacks.
        Only read-only GETs are made and every candidate must pass the same host
        policy. The bearer token is attached only to the Canvas API host.
        """
        candidates: list[str] = []
        try:
            record = self.get_file(course_id, file_id)
        except Week9LiveError:
            record = {}
        for key in ("url", "preview_url"):
            value = str(record.get(key) or "").strip()
            if value and value not in candidates:
                candidates.append(value)
        for fallback in (
            f"{self.base_url}/api/v1/courses/{course_id}/files/{file_id}/download",
            f"{self.base_url}/api/v1/files/{file_id}/download",
        ):
            if fallback not in candidates:
                candidates.append(fallback)
        last: Week9LiveError | None = None
        for url in candidates:
            try:
                status, _headers, payload, _final = self._open_bytes(
                    url, headers=self._download_headers(url),
                )
            except Week9LiveError as exc:
                last = exc
                continue
            if status != 200:
                last = Week9LiveError(
                    f"file download returned HTTP {status}", code="DOWNLOAD_FAILED", status=502,
                )
                continue
            return hashlib.sha256(payload).hexdigest(), len(payload)
        if last is not None:
            raise last
        raise Week9LiveError("file download has no usable URL", code="DOWNLOAD_FAILED", status=502)

    @staticmethod
    def normalize_folder_name(full_name: Any) -> str:
        """Normalize a Canvas folder path to ``A/B`` for stable comparison.

        Canvas returns ``course files/Q2W9 Newsletter/Spirit Week`` while the
        approved descriptor uses ``Course Files / Q2W9 Newsletter / Spirit Week``.
        Comparing the normalized tail path keeps the exact approved segments
        without depending on Canvas's presentation prefix.
        """
        parts = [part.strip() for part in str(full_name or "").split("/") if part.strip()]
        if parts and parts[0].lower() == "course files":
            parts = parts[1:]
        return "/".join(parts)

    @staticmethod
    def _full_name_parts(full_name: Any) -> list[str]:
        return [part.strip() for part in str(full_name or "").split("/") if part.strip()]

    @classmethod
    def _leaf_name(cls, folder: dict[str, Any]) -> str:
        parts = cls._full_name_parts(folder.get("full_name"))
        return parts[-1] if parts else ""

    @staticmethod
    def folder_owner_id(folder: dict[str, Any]) -> str:
        """Return the Canvas course owner from the fields Canvas really sends.

        Canvas's course folder object does not normally include ``course_id``.
        It identifies ownership with ``context_type`` + ``context_id``. Some
        responses include a convenience ``course_id`` as well. Every observed
        signal must agree; a missing or contradictory signal fails closed.
        """
        course_value = folder.get("course_id")
        context_value = folder.get("context_id")
        context_type = folder.get("context_type")
        ids: set[str] = set()
        if course_value not in (None, ""):
            ids.add(str(course_value))
        if context_value not in (None, ""):
            ids.add(str(context_value))
        if context_type not in (None, ""):
            if str(context_type).strip().lower() != "course":
                raise Week9LiveError(
                    f"folder context_type {context_type!r} is not a course context",
                    code="FOLDER_OWNERSHIP_CONFLICT",
                    status=409,
                )
            if context_value in (None, ""):
                raise Week9LiveError(
                    "folder declares a course context_type without a context_id",
                    code="FOLDER_OWNERSHIP_UNKNOWN",
                    status=409,
                )
        if not ids:
            raise Week9LiveError(
                "folder response has no course ownership field",
                code="FOLDER_OWNERSHIP_UNKNOWN",
                status=409,
            )
        if len(ids) > 1:
            raise Week9LiveError(
                "folder ownership fields disagree",
                code="FOLDER_OWNERSHIP_CONFLICT",
                status=409,
            )
        return next(iter(ids))

    @classmethod
    def assert_folder_owned_by_course(cls, folder: dict[str, Any], course_id: int) -> None:
        owner = cls.folder_owner_id(folder)
        if owner != str(int(course_id)):
            raise Week9LiveError(
                "created folder belongs to the wrong course",
                code="FOLDER_COURSE_MISMATCH",
                status=409,
            )

    @staticmethod
    def _folder_index(folders: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for folder in folders:
            folder_id = str(folder.get("id") or "")
            if not folder_id:
                raise Week9LiveError("folder response has no id", code="FOLDER_IDENTITY_INVALID", status=502)
            if folder_id in index:
                raise Week9LiveError(
                    f"folder id {folder_id} appears more than once",
                    code="FOLDER_IDENTITY_AMBIGUOUS",
                    status=409,
                )
            index[folder_id] = folder
        return index

    def _folder_chain(
        self,
        folder: dict[str, Any],
        index: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return the leaf-to-root ancestor chain, failing closed on any gap."""
        chain: list[dict[str, Any]] = []
        seen: set[str] = set()
        current: dict[str, Any] | None = folder
        while current is not None:
            folder_id = str(current.get("id") or "")
            if folder_id in seen:
                raise Week9LiveError("folder parent chain contains a cycle", code="FOLDER_CHAIN_CYCLE", status=409)
            seen.add(folder_id)
            chain.append(current)
            parent_id = current.get("parent_folder_id")
            if parent_id in (None, ""):
                break
            current = index.get(str(parent_id))
            if current is None:
                raise Week9LiveError(
                    "folder parent chain is incomplete",
                    code="FOLDER_CHAIN_INCOMPLETE",
                    status=409,
                )
        return chain

    def _course_root_folder(
        self,
        course_id: int,
        folders: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        records = list(folders) if folders is not None else self.list_folders(course_id)
        roots = [
            folder for folder in records
            if self.normalize_folder_name(folder.get("full_name")) == ""
            and folder.get("parent_folder_id") in (None, "")
        ]
        if not roots:
            raise Week9LiveError("course files root folder is missing", code="FOLDER_ROOT_MISSING", status=409)
        if len(roots) > 1:
            raise Week9LiveError("course files root folder is ambiguous", code="FOLDER_ROOT_AMBIGUOUS", status=409)
        root = roots[0]
        self.assert_folder_owned_by_course(root, course_id)
        return root

    def inspect_folder_path(
        self,
        course_id: int,
        folder_path: str,
        *,
        expected_root_id: str | None = None,
        folders: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Inspect a folder path and its complete parent chain without writing.

        The result is deliberately data-only: callers that make a decision
        (preflight, recovery) can report every problem instead of relying on
        the last folder name alone.
        """
        records = list(folders) if folders is not None else self.list_folders(course_id)
        index = self._folder_index(records)
        wanted = self.normalize_folder_name(folder_path)
        wanted_segments = tuple(part for part in wanted.split("/") if part)
        result: dict[str, Any] = {
            "folderPath": folder_path,
            "normalizedPath": wanted,
            "present": False,
            "ok": False,
            "folder": None,
            "folderId": None,
            "chainIds": [],
            "rootFolderId": None,
            "errors": [],
            "duplicateNameArtifacts": [],
        }
        leaf = wanted_segments[-1] if wanted_segments else ""
        result["duplicateNameArtifacts"] = [
            {
                "id": str(folder.get("id")),
                "fullName": folder.get("full_name"),
                "parentFolderId": folder.get("parent_folder_id"),
            }
            for folder in records
            if leaf and self._leaf_name(folder) == leaf
            and self.normalize_folder_name(folder.get("full_name")) != wanted
        ]
        candidates = [
            folder for folder in records
            if self.normalize_folder_name(folder.get("full_name")) == wanted
        ]
        if not candidates:
            return result
        if len(candidates) > 1:
            result["errors"].append("FOLDER_AMBIGUOUS")
            result["folderIds"] = sorted(str(folder.get("id")) for folder in candidates)
            return result
        folder = candidates[0]
        result.update({"present": True, "folder": folder, "folderId": str(folder.get("id"))})
        try:
            self.assert_folder_owned_by_course(folder, course_id)
        except Week9LiveError as exc:
            result["errors"].append(exc.code)
        try:
            chain = self._folder_chain(folder, index)
        except Week9LiveError as exc:
            result["errors"].append(exc.code)
            return result
        result["chainIds"] = [str(item.get("id")) for item in chain]
        root = chain[-1]
        result["rootFolderId"] = str(root.get("id"))
        for ancestor in chain:
            try:
                self.assert_folder_owned_by_course(ancestor, course_id)
            except Week9LiveError as exc:
                result["errors"].append(exc.code)
        if expected_root_id is not None and str(root.get("id")) != str(expected_root_id):
            result["errors"].append("FOLDER_ROOT_MISMATCH")
        if expected_root_id is None:
            try:
                self._course_root_folder(course_id, records)
            except Week9LiveError as exc:
                result["errors"].append(exc.code)
        if (
            self.normalize_folder_name(root.get("full_name")) != ""
            or root.get("parent_folder_id") not in (None, "")
        ):
            result["errors"].append("FOLDER_ROOT_INVALID")
        chain_segments = tuple(
            self._leaf_name(item) for item in reversed(chain)
        )[1:]
        if chain_segments != wanted_segments:
            result["errors"].append("FOLDER_PATH_CONTRADICTION")
        if self.normalize_folder_name(folder.get("full_name")) != "/".join(chain_segments):
            result["errors"].append("FOLDER_PATH_CONTRADICTION")
        result["ok"] = not result["errors"]
        return result

    def resolve_folder(
        self,
        course_id: int,
        folder_path: str,
        *,
        expected_root_id: str | None = None,
        folders: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Resolve one exact folder path and verify its full parent chain."""
        state = self.inspect_folder_path(
            course_id, folder_path, expected_root_id=expected_root_id, folders=folders,
        )
        if "FOLDER_AMBIGUOUS" in (state.get("errors") or []):
            raise Week9LiveError(
                "more than one folder has this exact full path",
                code="FOLDER_AMBIGUOUS",
                status=409,
            )
        if not state["present"]:
            raise Week9LiveError("folder is missing", code="PARENT_FOLDER_MISSING", status=409)
        if not state["ok"]:
            code = str((state.get("errors") or ["FOLDER_PATH_MISMATCH"])[0])
            raise Week9LiveError(
                f"folder path is not the approved nested location: {code}",
                code=code,
                status=409,
            )
        return dict(state["folder"])

    def folder_chain_ids(
        self,
        course_id: int,
        folder: dict[str, Any],
        *,
        folders: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        records = list(folders) if folders is not None else self.list_folders(course_id)
        index = self._folder_index(records)
        return [str(item.get("id")) for item in self._folder_chain(folder, index)]

    def _resolve_parent_folder(
        self,
        course_id: int,
        *,
        parent_folder_id: str | None,
        parent_folder_path: str | None,
        folders: list[dict[str, Any]],
    ) -> dict[str, Any]:
        index = self._folder_index(folders)
        by_id = None
        if parent_folder_id is not None:
            by_id = index.get(str(parent_folder_id))
            if by_id is None:
                raise Week9LiveError("parent folder id is missing", code="PARENT_FOLDER_MISSING", status=409)
        by_path = None
        if parent_folder_path is not None:
            if self.normalize_folder_name(parent_folder_path) == "":
                by_path = self._course_root_folder(course_id, folders)
            else:
                by_path = self.resolve_folder(course_id, parent_folder_path, folders=folders)
        if by_id is not None and by_path is not None:
            if str(by_id.get("id")) != str(by_path.get("id")):
                raise Week9LiveError(
                    "parent folder id and path point at different folders",
                    code="FOLDER_PARENT_CONFLICT",
                    status=409,
                )
        parent = by_path or by_id
        if parent is None:
            raise Week9LiveError(
                "folder creation needs an explicit course-files parent; Canvas defaults are refused",
                code="FOLDER_PARENT_REQUIRED",
                status=403,
            )
        self.assert_folder_owned_by_course(parent, course_id)
        parent_path = self.normalize_folder_name(parent.get("full_name"))
        if parent_path == "":
            self._course_root_folder(course_id, folders)
        else:
            self.resolve_folder(course_id, str(parent.get("full_name")), folders=folders)
        return parent

    # ------------------------------------------------------------------
    # PAGE_BODY_UPDATE
    # ------------------------------------------------------------------
    def update_page_body(self, course_id: int, page_id: str, body: str) -> dict[str, Any]:
        armed = self._require(PAGE_BODY_UPDATE)
        target = armed.target
        if int(course_id) != armed.courseId or str(page_id) != str(target.get("pageId")):
            raise Week9LiveError("page update target does not match the capability", code="TARGET_MISMATCH", status=403)
        if sha_text(body) != armed.payloadSha256:
            raise Week9LiveError("page body does not match the authorized payload", code="PAYLOAD_MISMATCH", status=409)
        before = self.get_page(course_id, page_id)
        if str(before.get("url")) != str(target.get("slug")) or str(before.get("title")) != str(target.get("title")):
            raise Week9LiveError("page identity changed after authorization", code="PAGE_MISMATCH", status=409)
        if before.get("published") is not bool(target.get("published")):
            raise Week9LiveError("page published state changed after authorization", code="PAGE_STATE_MISMATCH", status=409)
        # Generic PAGE_BODY_UPDATE is permanently forbidden from touching a
        # Front Page. Independently read the Front Page endpoint so a page that
        # became Front Page after authorization can never be mutated here.
        if bool(before.get("front_page")) is not bool(target.get("frontPage")) or bool(before.get("front_page")):
            raise Week9LiveError(
                "PAGE_BODY_UPDATE cannot target the current front page",
                code="FRONT_PAGE_FORBIDDEN",
                status=409,
            )
        front_before = self._get_front_page_optional(course_id, PAGE_BODY_UPDATE)
        front_before_id = str((front_before or {}).get("page_id") or (front_before or {}).get("id") or "")
        if front_before_id == str(page_id):
            raise Week9LiveError(
                "PAGE_BODY_UPDATE cannot target the current front page",
                code="FRONT_PAGE_FORBIDDEN",
                status=409,
            )
        if _body_hash(before.get("body")) != str(armed.beforeStateSha256):
            raise Week9LiveError("page before-state changed after authorization", code="BEFORE_STATE_CHANGED", status=409)
        self._write_attempted = True
        self._api_json(PAGE_BODY_UPDATE, "PUT", f"/api/v1/courses/{course_id}/pages/page_id:{page_id}", {
            "wiki_page[body]": body,
            "wiki_page[published]": "true",
        })
        after = self.get_page(course_id, page_id)
        after_body = str(after.get("body") or "")
        if sha_text(after_body) == armed.payloadSha256:
            readback_mode = "exact"
        elif semantic_page_match(after_body, body):
            # Canvas sanitizes stored HTML (injected global stylesheet, removed
            # unsupported CSS, course-scoped file URLs). The visible content,
            # headings, links, image ids and sections are unchanged.
            readback_mode = "semantic"
        else:
            raise PostWriteVerificationError("page readback body hash does not match the write", code="READBACK_MISMATCH", status=409)
        if str(after.get("title")) != str(target.get("title")):
            raise PostWriteVerificationError("page readback title changed unexpectedly", code="READBACK_TITLE_CHANGED", status=409)
        if str(after.get("url")) != str(target.get("slug")):
            raise PostWriteVerificationError("page readback slug changed unexpectedly", code="READBACK_SLUG_CHANGED", status=409)
        if bool(after.get("front_page")):
            raise PostWriteVerificationError("page readback unexpectedly became the front page", code="FRONT_PAGE_CHANGED", status=409)
        front_after = self._get_front_page_optional(course_id, PAGE_BODY_UPDATE)
        front_after_id = str((front_after or {}).get("page_id") or (front_after or {}).get("id") or "")
        if front_before_id != front_after_id or front_after_id == str(page_id):
            raise PostWriteVerificationError("front page selection changed during page update", code="FRONT_PAGE_CHANGED", status=409)
        receipt = {
            "operation": "UPDATE_PAGE_BODY",
            "courseId": course_id,
            "pageId": str(after.get("page_id") or page_id),
            "slug": after.get("url"),
            "title": after.get("title"),
            "published": after.get("published"),
            "frontPage": bool(after.get("front_page")),
            "frontPageId": front_after_id or None,
            "frontPagePreserved": True,
            "bodySha256": _body_hash(after.get("body")),
            "readbackMode": readback_mode,
        }
        self._record(receipt)
        return receipt

    # ------------------------------------------------------------------
    # FRONT_PAGE_BODY_UPDATE
    # ------------------------------------------------------------------
    def _front_page_identity(
        self,
        course_id: int,
        page_id: str,
        target: dict[str, Any],
        *,
        stage: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """GET both the exact page and the course Front Page independently."""
        error_cls = PostWriteVerificationError if stage == "after" else Week9LiveError
        page = self._api_json(
            FRONT_PAGE_BODY_UPDATE, "GET",
            f"/api/v1/courses/{course_id}/pages/page_id:{page_id}",
        )
        front = self._get_front_page_optional(course_id, FRONT_PAGE_BODY_UPDATE)
        page_id_value = str(page.get("page_id") or page.get("id") or "")
        front_id = str((front or {}).get("page_id") or (front or {}).get("id") or "")
        code_prefix = "BEFORE" if stage == "before" else "READBACK"
        if page_id_value != str(target.get("pageId")):
            raise error_cls(
                "page endpoint did not identify the authorized page",
                code=f"{code_prefix}_PAGE_MISMATCH",
                status=409,
            )
        if front is None or front_id != str(target.get("pageId")):
            raise error_cls(
                "course front page endpoint does not identify the authorized front page",
                code=(
                    "FRONT_PAGE_BEFORE_STATE_MISMATCH" if stage == "before"
                    else "FRONT_PAGE_CHANGED"
                ),
                status=409,
            )
        if str(page.get("url") or "") != str(target.get("slug")) or str(page.get("title") or "") != str(target.get("title")):
            raise error_cls(
                "page identity changed after authorization",
                code=f"{code_prefix}_PAGE_IDENTITY_MISMATCH",
                status=409,
            )
        if page.get("published") is not bool(target.get("published")):
            raise error_cls(
                "page published state changed after authorization",
                code=f"{code_prefix}_PUBLISHED_STATE_MISMATCH",
                status=409,
            )
        if page.get("front_page") is not bool(target.get("frontPage")):
            raise error_cls(
                "page front-page state changed after authorization",
                code=(
                    "FRONT_PAGE_BEFORE_STATE_MISMATCH" if stage == "before"
                    else "FRONT_PAGE_CHANGED"
                ),
                status=409,
            )
        if page.get("locked_for_user") is True:
            raise error_cls(
                "front page is locked for editing",
                code="PAGE_LOCKED",
                status=409,
            )
        # The independent Front Page endpoint must also carry the same identity.
        if str(front.get("url") or "") != str(target.get("slug")) or str(front.get("title") or "") != str(target.get("title")):
            raise error_cls(
                "course front page endpoint identity changed after authorization",
                code=(
                    "FRONT_PAGE_BEFORE_STATE_MISMATCH" if stage == "before"
                    else "FRONT_PAGE_CHANGED"
                ),
                status=409,
            )
        if bool(front.get("published")) is not bool(target.get("published")):
            raise error_cls(
                "course front page published state changed after authorization",
                code=(
                    "FRONT_PAGE_BEFORE_STATE_MISMATCH" if stage == "before"
                    else "FRONT_PAGE_CHANGED"
                ),
                status=409,
            )
        return page, front

    def update_front_page_body(self, course_id: int, page_id: str, body: str) -> dict[str, Any]:
        """Body-only update of the exact approved current Front Page.

        Security invariants:
        * The armed capability is the dedicated FRONT_PAGE_BODY_UPDATE scope.
        * Before the mutation the page and the course Front Page endpoint are
          read independently and must both identify the exact approved page,
          title, slug, published state, Front Page state and before-state hash.
        * The only form field sent is ``wiki_page[body]``.
        * After the mutation both endpoints are read again and must still
          identify the same Front Page with the approved body and a newer
          updated timestamp. A moved Front Page is reported FAIL and never
          automatically restored.
        """
        armed = self._require(FRONT_PAGE_BODY_UPDATE)
        target = armed.target
        if int(course_id) != armed.courseId or str(page_id) != str(target.get("pageId")):
            raise Week9LiveError("front-page update target does not match the capability", code="TARGET_MISMATCH", status=403)
        approved_after = str(target.get("afterSha256") or "")
        approved_before = str(target.get("beforeSha256") or "")
        if armed.payloadSha256 != approved_after or sha_text(body) != approved_after:
            raise Week9LiveError("page body does not match the authorized payload", code="PAYLOAD_MISMATCH", status=409)
        if str(armed.beforeStateSha256 or "") != approved_before:
            raise Week9LiveError("capability before-state binding does not match the target", code="BEFORE_STATE_MISMATCH", status=409)
        before, _front_before = self._front_page_identity(course_id, page_id, target, stage="before")
        before_body_hash = _body_hash(before.get("body"))
        if before_body_hash == approved_after:
            # Reconcile an already-applied write without issuing another PUT.
            raise Week9LiveError(
                "page body already matches the approved after-state; no write issued",
                code="ALREADY_SATISFIED",
                status=409,
            )
        if before_body_hash != approved_before:
            raise Week9LiveError("page before-state changed after authorization", code="BEFORE_STATE_CHANGED", status=409)
        before_ts = _parse_ts(before.get("updated_at"))
        if before_ts is None:
            raise Week9LiveError(
                "page has no valid before-update updated timestamp",
                code="BEFORE_TIMESTAMP_INVALID",
                status=409,
            )
        # Body only. Never send title, url, published or front_page fields.
        self._write_attempted = True
        self._api_json(
            FRONT_PAGE_BODY_UPDATE, "PUT",
            f"/api/v1/courses/{course_id}/pages/page_id:{page_id}",
            {"wiki_page[body]": body},
        )
        after, front_after = self._front_page_identity(course_id, page_id, target, stage="after")
        after_body = str(after.get("body") or "")
        if sha_text(after_body) == approved_after:
            readback_mode = "exact"
        elif semantic_page_match(after_body, body):
            # Canvas injects its account global stylesheet and normalizes
            # stored CSS. Visible content, links, headings and sections must
            # still match exactly.
            readback_mode = "semantic"
        else:
            raise PostWriteVerificationError(
                "page readback body does not match the approved after-state",
                code="READBACK_MISMATCH",
                status=409,
            )
        after_ts = _parse_ts(after.get("updated_at"))
        if after_ts is None:
            raise PostWriteVerificationError(
                "page readback has no valid updated timestamp",
                code="READBACK_TIMESTAMP_INVALID",
                status=409,
            )
        if after_ts < before_ts:
            raise PostWriteVerificationError(
                "page readback updated timestamp moved backwards",
                code="READBACK_TIMESTAMP_INVALID",
                status=409,
            )
        receipt = {
            "operation": "UPDATE_FRONT_PAGE_BODY",
            "courseId": course_id,
            "pageId": str(after.get("page_id") or page_id),
            "slug": after.get("url"),
            "title": after.get("title"),
            "published": after.get("published"),
            "frontPage": bool(after.get("front_page")),
            "frontPageId": str((front_after or {}).get("page_id") or (front_after or {}).get("id") or ""),
            "frontPagePreserved": True,
            "lockedForUser": after.get("locked_for_user"),
            "bodySha256": _body_hash(after.get("body")),
            "approvedAfterSha256": approved_after,
            "beforeStateSha256": approved_before,
            "readbackMode": readback_mode,
            "bodyExact": readback_mode == "exact",
            "updatedAtBefore": before.get("updated_at"),
            "updatedAtAfter": after.get("updated_at"),
            "updatedAtChanged": after_ts != before_ts,
        }
        self._record(receipt)
        return receipt

    # ------------------------------------------------------------------
    # FRONT_PAGE_SELECTION / FRONT_PAGE_RESTORE
    # ------------------------------------------------------------------
    def _set_front_page(self, scope: str, course_id: int, page_id: str, *, expected_previous: str) -> dict[str, Any]:
        armed = self._require(scope)
        target = armed.target
        if int(course_id) != armed.courseId or str(page_id) != str(target.get("pageId")):
            raise Week9LiveError("front-page target does not match the capability", code="TARGET_MISMATCH", status=403)
        page = self.get_page(course_id, page_id)
        if str(page.get("url")) != str(target.get("slug")) or str(page.get("title")) != str(target.get("title")):
            raise Week9LiveError("front-page page identity changed", code="PAGE_MISMATCH", status=409)
        if page.get("published") is not True:
            raise Week9LiveError("front-page target is not published", code="PAGE_NOT_PUBLISHED", status=409)
        current = self.get_front_page(course_id)
        current_id = str(current.get("page_id") or current.get("id") or "")
        if current_id != str(expected_previous):
            raise Week9LiveError("previous front page changed after authorization", code="FRONT_PAGE_BEFORE_STATE", status=409)
        if sha_text(current_id) != str(armed.beforeStateSha256):
            raise Week9LiveError("front-page before-state binding mismatch", code="BEFORE_STATE_MISMATCH", status=409)
        self._write_attempted = True
        self._api_json(scope, "PUT", f"/api/v1/courses/{course_id}/pages/page_id:{page_id}", {
            "wiki_page[front_page]": "true",
        })
        after = self.get_front_page(course_id)
        after_id = str(after.get("page_id") or after.get("id") or "")
        if after_id != str(page_id):
            raise Week9LiveError("front-page readback does not show the new page", code="READBACK_MISMATCH", status=409)
        receipt = {
            "operation": "SET_FRONT_PAGE",
            "courseId": course_id,
            "pageId": after_id,
            "previousFrontPageId": current_id,
            "slug": after.get("url"),
            "title": after.get("title"),
        }
        self._record(receipt)
        return receipt

    def select_front_page(self, course_id: int, page_id: str, *, expected_previous_id: str) -> dict[str, Any]:
        return self._set_front_page(FRONT_PAGE_SELECTION, course_id, page_id, expected_previous=expected_previous_id)

    def restore_front_page(self, course_id: int, page_id: str, *, expected_current_id: str) -> dict[str, Any]:
        return self._set_front_page(FRONT_PAGE_RESTORE, course_id, page_id, expected_previous=expected_current_id)

    # ------------------------------------------------------------------
    # COURSE_FOLDER_CREATE
    # ------------------------------------------------------------------
    def create_folder(
        self,
        course_id: int,
        full_name: str,
        *,
        parent_folder_id: str | None = None,
        parent_folder_path: str | None = None,
    ) -> dict[str, Any]:
        armed = self._require(COURSE_FOLDER_CREATE)
        target = armed.target
        if int(course_id) != armed.courseId or str(full_name) != str(target.get("folderPath")):
            raise Week9LiveError("folder target does not match the capability", code="TARGET_MISMATCH", status=403)
        wanted = self.normalize_folder_name(full_name)
        target_parent_id = target.get("parentFolderId")
        target_parent_path = target.get("parentFolderPath")
        if parent_folder_id is not None and target_parent_id is not None \
                and str(parent_folder_id) != str(target_parent_id):
            raise Week9LiveError("parent folder id does not match the capability", code="TARGET_MISMATCH", status=403)
        if parent_folder_path is not None and target_parent_path is not None \
                and str(parent_folder_path) != str(target_parent_path):
            raise Week9LiveError("parent folder path does not match the capability", code="TARGET_MISMATCH", status=403)
        requested_parent_id = parent_folder_id if parent_folder_id is not None else target_parent_id
        requested_parent_path = parent_folder_path if parent_folder_path is not None else target_parent_path
        folders = self.list_folders(course_id)
        parent = self._resolve_parent_folder(
            course_id,
            parent_folder_id=requested_parent_id,
            parent_folder_path=requested_parent_path,
            folders=folders,
        )
        parent_id = str(parent.get("id"))

        existing = self.inspect_folder_path(course_id, full_name, folders=folders)
        if "FOLDER_AMBIGUOUS" in (existing.get("errors") or []):
            self._record({
                "operation": "CREATE_COURSE_FOLDER", "courseId": course_id,
                "conflict": True, "reason": "duplicate full path already exists",
                "errors": existing.get("errors"),
            })
            raise Week9LiveError(
                "more than one folder already has this exact full path",
                code="FOLDER_LOCATION_CONFLICT",
                status=409,
            )
        if existing["present"]:
            if not existing["ok"]:
                self._record({
                    "operation": "CREATE_COURSE_FOLDER", "courseId": course_id,
                    "folderId": existing.get("folderId"), "conflict": True,
                    "reason": "existing folder is not at the approved nested path",
                    "errors": existing.get("errors"),
                })
                code = str((existing.get("errors") or ["FOLDER_PATH_MISMATCH"])[0])
                raise Week9LiveError(
                    "a folder with this name exists outside the approved nested location",
                    code="FOLDER_LOCATION_CONFLICT",
                    status=409,
                )
            if str(existing["folder"].get("parent_folder_id")) != parent_id:
                self._record({
                    "operation": "CREATE_COURSE_FOLDER", "courseId": course_id,
                    "folderId": existing.get("folderId"), "conflict": True,
                    "reason": "folder exists under a different parent",
                })
                raise Week9LiveError(
                    "a folder with this name exists under a different parent",
                    code="FOLDER_LOCATION_CONFLICT",
                    status=409,
                )
            receipt = {
                "operation": "CREATE_COURSE_FOLDER",
                "courseId": course_id,
                "folderId": str(existing["folder"].get("id")),
                "fullName": existing["folder"].get("full_name"),
                "parentFolderId": existing["folder"].get("parent_folder_id"),
                "rootFolderId": existing.get("rootFolderId"),
                "parentChainIds": existing.get("chainIds"),
                "alreadySatisfied": True,
            }
            self._record(receipt)
            return receipt

        self._write_attempted = True
        created = self._api_json(COURSE_FOLDER_CREATE, "POST", f"/api/v1/courses/{course_id}/folders", {
            "name": str(full_name).split("/")[-1].strip(),
            "parent_folder_id": parent_id,
        })
        folder_id = str(created.get("id") or "")
        if not folder_id:
            raise Week9LiveError("folder create returned no id", code="FOLDER_IDENTITY_UNKNOWN", status=502)
        # Independent readback: never trust the write response, and never accept
        # the last folder name alone. The full chain must reach the course root.
        readback_folders = self._readback_retry(lambda: self.list_folders(course_id))
        readback = next((f for f in readback_folders if str(f.get("id")) == folder_id), None)
        if readback is None:
            raise Week9LiveError("created folder is absent on independent readback", code="READBACK_MISSING", status=409)
        try:
            self.assert_folder_owned_by_course(readback, course_id)
        except Week9LiveError:
            self._record({"operation": "CREATE_COURSE_FOLDER", "courseId": course_id,
                          "folderId": folder_id, "orphan": True,
                          "reason": "folder ownership is missing or contradictory"})
            raise
        state = self.inspect_folder_path(course_id, full_name, folders=readback_folders)
        if not state["present"] or not state["ok"]:
            self._record({"operation": "CREATE_COURSE_FOLDER", "courseId": course_id,
                          "folderId": folder_id, "orphan": True,
                          "reason": "created folder is not at the approved nested path",
                          "errors": state.get("errors")})
            code = str((state.get("errors") or ["FOLDER_NAME_MISMATCH"])[0])
            raise Week9LiveError(
                "created folder is not at the approved nested path",
                code="FOLDER_LOCATION_CONFLICT" if code in (
                    "FOLDER_PATH_CONTRADICTION", "FOLDER_CHAIN_INCOMPLETE",
                    "FOLDER_CHAIN_CYCLE", "FOLDER_ROOT_INVALID",
                ) else code,
                status=409,
            )
        if str(readback.get("parent_folder_id")) != parent_id:
            self._record({"operation": "CREATE_COURSE_FOLDER", "courseId": course_id,
                          "folderId": folder_id, "orphan": True,
                          "reason": "folder parent mismatch"})
            raise Week9LiveError("created folder parent does not match", code="FOLDER_PARENT_MISMATCH", status=409)
        receipt = {
            "operation": "CREATE_COURSE_FOLDER",
            "courseId": course_id,
            "folderId": folder_id,
            "fullName": readback.get("full_name"),
            "parentFolderId": readback.get("parent_folder_id"),
            "rootFolderId": state.get("rootFolderId"),
            "parentChainIds": state.get("chainIds"),
            "alreadySatisfied": False,
        }
        self._record(receipt)
        return receipt


    # ------------------------------------------------------------------
    # COURSE_FILE_UPLOAD
    # ------------------------------------------------------------------
    def resolve_folder_id(self, course_id: int, folder_path: str) -> str:
        return self._resolve_folder_id(course_id, folder_path)

    def _resolve_folder_id(self, course_id: int, folder_path: str) -> str:
        folder = self.resolve_folder(course_id, folder_path)
        if not str(folder.get("id") or ""):
            raise Week9LiveError("upload folder has no id", code="PARENT_FOLDER_MISSING", status=409)
        return str(folder["id"])

    def upload_file(
        self,
        course_id: int,
        *,
        filename: str,
        mime: str,
        data: bytes,
        folder_path: str,
    ) -> dict[str, Any]:
        armed = self._require(COURSE_FILE_UPLOAD)
        target = armed.target
        if int(course_id) != armed.courseId:
            raise Week9LiveError("upload course does not match the capability", code="COURSE_MISMATCH", status=403)
        if filename != str(target.get("filename")) or mime != str(target.get("mime")):
            raise Week9LiveError("upload identity does not match the capability", code="FILE_IDENTITY_MISMATCH", status=409)
        if len(data) != int(target.get("size") or -1):
            raise Week9LiveError("upload size does not match the capability", code="FILE_SIZE_MISMATCH", status=409)
        if not data or hashlib.sha256(data).hexdigest() != armed.payloadSha256:
            raise Week9LiveError("upload bytes do not match the authorized payload", code="PAYLOAD_MISMATCH", status=409)
        if str(folder_path) != str(target.get("folderPath")):
            raise Week9LiveError("upload folder does not match the capability", code="FOLDER_MISMATCH", status=409)
        # Placement is bound by the signed folder path, not a caller id.
        if self.normalize_folder_name(folder_path) != self.normalize_folder_name(target.get("parentFolderPath")):
            raise Week9LiveError("upload parent folder does not match the capability", code="FOLDER_MISMATCH", status=409)
        parent_folder_id = self._resolve_folder_id(course_id, str(target.get("parentFolderPath")))

        self._write_attempted = True
        initiation = self._api_json(COURSE_FILE_UPLOAD, "POST", f"/api/v1/courses/{course_id}/files", {
            "name": filename,
            "size": len(data),
            "content_type": mime,
            "parent_folder_id": parent_folder_id,
        })
        upload_url = str(initiation.get("upload_url") or "")
        upload_params = initiation.get("upload_params") or {}
        if not upload_url or not isinstance(upload_params, dict):
            raise Week9LiveError("Canvas did not return a usable upload target", code="UPLOAD_INITIATION_INVALID", status=502)
        if not host_allowed(upload_url, api_host=self.api_host, allow_loopback=self.allow_loopback):
            raise Week9LiveError(
                f"Canvas upload target is not allowlisted: {safe_http.redact_url(upload_url)}",
                code="UPLOAD_HOST_REFUSED",
                status=403,
            )
        body, content_type = _multipart(upload_params, filename=filename, mime=mime, data=data)
        # The bearer token is deliberately absent: storage hosts never see it.
        status, _headers, payload, final_url = self._open_bytes(
            upload_url, method="POST", data=body, headers={"Content-Type": content_type},
        )
        if status not in (200, 201):
            raise Week9LiveError(f"upload storage returned HTTP {status}", code="UPLOAD_FAILED", status=502)
        completion: dict[str, Any] = {}
        if payload:
            try:
                decoded = json.loads(payload.decode("utf-8"))
                if isinstance(decoded, dict):
                    completion = decoded
            except (UnicodeDecodeError, json.JSONDecodeError):
                completion = {}
        file_id = completion.get("id") or initiation.get("id")
        if not file_id:
            # Some Canvas versions complete the storage POST without a JSON
            # body. Look the file up by the exact approved identity before
            # declaring the result unknown.
            match = next(
                (f for f in self._readback_retry(lambda: self.list_files(course_id))
                 if str(f.get("display_name") or f.get("filename")) == filename
                 and int(f.get("size") or -1) == len(data)
                 and str(f.get("folder_id") or "") == str(parent_folder_id)),
                None,
            )
            file_id = (match or {}).get("id")
        if not file_id:
            raise Week9LiveError("upload completion returned no file id", code="UPLOAD_IDENTITY_UNKNOWN", status=502)
        record = self._readback_retry(lambda: self.get_file(course_id, str(file_id)))
        if str(record.get("display_name") or record.get("filename")) != filename:
            raise Week9LiveError("uploaded file name does not match", code="FILE_IDENTITY_MISMATCH", status=409)
        if str(record.get("content-type") or record.get("content_type")) != mime:
            raise Week9LiveError("uploaded file MIME does not match", code="FILE_MIME_MISMATCH", status=409)
        if int(record.get("size") or -1) != len(data):
            raise Week9LiveError("uploaded file size does not match", code="FILE_SIZE_MISMATCH", status=409)
        if str(record.get("folder_id") or "") != str(parent_folder_id):
            raise Week9LiveError("uploaded file landed in the wrong folder", code="FILE_FOLDER_MISMATCH", status=409)
        digest, size = self.download_file_sha256(course_id, str(file_id))
        if digest != armed.payloadSha256:
            raise Week9LiveError("downloaded file hash does not match the upload", code="HASH_MISMATCH", status=409)
        receipt = {
            "operation": "UPLOAD_COURSE_FILE",
            "courseId": course_id,
            "fileId": str(file_id),
            "filename": filename,
            "mime": mime,
            "size": size,
            "sha256": digest,
            "folderPath": folder_path,
            "folderId": parent_folder_id,
            "fileUrl": safe_http.redact_url(str(record.get("url") or "")),
            "finalUrl": safe_http.redact_url(final_url),
        }
        self._record(receipt)
        return receipt

    # ------------------------------------------------------------------
    # ASSIGNMENT_CREATE
    # ------------------------------------------------------------------
    def create_assignment(
        self,
        course_id: int,
        *,
        title: str,
        description: str,
        assignment_group_id: str,
        assignment_group: str,
        points: int,
        grading_type: str,
        submission_types: list[str],
        due_at: str,
        published: bool,
        omit_from_final_grade: bool,
    ) -> dict[str, Any]:
        armed = self._require(ASSIGNMENT_CREATE)
        target = armed.target
        if int(course_id) != armed.courseId or title != str(target.get("title")):
            raise Week9LiveError("assignment target does not match the capability", code="TARGET_MISMATCH", status=403)
        if not isinstance(published, bool) or published is not True:
            raise Week9LiveError("assignment must be published", code="SETTINGS_MISMATCH", status=409)
        settings = {
            "courseId": int(course_id),
            "title": title,
            "assignmentGroupId": int(assignment_group_id),
            "assignmentGroup": assignment_group,
            "pointsPossible": int(points),
            "gradingType": grading_type,
            "submissionTypes": list(submission_types),
            "dueAt": due_at,
            "published": True,
            "omitFromFinalGrade": bool(omit_from_final_grade),
            "description": description,
        }
        if sha_payload(settings) != str(target.get("settingsSha256")):
            raise Week9LiveError("assignment settings do not match the capability", code="SETTINGS_MISMATCH", status=409)
        groups = {int(group.get("id")): str(group.get("name")) for group in self.list_assignment_groups(course_id)}
        if groups.get(int(assignment_group_id)) != assignment_group:
            raise Week9LiveError("assignment group is not the approved group", code="WRONG_ASSIGNMENT_GROUP", status=409)
        existing = [a for a in self.list_assignments(course_id) if str(a.get("name")) == title]
        if existing:
            if len(existing) > 1:
                raise Week9LiveError("multiple assignments share this title", code="ASSIGNMENT_AMBIGUOUS", status=409)
            if not self._assignment_matches(existing[0], settings, description):
                raise Week9LiveError("assignment exists with different settings", code="ASSIGNMENT_CONFLICT", status=409)
            receipt = {"operation": "CREATE_ASSIGNMENT", "courseId": course_id,
                       "assignmentId": str(existing[0].get("id")), "title": title, "alreadySatisfied": True}
            self._record(receipt)
            return receipt
        self._write_attempted = True
        form: dict[str, Any] = {
            "assignment[name]": title,
            "assignment[description]": description,
            "assignment[assignment_group_id]": str(assignment_group_id),
            "assignment[points_possible]": str(points),
            "assignment[grading_type]": grading_type,
            "assignment[published]": "true",
            "assignment[omit_from_final_grade]": "true" if omit_from_final_grade else "false",
            "assignment[due_at]": due_at,
        }
        for submission_type in submission_types:
            form.setdefault("assignment[submission_types][]", [])
            form["assignment[submission_types][]"].append(submission_type)
        created = self._api_json(ASSIGNMENT_CREATE, "POST", f"/api/v1/courses/{course_id}/assignments", form)
        assignment_id = created.get("id")
        if not assignment_id:
            raise Week9LiveError("assignment create returned no id", code="ASSIGNMENT_IDENTITY_UNKNOWN", status=502)
        readback = self.get_assignment(course_id, str(assignment_id))
        if not self._assignment_matches(readback, settings, description):
            raise Week9LiveError("assignment readback does not match the approved settings", code="READBACK_MISMATCH", status=409)
        receipt = {
            "operation": "CREATE_ASSIGNMENT",
            "courseId": course_id,
            "assignmentId": str(assignment_id),
            "title": readback.get("name"),
            "assignmentGroupId": str(readback.get("assignment_group_id")),
            "points": readback.get("points_possible"),
            "gradingType": readback.get("grading_type"),
            "submissionTypes": readback.get("submission_types"),
            "dueAt": readback.get("due_at"),
            "published": readback.get("published"),
            "omitFromFinalGrade": readback.get("omit_from_final_grade"),
            "alreadySatisfied": False,
        }
        self._record(receipt)
        return receipt

    @staticmethod
    def _assignment_matches(record: dict[str, Any], settings: dict[str, Any], description: str) -> bool:
        points = record.get("points_possible")
        try:
            points_value = float(points) if points is not None else -1.0
        except (TypeError, ValueError):
            points_value = -1.0
        recorded_description = str(record.get("description") or "")
        return (
            str(record.get("assignment_group_id")) == str(settings["assignmentGroupId"])
            and points_value == float(settings["pointsPossible"])
            and str(record.get("grading_type")) == str(settings["gradingType"])
            and list(record.get("submission_types") or []) == list(settings["submissionTypes"])
            and _same_instant(record.get("due_at"), settings["dueAt"])
            and record.get("published") is True
            and bool(record.get("omit_from_final_grade")) is bool(settings["omitFromFinalGrade"])
            and (
                recorded_description == str(description or "")
                or semantic_page_match(recorded_description, description)
            )
        )

    # ------------------------------------------------------------------
    # ANNOUNCEMENT_CREATE / UPDATE / SCHEDULE
    # ------------------------------------------------------------------
    def create_announcement(
        self,
        course_id: int,
        *,
        title: str,
        message: str,
        delayed_post_at: str | None,
        published: bool,
    ) -> dict[str, Any]:
        armed = self._require(ANNOUNCEMENT_CREATE)
        target = armed.target
        if int(course_id) != armed.courseId or title != str(target.get("title")):
            raise Week9LiveError("announcement target does not match the capability", code="TARGET_MISMATCH", status=403)
        if sha_text(message) != str(target.get("messageSha256")):
            raise Week9LiveError("announcement message does not match the capability", code="MESSAGE_MISMATCH", status=409)
        if not isinstance(published, bool) or published is not bool(target.get("published")):
            raise Week9LiveError("announcement published state does not match the capability", code="PUBLISHED_MISMATCH", status=409)
        # The signed `armed.scheduleUtc` is authoritative; the target copy must agree.
        if armed.scheduleUtc:
            if not _same_instant(delayed_post_at, armed.scheduleUtc):
                raise Week9LiveError("announcement schedule does not match the capability", code="SCHEDULE_MISMATCH", status=409)
        elif delayed_post_at is not None:
            raise Week9LiveError("capability does not authorize a scheduled announcement", code="SCHEDULE_MISMATCH", status=409)
        if delayed_post_at:
            when = _parse_ts(delayed_post_at)
            if when is None:
                raise Week9LiveError("announcement schedule is invalid", code="SCHEDULE_INVALID", status=409)
            if when <= self._clock():
                raise Week9LiveError("announcement schedule is in the past", code="SCHEDULE_IN_PAST", status=409)
        existing = [a for a in self.list_announcements(course_id) if str(a.get("title")) == title]
        if existing:
            if len(existing) > 1:
                raise Week9LiveError("multiple same-title announcements exist", code="ANNOUNCEMENT_AMBIGUOUS", status=409)
            current = existing[0]
            if (
                str(current.get("message") or "") != message
                or not _same_instant(current.get("delayed_post_at"), delayed_post_at)
                or current.get("published") is not bool(published)
            ):
                raise Week9LiveError("same-title announcement has a different body or schedule", code="ANNOUNCEMENT_CONFLICT", status=409)
            receipt = {"operation": "CREATE_ANNOUNCEMENT", "courseId": course_id,
                       "announcementId": str(current.get("id")), "title": title, "alreadySatisfied": True}
            self._record(receipt)
            return receipt
        self._write_attempted = True
        data: dict[str, Any] = {"title": title, "message": message, "is_announcement": "true",
                                "published": "true" if published else "false"}
        if delayed_post_at:
            data["delayed_post_at"] = delayed_post_at
        created = self._api_json(ANNOUNCEMENT_CREATE, "POST", f"/api/v1/courses/{course_id}/discussion_topics", data)
        topic_id = created.get("id")
        if not topic_id:
            raise Week9LiveError("announcement create returned no id", code="ANNOUNCEMENT_IDENTITY_UNKNOWN", status=502)
        readback = self.get_announcement(course_id, str(topic_id))
        if readback.get("is_announcement") is not True:
            raise Week9LiveError("created object is not an announcement", code="NOT_AN_ANNOUNCEMENT", status=409)
        if str(readback.get("title")) != title or not (
            str(readback.get("message") or "") == message
            or semantic_page_match(readback.get("message"), message)
        ):
            raise Week9LiveError("announcement readback does not match the write", code="READBACK_MISMATCH", status=409)
        if not _same_instant(readback.get("delayed_post_at"), delayed_post_at):
            raise Week9LiveError("announcement readback schedule does not match", code="READBACK_SCHEDULE_MISMATCH", status=409)
        if delayed_post_at:
            when = _parse_ts(readback.get("delayed_post_at"))
            if when is None or when <= self._clock():
                raise Week9LiveError(
                    "scheduled announcement did not retain a future schedule",
                    code="SCHEDULE_NOT_HELD", status=409,
                )
        receipt = {
            "operation": "CREATE_ANNOUNCEMENT",
            "courseId": course_id,
            "announcementId": str(topic_id),
            "title": readback.get("title"),
            "messageSha256": sha_text(str(readback.get("message") or "")),
            "published": readback.get("published"),
            "delayedPostAt": readback.get("delayed_post_at"),
            "postedAt": readback.get("posted_at"),
            "alreadySatisfied": False,
        }
        self._record(receipt)
        return receipt

    def _require_announcement(self, record: dict[str, Any]) -> None:
        if record.get("is_announcement") is not True:
            raise Week9LiveError("target is not a course announcement", code="NOT_AN_ANNOUNCEMENT", status=409)

    def update_announcement(self, course_id: int, announcement_id: str, *, title: str, message: str) -> dict[str, Any]:
        armed = self._require(ANNOUNCEMENT_UPDATE)
        target = armed.target
        if int(course_id) != armed.courseId or str(announcement_id) != str(target.get("announcementId")):
            raise Week9LiveError("announcement update target does not match the capability", code="TARGET_MISMATCH", status=403)
        if title != str(target.get("title")) or sha_text(message) != str(target.get("messageSha256")):
            raise Week9LiveError("announcement update payload does not match the capability", code="PAYLOAD_MISMATCH", status=409)
        before = self.get_announcement(course_id, announcement_id)
        self._require_announcement(before)
        if str(before.get("title")) != str(target.get("beforeTitle")) or \
                sha_text(str(before.get("message") or "")) != str(target.get("beforeMessageSha256")):
            raise Week9LiveError("announcement before-state changed after authorization", code="BEFORE_STATE_CHANGED", status=409)
        self._write_attempted = True
        self._api_json(ANNOUNCEMENT_UPDATE, "PUT", f"/api/v1/courses/{course_id}/discussion_topics/{announcement_id}", {
            "title": title,
            "message": message,
        })
        after = self.get_announcement(course_id, announcement_id)
        if str(after.get("title")) != title or not (
            sha_text(str(after.get("message") or "")) == armed.payloadSha256
            or semantic_page_match(after.get("message"), message)
        ):
            raise Week9LiveError("announcement readback does not match the update", code="READBACK_MISMATCH", status=409)
        receipt = {
            "operation": "UPDATE_ANNOUNCEMENT",
            "courseId": course_id,
            "announcementId": str(announcement_id),
            "title": after.get("title"),
            "messageSha256": sha_text(str(after.get("message") or "")),
            "delayedPostAt": after.get("delayed_post_at"),
        }
        self._record(receipt)
        return receipt

    def schedule_announcement(self, course_id: int, announcement_id: str, delayed_post_at: str) -> dict[str, Any]:
        armed = self._require(ANNOUNCEMENT_SCHEDULE)
        target = armed.target
        if int(course_id) != armed.courseId or str(announcement_id) != str(target.get("announcementId")):
            raise Week9LiveError("announcement schedule target does not match the capability", code="TARGET_MISMATCH", status=403)
        if not _same_instant(delayed_post_at, armed.scheduleUtc):
            raise Week9LiveError("announcement schedule does not match the capability", code="SCHEDULE_MISMATCH", status=409)
        when = _parse_ts(delayed_post_at)
        if when is None:
            raise Week9LiveError("announcement schedule is invalid", code="SCHEDULE_INVALID", status=409)
        if when <= self._clock():
            raise Week9LiveError("announcement schedule is in the past", code="SCHEDULE_IN_PAST", status=409)
        before = self.get_announcement(course_id, announcement_id)
        self._require_announcement(before)
        if not _same_instant(before.get("delayed_post_at"), target.get("beforeSchedule")):
            raise Week9LiveError("announcement schedule changed after authorization", code="BEFORE_STATE_CHANGED", status=409)
        self._write_attempted = True
        self._api_json(ANNOUNCEMENT_SCHEDULE, "PUT", f"/api/v1/courses/{course_id}/discussion_topics/{announcement_id}", {
            "delayed_post_at": delayed_post_at,
        })
        after = self.get_announcement(course_id, announcement_id)
        if not _same_instant(after.get("delayed_post_at"), delayed_post_at):
            raise Week9LiveError("announcement readback schedule does not match", code="READBACK_SCHEDULE_MISMATCH", status=409)
        when = _parse_ts(after.get("delayed_post_at"))
        if when is None or when <= self._clock():
            raise Week9LiveError(
                "scheduled announcement did not retain a future schedule",
                code="SCHEDULE_NOT_HELD", status=409,
            )
        receipt = {
            "operation": "SCHEDULE_ANNOUNCEMENT",
            "courseId": course_id,
            "announcementId": str(announcement_id),
            "delayedPostAt": after.get("delayed_post_at"),
            "postedAt": after.get("posted_at"),
            "published": after.get("published"),
        }
        self._record(receipt)
        return receipt

    # ------------------------------------------------------------------
    def _record(self, receipt: dict[str, Any]) -> None:
        self._audit.append({"at": self._clock().isoformat(), **receipt})

    def record_decision(self, receipt: dict[str, Any]) -> None:
        """Record a read-only reconciliation decision in the transport audit."""
        self._record(receipt)

    def audit_trail(self) -> list[dict[str, Any]]:
        return list(self._audit)


def from_env(
    *,
    clock: Callable[[], datetime] | None = None,
    allowed_scopes: frozenset[str] | None = None,
) -> Week9LiveCanvas:
    """Construct the production transport from the canonical Canvas credentials.

    This is the only production entrypoint. It refuses to construct unless the
    certified activation record matches the runtime files on disk, does not
    accept a base URL or token from arguments, and refuses any host other than
    the approved one.
    """
    from scripts.canvas_llm_phase22 import canvas_credentials
    from scripts.newsletter_studio.publishing import week9_artifact

    activation = week9_artifact.assert_activated()
    credentials = canvas_credentials.load_credentials()
    return Week9LiveCanvas(
        base_url=credentials.get("CANVAS_BASE_URL") or "",
        token=credentials.get("CANVAS_TOKEN") or "",
        clock=clock,
        allowed_scopes=allowed_scopes,
        activation=activation,
        production=True,
    )


def from_env_read_only(
    *,
    clock: Callable[[], datetime] | None = None,
) -> Week9LiveCanvas:
    """Construct a transport that can only read Canvas.

    Recovery reconciliation runs after a failed write and must remain usable
    when the signed write activation is stale. This constructor still requires
    the canonical host and credentials, exposes only the read primitives, and
    refuses every ``arm()`` call, so it cannot mutate Canvas.
    """
    from scripts.canvas_llm_phase22 import canvas_credentials

    credentials = canvas_credentials.load_credentials()
    return Week9LiveCanvas(
        base_url=credentials.get("CANVAS_BASE_URL") or "",
        token=credentials.get("CANVAS_TOKEN") or "",
        clock=clock,
        allowed_scopes=frozenset({authority.COURSE_FOLDER_CREATE}),
        read_only=True,
    )
