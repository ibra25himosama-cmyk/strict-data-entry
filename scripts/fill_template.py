#!/usr/bin/env python3
"""
Deterministic Word (.docx) and Excel (.xlsx) template filler for strict-data-entry.

Replaces exact {{key}} placeholders using values from a JSON dictionary.
  - Preserves existing Word/Excel styles, fonts, and RTL direction.
  - Forces Text ('@') format on replaced Excel cells to preserve leading zeros.
  - Never invents missing keys; reports every replaced and every remaining {{placeholder}}.

Usage:
    python3 fill_template.py <template.docx|template.xlsx> <data.json> <output> [--strict]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def _replace_text(text: str, data: dict[str, str]) -> tuple[str, int, list[str]]:
    replaced = 0
    missing: list[str] = []

    def sub(match: re.Match[str]) -> str:
        nonlocal replaced
        key = match.group(1)
        if key in data:
            replaced += 1
            return str(data[key])
        missing.append(key)
        return match.group(0)

    return PLACEHOLDER_RE.sub(sub, text), replaced, missing


def _fill_docx_paragraph(paragraph: Any, data: dict[str, str]) -> tuple[int, list[str]]:
    full = "".join(r.text for r in paragraph.runs) if paragraph.runs else paragraph.text
    if "{{" not in full:
        return 0, []
    new_text, count, missing = _replace_text(full, data)
    if count > 0:
        if paragraph.runs:
            # Keep first run formatting (font, size, bold, color, RTL) and clear trailing fragments
            paragraph.runs[0].text = new_text
            for r in paragraph.runs[1:]:
                r.text = ""
        else:
            paragraph.text = new_text
    return count, missing


def fill_docx(template_path: Path, data: dict[str, str], output_path: Path) -> dict[str, Any]:
    from docx import Document  # type: ignore

    doc = Document(str(template_path))
    total_replaced = 0
    missing_keys: list[str] = []

    for p in doc.paragraphs:
        c, m = _fill_docx_paragraph(p, data)
        total_replaced += c
        missing_keys.extend(m)

    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    c, m = _fill_docx_paragraph(p, data)
                    total_replaced += c
                    missing_keys.extend(m)

    for section in doc.sections:
        for container in (section.header, section.footer):
            for p in container.paragraphs:
                c, m = _fill_docx_paragraph(p, data)
                total_replaced += c
                missing_keys.extend(m)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return {
        "replaced_count": total_replaced,
        "unfilled_keys": sorted(set(missing_keys)),
        "output": str(output_path),
    }


def fill_xlsx(template_path: Path, data: dict[str, str], output_path: Path) -> dict[str, Any]:
    import openpyxl  # type: ignore

    wb = openpyxl.load_workbook(str(template_path))
    total_replaced = 0
    missing_keys: list[str] = []

    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and "{{" in cell.value:
                    new_val, c, m = _replace_text(cell.value, data)
                    missing_keys.extend(m)
                    if c > 0:
                        cell.value = new_val
                        cell.number_format = "@"
                        total_replaced += c

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return {
        "replaced_count": total_replaced,
        "unfilled_keys": sorted(set(missing_keys)),
        "output": str(output_path),
    }


def create_new_docx(data: dict[str, str], output_path: Path) -> dict[str, Any]:
    from docx import Document  # type: ignore

    doc = Document()
    tbl = doc.add_table(rows=1, cols=2)
    hdr = tbl.rows[0].cells
    hdr[0].text = "الحقل"
    hdr[1].text = "القيمة"
    for k, v in data.items():
        row_cells = tbl.add_row().cells
        row_cells[0].text = str(k)
        row_cells[1].text = str(v)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return {
        "created_new_file": True,
        "replaced_count": len(data),
        "unfilled_keys": [],
        "output": str(output_path),
    }


def create_new_xlsx(data: dict[str, str], output_path: Path) -> dict[str, Any]:
    import openpyxl  # type: ignore

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "البيانات"
    ws.views.sheetView[0].rightToLeft = True
    c1 = ws.cell(1, 1, "الحقل")
    c2 = ws.cell(1, 2, "القيمة")
    c1.number_format = "@"
    c2.number_format = "@"
    for idx, (k, v) in enumerate(data.items(), start=2):
        ck = ws.cell(idx, 1, str(k))
        cv = ws.cell(idx, 2, str(v))
        ck.number_format = "@"
        cv.number_format = "@"
    ws.freeze_panes = "A2"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return {
        "created_new_file": True,
        "replaced_count": len(data),
        "unfilled_keys": [],
        "output": str(output_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fill {{key}} placeholders in Word/Excel templates.")
    parser.add_argument("template", type=Path, help="Template file (.docx or .xlsx). If missing, a new file is created.")
    parser.add_argument("data_json", type=Path, help="JSON object mapping placeholder keys to exact string values.")
    parser.add_argument("output", type=Path, help="New output file path (never overwrites an existing template).")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any {{placeholder}} remains unfilled.")
    parser.add_argument("--json-report", action="store_true", help="Output JSON report.")
    args = parser.parse_args()

    # Never modify or overwrite an existing template in place
    if args.template.exists() and args.template.resolve() == args.output.resolve():
        msg = "TEMPLATE_OVERWRITE_BLOCKED: Refusing to modify the original template in place. Specify a new output file path."
        if args.json_report:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1

    raw_data = json.loads(args.data_json.read_text(encoding="utf-8-sig"))
    if not isinstance(raw_data, dict):
        raise ValueError("data_json must be a JSON object mapping keys to values.")
    data = {str(k): ("" if v is None else str(v)) for k, v in raw_data.items()}

    out_suffix = args.output.suffix.lower()
    tpl_suffix = args.template.suffix.lower()

    if not args.template.exists():
        # Form/template does not exist -> create a brand-new file strictly from provided data
        target_suffix = out_suffix or tpl_suffix
        if target_suffix == ".docx":
            res = create_new_docx(data, args.output)
        elif target_suffix in (".xlsx", ".xlsm"):
            res = create_new_xlsx(data, args.output)
        else:
            raise ValueError(
                f"Cannot create new file for extension '{target_suffix}'. Use .docx or .xlsx."
            )
    else:
        if tpl_suffix == ".docx":
            res = fill_docx(args.template, data, args.output)
        elif tpl_suffix in (".xlsx", ".xlsm"):
            res = fill_xlsx(args.template, data, args.output)
        else:
            raise ValueError(f"Unsupported template extension '{tpl_suffix}'. Use .docx or .xlsx.")
        res["created_new_file"] = False

    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        action = "Created new file" if res.get("created_new_file") else "Filled"
        print(f"{action} ({res['replaced_count']} field(s)) -> {res['output']}")
        if res["unfilled_keys"]:
            print(f"Unfilled keys (left untouched): {res['unfilled_keys']}")

    if args.strict and res["unfilled_keys"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
