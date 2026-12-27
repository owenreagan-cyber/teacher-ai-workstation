# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/safety.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Read-only enforcement helpers.

MFI never mutates user files. Every user-file read goes through open_user_file_readonly(),
which opens with O_RDONLY | O_NOFOLLOW, refuses dataless (cloud-only) files so reading can
never trigger hydration, and verifies on the open descriptor that the file is the same
inode that was inventoried (expected identity), so a path swapped after the scan is refused.

External tools (Poppler, ExifTool) never receive a user path: run_tool_on_fd() hands them
an already-verified descriptor as /dev/fd/N, with a minimal environment, a non-writable
working directory, a timeout and a bounded output buffer. Error messages produced here
never contain file paths or names.
"""
from __future__ import annotations

import os
import selectors
import signal
import stat
import subprocess
import time
from typing import Optional

SF_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)
SAFE_TOOL_DIR = "/var/empty"        # root-owned, not writable: tools cannot leave temporary files
TOOL_ENV = {"PATH": "/usr/bin:/bin", "HOME": SAFE_TOOL_DIR, "TMPDIR": SAFE_TOOL_DIR, "LC_ALL": "C",
            "LANG": "C"}


class ReadOnlyViolation(RuntimeError):
    """Raised when code attempts something MFI forbids, or a file changed under us."""


class PlaceholderRefused(ReadOnlyViolation):
    """Opening this file could download (hydrate) cloud content."""


class UnsafeHandoff(ReadOnlyViolation):
    """A descriptor-based handoff to an external tool cannot be established safely."""


class ToolOutputTooLarge(RuntimeError):
    """An external tool produced more output than allowed and was stopped."""


def is_dataless(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS)


def open_user_fd(path: str | os.PathLike, expect: Optional[tuple[int, int]] = None) -> int:
    """Open a regular user file read-only and return a raw descriptor (caller closes it).

    expect=(st_dev, st_ino) pins the file to the inode recorded at scan time.
    """
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ReadOnlyViolation("not a regular file")
    if is_dataless(st):
        raise PlaceholderRefused("dataless (cloud-only) file: reading would hydrate it")
    if expect is not None and (st.st_dev, st.st_ino) != tuple(expect):
        raise ReadOnlyViolation("file identity changed since it was inventoried")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or is_dataless(fst) or (fst.st_ino, fst.st_dev) != (st.st_ino, st.st_dev):
            raise ReadOnlyViolation("file changed between check and open")
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_user_file_readonly(path: str | os.PathLike, expect: Optional[tuple[int, int]] = None):
    """Binary, read-only file object for a regular user file (see open_user_fd)."""
    fd = open_user_fd(path, expect)
    try:
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


# --------------------------------------------------------------------------- external tools
def fd_handoff_supported() -> bool:
    """True when opening /dev/fd/N yields the SAME open file as descriptor N (macOS fdesc dup
    semantics), i.e. a child given /dev/fd/N reads the verified file, not a path lookup."""
    try:
        if not stat.S_ISDIR(os.stat("/dev/fd").st_mode):
            return False
    except OSError:
        return False
    r, w = os.pipe()
    probe = None
    try:
        probe = os.open(f"/dev/fd/{r}", os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
        a, b = os.fstat(r), os.fstat(probe)
        return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
    except OSError:
        return False
    finally:
        for fd in (probe, r, w):
            if fd is not None:
                os.close(fd)


def safe_tool_dir_ok() -> bool:
    try:
        st = os.stat(SAFE_TOOL_DIR)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022 and \
        not os.access(SAFE_TOOL_DIR, os.W_OK)


def run_tool_on_fd(argv_before: list[str], fd: int, argv_after: list[str], *, timeout: float,
                   max_output: int) -> subprocess.CompletedProcess:
    """Run an external tool on an open descriptor, passed as /dev/fd/N.

    * no shell, no user path in argv (the descriptor path cannot start with '-');
    * only that descriptor is inherited (close_fds + pass_fds);
    * minimal environment; HOME/TMPDIR/cwd point at a root-owned non-writable directory;
    * stdout/stderr are read with a hard byte ceiling; the tool is killed on overflow or timeout.
    """
    if not fd_handoff_supported():
        raise UnsafeHandoff("descriptor handoff (/dev/fd) unavailable")
    if not safe_tool_dir_ok():
        raise UnsafeHandoff("no non-writable working directory for external tools")
    os.lseek(fd, 0, os.SEEK_SET)
    args = [*argv_before, f"/dev/fd/{fd}", *argv_after]
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            pass_fds=(fd,), close_fds=True, cwd=SAFE_TOOL_DIR, env=dict(TOOL_ENV),
                            start_new_session=True)
    out, err = bytearray(), bytearray()
    deadline = time.monotonic() + timeout
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ, out)
    sel.register(proc.stderr, selectors.EVENT_READ, err)
    try:
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(os.path.basename(args[0]), timeout)
            for key, _ in sel.select(timeout=min(remaining, 0.5)):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                key.data.extend(chunk)
                if len(out) > max_output or len(err) > 65536:
                    raise ToolOutputTooLarge("external tool output exceeded the limit")
        rc = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
    except BaseException:
        _kill(proc)
        raise
    finally:
        sel.close()
        proc.stdout.close()
        proc.stderr.close()
    return subprocess.CompletedProcess(args, rc, bytes(out), bytes(err))


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def run_tool_with_input(argv: list[str], data: bytes, *, timeout: float, max_output: int,
                        max_input: int = 64 * 1024 * 1024) -> subprocess.CompletedProcess:
    """Run an external tool on bytes MFI already holds in memory (MFI 0.2.4: OCR of a rendered page
    or of an image read from a verified package). Same isolation as run_tool_on_fd: no shell, no
    user path in argv, no inherited descriptors, minimal environment, a root-owned non-writable
    working directory, a timeout and a hard output ceiling. The input is written by a helper thread
    so a tool that stops reading cannot deadlock MFI."""
    import threading
    if len(data) > max_input:
        raise ToolOutputTooLarge("input for the external tool exceeds the limit")
    if not safe_tool_dir_ok():
        raise UnsafeHandoff("no non-writable working directory for external tools")
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            close_fds=True, cwd=SAFE_TOOL_DIR, env=dict(TOOL_ENV), start_new_session=True)

    def feed():
        try:
            proc.stdin.write(data)
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    out, err = bytearray(), bytearray()
    deadline = time.monotonic() + timeout
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ, out)
    sel.register(proc.stderr, selectors.EVENT_READ, err)
    try:
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(os.path.basename(argv[0]), timeout)
            for key, _ in sel.select(timeout=min(remaining, 0.5)):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                key.data.extend(chunk)
                if len(out) > max_output or len(err) > 65536:
                    raise ToolOutputTooLarge("external tool output exceeded the limit")
        rc = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
    except BaseException:
        _kill(proc)
        raise
    finally:
        sel.close()
        proc.stdout.close()
        proc.stderr.close()
        writer.join(timeout=1)
    return subprocess.CompletedProcess(argv, rc, bytes(out), bytes(err))
