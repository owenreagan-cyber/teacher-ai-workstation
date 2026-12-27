# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/inventory/metadata.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Filesystem metadata from lstat only (never follows symlinks, never opens dataless files)."""
from __future__ import annotations

import dataclasses
import mimetypes
import os
import stat
from datetime import datetime, timezone
from typing import Optional

from cos.files.reader.safety import SF_DATALESS, PlaceholderRefused, ReadOnlyViolation, open_user_file_readonly

UF_COMPRESSED = getattr(stat, "UF_COMPRESSED", 0x20)

# Directories macOS presents as single documents/apps. Never descended into.
PACKAGE_EXTENSIONS = frozenset({
    ".app", ".bundle", ".framework", ".plugin", ".kext", ".appex", ".xpc", ".prefpane", ".saver",
    ".pkg", ".mpkg", ".rtfd", ".pages", ".key", ".numbers", ".photoslibrary", ".photolibrary",
    ".musiclibrary", ".imovielibrary", ".tvlibrary", ".fcpbundle", ".band", ".logicx",
    ".sparsebundle", ".xcodeproj", ".xcworkspace", ".playground", ".scptd", ".lpdf",
    ".nib", ".xcassets", ".theater", ".epub",
})

# Finder alias files begin with this bookmark-data signature.
ALIAS_MAGIC = b"book\x00\x00\x00\x00mark\x00\x00\x00\x00"

KIND_FILE, KIND_DIR, KIND_SYMLINK, KIND_PACKAGE = "file", "directory", "symlink", "package"
KIND_FIFO, KIND_SOCKET, KIND_CHAR, KIND_BLOCK, KIND_OTHER = "fifo", "socket", "char_device", "block_device", "other"

# availability_state values
AVAILABLE_LOCAL = "LOCAL"
PLACEHOLDER_DATALESS = "CLOUD_ONLY_DATALESS"
PLACEHOLDER_ICLOUD_STUB = "CLOUD_ONLY_ICLOUD_STUB"
NOT_APPLICABLE = "NOT_APPLICABLE"


def iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def kind_of(st: os.stat_result, name: str) -> str:
    m = st.st_mode
    if stat.S_ISLNK(m):
        return KIND_SYMLINK
    if stat.S_ISDIR(m):
        return KIND_PACKAGE if os.path.splitext(name)[1].lower() in PACKAGE_EXTENSIONS else KIND_DIR
    if stat.S_ISREG(m):
        return KIND_FILE
    if stat.S_ISFIFO(m):
        return KIND_FIFO
    if stat.S_ISSOCK(m):
        return KIND_SOCKET
    if stat.S_ISCHR(m):
        return KIND_CHAR
    if stat.S_ISBLK(m):
        return KIND_BLOCK
    return KIND_OTHER


def placeholder_state(name: str, st_flags: int) -> tuple[str, bool]:
    """Conservative cloud-placeholder detection: (availability_state, is_placeholder).

    * SF_DATALESS: File Provider / iCloud file whose contents are not on disk.
    * Legacy iCloud stub: ".Name.ext.icloud" files standing in for evicted documents.
    """
    if st_flags & SF_DATALESS:
        return PLACEHOLDER_DATALESS, True
    if name.startswith(".") and name.endswith(".icloud") and len(name) > len("..icloud"):
        return PLACEHOLDER_ICLOUD_STUB, True
    return AVAILABLE_LOCAL, False


def icloud_stub_original_name(name: str) -> Optional[str]:
    if name.startswith(".") and name.endswith(".icloud"):
        return name[1:-len(".icloud")]
    return None


def guess_mime(name: str) -> Optional[str]:
    mt, _ = mimetypes.guess_type(name, strict=False)
    return mt


FINDER_INFO_XATTR = "com.apple.FinderInfo"
FINDER_FLAG_IS_ALIAS = 0x8000


def finder_alias_flag(path: str) -> bool:
    """Finder's kIsAlias flag (FinderInfo extended attribute, bytes 8-9). METADATA ONLY: reading an
    extended attribute never opens the file's data and never hydrates a cloud placeholder."""
    from cos.files.reader.locations import xattr_value
    try:
        info = xattr_value(path, FINDER_INFO_XATTR, 32)
    except OSError:
        return False
    return info is not None and len(info) >= 10 and bool(int.from_bytes(info[8:10], "big") & FINDER_FLAG_IS_ALIAS)


def is_alias_file(path: str, st: os.stat_result, *, content_allowed: bool = True) -> bool:
    """Detect Finder alias (bookmark) files. MFI 0.2.2: the Finder flag (metadata) always; the
    bookmark signature (the first 16 bytes of the file) only when content may be read — a
    metadata-only scan never opens a user file. Never reads dataless files."""
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_flags", 0) & SF_DATALESS:
        return False
    if finder_alias_flag(path):
        return True
    if not content_allowed or st.st_size < len(ALIAS_MAGIC):
        return False
    try:
        with open_user_file_readonly(path) as f:
            return f.read(len(ALIAS_MAGIC)) == ALIAS_MAGIC
    except (OSError, ReadOnlyViolation, PlaceholderRefused):
        return False


@dataclasses.dataclass
class FileMeta:
    path: str
    name: str
    extension: str
    kind: str
    size: int
    mtime: Optional[str]
    ctime: Optional[str]
    birthtime: Optional[str]
    mode: int
    inode: int
    device: int
    flags: int
    availability_state: str
    is_placeholder: bool
    is_symlink: bool
    is_package: bool
    is_alias: bool
    is_compressed: bool
    symlink_target: Optional[str]
    mime_type: Optional[str]
    # 0.2.5: exact timestamps for the incremental-scan identity (mfi.cache); 0 when unknown
    mtime_ns: int = 0
    ctime_ns: int = 0


def read_meta(path: str, st: Optional[os.stat_result] = None, *, content_allowed: bool = True) -> FileMeta:
    """Filesystem metadata. content_allowed=False (MFI 0.2.2, metadata-only scans) guarantees the
    file's data is never opened."""
    st = st or os.lstat(path)
    name = os.path.basename(path)
    kind = kind_of(st, name)
    flags = getattr(st, "st_flags", 0)
    if kind in (KIND_FILE, KIND_PACKAGE):
        avail, placeholder = placeholder_state(name, flags)
    else:
        avail, placeholder = NOT_APPLICABLE, False
    target = None
    if kind == KIND_SYMLINK:
        try:
            target = os.readlink(path)
        except OSError:
            target = None
    ext_name = icloud_stub_original_name(name) if avail == PLACEHOLDER_ICLOUD_STUB else name
    ext = os.path.splitext(ext_name or name)[1].lower()
    return FileMeta(
        path=path,
        name=name,
        extension=ext,
        kind=kind,
        size=st.st_size,
        mtime=iso(st.st_mtime),
        ctime=iso(st.st_ctime),
        birthtime=iso(getattr(st, "st_birthtime", None)),
        mode=st.st_mode,
        inode=st.st_ino,
        device=st.st_dev,
        flags=flags,
        availability_state=avail,
        is_placeholder=placeholder,
        is_symlink=kind == KIND_SYMLINK,
        is_package=kind == KIND_PACKAGE,
        is_alias=kind == KIND_FILE and not placeholder and is_alias_file(path, st, content_allowed=content_allowed),
        is_compressed=bool(flags & UF_COMPRESSED),
        symlink_target=target,
        mime_type=guess_mime(ext_name or name) if kind in (KIND_FILE, KIND_PACKAGE) else None,
        mtime_ns=getattr(st, "st_mtime_ns", 0), ctime_ns=getattr(st, "st_ctime_ns", 0),
    )
