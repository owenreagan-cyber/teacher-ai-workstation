"""Network egress allowlist for HTTP requests made by cos's own Python code.

Scope: this module governs HTTP that cos itself makes. Every such request goes
through request(), and a test enforces that no other cos module imports a
networking library. It is not an OS firewall: it cannot see traffic from
subprocesses. The subprocess boundary is covered separately:
  - mac.status runs fixed system binaries (pmset, memory_pressure, df, sysctl)
    that do not use the network;
  - the EventKit helper is cos's own code and makes no network calls;
  - each wrapped bin/chief-of-staff status command is statically checked at
    registration (cos/tools/script_contract.py) and is disabled if its script
    tree invokes a network-capable or mutating command.

Allowed destinations (scheme, host, port) are fixed in code:
  - local Ollama on 127.0.0.1 / localhost, port 11434, plain http
  - Open-Meteo forecast API over https
  - Brave Search API over https (web.search; the query is only ever text Owen typed)
  - Google Routes API over https (commute.eta, only when Owen chose Google Maps; it sends two
    coordinates rounded to about 100 m, the key travels in a header and is never logged)

The commute's Apple Maps option runs a small helper (cos/helpers/maps-eta) that asks Apple Maps
for a drive time through MapKit. It is the one subprocess here that reaches the network, and it
only ever receives two rounded coordinates; it is off unless Owen chose Apple Maps.

One narrow, separate door, request_approved(), serves web.fetch. It never widens ALLOWED. It
reads a page only from a site Owen approved one by one (cos/approved_sites.py), only over https
on port 443, never follows a redirect, sends no cookies or login, refuses any address that is
private, loopback, link-local or otherwise not public (the name is resolved once, every address is
checked, and the connection goes to the address that was checked), verifies the certificate, and
reads only text-like pages up to a fixed size and time.

Anything else raises EgressDenied before a socket is opened. Redirects are
refused (a 3xx could point elsewhere) and environment proxies are ignored.
Refusals are reported to the audit callback when one is given.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

ALLOWED = frozenset({
    ("http", "127.0.0.1", 11434),
    ("http", "localhost", 11434),
    ("https", "api.open-meteo.com", 443),
    ("https", "api.search.brave.com", 443),
    ("https", "routes.googleapis.com", 443),
})
MAX_RESPONSE_BYTES = 2_000_000
DEFAULT_PORTS = {"http": 80, "https": 443}


class EgressDenied(Exception):
    pass


class EgressError(Exception):
    """An allowed request that failed (network error or HTTP error status)."""

    def __init__(self, message, status=None, body=b""):
        super().__init__(message)
        self.status = status
        self.body = body


def check_url(url: str) -> tuple[str, str, int]:
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise EgressDenied(f"unparseable url ({e})")
    scheme = (parts.scheme or "").lower()
    host = parts.hostname or ""
    if parts.username is not None or parts.password is not None:
        raise EgressDenied("credentials in url are not allowed")
    if port is None:
        port = DEFAULT_PORTS.get(scheme, -1)
    dest = (scheme, host, port)
    if dest not in ALLOWED:
        raise EgressDenied(f"destination not on allowlist: {scheme}://{host}:{port}")
    return dest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise EgressDenied(f"redirect refused ({code})")


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def request(method: str, url: str, *, body: bytes | None = None, headers: dict | None = None,
            timeout: float = 30, audit=None, opener_factory=_opener) -> bytes:
    """Make one allowlisted HTTP request and return the response body."""
    try:
        dest = check_url(url)
    except EgressDenied as e:
        if audit is not None:
            audit("egress_denied", url_host=_host_only(url), reason=str(e))
        raise
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with opener_factory().open(req, timeout=timeout) as resp:
            data = resp.read(MAX_RESPONSE_BYTES + 1)
    except EgressDenied as e:
        if audit is not None:
            audit("egress_denied", url_host=dest[1], reason=str(e))
        raise
    except urllib.error.HTTPError as e:
        raise EgressError(f"HTTP {e.code} from {dest[1]}", status=e.code, body=e.read(4096))
    except (urllib.error.URLError, OSError) as e:
        raise EgressError(f"request to {dest[1]} failed: {e}")
    if len(data) > MAX_RESPONSE_BYTES:
        raise EgressError(f"response from {dest[1]} exceeds {MAX_RESPONSE_BYTES} bytes")
    return data


def _host_only(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


# ---------------------------------------------------------------------------------------------
# request_approved: read one page from a site Owen approved (web.fetch)

MAX_PAGE_BYTES = 1_000_000
FETCH_TIMEOUT_S = 15.0
MAX_ADDRESSES_TRIED = 4
PAGE_USER_AGENT = "Chief/1.0 (Owen's personal assistant; read-only)"
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/xhtml+xml",
              "application/rss+xml", "application/atom+xml", "application/ld+json")


def _public_address(ip_text: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None or ip.teredo is not None:
            return False
    return bool(ip.is_global and not ip.is_multicast and not ip.is_reserved and not ip.is_unspecified)


def local_address(host: str) -> str:
    """One address for a host name, for telling whether a file server is on the home network. It looks the
    name up and nothing more: no connection is made and nothing is sent to the host."""
    return socket.getaddrinfo(host, None)[0][4][0].split("%")[0]


def reachable(host: str, timeout: float = 5.0) -> bool:
    """Whether a connection to `host` on 443 opens at a public address. It is closed at once with nothing
    written. A private or local answer (a captive portal, a hosts entry) does not count."""
    try:
        address = next((a for a in _resolve(host) if _public_address(a)), "")
        if not address:
            return False
        with socket.create_connection((address, 443), timeout):
            return True
    except OSError:
        return False


def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    seen: list[str] = []
    for info in infos:
        addr = info[4][0]
        if addr not in seen:
            seen.append(addr)
    return seen


class _PinnedHTTPS(http.client.HTTPSConnection):
    """An https connection to one already-checked address, still verifying the host name."""

    def __init__(self, ip: str, host: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _https_get(ip: str, host: str, target: str, timeout: float, max_bytes: int):
    """(status, headers, body bytes up to max_bytes + 1) from one GET with no cookies or login."""
    deadline = time.monotonic() + timeout
    conn = _PinnedHTTPS(ip, host, timeout)
    try:
        conn.request("GET", target, headers={
            "Host": host, "User-Agent": PAGE_USER_AGENT, "Accept-Encoding": "identity",
            "Accept": "text/html,text/plain,application/json,application/xml;q=0.9,*/*;q=0.1",
            "Connection": "close"})
        resp = conn.getresponse()
        if time.monotonic() > deadline:
            raise EgressError(f"{host} took longer than {int(timeout)} seconds to answer")
        headers = {k.lower(): v for k, v in resp.getheaders()}
        chunks, total = [], 0
        while total <= max_bytes:
            left = deadline - time.monotonic()
            if left <= 0:
                raise EgressError(f"reading from {host} took longer than {int(timeout)} seconds")
            if conn.sock is not None:
                conn.sock.settimeout(left)
            chunk = resp.read(min(65536, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return resp.status, headers, b"".join(chunks)
    finally:
        conn.close()


def check_page_url(url: str, is_approved) -> tuple[str, str]:
    """(host, request target) for an https page URL on an approved site, else EgressDenied."""
    if not isinstance(url, str) or len(url) > 2000 or any(ord(c) < 33 or ord(c) > 126 for c in url):
        raise EgressDenied("not a usable web address")
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise EgressDenied(f"unparseable url ({e})")
    if (parts.scheme or "").lower() != "https":
        raise EgressDenied("only https pages can be read")
    if parts.username is not None or parts.password is not None:
        raise EgressDenied("credentials in url are not allowed")
    if port not in (None, 443):
        raise EgressDenied("only the standard https port is allowed")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or not is_approved(host):
        raise EgressDenied(f"site not approved: {host or '?'}")
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return host, target


def request_approved(url: str, *, is_approved, audit=None, resolver=_resolve, transport=_https_get,
                     timeout: float = FETCH_TIMEOUT_S, max_bytes: int = MAX_PAGE_BYTES) -> dict:
    """Read one page from a site Owen approved. Returns {"host", "status", "content_type", "body"}.
    Raises EgressDenied (refused before any request, or a redirect / non-text page) or EgressError."""
    try:
        host, target = check_page_url(url, is_approved)
    except EgressDenied as e:
        if audit is not None:
            audit("egress_denied", url_host=_host_only(url), reason=str(e))
        raise
    try:
        addresses = resolver(host)
    except OSError:
        raise EgressError(f"could not find {host} (name lookup failed)")
    if not addresses or not all(_public_address(a) for a in addresses):
        if audit is not None:
            audit("egress_denied", url_host=host, reason="non_public_address")
        raise EgressDenied(f"{host} points at a non-public address, so it was not contacted")
    deadline = time.monotonic() + timeout
    status = headers = body = None
    last = "no address could be reached"
    for ip in addresses[:MAX_ADDRESSES_TRIED]:  # every one of these was checked public above
        left = deadline - time.monotonic()
        if left <= 0:
            break
        try:
            status, headers, body = transport(ip, host, target, left, max_bytes)
            break
        except EgressError:
            raise
        except (ssl.SSLError, ssl.CertificateError) as e:
            raise EgressError(f"{host} did not present a valid certificate ({type(e).__name__})")
        except (OSError, http.client.HTTPException) as e:
            last = type(e).__name__
    if status is None:
        raise EgressError(f"request to {host} failed: {last}")
    if 300 <= status < 400:
        where = _host_only(headers.get("location", "")) if headers.get("location", "").startswith(
            ("http://", "https://")) else host
        if audit is not None:
            audit("egress_denied", url_host=host, reason="redirect_refused")
        hint = (f" It sends readers to {where}; approve that site too if you want it."
                if where != host else " It redirected to another page on the same site, which is not followed.")
        raise EgressDenied(f"{host} redirected ({status}) and redirects are not followed.{hint}")
    if status >= 400:
        raise EgressError(f"HTTP {status} from {host}", status=status)
    if len(body) > max_bytes:
        raise EgressError(f"the page from {host} is larger than {max_bytes // 1000} KB")
    ctype = headers.get("content-type", "").split(";")[0].strip().lower()
    if not ctype.startswith(TEXT_TYPES):
        raise EgressDenied(f"{host} sent {ctype or 'an unknown type'}, and only text pages are read")
    return {"host": host, "status": status, "content_type": ctype, "body": body,
            "charset": _charset(headers.get("content-type", ""))}


def _charset(content_type: str) -> str:
    for piece in content_type.split(";")[1:]:
        key, _, value = piece.strip().partition("=")
        if key.lower() == "charset" and value.strip().strip('"\'').isascii():
            return value.strip().strip('"\'').lower()[:20]
    return "utf-8"
