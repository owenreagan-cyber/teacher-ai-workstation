"""Fail-closed authenticated HTTP for Canvas API traffic.

Canvas bearer tokens must never be forwarded to a redirect destination. This
module installs a redirect handler that refuses *every* 3xx response, including
same-origin, cross-origin, relative, malformed, and HTTPS-to-HTTP redirects.
Callers get a normal ``HTTPError`` with the redirect status and a generic
reason, so existing transport error handling stays intact.

Environment proxies are intentionally ignored for authenticated Canvas
requests. A proxy injected through ``HTTP_PROXY``/``HTTPS_PROXY`` must not
receive a bearer token; if a school network genuinely requires an explicit
proxy, that needs a separate reviewed configuration path.
"""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from typing import Any

class RedirectRefused(urllib.error.HTTPError):
    """Raised internally when an authenticated request receives a 3xx."""

    def __init__(self, url: str, code: int, headers: Any, fp: Any) -> None:
        super().__init__(url, code, "Canvas redirect refused", headers, fp)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect before Location is parsed or a second request is made."""

    def _refuse(self, req, fp, code, msg, headers):  # noqa: ANN001
        try:
            fp.close()
        except Exception:  # noqa: BLE001 - best-effort fd cleanup
            pass
        raise RedirectRefused(redact_url(req.full_url), code, headers, None)

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        try:
            fp.close()
        except Exception:  # noqa: BLE001 - best-effort fd cleanup
            pass
        raise RedirectRefused(redact_url(req.full_url), code, headers, None)

    http_error_301 = _refuse
    http_error_302 = _refuse
    http_error_303 = _refuse
    http_error_307 = _refuse
    http_error_308 = _refuse


def build_opener() -> urllib.request.OpenerDirector:
    """Build an opener with no redirects and no environment proxies."""
    return urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


_OPENER = build_opener()


def open_authenticated(request: urllib.request.Request, *, timeout: int = 30) -> Any:
    """Open one authenticated request. Any 3xx fails closed."""
    return _OPENER.open(request, timeout=timeout)


def redact_url(url: str) -> str:
    """Return a URL without query, fragment, or userinfo.

    Canvas API tokens are normally headers, but this keeps any accidental
    token-in-query or userinfo out of exception text.
    """
    parts = urllib.parse.urlsplit(str(url or ""))
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


def redact_secret(text: Any, secret: str | None) -> str:
    """Replace a bearer token or token-like value in diagnostic text."""
    value = str(text or "")
    if secret:
        value = value.replace(str(secret), "[REDACTED]")
    return value


def sanitize_exception(exc: BaseException, secret: str | None) -> BaseException:
    """Redact the exception's own message before it is chained as a cause.

    ``HTTPError.__str__`` and tracebacks read ``exc.msg``/``exc.reason``, not
    only the wrapper message. Sanitizing both attributes prevents a
    server-echoed token from reappearing in a chained traceback.
    """
    current = getattr(exc, "reason", None) or getattr(exc, "msg", None)
    if current:
        redacted = redact_secret(current, secret)
        for attribute in ("msg", "reason"):
            try:
                setattr(exc, attribute, redacted)
            except (AttributeError, TypeError):
                pass
    return exc
