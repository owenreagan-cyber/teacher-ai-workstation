"""Read-only maps of iCloud Drive, the personal Google Drive and the NAS.

Nothing here moves, renames, deletes, downloads or uploads. Cloud-only ("dataless") items are recorded from
their metadata and never opened: the process first tells macOS never to fetch content for it
(``IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES``), and refuses to scan if it cannot.

File names can hold student names. They go only into owner-only files under ``~/ChiefReports``; what a
command returns (and so what reaches a terminal, a log or a model) is counts and sizes with fixed wording.
"""
from __future__ import annotations

import collections
import ctypes
import dataclasses
import errno
import hashlib
import ipaddress
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
from typing import Callable

from cos.egress import local_address

SF_DATALESS = 0x40000000
SCHOOL_DOMAINS = ("thalesacademy.org",)
PLACES = ("icloud", "gdrive", "nas")
# Libraries that are another app's database: counted as one item, never entered.
APP_LIBRARIES = (".photoslibrary", ".photolibrary", ".musiclibrary", ".tvlibrary", ".aplibrary", ".imovielibrary")
GENERATED_DIRS = {".git", "node_modules", ".venv", "__pycache__"}
LAN = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                                              "fe80::/10", "fd00::/8"))
OLD_DAYS = 730
LISTED = 50


class MapError(Exception):
    """Refused; the message is fixed wording and never holds a file name."""


@dataclasses.dataclass(frozen=True)
class Budget:
    max_entries: int = 200_000
    max_depth: int = 25
    max_seconds: float = 600.0
    hash_max_file: int = 200 * 1024 ** 2        # only files smaller than this are hashed
    hash_max_total: int = 20 * 1024 ** 3
    hash_max_seconds: float = 900.0


def forbid_downloads() -> None:
    """Tell the kernel this process must never materialize a cloud-only file or folder."""
    if sys.platform != "darwin":
        raise MapError("maps run only on macOS")
    lib = ctypes.CDLL(None, use_errno=True)
    # type 3 = materialize dataless files, scope 0 = this process, policy 1 = off (<sys/resource.h>)
    if lib.setiopolicy_np(3, 0, 1) != 0 or lib.getiopolicy_np(3, 0) != 1:
        raise MapError("could not forbid downloads, so nothing was scanned")


def is_dataless(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS)


def _kind(name: str) -> str:
    ext = os.path.splitext(name)[1].lower().lstrip(".")
    return ext[:12] if ext else "(none)"


def walk(label: str, root: str, budget: Budget, beat: Callable[[], None], state: dict,
         monotonic: Callable[[], float] = time.monotonic) -> list[dict]:
    """Metadata of the files under root. Links are never followed; cut-short reasons go in state."""
    out: list[dict] = []
    deadline = state.setdefault("deadline", monotonic() + budget.max_seconds)
    try:
        root_dev = os.lstat(root).st_dev
    except OSError:
        state["reasons"].add("a starting folder could not be read")
        return out
    stack = [(root, "", 0)]
    while stack:
        folder, rel, depth = stack.pop()
        beat()
        try:
            entries = os.scandir(folder)
        except OSError as e:
            state["unlisted" if e.errno == errno.EDEADLK else "unreadable"] += 1
            continue
        with entries:
            try:
                for entry in entries:
                    if state["entries"] >= budget.max_entries:
                        state["reasons"].add("the file count limit was reached")
                        return out
                    if monotonic() > deadline:
                        state["reasons"].add("the time limit was reached")
                        return out
                    state["entries"] += 1
                    if state["entries"] % 200 == 0:
                        beat()
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        state["unreadable"] += 1
                        continue
                    name = entry.name
                    child = f"{rel}/{name}" if rel else name
                    if stat.S_ISDIR(st.st_mode):
                        if name.lower().endswith(APP_LIBRARIES):
                            state["libraries"] += 1
                        elif is_dataless(st):
                            state["unlisted"] += 1          # listing it would mean fetching it
                        elif st.st_dev != root_dev:
                            state["other_volume"] += 1
                        elif depth + 1 > budget.max_depth:
                            state["reasons"].add("the depth limit was reached")
                        else:
                            stack.append((entry.path, child, depth + 1))
                        continue
                    if not stat.S_ISREG(st.st_mode) or name == ".DS_Store":
                        continue
                    evicted = is_dataless(st)
                    # the older placeholder form: ".Report.pdf.icloud" stands for "Report.pdf"
                    if name.startswith(".") and name.endswith(".icloud"):
                        child = f"{rel}/{name[1:-7]}" if rel else name[1:-7]
                        name, evicted = name[1:-7], True
                    out.append({"root": label, "rel": child, "size": st.st_size, "mtime": int(st.st_mtime),
                                "ctime": int(getattr(st, "st_birthtime", st.st_ctime)), "kind": _kind(name),
                                "evicted": evicted, "path": entry.path, "ino": st.st_ino})
            except OSError as e:
                state["unlisted" if e.errno == errno.EDEADLK else "unreadable"] += 1
    return out


def hash_local(files: list[dict], budget: Budget, beat: Callable[[], None], state: dict,
               monotonic: Callable[[], float] = time.monotonic) -> None:
    """SHA-256 of files that are already fully on this Mac and small enough, within a per-run cap."""
    deadline = monotonic() + budget.hash_max_seconds
    total = 0
    for f in files:
        if f["evicted"] or not 0 < f["size"] < budget.hash_max_file:
            continue
        if total + f["size"] > budget.hash_max_total or monotonic() > deadline:
            state["reasons"].add("the hashing limit was reached, so duplicates are incomplete")
            return
        beat()
        try:
            fd = os.open(f["path"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            state["unhashed"] += 1
            continue
        try:
            st = os.fstat(fd)
            # it may have been evicted or replaced since it was listed
            if is_dataless(st) or st.st_ino != f["ino"] or not stat.S_ISREG(st.st_mode):
                state["unhashed"] += 1
                continue
            digest, read = hashlib.sha256(), 0
            while chunk := os.read(fd, 1 << 20):
                read += len(chunk)
                if read > f["size"]:
                    break
                digest.update(chunk)
                beat()
            if read == f["size"]:
                f["sha256"] = digest.hexdigest()
            else:
                state["unhashed"] += 1
            total += read
        except OSError:
            state["unhashed"] += 1
        finally:
            os.close(fd)


def _new_state() -> dict:
    return {"entries": 0, "unreadable": 0, "unlisted": 0, "libraries": 0, "other_volume": 0, "unhashed": 0,
            "reasons": set()}


def _snapshot(place: str, files: list[dict], state: dict, extra: dict, now: float) -> dict:
    reasons = set(state["reasons"])
    if state["unreadable"]:
        reasons.add("some items could not be read")
    if state["unlisted"]:
        reasons.add("some cloud-only folders were not opened")
    return {"place": place, "taken_at": int(now), "state": "PARTIAL" if reasons else "COMPLETE",
            "reasons": sorted(reasons),
            "counts": {k: state[k] for k in ("unreadable", "unlisted", "libraries", "other_volume", "unhashed")},
            "files": [{k: v for k, v in f.items() if k not in ("path", "ino")} for f in files], **extra}


# -- the three places ----------------------------------------------------------------------------------
def icloud_roots(home: str) -> list[tuple[str, str]]:
    drive = os.path.join(home, "Library", "Mobile Documents", "com~apple~CloudDocs")
    if not os.path.isdir(drive):
        raise MapError("iCloud Drive was not found")
    roots = [("iCloud Drive", drive)]
    for name in ("Desktop", "Documents"):
        # macOS leaves this link inside iCloud Drive when the folder is synced
        link, local = os.path.join(drive, name), os.path.join(home, name)
        if os.path.islink(link) and os.path.realpath(link) == os.path.realpath(local):
            roots.append((name, local))
    return roots


def map_icloud(home: str, budget: Budget, beat: Callable[[], None], now: float) -> dict:
    state = _new_state()
    roots = icloud_roots(home)
    files = [f for label, root in roots for f in walk(label, root, budget, beat, state)]
    hash_local(files, budget, beat, state)
    return _snapshot("icloud", files, state, {"roots": [label for label, _ in roots]}, now)


def gdrive_mount(home: str, account: str | None) -> str:
    base = os.path.join(home, "Library", "CloudStorage")
    try:
        mounts = sorted(n for n in os.listdir(base) if n.startswith("GoogleDrive-"))
    except OSError:
        raise MapError("no Google Drive for desktop folder could be read") from None
    if account:
        mounts = [n for n in mounts if n[len("GoogleDrive-"):].lower() == account.strip().lower()]
    if not mounts:
        raise MapError("no matching Google Drive mount was found")
    if len(mounts) > 1:
        raise MapError(f"there are {len(mounts)} Google Drive mounts; say which is personal with --account")
    if mounts[0].lower().endswith(tuple("@" + d for d in SCHOOL_DOMAINS)):
        raise MapError("that is the school account, which is never mapped")
    return os.path.join(base, mounts[0])


def map_gdrive(home: str, budget: Budget, beat: Callable[[], None], now: float, account: str | None = None) -> dict:
    state = _new_state()
    files = walk("Google Drive (personal)", gdrive_mount(home, account), budget, beat, state)
    return _snapshot("gdrive", files, state, {"roots": ["Google Drive (personal)"]}, now)      # no content is read


def _run_text(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, timeout=20, check=True).stdout


def on_home_network(host: str, run: Callable[[list[str]], str] = _run_text,
                    resolve: Callable[[str], str] = local_address) -> bool:
    """True only for a private-network address reached directly over Ethernet or Wi-Fi (not a VPN)."""
    if "._" in host:                                    # "NAS._smb._tcp.local" -> "NAS.local"
        host = host.split("._", 1)[0] + ".local"
    try:
        address = resolve(host)
        ip = ipaddress.ip_address(address)
        if not any(ip in net for net in LAN):
            return False
        route = run(["/sbin/route", "-n", "get", *(["-inet6"] if ip.version == 6 else []), address])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return False
    return any(line.strip().startswith("interface: en") for line in route.splitlines())


def network_shares(run: Callable[[list[str]], str] = _run_text,
                   home_network: Callable[[str], bool] | None = None) -> list[str]:
    """Mount points of network shares served from the home network. Server and user names are not kept."""
    check = home_network or (lambda host: on_home_network(host, run))
    found = []
    for line in run(["/sbin/mount"]).splitlines():
        source, sep, rest = line.partition(" on ")
        point, sep2, options = rest.rpartition(" (")
        kind = options.split(",")[0].rstrip(")")
        if not sep or not sep2 or kind not in ("smbfs", "nfs", "afpfs") or "/.timemachine" in point \
                or point.startswith("/Volumes/com.apple.TimeMachine"):
            continue
        host = source[2:].split("/", 1)[0].rsplit("@", 1)[-1] if source.startswith("//") else source.split(":", 1)[0]
        if check(urllib.parse.unquote(host)):
            found.append(point)
    return found


def map_nas(budget: Budget, beat: Callable[[], None], now: float, shares: Callable[[], list[str]] = network_shares,
            backup: Callable[[], dict] | None = None) -> dict:
    points = shares()
    if not points:
        raise MapError("no NAS share is mounted from the home network")
    state = _new_state()
    capacity, files = [], []
    for point in points:
        label = os.path.basename(point.rstrip("/")) or "share"
        try:
            v = os.statvfs(point)
            capacity.append({"share": label, "free": v.f_bavail * v.f_frsize, "total": v.f_blocks * v.f_frsize})
        except OSError:
            state["reasons"].add("a share's capacity could not be read")
        files += walk(label, point, budget, beat, state)          # sizes only; nothing is opened
    if backup is None:
        from cos.tools.files import backup_status
        backup = lambda: backup_status(None, {})      # noqa: E731
    status = backup()
    if not status.get("ok"):
        state["reasons"].add("backup status could not be verified")
    return _snapshot("nas", files, state, {"roots": [c["share"] for c in capacity], "capacity": capacity,
                                           "backup": status.get("repos", [])}, now)


# -- storing and reporting -----------------------------------------------------------------------------
def reports_dir(home: str) -> str:
    folder = os.path.join(home, "ChiefReports")
    for path in (folder, os.path.join(folder, "data")):
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise MapError("the ChiefReports folder is not a plain folder of yours")
        os.chmod(path, 0o700)
    if os.path.lexists(os.path.join(folder, ".git")):
        raise MapError("the ChiefReports folder is a git repository")
    return folder


def _write(path: str, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")      # 0600
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
        f.write(text)
    os.replace(tmp, path)


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def _safe(name: str) -> str:
    """A file name as inert text: no line breaks or control characters, no Markdown effect."""
    clean = "".join(c if c.isprintable() else "?" for c in name)
    return "`" + clean.replace("`", "'") + "`"


def duplicates(files: list[dict]) -> list[list[dict]]:
    """Groups of hashed files with identical content, largest waste first. Code folders are left out."""
    groups = collections.defaultdict(list)
    for f in files:
        if f.get("sha256") and not GENERATED_DIRS & set(f["rel"].split("/")[:-1]):
            groups[f["sha256"]].append(f)
    return sorted((g for g in groups.values() if len(g) > 1), key=lambda g: -g[0]["size"] * (len(g) - 1))


def summary(snap: dict) -> dict:
    """Counts and sizes only. This is all a command returns."""
    files = snap["files"]
    dups = duplicates(files)
    out = {"place": snap["place"], "state": snap["state"], "reasons": snap["reasons"], "files": len(files),
           "bytes": sum(f["size"] for f in files),
           "cloud_only_files": sum(f["evicted"] for f in files),
           "cloud_only_bytes": sum(f["size"] for f in files if f["evicted"]),
           "hashed_files": sum(1 for f in files if f.get("sha256")), "duplicate_sets": len(dups),
           "duplicate_extra_bytes": sum(g[0]["size"] * (len(g) - 1) for g in dups),
           **{f"{k}_count": v for k, v in snap["counts"].items()}}
    if snap["place"] == "nas":
        out["capacity"] = [{"free": c["free"], "total": c["total"]} for c in snap["capacity"]]
        out["backup_repos"] = len(snap["backup"])
        out["backup_repos_successful"] = sum(1 for r in snap["backup"] if str(r.get("result")).upper() == "SUCCESS")
    return out


def _where(f: dict) -> str:
    return _safe(f"{f['root']}/{f['rel']}")


def render(snaps: dict[str, dict], now: float) -> str:
    lines = ["# Phase 6 storage map", "",
             "Private: file names can contain student names. Keep this on this Mac.", ""]
    lines += ["## Totals by place", "", "| Place | Files | Size | Cloud-only | State | Taken |", "|---|---|---|---|---|---|"]
    for place in PLACES:
        if place not in snaps:
            lines.append(f"| {place} | | | | not mapped | |")
            continue
        s = summary(snaps[place])
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(snaps[place]["taken_at"]))
        lines.append(f"| {place} | {s['files']} | {_size(s['bytes'])} | {s['cloud_only_files']} "
                     f"({_size(s['cloud_only_bytes'])}) | {s['state']} | {when} |")
    for place, snap in snaps.items():
        if snap["reasons"]:
            lines += ["", f"**{place} is partial:** " + "; ".join(snap["reasons"]) + "."]
    nas = snaps.get("nas")
    if nas:
        lines += ["", "## NAS capacity and backups", ""]
        lines += [f"- {_safe(c['share'])}: {_size(c['free'])} free of {_size(c['total'])}" for c in nas["capacity"]]
        lines += [f"- backup {_safe(str(r.get('repo')))}: {_safe(str(r.get('result')))}, last success "
                  f"{_safe(str(r.get('last_success_at') or 'unknown'))}" for r in nas["backup"]]
    everything = [dict(f, place=p) for p, s in snaps.items() for f in s["files"]]

    lines += ["", "## Biggest folders (two levels)", "", "A partial scan makes these lower bounds.", ""]
    folders: collections.Counter = collections.Counter()
    for f in everything:
        parts = f["rel"].split("/")[:-1]
        for depth in (1, 2):
            if len(parts) >= depth:
                folders[f"{f['root']}/{'/'.join(parts[:depth])}"] += f["size"]
    lines += [f"- {_size(n)}: {_safe(k)}" for k, n in folders.most_common(LISTED)] or ["- none"]

    lines += ["", "## Likely duplicates (identical content)", "",
              "Only iCloud files already on this Mac are compared by content.", ""]
    for group in duplicates(everything)[:LISTED]:
        lines.append(f"- {len(group)} copies of {_size(group[0]['size'])}:")
        lines += [f"  - {_where(f)}" for f in group[:10]]

    lines += ["", "## In more than one place (same name and size, content not compared)", ""]
    same = collections.defaultdict(list)
    for f in everything:
        if f["size"]:
            same[(os.path.basename(f["rel"]).casefold(), f["size"])].append(f)
    shared = sorted((g for g in same.values() if len({f["place"] for f in g}) > 1), key=lambda g: -g[0]["size"])
    lines.append(f"{len(shared)} files. The largest:")
    lines += [f"- {_size(g[0]['size'])}: " + " | ".join(_where(f) for f in g[:4]) for g in shared[:LISTED]]

    old = sorted((f for f in everything if f["mtime"] < now - OLD_DAYS * 86400), key=lambda f: -f["size"])
    lines += ["", "## Old and untouched (not changed in two years)", "",
              f"{len(old)} files, {_size(sum(f['size'] for f in old))}. The largest:"]
    lines += [f"- {_size(f['size'])}, {time.strftime('%Y-%m-%d', time.localtime(f['mtime']))}: {_where(f)}"
              for f in old[:LISTED]]
    return "\n".join(lines) + "\n"


def store(home: str, snap: dict, now: float) -> str:
    """Save this place's snapshot and rebuild the report from every place mapped so far."""
    folder = reports_dir(home)
    _write(os.path.join(folder, "data", f"phase6-{snap['place']}.json"), json.dumps(snap))
    snaps = {}
    for place in PLACES:
        try:
            with open(os.path.join(folder, "data", f"phase6-{place}.json"), encoding="utf-8") as f:
                snaps[place] = json.load(f)
        except (OSError, ValueError):
            continue
    report = os.path.join(folder, f"phase6-map-{time.strftime('%Y-%m-%d', time.localtime(now))}.md")
    _write(report, render(snaps, now))
    return report


def run(place: str, *, home: str, beat: Callable[[], None], account: str | None = None,
        budget: Budget = Budget(), now: float | None = None, protect: Callable[[], None] = forbid_downloads) -> dict:
    if place not in PLACES:
        raise MapError("say which to map: icloud, gdrive or nas")
    beat()
    protect()                              # before anything is listed
    now = time.time() if now is None else now
    if place == "icloud":
        snap = map_icloud(home, budget, beat, now)
    elif place == "gdrive":
        snap = map_gdrive(home, budget, beat, now, account)
    else:
        snap = map_nas(budget, beat, now)
    report = store(home, snap, now)
    return {"ok": True, **summary(snap), "report": report}
