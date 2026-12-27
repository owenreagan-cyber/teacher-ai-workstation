"""The local volumes worth watching, each read on its own.

Watched: the Mac's data volume and every browsable, writable, local volume under /Volumes. Left out:
network shares, disk images, Time Machine and system volumes, and anything that cannot be told apart.
"""
from __future__ import annotations

import dataclasses
import os
import plistlib
import subprocess
from typing import Callable, Optional

from cos.tools import run_cmd

DATA_VOLUME = "/System/Volumes/Data"
LOCAL_TYPES = {"apfs", "hfs", "exfat", "msdos", "ntfs"}


@dataclasses.dataclass(frozen=True)
class Volume:
    name: str
    mount: str
    total: int
    free: int
    internal: bool = False

    @property
    def free_percent(self) -> float:
        return 100.0 * self.free / self.total if self.total else 0.0


def _run(argv: list[str]) -> bytes:
    result = run_cmd(argv, timeout=20)          # no shell, minimal environment, capped output
    if result.returncode != 0:
        raise OSError(f"{os.path.basename(argv[0])} failed")
    return result.stdout.encode()


def candidates(mount_output: str) -> list[str]:
    points = []
    for line in mount_output.splitlines():
        _source, sep, rest = line.partition(" on ")
        point, sep2, options = rest.rpartition(" (")
        if not sep or not sep2:
            continue
        flags = [f.strip() for f in options.rstrip(")").split(",")]
        if flags[0] not in LOCAL_TYPES:
            continue
        if point == DATA_VOLUME:
            points.append(point)
        elif point.startswith("/Volumes/") and not {"read-only", "nobrowse"} & set(flags) \
                and "timemachine" not in point.lower():
            points.append(point)
    return points


def is_disk_image(point: str, run: Callable[[list[str]], bytes]) -> bool:
    """True for a disk image, and when it cannot be told."""
    try:
        info = plistlib.loads(run(["/usr/sbin/diskutil", "info", "-plist", point]))
        protocol = info.get("BusProtocol")
        return not protocol or str(protocol) == "Disk Image"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError, plistlib.InvalidFileException):
        return True


def backup_targets(run: Callable[[list[str]], bytes]) -> Optional[set]:
    """Mount points Time Machine backs up to, or None when that cannot be told."""
    try:
        info = plistlib.loads(run(["/usr/bin/tmutil", "destinationinfo", "-X"]))
        return {d["MountPoint"] for d in info.get("Destinations", []) if "MountPoint" in d}
    except (OSError, ValueError, AttributeError, TypeError, subprocess.SubprocessError,
            plistlib.InvalidFileException):
        return None


def list_volumes(run: Callable[[list[str]], bytes] = _run, statvfs: Callable = os.statvfs,
                 exists: Callable[[str], bool] = os.path.exists) -> list[Volume]:
    out = []
    targets = backup_targets(run)
    for point in candidates(run(["/sbin/mount"]).decode("utf-8", "replace")):
        data = point == DATA_VOLUME
        if not data and (targets is None or point in targets
                         or exists(os.path.join(point, "Backups.backupdb")) or is_disk_image(point, run)):
            continue
        try:
            v = statvfs(point)
        except OSError:
            continue
        out.append(Volume("Macintosh HD" if data else os.path.basename(point), point,
                          v.f_blocks * v.f_frsize, v.f_bavail * v.f_frsize, internal=data))
    return out
