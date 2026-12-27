# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/extractors/xlsx.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Excel (.xlsx) extraction: openpyxl when installed, else the stdlib OOXML reader.

Extracts sheet names, the header row and (BOUNDED_TEXT only) a bounded sample of values per
sheet. Formulas are never evaluated; cached values only. Legacy binary .xls is reported
UNSUPPORTED.

MFI 0.2: in headers-only mode (the default for spreadsheets) NO row value is kept: only sheet
names and header rows. Up to Limits.privacy_scan_rows rows of up to privacy_scan_sheets
sheets are read for privacy SCREENING only (never stored); anything beyond makes the
inspection PARTIAL.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as ET

from cos.files.reader.base import (EMPTY, FAILED, INSPECTION_COMPLETE, INSPECTION_PARTIAL, OK, Extractor, bound_text,
                                 module_available)
from cos.files.reader.ooxml import NS, OoxmlError, OoxmlPackage

S = "{%s}" % NS["s"]
R = "{%s}" % NS["r"]
MAX_COLS = 30          # columns kept
SCREEN_COLS = 200      # columns screened


class XlsxExtractor(Extractor):
    name = "xlsx"
    version = "2"
    extensions = (".xlsx", ".xlsm", ".xltx")

    def availability(self):
        return True, "openpyxl" if module_available("openpyxl") else "stdlib-ooxml"

    def extract(self, path, limits, expect=None):
        backend = self.availability()[1]
        complete, side = False, ""
        try:
            if backend == "stdlib-ooxml":
                sheets, side, complete = self._stdlib(path, limits, expect)
            else:  # pragma: no cover
                sheets = self._lib(path, limits)
        except (OoxmlError, ET.ParseError) as e:
            return self.result(FAILED, error=str(e) if isinstance(e, OoxmlError) else "malformed XML in package",
                               metadata={"backend": backend})
        keep = 1 if limits.headers_only else limits.sample_rows + 1
        names = [n for n, _ in sheets]
        lines = []
        for name, rows in sheets[: limits.max_units]:
            lines.append(f"## {name}")
            lines += [" | ".join(r[:MAX_COLS]) for r in rows[:keep]]
        body, trunc = bound_text("\n".join(lines), limits)
        headers = {n: (rows[0][:MAX_COLS] if rows else []) for n, rows in sheets[: limits.max_units]}
        meta = {"backend": backend, "sheet_names": names[: limits.max_units], "headers": headers,
                "storage": "headers only" if limits.headers_only else "header + sample rows"}
        screen = "\n".join(f"{n}\n" + "\n".join(" | ".join(r) for r in rows) for n, rows in sheets) + "\n" + side
        insp = INSPECTION_COMPLETE if complete else INSPECTION_PARTIAL
        screened = (f"sheets {min(len(sheets), limits.privacy_scan_sheets)}/{len(sheets)}, up to "
                    f"{limits.privacy_scan_rows} rows each")
        head_words = [h for hs in headers.values() for h in hs if h.strip()]
        if not any(rows for _, rows in sheets):
            return self.result(EMPTY, unit_count=len(sheets), unit_kind="sheets", metadata=meta, inspection=insp,
                               screened=screened, privacy_text=screen, privacy_rows=[])
        return self.result(OK, title=None, text=body, truncated=trunc, unit_count=len(sheets), unit_kind="sheets",
                           metadata=meta, inspection=insp, screened=screened, privacy_text=screen,
                           privacy_rows=[r for _, rows in sheets for r in rows[:5]],
                           headings=(names + head_words)[: limits.max_units])

    def _stdlib(self, path, limits, expect=None):
        complete = True
        with OoxmlPackage(path, limits, expect) as pkg:
            shared = []
            if pkg.has("xl/sharedStrings.xml"):
                for si in pkg.xml("xl/sharedStrings.xml").iter(S + "si"):
                    shared.append("".join(t.text or "" for t in si.iter(S + "t")))
                    if len(shared) > 200_000:
                        complete = False
                        break
            wb = pkg.xml("xl/workbook.xml")
            rels = pkg.rels("xl/workbook.xml")
            sheets = []
            for sh in wb.iter(S + "sheet"):
                name = sh.get("name") or "?"
                part = rels.get(sh.get(R + "id"))
                rows = []
                if part and pkg.has(part):
                    if len(sheets) >= limits.privacy_scan_sheets or not pkg.affordable(part):
                        complete = False              # counted, not read: inspection PARTIAL
                    else:
                        rows = self._sample_rows(pkg.read(part), shared, limits.privacy_scan_rows + 2)
                        if len(rows) > limits.privacy_scan_rows + 1:
                            rows = rows[: limits.privacy_scan_rows + 1]
                            complete = False
                sheets.append((name, rows))
            # Comments may name people: screened, never stored.
            side, side_complete = pkg.screening_text(r"xl/comments\d*\.xml|xl/threadedComments/[^/]+\.xml")
            complete = complete and side_complete
        return sheets, side, complete

    @staticmethod
    def _sample_rows(data: bytes, shared: list[str], max_rows: int) -> list[list[str]]:
        rows: list[list[str]] = []
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if el.tag != S + "row":
                continue
            vals = []
            for c in el.findall(S + "c")[:SCREEN_COLS]:
                t = c.get("t")
                v = c.find(S + "v")
                if t == "s" and v is not None and (v.text or "").isdigit():
                    i = int(v.text)
                    vals.append(shared[i][:100] if i < len(shared) else "")
                elif t == "inlineStr":
                    vals.append("".join(x.text or "" for x in c.iter(S + "t"))[:100])
                else:
                    vals.append((v.text or "")[:100] if v is not None else "")
            el.clear()
            if any(vals):
                rows.append(vals)
            if len(rows) >= max_rows:
                break
        return rows

    def _lib(self, path, limits):  # pragma: no cover - openpyxl is not installed in MFI 0.1
        import openpyxl
        from cos.files.reader.safety import open_user_file_readonly
        with open_user_file_readonly(path) as f:
            wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets:
                rows = []
                for row in ws.iter_rows(max_row=limits.sample_rows + 1, max_col=MAX_COLS, values_only=True):
                    rows.append(["" if v is None else str(v)[:100] for v in row])
                out.append((ws.title, rows))
            wb.close()
        return out
