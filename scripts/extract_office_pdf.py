#!/usr/bin/env python3
"""
Deterministic extractor for all document types in strict-data-entry workflows.

Supported formats:
  - Office (OOXML):   .xlsx, .xlsm (openpyxl or stdlib XML), .docx (python-docx or stdlib XML),
                      .pptx (python-pptx or stdlib XML)
  - Legacy Office:    .xls (xlrd)
  - OpenDocument:     .odt, .ods, .odp (built-in stdlib XML, zero dependencies)
  - PDF:              .pdf (pdfplumber -> pypdf -> PyMuPDF/fitz -> pdftotext)
  - Structured Data:  .csv, .tsv, .json, .xml
  - Documents/Web:    .txt, .md, .log, .rtf, .html, .htm, .eml
  - Images (OCR):     .png, .jpg, .jpeg, .webp, .tif, .tiff, .bmp (tesseract if installed;
                      otherwise flagged OCR_REQUIRED — never guessed)

Principles:
  - Never invent, guess, autocorrect, or silently drop content.
  - Preserve leading zeros, Arabic diacritics/hamzas, punctuation, and row order.
  - Flag scanned/image-only PDFs and images explicitly when OCR is unavailable.

Usage:
    python3 extract_office_pdf.py <file_or_dir>
        [--sheet NAME_OR_IDX] [--table IDX]
        [--mode auto|table|text]
        [--ocr-lang ara+eng]
        [--format json|csv|tsv|text]
        [--output OUT_FILE] [--output-dir OUT_DIR]
"""

from __future__ import annotations

import argparse
import csv
import email
import email.policy
import html.parser
import io
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(idx - 1, 0)


def _cell_ref_to_col(ref: str) -> int:
    m = re.match(r"^([A-Za-z]+)", ref or "")
    if not m:
        return -1
    return _col_letters_to_index(m.group(1).upper())


def _stringify(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False, sort_keys=True)
    return str(val)


def _table_to_dict(
    headers: list[str],
    rows: list[list[str]],
    source: str,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "kind": "table",
        "source": source,
        "headers": headers,
        "rows": rows,
        "row_count": len(rows),
        "column_count": len(headers),
        "warnings": warnings or [],
    }


def _text_to_dict(
    text: str,
    source: str,
    units: list[dict[str, Any]] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "kind": "text",
        "source": source,
        "text": text,
        "units": units or [],
        "warnings": warnings or [],
    }


def _read_text_safe(path: Path) -> tuple[str, list[str]]:
    warnings: list[str] = []
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc not in ("utf-8-sig", "utf-8"):
                warnings.append(f"Decoded using fallback encoding '{enc}'.")
            return text, warnings
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), ["Decoded with replacement characters due to unknown encoding."]


# ---------------------------------------------------------------------------
# CSV / TSV / JSON
# ---------------------------------------------------------------------------

def load_delimited(path: Path, delimiter: str) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=delimiter))
    if not rows:
        return _table_to_dict([], [], str(path))
    return _table_to_dict(rows[0], rows[1:], str(path))


def load_json_file(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError(f"Unsupported JSON root type in {path}: expected list or object")
    if not data:
        return _table_to_dict([], [], str(path))
    if not all(isinstance(item, dict) for item in data):
        raise ValueError(f"All JSON list items in {path} must be objects/dicts")

    headers: list[str] = []
    seen: set[str] = set()
    for item in data:
        for k in item.keys():
            if k not in seen:
                headers.append(k)
                seen.add(k)

    def val_str(v: Any) -> str:
        if v is None:
            return "<NULL>"
        return _stringify(v)

    rows = [[val_str(item.get(h, "<MISSING_KEY>")) for h in headers] for item in data]
    return _table_to_dict(headers, rows, str(path))


# ---------------------------------------------------------------------------
# Excel (.xlsx / .xlsm / .xls)
# ---------------------------------------------------------------------------

def _load_xlsx_openpyxl(path: Path, sheet: str | int | None) -> dict[str, Any]:
    import openpyxl  # type: ignore

    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    try:
        warnings: list[str] = []
        hidden_sheets = [name for name in wb.sheetnames if wb[name].sheet_state != "visible"]
        if hidden_sheets:
            warnings.append(f"HIDDEN_SHEETS: Workbook contains hidden sheet(s): {hidden_sheets}")

        if sheet is None:
            ws = wb.active
            if len(wb.sheetnames) > 1:
                warnings.append(
                    f"Multiple sheets present ({wb.sheetnames}); read active sheet '{ws.title}'. "
                    "Pass --sheet to target another sheet."
                )
        elif isinstance(sheet, int) or (isinstance(sheet, str) and sheet.isdigit()):
            ws = wb[wb.sheetnames[int(sheet)]]
        else:
            ws = wb[sheet]

        sheet_title = ws.title
        merged_ranges = [str(r) for r in ws.merged_cells.ranges]
        if merged_ranges:
            sample = merged_ranges[:10]
            suffix = f" (+{len(merged_ranges) - 10} more)" if len(merged_ranges) > 10 else ""
            warnings.append(f"MERGED_CELLS: Sheet '{sheet_title}' has merged ranges: {sample}{suffix}")

        raw_rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    # Inspect formulas without modifying cached values
    wb_f = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        ws_f = wb_f[sheet_title]
        formula_cells: list[str] = []
        for r_idx, row in enumerate(ws_f.iter_rows(values_only=True), start=1):
            for c_idx, val in enumerate(row, start=1):
                if isinstance(val, str) and val.startswith("="):
                    if len(formula_cells) < 10:
                        formula_cells.append(f"R{r_idx}C{c_idx}")
                    else:
                        formula_cells.append("")
        if formula_cells:
            shown = [c for c in formula_cells if c]
            warnings.append(
                f"FORMULA_CELLS: Sheet '{sheet_title}' contains {len(formula_cells)} formula cell(s) "
                f"(sample: {shown}). Cached values extracted; verify recalculated values if source changed."
            )
    finally:
        wb_f.close()

    if not raw_rows:
        return _table_to_dict([], [], f"{path}#{sheet_title}", warnings)
    str_rows = [[_stringify(c) for c in r] for r in raw_rows]
    return _table_to_dict(str_rows[0], str_rows[1:], f"{path}#{sheet_title}", warnings)


def _load_xlsx_stdlib(path: Path, sheet: str | int | None) -> dict[str, Any]:
    ns = {
        "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    warnings: list[str] = [
        "Read .xlsx using built-in OOXML XML parser (openpyxl not installed). "
        "Formula cells return cached values only."
    ]
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.findall(".//m:t", ns)))

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_elems = wb_root.findall(".//m:sheets/m:sheet", ns)
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map: dict[str, str] = {}
        for rel in rels_root.findall("pr:Relationship", ns):
            rid = rel.attrib.get("Id", "")
            target = rel.attrib.get("Target", "").lstrip("/")
            if not target.startswith("xl/"):
                target = f"xl/{target}"
            rel_map[rid] = target

        sheets_info = [
            (se.attrib.get("name", ""), rel_map.get(se.attrib.get(f"{{{ns['r']}}}id", ""), ""))
            for se in sheet_elems
        ]
        if not sheets_info:
            return _table_to_dict([], [], str(path), warnings)

        if len(sheets_info) > 1 and sheet is None:
            warnings.append(
                f"Multiple sheets present ({[s[0] for s in sheets_info]}); read first sheet '{sheets_info[0][0]}'. "
                "Pass --sheet to target another sheet."
            )

        selected = sheets_info[0]
        if sheet is not None:
            if isinstance(sheet, int) or (isinstance(sheet, str) and sheet.isdigit()):
                selected = sheets_info[int(sheet)]
            else:
                matches = [s for s in sheets_info if s[0] == sheet]
                if not matches:
                    raise ValueError(
                        f"Sheet '{sheet}' not found in {path}. Available: {[s[0] for s in sheets_info]}"
                    )
                selected = matches[0]

        sheet_name, sheet_xml_path = selected
        if sheet_xml_path not in names:
            raise ValueError(f"Sheet XML '{sheet_xml_path}' missing in {path}")

        ws_root = ET.fromstring(zf.read(sheet_xml_path))
        raw_rows: list[list[str]] = []
        max_col = 0
        for row_el in ws_root.findall(".//m:sheetData/m:row", ns):
            row_map: dict[int, str] = {}
            next_col = 0
            for c_el in row_el.findall("m:c", ns):
                c_idx = _cell_ref_to_col(c_el.attrib.get("r", ""))
                if c_idx < 0:
                    c_idx = next_col
                next_col = c_idx + 1
                c_type = c_el.attrib.get("t", "")
                val = ""
                if c_type == "s":
                    v_el = c_el.find("m:v", ns)
                    if v_el is not None and v_el.text is not None:
                        val = shared[int(v_el.text)]
                elif c_type == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.findall(".//m:is//m:t", ns))
                elif c_type == "b":
                    v_el = c_el.find("m:v", ns)
                    val = "true" if (v_el is not None and v_el.text == "1") else "false"
                else:
                    v_el = c_el.find("m:v", ns)
                    if v_el is not None and v_el.text is not None:
                        val = v_el.text
                row_map[c_idx] = val
                max_col = max(max_col, c_idx + 1)
            raw_rows.append([row_map.get(i, "") for i in range(max_col)])

        for r in raw_rows:
            if len(r) < max_col:
                r.extend([""] * (max_col - len(r)))

    if not raw_rows:
        return _table_to_dict([], [], f"{path}#{sheet_name}", warnings)
    return _table_to_dict(raw_rows[0], raw_rows[1:], f"{path}#{sheet_name}", warnings)


def load_excel(path: Path, sheet: str | int | None) -> dict[str, Any]:
    if path.suffix.lower() == ".xls":
        try:
            import xlrd  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "xlrd is required to read legacy .xls files. "
                "Install xlrd or convert the file to .xlsx/.csv."
            ) from exc
        wb = xlrd.open_workbook(str(path))
        warnings: list[str] = []
        if sheet is None:
            ws = wb.sheet_by_index(0)
            if wb.nsheets > 1:
                warnings.append(f"Multiple sheets present ({wb.sheet_names()}); read first sheet '{ws.name}'.")
        elif isinstance(sheet, int) or (isinstance(sheet, str) and sheet.isdigit()):
            ws = wb.sheet_by_index(int(sheet))
        else:
            ws = wb.sheet_by_name(sheet)
        raw_rows = [[_stringify(ws.cell_value(r, c)) for c in range(ws.ncols)] for r in range(ws.nrows)]
        if not raw_rows:
            return _table_to_dict([], [], f"{path}#{ws.name}", warnings)
        return _table_to_dict(raw_rows[0], raw_rows[1:], f"{path}#{ws.name}", warnings)

    try:
        import openpyxl  # noqa: F401
        return _load_xlsx_openpyxl(path, sheet)
    except ImportError:
        return _load_xlsx_stdlib(path, sheet)


# ---------------------------------------------------------------------------
# Word (.docx)
# ---------------------------------------------------------------------------

def _load_docx_stdlib(path: Path) -> tuple[list[str], list[list[list[str]]], list[str]]:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    warnings = ["Read .docx using built-in OOXML XML parser (python-docx not installed)."]
    with zipfile.ZipFile(path, "r") as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find("w:body", ns)
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []
    if body is None:
        return paragraphs, tables, warnings

    for child in body:
        tag = child.tag.split("}")[-1]
        if tag == "p":
            txt = "".join(t.text or "" for t in child.findall(".//w:t", ns))
            if txt != "":
                paragraphs.append(txt)
        elif tag == "tbl":
            tbl_rows: list[list[str]] = []
            for tr in child.findall("w:tr", ns):
                row: list[str] = []
                for tc in tr.findall("w:tc", ns):
                    cell_paras = ["".join(t.text or "" for t in p.findall(".//w:t", ns)) for p in tc.findall("w:p", ns)]
                    row.append("\n".join(cell_paras))
                tbl_rows.append(row)
            tables.append(tbl_rows)
    return paragraphs, tables, warnings


def load_docx(path: Path, mode: str = "auto", table_idx: int = 0) -> dict[str, Any]:
    warnings: list[str] = []
    try:
        import docx  # type: ignore
        doc = docx.Document(str(path))
        paragraphs = [p.text for p in doc.paragraphs if p.text != ""]
        tables = [[[cell.text for cell in row.cells] for row in tbl.rows] for tbl in doc.tables]
    except ImportError:
        paragraphs, tables, warnings = _load_docx_stdlib(path)

    if mode == "table" or (mode == "auto" and tables):
        if not tables:
            raise ValueError(f"No tables found in {path}")
        if len(tables) > 1:
            warnings.append(
                f"Document contains {len(tables)} tables; extracted table index {table_idx}. "
                "Pass --table to select another."
            )
        if table_idx < 0 or table_idx >= len(tables):
            raise IndexError(f"Table index {table_idx} out of range (0..{len(tables) - 1}) in {path}")
        tbl = tables[table_idx]
        if not tbl:
            return _table_to_dict([], [], f"{path}#table{table_idx}", warnings)
        return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings)

    units = [{"paragraph": i + 1, "text": p} for i, p in enumerate(paragraphs)]
    return _text_to_dict("\n".join(paragraphs), str(path), units, warnings)


# ---------------------------------------------------------------------------
# PowerPoint (.pptx)
# ---------------------------------------------------------------------------

def _load_pptx_stdlib(path: Path) -> tuple[list[dict[str, Any]], list[list[list[str]]], list[str]]:
    ns = {
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    }
    warnings = ["Read .pptx using built-in OOXML XML parser (python-pptx not installed)."]
    slides: list[dict[str, Any]] = []
    tables: list[list[list[str]]] = []

    with zipfile.ZipFile(path, "r") as zf:
        slide_files = sorted(
            [n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)],
            key=lambda s: int(re.search(r"slide(\d+)\.xml$", s).group(1)),  # type: ignore[union-attr]
        )
        for s_idx, sf in enumerate(slide_files, start=1):
            root = ET.fromstring(zf.read(sf))
            texts: list[str] = []
            for p_el in root.findall(".//a:p", ns):
                p_txt = "".join(t.text or "" for t in p_el.findall(".//a:t", ns))
                if p_txt != "":
                    texts.append(p_txt)
            for tbl_el in root.findall(".//a:tbl", ns):
                tbl_rows: list[list[str]] = []
                for tr in tbl_el.findall("a:tr", ns):
                    row: list[str] = []
                    for tc in tr.findall("a:tc", ns):
                        cell_lines = [
                            "".join(t.text or "" for t in p_el.findall(".//a:t", ns))
                            for p_el in tc.findall(".//a:p", ns)
                        ]
                        row.append("\n".join(cell_lines))
                    tbl_rows.append(row)
                tables.append(tbl_rows)
            slides.append({"slide": s_idx, "text": "\n".join(texts)})

    return slides, tables, warnings


def load_pptx(path: Path, mode: str = "auto", table_idx: int = 0) -> dict[str, Any]:
    warnings: list[str] = []
    try:
        from pptx import Presentation  # type: ignore
        prs = Presentation(str(path))
        slides: list[dict[str, Any]] = []
        tables: list[list[list[str]]] = []
        for s_idx, slide in enumerate(prs.slides, start=1):
            lines: list[str] = []
            for shape in slide.shapes:
                if shape.has_table:
                    tables.append([[cell.text for cell in row.cells] for row in shape.table.rows])
                elif shape.has_text_frame:
                    for p in shape.text_frame.paragraphs:
                        if p.text != "":
                            lines.append(p.text)
            slides.append({"slide": s_idx, "text": "\n".join(lines)})
    except ImportError:
        slides, tables, warnings = _load_pptx_stdlib(path)

    if mode == "table" or (mode == "auto" and tables):
        if not tables:
            raise ValueError(f"No tables found in {path}")
        if len(tables) > 1:
            warnings.append(
                f"Presentation contains {len(tables)} tables; extracted table index {table_idx}. "
                "Pass --table to select another."
            )
        if table_idx < 0 or table_idx >= len(tables):
            raise IndexError(f"Table index {table_idx} out of range (0..{len(tables) - 1}) in {path}")
        tbl = tables[table_idx]
        if not tbl:
            return _table_to_dict([], [], f"{path}#table{table_idx}", warnings)
        return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings)

    full_text = "\n\n".join(f"[Slide {s['slide']}]\n{s['text']}" for s in slides)
    return _text_to_dict(full_text, str(path), slides, warnings)


# ---------------------------------------------------------------------------
# OpenDocument (.odt / .ods / .odp) — zero-dependency stdlib XML
# ---------------------------------------------------------------------------

def _odf_text(elem: ET.Element) -> str:
    return "".join(elem.itertext())


def _odf_table_rows(tbl_el: ET.Element, table_ns: str, text_ns: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for tr in tbl_el.findall(f"{{{table_ns}}}table-row"):
        row: list[str] = []
        for cell in tr.findall(f"{{{table_ns}}}table-cell"):
            repeat = int(cell.attrib.get(f"{{{table_ns}}}number-columns-repeated", "1"))
            p_texts = [_odf_text(p) for p in cell.findall(f"{{{text_ns}}}p")]
            val = "\n".join(p_texts)
            # Guard against LibreOffice trailing 1024+ empty repeated cells
            if repeat > 100 and val == "":
                continue
            row.extend([val] * repeat)
        # Trim only synthetic trailing empty cells from ODS grid padding? No—keep actual rows intact
        while row and row[-1] == "" and len(row) > 1 and rows and len(row) > len(rows[0]):
            row.pop()
        if any(c != "" for c in row):
            rows.append(row)
    max_cols = max((len(r) for r in rows), default=0)
    for r in rows:
        if len(r) < max_cols:
            r.extend([""] * (max_cols - len(r)))
    return rows


def load_opendocument(path: Path, mode: str = "auto", sheet: str | int | None = None, table_idx: int = 0) -> dict[str, Any]:
    office_ns = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    table_ns = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    text_ns = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    draw_ns = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
    suffix = path.suffix.lower()
    warnings: list[str] = []

    with zipfile.ZipFile(path, "r") as zf:
        root = ET.fromstring(zf.read("content.xml"))

    if suffix == ".ods":
        sheets = root.findall(f".//{{{table_ns}}}table")
        if not sheets:
            return _table_to_dict([], [], str(path), warnings)
        sheet_names = [s.attrib.get(f"{{{table_ns}}}name", f"Sheet{i+1}") for i, s in enumerate(sheets)]
        if len(sheets) > 1 and sheet is None:
            warnings.append(f"Multiple sheets present ({sheet_names}); read first sheet '{sheet_names[0]}'. Pass --sheet to select another.")
        selected_idx = 0
        if sheet is not None:
            if isinstance(sheet, int) or (isinstance(sheet, str) and sheet.isdigit()):
                selected_idx = int(sheet)
            else:
                selected_idx = sheet_names.index(sheet)
        rows = _odf_table_rows(sheets[selected_idx], table_ns, text_ns)
        if not rows:
            return _table_to_dict([], [], f"{path}#{sheet_names[selected_idx]}", warnings)
        return _table_to_dict(rows[0], rows[1:], f"{path}#{sheet_names[selected_idx]}", warnings)

    if suffix == ".odt":
        tables = [_odf_table_rows(t, table_ns, text_ns) for t in root.findall(f".//{{{table_ns}}}table")]
        if mode == "table" or (mode == "auto" and tables):
            if not tables:
                raise ValueError(f"No tables found in {path}")
            if len(tables) > 1:
                warnings.append(f"Document contains {len(tables)} tables; extracted table index {table_idx}.")
            tbl = tables[table_idx]
            return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings) if tbl else _table_to_dict([], [], f"{path}#table{table_idx}", warnings)
        body = root.find(f"{{{office_ns}}}body/{{{office_ns}}}text")
        paras = [_odf_text(el) for el in (body if body is not None else []) if el.tag in (f"{{{text_ns}}}p", f"{{{text_ns}}}h")]
        paras = [p for p in paras if p != ""]
        return _text_to_dict("\n".join(paras), str(path), [{"paragraph": i + 1, "text": p} for i, p in enumerate(paras)], warnings)

    # .odp
    pages = root.findall(f".//{{{draw_ns}}}page")
    tables = [_odf_table_rows(t, table_ns, text_ns) for t in root.findall(f".//{{{table_ns}}}table")]
    if mode == "table" or (mode == "auto" and tables):
        if not tables:
            raise ValueError(f"No tables found in {path}")
        if len(tables) > 1:
            warnings.append(f"Presentation contains {len(tables)} tables; extracted table index {table_idx}.")
        tbl = tables[table_idx]
        return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings) if tbl else _table_to_dict([], [], f"{path}#table{table_idx}", warnings)
    slides = []
    for idx, pg in enumerate(pages, start=1):
        lines = [_odf_text(p) for p in pg.findall(f".//{{{text_ns}}}p") if _odf_text(p) != ""]
        slides.append({"slide": idx, "text": "\n".join(lines)})
    full_text = "\n\n".join(f"[Slide {s['slide']}]\n{s['text']}" for s in slides)
    return _text_to_dict(full_text, str(path), slides, warnings)


# ---------------------------------------------------------------------------
# PDF (.pdf)
# ---------------------------------------------------------------------------

def load_pdf(path: Path, mode: str = "auto", table_idx: int = 0) -> dict[str, Any]:
    warnings: list[str] = []
    tables: list[list[list[str]]] = []
    pages: list[dict[str, Any]] = []
    engine: str | None = None

    if engine is None:
        try:
            import pdfplumber  # type: ignore
            engine = "pdfplumber"
            with pdfplumber.open(str(path)) as pdf:
                for p_idx, page in enumerate(pdf.pages, start=1):
                    pages.append({"page": p_idx, "text": page.extract_text() or ""})
                    for tbl in page.extract_tables() or []:
                        cleaned = [["" if c is None else str(c) for c in row] for row in tbl]
                        if cleaned:
                            tables.append(cleaned)
        except ImportError:
            pass

    if engine is None:
        try:
            from pypdf import PdfReader  # type: ignore
            engine = "pypdf"
            reader = PdfReader(str(path))
            for p_idx, page in enumerate(reader.pages, start=1):
                pages.append({"page": p_idx, "text": page.extract_text() or ""})
        except ImportError:
            pass

    if engine is None:
        try:
            import fitz  # type: ignore
            engine = "pymupdf"
            doc = fitz.open(str(path))
            try:
                for p_idx, page in enumerate(doc, start=1):
                    pages.append({"page": p_idx, "text": page.get_text("text") or ""})
            finally:
                doc.close()
        except ImportError:
            pass

    if engine is None and shutil.which("pdftotext"):
        engine = "pdftotext"
        proc = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True)
        raw_pages = proc.stdout.split("\f")
        if raw_pages and raw_pages[-1] == "":
            raw_pages.pop()
        for p_idx, p_txt in enumerate(raw_pages, start=1):
            pages.append({"page": p_idx, "text": p_txt})

    if engine is None:
        raise RuntimeError(
            "No PDF extraction backend available. Install one of: "
            "pdfplumber (recommended for tables), pypdf, pymupdf, or poppler-utils (pdftotext)."
        )

    all_text = "\n".join(p["text"] for p in pages)
    if not all_text.strip():
        warnings.append(
            "SCANNED_OR_EMPTY_PDF: No extractable text layer found. "
            "Do NOT guess content; use OCR or ask the user for a text/image transcription."
        )

    if mode == "table" and not tables:
        try:
            import camelot  # type: ignore

            for flavor in ("lattice", "stream"):
                cam_tables = camelot.read_pdf(str(path), pages="all", flavor=flavor)
                if cam_tables and len(cam_tables) > 0:
                    for ct in cam_tables:
                        rows = [["" if c is None else str(c) for c in r] for r in ct.df.values.tolist()]
                        if rows:
                            tables.append(rows)
                    warnings.append(f"Extracted PDF tables using optional camelot backend (flavor={flavor}).")
                    break
        except ImportError:
            pass

    if mode == "table" or (mode == "auto" and tables):
        if not tables:
            raise ValueError(
                f"No tables extracted from {path} using backend '{engine}'. "
                "Try --mode text or install pdfplumber / camelot for PDF table extraction."
            )
        if len(tables) > 1:
            warnings.append(
                f"PDF contains {len(tables)} tables; extracted table index {table_idx}. "
                "Pass --table to select another."
            )
        if table_idx < 0 or table_idx >= len(tables):
            raise IndexError(f"Table index {table_idx} out of range (0..{len(tables) - 1}) in {path}")
        tbl = tables[table_idx]
        return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings)

    if mode == "text" and engine != "pdfplumber":
        warnings.append(f"Extracted PDF text using '{engine}' (for Arabic RTL tables, verify visual order).")
    return _text_to_dict(all_text, str(path), pages, warnings)


# ---------------------------------------------------------------------------
# HTML / XML / RTF / EML / TXT / MD / LOG
# ---------------------------------------------------------------------------

class _HTMLDocParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.text_parts: list[str] = []
        self.tables: list[list[list[str]]] = []
        self._in_table = 0
        self._cur_table: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cur_cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip_depth += 1
        elif t == "table":
            self._in_table += 1
            if self._in_table == 1:
                self._cur_table = []
        elif t == "tr" and self._in_table == 1:
            self._cur_row = []
        elif t in ("td", "th") and self._in_table == 1:
            self._cur_cell = []
        elif t in ("br", "p", "div", "li"):
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t in ("td", "th") and self._in_table == 1 and self._cur_cell is not None:
            self._cur_row.append("".join(self._cur_cell).strip())
            self._cur_cell = None
        elif t == "tr" and self._in_table == 1:
            if self._cur_row:
                self._cur_table.append(self._cur_row)
            self._cur_row = []
        elif t == "table" and self._in_table > 0:
            if self._in_table == 1 and self._cur_table:
                self.tables.append(self._cur_table)
            self._in_table -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        self.text_parts.append(data)
        if self._cur_cell is not None:
            self._cur_cell.append(data)


def load_html(path: Path, mode: str = "auto", table_idx: int = 0) -> dict[str, Any]:
    raw, warnings = _read_text_safe(path)
    parser = _HTMLDocParser()
    parser.feed(raw)
    if mode == "table" or (mode == "auto" and parser.tables):
        if not parser.tables:
            raise ValueError(f"No HTML tables found in {path}")
        if len(parser.tables) > 1:
            warnings.append(f"HTML contains {len(parser.tables)} tables; extracted table index {table_idx}.")
        tbl = parser.tables[table_idx]
        return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings)
    text = re.sub(r"\n{3,}", "\n\n", "".join(parser.text_parts)).strip()
    return _text_to_dict(text, str(path), warnings=warnings)


def load_xml(path: Path) -> dict[str, Any]:
    raw, warnings = _read_text_safe(path)
    root = ET.fromstring(raw)
    children = list(root)
    if children and all(len(list(c)) > 0 for c in children):
        # Uniform record elements -> table
        headers: list[str] = []
        seen: set[str] = set()
        records: list[dict[str, str]] = []
        for child in children:
            rec: dict[str, str] = {}
            for field in child:
                tag = field.tag.split("}")[-1]
                if tag not in seen:
                    headers.append(tag)
                    seen.add(tag)
                rec[tag] = field.text or ""
            records.append(rec)
        if headers:
            rows = [[rec.get(h, "") for h in headers] for rec in records]
            return _table_to_dict(headers, rows, str(path), warnings)
    return _text_to_dict(raw, str(path), warnings=warnings)


def load_rtf(path: Path) -> dict[str, Any]:
    raw, warnings = _read_text_safe(path)
    warnings.append("RTF extracted with basic control-word stripper; verify complex tables/Arabic encodings manually.")
    # Decode hex escapes \'hh and basic paragraph breaks
    text = raw.replace("\\par", "\n").replace("\\line", "\n").replace("\\tab", "\t")
    text = re.sub(r"\\'[0-9a-fA-F]{2}", lambda m: bytes.fromhex(m.group(0)[2:]).decode("cp1256", errors="replace"), text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = re.sub(r"[{}]", "", text)
    return _text_to_dict(text.strip(), str(path), warnings=warnings)


def load_eml(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    headers = {
        "From": str(msg.get("From", "")),
        "To": str(msg.get("To", "")),
        "Cc": str(msg.get("Cc", "")),
        "Date": str(msg.get("Date", "")),
        "Subject": str(msg.get("Subject", "")),
    }
    body_part = msg.get_body(preferencelist=("plain", "html"))
    body = body_part.get_content() if body_part is not None else ""
    attachments = [
        part.get_filename()
        for part in msg.iter_attachments()
        if part.get_filename()
    ]
    warnings: list[str] = []
    if attachments:
        warnings.append(f"Email has attachments (extract separately): {attachments}")
    full = "\n".join(f"{k}: {v}" for k, v in headers.items() if v) + "\n\n" + str(body)
    return _text_to_dict(full, str(path), [{"headers": headers, "attachments": attachments}], warnings)


def _extract_markdown_tables(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines) - 1:
        if "|" in lines[i] and re.match(r"^\s*\|?[\s:\-]+\|[\s:\-\|]+\s*$", lines[i + 1]):
            def split_row(line: str) -> list[str]:
                s = line.strip()
                if s.startswith("|"):
                    s = s[1:]
                if s.endswith("|"):
                    s = s[:-1]
                return [cell.strip() for cell in s.split("|")]
            tbl = [split_row(lines[i])]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                tbl.append(split_row(lines[i]))
                i += 1
            tables.append(tbl)
        else:
            i += 1
    return tables


def load_plain_text(path: Path, mode: str = "auto", table_idx: int = 0) -> dict[str, Any]:
    text, warnings = _read_text_safe(path)
    if path.suffix.lower() == ".md" and mode in ("auto", "table"):
        tables = _extract_markdown_tables(text)
        if tables and (mode == "table" or mode == "auto"):
            if len(tables) > 1:
                warnings.append(f"Markdown contains {len(tables)} tables; extracted table index {table_idx}.")
            tbl = tables[table_idx]
            return _table_to_dict(tbl[0], tbl[1:], f"{path}#table{table_idx}", warnings)
        if mode == "table" and not tables:
            raise ValueError(f"No Markdown tables found in {path}")
    return _text_to_dict(text, str(path), warnings=warnings)


# ---------------------------------------------------------------------------
# Images (.png / .jpg / .jpeg / .webp / .tif / .tiff / .bmp)
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}


def _preprocess_image_for_ocr(path: Path) -> Path | None:
    """Enhance image contrast/scale for OCR using Pillow; returns temp PNG path or None."""
    try:
        import tempfile
        from PIL import Image, ImageFilter, ImageOps  # type: ignore
    except ImportError:
        return None

    with Image.open(path) as img:
        gray = ImageOps.grayscale(img)
        if gray.width < 1400:
            scale = 2
            gray = gray.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)
        gray = ImageOps.autocontrast(gray)
        gray = gray.filter(ImageFilter.SHARPEN)
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp_path = Path(tmp.name)
        tmp.close()
        gray.save(tmp_path)
        return tmp_path


def load_image(
    path: Path,
    ocr_lang: str = "ara+eng",
    tesseract_extra_args: list[str] | None = None,
    preprocess: bool = True,
) -> dict[str, Any]:
    if not shutil.which("tesseract"):
        return _text_to_dict(
            "",
            str(path),
            warnings=[
                "OCR_REQUIRED: Image file requires OCR, but 'tesseract' is not installed. "
                "Do NOT guess content; install tesseract-ocr (with ara/eng language packs) or ask the user."
            ],
        )

    tmp_img: Path | None = None
    target_path = path
    try:
        if preprocess:
            try:
                tmp_img = _preprocess_image_for_ocr(path)
                if tmp_img is not None:
                    target_path = tmp_img
            except Exception:
                target_path = path

        cmd = ["tesseract", str(target_path), "stdout", "-l", ocr_lang]
        if tesseract_extra_args:
            cmd.extend(tesseract_extra_args)
        proc = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        if tmp_img is not None and tmp_img.exists():
            tmp_img.unlink(missing_ok=True)

    warnings: list[str] = []
    if proc.returncode != 0:
        warnings.append(f"OCR_ERROR: tesseract exited {proc.returncode}: {proc.stderr.strip()}")
    elif not proc.stdout.strip():
        warnings.append("OCR_EMPTY: tesseract extracted no text from this image. Do NOT guess content.")
    return _text_to_dict(proc.stdout, str(path), warnings=warnings)


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

SUPPORTED_EXTENSIONS = {
    ".csv", ".tsv", ".json", ".xml",
    ".xlsx", ".xlsm", ".xls",
    ".docx", ".pptx",
    ".odt", ".ods", ".odp",
    ".pdf",
    ".txt", ".md", ".log", ".rtf", ".html", ".htm", ".eml",
} | IMAGE_EXTENSIONS


def load_any(
    path: Path,
    *,
    sheet: str | int | None = None,
    table_idx: int = 0,
    mode: str = "auto",
    ocr_lang: str = "ara+eng",
    tesseract_extra_args: list[str] | None = None,
) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return load_delimited(path, ",")
    if suffix == ".tsv":
        return load_delimited(path, "\t")
    if suffix == ".json":
        return load_json_file(path)
    if suffix == ".xml":
        return load_xml(path)
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        return load_excel(path, sheet)
    if suffix == ".docx":
        return load_docx(path, mode=mode, table_idx=table_idx)
    if suffix == ".pptx":
        return load_pptx(path, mode=mode, table_idx=table_idx)
    if suffix in {".odt", ".ods", ".odp"}:
        return load_opendocument(path, mode=mode, sheet=sheet, table_idx=table_idx)
    if suffix == ".pdf":
        return load_pdf(path, mode=mode, table_idx=table_idx)
    if suffix in {".html", ".htm"}:
        return load_html(path, mode=mode, table_idx=table_idx)
    if suffix == ".rtf":
        return load_rtf(path)
    if suffix == ".eml":
        return load_eml(path)
    if suffix in {".txt", ".md", ".log"}:
        return load_plain_text(path, mode=mode, table_idx=table_idx)
    if suffix in IMAGE_EXTENSIONS:
        return load_image(path, ocr_lang=ocr_lang, tesseract_extra_args=tesseract_extra_args)
    try:
        from markitdown import MarkItDown  # type: ignore

        md = MarkItDown()
        converted = md.convert(str(path))
        return _text_to_dict(
            converted.text_content or "",
            str(path),
            warnings=[f"Extracted via optional markitdown backend for extension '{suffix}'."],
        )
    except ImportError:
        pass
    raise ValueError(
        f"Unsupported file extension '{suffix}' for {path}. "
        f"Supported: {sorted(SUPPORTED_EXTENSIONS)} (or install optional 'markitdown')."
    )


def render_output(data: dict[str, Any], out_format: str) -> str:
    if out_format == "json":
        return json.dumps(data, ensure_ascii=False, indent=2)

    if data["kind"] == "table" and out_format in {"csv", "tsv"}:
        delim = "," if out_format == "csv" else "\t"
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=delim, lineterminator="\n")
        if data["headers"]:
            writer.writerow(data["headers"])
        writer.writerows(data["rows"])
        return buf.getvalue()

    if data["kind"] == "text":
        return data["text"]

    lines = ["\t".join(data["headers"])] if data["headers"] else []
    lines.extend("\t".join(r) for r in data["rows"])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract data verbatim from all supported documents.")
    parser.add_argument("path", type=Path, help="Input file or directory")
    parser.add_argument("--sheet", default=None, help="Sheet name or 0-based index for Excel/ODS files.")
    parser.add_argument("--table", type=int, default=0, help="0-based table index for Word/PPTX/ODT/ODP/PDF/HTML/MD.")
    parser.add_argument("--mode", choices=["auto", "table", "text"], default="auto", help="Extraction mode.")
    parser.add_argument("--ocr-lang", default="ara+eng", help="Tesseract OCR languages (default: ara+eng).")
    parser.add_argument("--format", dest="out_format", choices=["json", "csv", "tsv", "text"], default="json")
    parser.add_argument("--output", type=Path, default=None, help="Optional single output file path.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Optional output directory for batch extraction.")
    args = parser.parse_args()

    if args.path.is_dir():
        files = sorted(
            p for p in args.path.rglob("*")
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        )
        if not files:
            print(f"No supported documents found in {args.path}", file=sys.stderr)
            return 1

        results: list[dict[str, Any]] = []
        for f in files:
            try:
                item = load_any(f, sheet=args.sheet, table_idx=args.table, mode=args.mode, ocr_lang=args.ocr_lang)
            except Exception as exc:
                item = {"kind": "error", "source": str(f), "error": str(exc), "warnings": []}
            results.append(item)
            if args.output_dir:
                args.output_dir.mkdir(parents=True, exist_ok=True)
                ext = "json" if item["kind"] == "error" else args.out_format
                out_file = args.output_dir / f"{f.stem}.{ext}"
                rendered = (
                    json.dumps(item, ensure_ascii=False, indent=2)
                    if item["kind"] == "error"
                    else render_output(item, args.out_format)
                )
                out_file.write_text(rendered, encoding="utf-8")

        if not args.output_dir:
            payload = json.dumps(results, ensure_ascii=False, indent=2)
            if args.output:
                args.output.write_text(payload, encoding="utf-8")
                print(f"Wrote {args.output} ({len(results)} documents)")
            else:
                print(payload)
        else:
            print(f"Extracted {len(results)} documents to {args.output_dir}")
        return 0

    data = load_any(args.path, sheet=args.sheet, table_idx=args.table, mode=args.mode, ocr_lang=args.ocr_lang)
    rendered = render_output(data, args.out_format)

    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {args.output} ({data['kind']})")
        for w in data.get("warnings", []):
            print(f"WARNING: {w}", file=sys.stderr)
    else:
        print(rendered, end="" if rendered.endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
