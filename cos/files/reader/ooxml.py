# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/ooxml.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Bounded standard-library reader for Office Open XML packages (.docx/.pptx/.xlsx).

Used when python-docx / python-pptx / openpyxl are not installed (the case in MFI 0.1).
It reads only the XML parts it needs and enforces:
  * a maximum number of zip members and a maximum uncompressed size per part (zip bombs);
  * refusal of any part containing a DOCTYPE (entity-expansion / XXE defence) and of any part
    not encoded as UTF-8 (so the byte-level DOCTYPE check cannot be evaded with UTF-16);
  * a maximum element count and nesting depth per part (quadratic-parse defence);
  * no extraction to disk — parts are read into memory only.
"""
from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

from cos.files.reader.limits import Limits
from cos.files.reader.safety import open_user_file_readonly

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
}


class OoxmlError(Exception):
    pass


MAX_XML_ELEMENTS = 200_000
MAX_XML_DEPTH = 64
_DECL_ENCODING = re.compile(rb"""^<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")


def parse_bounded(data: bytes) -> ET.Element:
    """Parse XML with element-count and depth ceilings; refuse non-UTF-8 input."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data[:512]:
        raise OoxmlError("a package part is not UTF-8 encoded; refused")
    m = _DECL_ENCODING.match(data.lstrip(b"\xef\xbb\xbf")[:200])
    if m and m.group(1).lower() not in (b"utf-8", b"utf8"):
        raise OoxmlError("a package part is not UTF-8 encoded; refused")
    parser = ET.XMLPullParser(events=("start", "end"))
    depth = count = 0
    root = None
    try:
        for i in range(0, len(data), 65536):
            parser.feed(data[i:i + 65536])
            for ev, el in parser.read_events():
                if ev == "start":
                    depth += 1
                    count += 1
                    if root is None:
                        root = el
                    if depth > MAX_XML_DEPTH or count > MAX_XML_ELEMENTS:
                        raise OoxmlError("a package part is too deeply nested or too large; refused")
                else:
                    depth -= 1
        parser.close()
        for _ in parser.read_events():
            pass
    except ET.ParseError as e:
        raise OoxmlError("malformed XML in package") from e
    if root is None:
        raise OoxmlError("malformed XML in package")
    return root


class OoxmlPackage:
    def __init__(self, path: str, limits: Limits, expect=None):
        self.limits = limits
        self._fh = open_user_file_readonly(path, expect)
        try:
            self.zf = zipfile.ZipFile(self._fh)
        except zipfile.BadZipFile as e:
            self._fh.close()
            raise OoxmlError("not a valid Office Open XML (zip) package") from e
        infos = self.zf.infolist()
        if len(infos) > limits.max_zip_members:
            self.close()
            raise OoxmlError(f"too many package parts ({len(infos)})")
        self.names = {i.filename: i for i in infos}
        self.spent = 0          # decompressed bytes read so far (all parts)
        self.budget = getattr(limits, "privacy_screen_bytes", 48 * 1024 * 1024)

    def affordable(self, name: str) -> bool:
        """Whether reading this part stays within the per-file byte budget (declared size; the
        actual size is also capped per part by read())."""
        info = self.names.get(name)
        return info is not None and self.spent + info.file_size <= self.budget and self.spent <= self.budget

    def close(self):
        try:
            self.zf.close()
        finally:
            self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def has(self, name: str) -> bool:
        return name in self.names

    def read(self, name: str) -> bytes:
        info = self.names.get(name)
        if info is None:
            raise OoxmlError("a required package part is missing")
        if info.file_size > self.limits.max_zip_member_bytes:
            raise OoxmlError(f"a package part is too large ({info.file_size} bytes)")
        with self.zf.open(info) as f:
            data = f.read(self.limits.max_zip_member_bytes + 1)
        if len(data) > self.limits.max_zip_member_bytes:
            raise OoxmlError("a package part exceeds the size limit when decompressed")
        self.spent += len(data)
        if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
            raise OoxmlError("a package part declares a DOCTYPE/ENTITY; refused")
        return data

    def read_binary(self, name: str, max_bytes: int) -> bytes | None:
        """A media part (picture) for OCR, MFI 0.2.4: never parsed as XML; None when it is larger
        than max_bytes (declared or actual), so a decompression bomb costs at most max_bytes."""
        info = self.names.get(name)
        if info is None or info.file_size > max_bytes:
            return None
        with self.zf.open(info) as f:
            data = f.read(max_bytes + 1)
        return None if len(data) > max_bytes else data

    def picture_parts(self, part: str, root: ET.Element) -> list[str]:
        """Media parts embedded by <a:blip r:embed> in one part, in document order (each once)."""
        rels = self.rels(part)
        out = []
        for blip in root.iter("{%s}blip" % NS["a"]):
            target = rels.get(blip.get("{%s}embed" % NS["r"]) or "")
            if target and target not in out and self.has(target):
                out.append(target)
        return out

    def xml(self, name: str) -> ET.Element:
        return parse_bounded(self.read(name))

    def rels(self, part: str) -> dict[str, str]:
        """Relationship id -> absolute part name, for the given source part."""
        d, base = posixpath.split(part)
        rel_name = posixpath.join(d, "_rels", base + ".rels")
        if not self.has(rel_name):
            return {}
        out = {}
        for r in self.xml(rel_name).findall("rel:Relationship", NS):
            target = r.get("Target", "")
            if r.get("TargetMode") == "External":
                continue
            full = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(d, target))
            out[r.get("Id")] = full
        return out

    def matching(self, pattern: str, limit: int) -> tuple[list[str], bool]:
        """Part names fully matching a regex, sorted, at most limit (and whether more existed)."""
        rx = re.compile(pattern)
        hits = sorted(n for n in self.names if rx.fullmatch(n))
        return hits[:limit], len(hits) > limit

    def screening_text(self, pattern: str, limit: int = 200) -> tuple[str, bool]:
        """All text of the side parts matching pattern (headers, footers, comments, notes, ...),
        for privacy SCREENING only: never stored. Returns (text, complete)."""
        names, more = self.matching(pattern, limit)
        chunks = []
        for n in names:
            if not self.affordable(n):      # total cost bounded: the rest is not screened -> PARTIAL
                return "\n".join(chunks), False
            chunks.append(" ".join(t.strip() for t in self.xml(n).itertext() if t and t.strip()))
        return "\n".join(chunks), not more

    def core_title(self) -> str | None:
        if not self.has("docProps/core.xml"):
            return None
        el = self.xml("docProps/core.xml").find("dc:title", NS)
        t = (el.text or "").strip() if el is not None else ""
        return t or None


def text_of(el: ET.Element, tag: str) -> str:
    return "".join(t.text or "" for t in el.iter(tag))


def paragraph_texts(root: ET.Element, p_tag: str, t_tag: str):
    """Yield (paragraph element, text) in one linear pass. Text belongs to the innermost
    paragraph only, so nested paragraphs cannot make extraction quadratic."""
    stack: list[tuple[ET.Element, list[str]]] = []
    work = [(root, False)]
    while work:
        el, leaving = work.pop()
        if leaving:
            p, parts = stack.pop()
            yield p, "".join(parts)
            continue
        if el.tag == p_tag:
            stack.append((el, []))
            work.append((el, True))
        elif el.tag == t_tag and stack:
            stack[-1][1].append(el.text or "")
        work.extend((c, False) for c in reversed(list(el)))
