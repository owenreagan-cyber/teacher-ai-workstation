# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/inventory/locations.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Location identity checks that need no file contents: cloud synchronisation and repositories.

Cloud synchronisation (MFI 0.2 finding): on macOS, iCloud "Desktop & Documents" makes
~/Desktop and ~/Documents File Provider roots. Their *paths* are unchanged, so a path-prefix
test against ~/Library/Mobile Documents does not notice them. The File Provider framework
marks such folders with extended attributes (``com.apple.file-provider-domain-id``,
``com.apple.fileprovider.*``). MFI reads only the attribute NAMES (never values, never file
contents) with ``listxattr(XATTR_NOFOLLOW)``: reading names neither hydrates nor modifies
anything.

A scan root that is, or lies inside, a marked folder is refused, and a marked folder found
during a scan is not entered. If extended attributes cannot be read at all, the check fails
closed for roots (refused) and the condition is reported.

Development repositories: a directory holding a ``.git`` directory with an object store, or a
``.git`` file (linked worktree, submodule), is a working tree. Roots inside
one are refused unless the owner passes --allow-repository, and working trees met during a
scan are not entered (MFI 0.2 pilot rule: no active development repositories).
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
from typing import Optional

XATTR_NOFOLLOW = 0x0001
CLOUD_XATTR_PREFIXES = ("com.apple.file-provider", "com.apple.fileprovider")


class LocationCheckUnavailable(OSError):
    """Extended attributes could not be read (fail closed)."""


_libc = None


def _lib():
    global _libc
    if _libc is None:
        name = ctypes.util.find_library("c")
        if not name:
            raise LocationCheckUnavailable("libc not found")
        lib = ctypes.CDLL(name, use_errno=True)
        lib.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
        lib.listxattr.restype = ctypes.c_ssize_t
        lib.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t,
                                 ctypes.c_uint32, ctypes.c_int]
        lib.getxattr.restype = ctypes.c_ssize_t
        _libc = lib
    return _libc


def xattr_names(path: str) -> list[str]:
    """Names of the extended attributes on path itself (symlinks are not followed)."""
    lib = _lib()
    b = os.fsencode(path)
    for _ in range(3):                         # the list can grow between the two calls
        n = lib.listxattr(b, None, 0, XATTR_NOFOLLOW)
        if n < 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        if n == 0:
            return []
        buf = ctypes.create_string_buffer(n)
        m = lib.listxattr(b, buf, n, XATTR_NOFOLLOW)
        if m >= 0:
            return [x.decode("utf-8", "replace") for x in buf.raw[:m].split(b"\0") if x]
        if ctypes.get_errno() != 34:           # ERANGE: retry with a fresh size
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
    raise OSError(34, "extended attribute list kept changing")


def xattr_value(path: str, name: str, max_size: int = 64) -> Optional[bytes]:
    """The value of one small extended attribute on path itself (no symlink following), or None
    when absent or unreadable. Metadata only: never opens or hydrates the file's data."""
    lib = _lib()
    buf = ctypes.create_string_buffer(max_size)
    n = lib.getxattr(os.fsencode(path), name.encode(), buf, max_size, 0, XATTR_NOFOLLOW)
    return buf.raw[:n] if n >= 0 else None


def is_cloud_sync_folder(path: str) -> bool:
    """True if path itself carries a File Provider (cloud synchronisation) marker."""
    try:
        names = xattr_names(path)
    except FileNotFoundError:
        return False
    except OSError as e:
        raise LocationCheckUnavailable(f"extended attributes unreadable ({type(e).__name__})") from None
    return any(n.startswith(CLOUD_XATTR_PREFIXES) for n in names)


def _ancestors(real: str):
    p = real
    while True:
        yield p
        parent = os.path.dirname(p)
        if parent == p:
            return
        p = parent


def cloud_sync_ancestor(real_path: str) -> Optional[str]:
    """The nearest folder at or above real_path that is cloud-synchronised, else None.
    Raises LocationCheckUnavailable if any level cannot be checked."""
    for p in _ancestors(real_path):
        if is_cloud_sync_folder(p):
            return p
    return None


def is_repository(path: str) -> bool:
    """True if the directory is a Git working tree: it holds a .git DIRECTORY with an object
    store, or a .git FILE (linked worktree / submodule). Names and types only; nothing is read."""
    import stat as _stat
    try:
        st = os.lstat(os.path.join(path, ".git"))
    except OSError:
        return False
    if _stat.S_ISREG(st.st_mode):
        return True
    if _stat.S_ISDIR(st.st_mode):
        try:
            return _stat.S_ISDIR(os.lstat(os.path.join(path, ".git", "objects")).st_mode)
        except OSError:
            return False
    return False


def repository_ancestor(real_path: str) -> Optional[str]:
    """The nearest folder at or above real_path holding .git, else None."""
    for p in _ancestors(real_path):
        if is_repository(p):
            return p
    return None
