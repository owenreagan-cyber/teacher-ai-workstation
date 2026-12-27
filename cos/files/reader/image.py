# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/image.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Image metadata via ExifTool (if installed). No OCR is run automatically.

Only a fixed allowlist of non-identifying tags is requested; GPS/location, author/artist
and device serial numbers are never requested or stored. ExifTool never receives the
user's path: it reads an already-verified descriptor as /dev/fd/N, with the user's
~/.ExifTool_config disabled (-config "") and a non-writable working directory.
"""
from __future__ import annotations

import json
import os

from cos.files.reader.base import DEPENDENCY_MISSING, DISABLED_FOR_SAFETY, FAILED, METADATA_ONLY, Extractor, which
from cos.files.reader.safety import UnsafeHandoff, open_user_fd, run_tool_on_fd

TAGS = ["-ImageWidth", "-ImageHeight", "-MIMEType", "-FileType", "-ColorSpace", "-Orientation",
        "-DateTimeOriginal", "-CreateDate", "-Title", "-ImageDescription", "-Software"]
ALLOWED_KEYS = {t.lstrip("-") for t in TAGS}


class ImageExtractor(Extractor):
    name = "image"
    version = "2"
    extensions = (".png", ".jpg", ".jpeg", ".gif", ".heic", ".heif", ".tif", ".tiff", ".webp", ".bmp")

    def availability(self):
        return (True, "exiftool") if which("exiftool") else (False, "exiftool is not installed")

    def extract(self, path, limits, expect=None):
        tool = which("exiftool")
        if not tool:
            return self.result(DEPENDENCY_MISSING, error="exiftool is not installed")
        fd = open_user_fd(path, expect)
        try:
            try:
                proc = run_tool_on_fd([tool, "-config", "", "-json", "-n", "-fast2", *TAGS, "--"], fd, [],
                                      timeout=limits.tool_timeout_s, max_output=min(limits.tool_max_output_bytes,
                                                                                    1_000_000))
            except UnsafeHandoff as e:
                return self.result(DISABLED_FOR_SAFETY, error=f"external image tool disabled: {e}")
        finally:
            os.close(fd)
        if proc.returncode != 0:
            return self.result(FAILED, error=f"exiftool exit {proc.returncode}")
        try:
            data = json.loads(proc.stdout.decode("utf-8", errors="replace"))[0]
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except (ValueError, IndexError, KeyError) as e:
            return self.result(FAILED, error=f"unparseable exiftool output: {type(e).__name__}")
        meta = {}
        for k, v in data.items():
            if k not in ALLOWED_KEYS:       # untrusted output: only the tags we asked for
                continue
            if isinstance(v, str):
                meta[k] = v[:200]
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                meta[k] = v
        title = meta.get("Title") or meta.get("ImageDescription")
        return self.result(METADATA_ONLY, title=title if isinstance(title, str) and title.strip() else None,
                           metadata=meta, error=None if meta.get("ImageWidth") else "dimensions unavailable",
                           screened="embedded metadata only; image content not inspected (no OCR)")
