"""The one cloud folder files may be tidied inside: the owner's personal Google Drive.

Which mount that is comes only from config.json, written by the owner. There is no default, and only a
consumer Gmail mount can ever qualify, so a school or work account is refused whatever the file says.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
from typing import Callable

from cos import egress

SF_DATALESS = 0x40000000
MAX_ITEMS = 20
_PERSONAL = re.compile(r"GoogleDrive-[A-Za-z0-9._+-]+@gmail\.com")


def drive_root(mount: str, home: str) -> str:
    """'<mount>/My Drive' if `mount` is exactly a personal Google Drive for desktop folder, else ''.
    Shared drives, shortcuts to other people's folders and the Drive trash are outside it."""
    if not isinstance(mount, str) or not mount:
        return ""
    base = os.path.join(os.path.realpath(home), "Library", "CloudStorage")
    if os.path.dirname(mount) != base or not _PERSONAL.fullmatch(os.path.basename(mount)):
        return ""
    root = os.path.join(mount, "My Drive")
    return root if os.path.realpath(root) == root and os.path.isdir(root) else ""


def inside(path: str, root: str) -> bool:
    """Strictly inside, written plainly, and with no link anywhere above it that leads elsewhere."""
    if not root or os.path.normpath(path) != path or not path.startswith(root + os.sep):
        return False
    above = os.path.dirname(path)
    while not os.path.lexists(above):
        above = os.path.dirname(above)
    return os.path.realpath(above) == above


def cloud_only(path: str) -> bool:
    """The content is not on this Mac. lstat never downloads it. A path that is absent is not."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True                       # cannot tell: treat as not safely here
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS)


def _app_running() -> bool:
    try:
        return subprocess.run(["/usr/bin/pgrep", "-x", "Google Drive"], capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def online(running: Callable[[], bool] = _app_running,
           reachable: Callable[[str], bool] = egress.reachable) -> bool:
    """Drive for desktop is running and Google can be reached. It cannot show a paused sync."""
    return running() and reachable("www.googleapis.com")
