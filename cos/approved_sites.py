"""Approved sites: the websites Owen has said Chief may read (ask once per site).

Chief's fixed egress allowlist (cos/egress.py ALLOWED) never changes at run time. This file is
the one separate, narrower thing Owen can change: a short list of website names, each added only
by Owen (cos sites approve <site>, or the approval card in the app) and each removable at any
time (cos sites revoke <site>). web.fetch may read a page only on a site in this list.

A site is a plain host name such as espn.com. An approval covers only the exact host written:
"espn.com" and "www.espn.com" are two different approvals, and approving espn.com does not
approve anything under it. That keeps one approval from reaching hosts Owen never saw. Rules,
all enforced in normalize_host():

  * letters, digits, hyphens and dots only; at least two labels; each label 1-63 characters;
  * no IP address (v4, v6 or number-like), no "localhost", no ports, paths, users or schemes;
  * international names are stored in their ASCII (punycode) form, so a look-alike is visible;
  * at most MAX_SITES entries.

The file (approved_sites.json, mode 0600, in the state directory) is rewritten atomically under
an exclusive lock. A file that cannot be read or does not have the expected shape means NO site
is approved (fail closed) and says why; it is never guessed at.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
from datetime import datetime
from pathlib import Path

from cos.config import FILE_MODE, ensure_state_dir

FILE = "approved_sites.json"
MAX_SITES = 60
NOTE_CAP = 80
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


class SitesError(Exception):
    pass


def normalize_host(raw: str) -> str:
    """The lower-case ASCII host for something Owen typed, or SitesError saying what is wrong."""
    if not isinstance(raw, str):
        raise SitesError("a site is a plain website name such as espn.com")
    text = raw.strip().lower().rstrip(".")
    if not text or len(text) > 253:
        raise SitesError("a site is a plain website name such as espn.com")
    if re.search(r"[/:@?#\\\s\x00-\x1f\x7f\[\]%]", text):
        raise SitesError("give just the website name (such as espn.com), without https://, a path, "
                         "a port, or a login")
    try:
        text = text.encode("idna").decode("ascii")
    except UnicodeError:
        raise SitesError("that website name is not valid")
    labels = text.split(".")
    if len(labels) < 2 or not all(_LABEL.match(part) for part in labels):
        raise SitesError("that does not look like a website name (needs a name and an ending, "
                         "such as espn.com)")
    if text == "localhost" or text.endswith((".localhost", ".local", ".internal", ".lan", ".home",
                                              ".arpa")):
        raise SitesError("local and private names cannot be approved")
    if all(part.isdigit() or re.fullmatch(r"0x[0-9a-f]+", part) for part in labels):
        raise SitesError("an address of numbers is not a website name and cannot be approved")
    if labels[-1].isdigit():
        raise SitesError("that does not look like a website name")
    return text


class ApprovedSites:
    def __init__(self, state_dir: Path, clock=None):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / FILE
        self.clock = clock or (lambda: datetime.now().astimezone())

    def _read(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as e:
            raise SitesError(f"the approved-sites file cannot be read ({type(e).__name__})")
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
            sites = data["sites"]
            if not isinstance(sites, dict) or data.get("version") != 1:
                raise ValueError
            clean = {}
            for host, info in sites.items():
                if normalize_host(host) != host or not isinstance(info, dict):
                    raise ValueError
                clean[host] = {"approved_at": str(info.get("approved_at", ""))[:40],
                               "note": str(info.get("note", ""))[:NOTE_CAP]}
            return clean
        except (ValueError, KeyError, TypeError, SitesError):
            raise SitesError(f"the approved-sites file ({self.path}) is damaged, so no site is "
                             "approved. Fix or delete it.")

    def list(self) -> list[dict]:
        sites = self._read()
        return [{"host": h, **sites[h]} for h in sorted(sites)]

    def is_approved(self, host: str) -> bool:
        """True only for an exact, listed host. A damaged file approves nothing."""
        try:
            return normalize_host(host) in self._read()
        except SitesError:
            return False

    def _write_locked(self, mutate) -> dict:
        """Read, change and replace the file under an exclusive lock on a separate lock file (the
        data file itself is replaced, so a lock on it would not protect a second writer)."""
        ensure_state_dir(self.state_dir)
        lock_fd = os.open(self.path.with_name(FILE + ".lock"), os.O_RDWR | os.O_CREAT, FILE_MODE)
        with os.fdopen(lock_fd, "r+") as lock:
            os.fchmod(lock.fileno(), FILE_MODE)
            fcntl.flock(lock, fcntl.LOCK_EX)
            sites = self._read()
            result = mutate(sites)
            if result is not False:
                body = json.dumps({"version": 1, "sites": dict(sorted(sites.items()))}, indent=1)
                tmp = self.path.with_name(FILE + ".tmp")
                tfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
                with os.fdopen(tfd, "w", encoding="utf-8") as out:
                    os.fchmod(out.fileno(), FILE_MODE)
                    out.write(body)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(tmp, self.path)
            return result

    def approve(self, raw_host: str, note: str = "") -> tuple[str, bool]:
        """Add a site. Returns (host, newly_added)."""
        host = normalize_host(raw_host)
        note = re.sub(r"[\x00-\x1f\x7f]", " ", str(note))[:NOTE_CAP]

        def mutate(sites):
            if host in sites:
                return False
            if len(sites) >= MAX_SITES:
                raise SitesError(f"{MAX_SITES} sites are already approved; revoke one first")
            sites[host] = {"approved_at": self.clock().isoformat(timespec="seconds"), "note": note}
            return True

        return host, bool(self._write_locked(mutate))

    def revoke(self, raw_host: str) -> tuple[str, bool]:
        host = normalize_host(raw_host)

        def mutate(sites):
            if host not in sites:
                return False
            del sites[host]
            return True

        return host, bool(self._write_locked(mutate))
