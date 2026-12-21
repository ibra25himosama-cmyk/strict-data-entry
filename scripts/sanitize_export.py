"""Non-destructive tabular sanitizer & safe CSV/RTL-XLSX exporter for data-entry-master v10.9.0.

Reads CSV, JSON, or XLSX without mutating the source file; strips invisible BiDi
controls, normalizes Arabic/Persian digits in identifier/date/amount columns,
neutralizes formula-injection cells, preserves Presentation Forms-B warnings
without blind autofix, and optionally writes a new CSV or RTL XLSX file with
readback verification.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
import sys as _pg_sys
_pg_root = str(Path(__file__).resolve().parents[1])
if _pg_root not in _pg_sys.path:
    _pg_sys.path.insert(0, _pg_root)
import portable_guard  # noqa: F401
from typing import Any, Dict, List, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from validate import DIGITS, inspect_arabic_hygiene, safe_cell, strip_bidi_controls

DEFAULT_DIGIT_FIELD_TOKENS: tuple[str, ...] = (
    "id",
    "iban",
    "phone",
    "mobile",
    "date",
    "expiry",
    "amount",
    "salary",
    "total",
    "price",
    "number",
    "no",
    "cr_",
    "unified",
)

_WS_RE = re.compile(r"\s+")


def _sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_tabular_records(
    source: Sequence[Dict[str, Any]] | str | Path,
    *,
    sheet: str | None = None,
) -> List[Dict[str, Any]]:
    """Read-only loader supporting Python lists, CSV, JSON, and XLSX (openpyxl)."""
    if not isinstance(source, (str, Path)):
        return [dict(r) for r in source]
    p = portable_guard.reject_symlink_path(source)
    suf = p.suffix.lower()
    if suf == ".csv":
        with p.open("r", encoding="utf-8-sig", newline="") as fh:
            return [dict(r) for r in csv.DictReader(fh)]
    if suf == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [dict(r) for r in data]
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return [dict(r) for r in data["records"]]
        raise ValueError(f"Expected JSON list or object with 'records': {p}")
    if suf == ".xlsx":
        portable_guard.archive_layout(p)
        from openpyxl import load_workbook

        wb = load_workbook(p, read_only=True, data_only=False, keep_links=False)
        try:
            if sheet is None:
                if len(wb.sheetnames) != 1:
                    raise ValueError(f"Workbook has multiple sheets ({wb.sheetnames}); pass --sheet explicitly.")
                ws = wb[wb.sheetnames[0]]
            else:
                ws = wb[sheet]
            it = ws.iter_rows(values_only=True)
            raw_headers = next(it, None)
            if not raw_headers:
                return []
            headers = [str(h).strip() if h is not None else "" for h in raw_headers]
            if any(not h for h in headers) or len(set(headers)) != len(headers):
                raise ValueError("Missing or duplicate headers in XLSX sheet")
            rows: List[Dict[str, Any]] = []
            for vals in it:
                row_dict: Dict[str, Any] = {}
                for h, v in zip(headers, vals):
                    if v is None:
                        row_dict[h] = ""
                    elif isinstance(v, (dt.datetime, dt.date)):
                        row_dict[h] = (
                            v.date().isoformat()
                            if isinstance(v, dt.datetime) and v.time() == dt.time(0)
                            else v.isoformat()
                        )
                    else:
                        row_dict[h] = str(v)
                rows.append(row_dict)
            return rows
        finally:
            wb.close()
    raise ValueError(f"Unsupported file format: {suf!r}. Supported: .csv, .json, .xlsx")


def _is_digit_field(col_name: str, explicit_fields: Sequence[str] | None) -> bool:
    if explicit_fields is not None:
        return col_name in explicit_fields
    low = col_name.lower()
    return any(tok in low for tok in DEFAULT_DIGIT_FIELD_TOKENS)


def sanitize_records(
    records: Sequence[Dict[str, Any]],
    *,
    digit_fields: Sequence[str] | None = None,
    escape_formulas: bool = True,
) -> Dict[str, Any]:
    """Deterministically sanitize tabular records without fabricating missing fields."""
    raw_rows = [dict(r) for r in records]
    sanitized: List[Dict[str, str]] = []
    headers: List[str] = []
    seen_h = set()
    for r in raw_rows:
        for k in r.keys():
            ks = str(k)
            if ks not in seen_h:
                seen_h.add(ks)
                headers.append(ks)

    stripped_bidi = 0
    normalized_digits = 0
    escaped_formulas = 0
    trimmed_cells = 0
    forms_b_warnings: List[Dict[str, Any]] = []

    for idx, r in enumerate(raw_rows):
        out_row: Dict[str, str] = {}
        for col in headers:
            orig = "" if r.get(col) is None else str(r.get(col))
            val = orig
            no_bidi = strip_bidi_controls(val)
            if no_bidi != val:
                stripped_bidi += 1
                val = no_bidi
            hyg = inspect_arabic_hygiene(val)
            if hyg["presentation_forms_b_count"] > 0:
                forms_b_warnings.append({
                    "row": idx,
                    "column": col,
                    "presentation_forms_b_count": hyg["presentation_forms_b_count"],
                    "unsafe_to_autofix": hyg["unsafe_to_autofix"],
                })
            collapsed = _WS_RE.sub(" ", val).strip()
            if collapsed != val:
                trimmed_cells += 1
                val = collapsed
            if val and _is_digit_field(col, digit_fields):
                translated = val.translate(DIGITS)
                if translated != val:
                    normalized_digits += 1
                    val = translated
            if escape_formulas and val:
                guarded = safe_cell(val)
                if guarded != val:
                    escaped_formulas += 1
                    val = guarded
            out_row[col] = val
        sanitized.append(out_row)

    return {
        "schema": "data-entry-master/sanitize-export/v1",
        "row_count": len(sanitized),
        "columns": headers,
        "summary": {
            "stripped_bidi_cells": stripped_bidi,
            "normalized_digit_cells": normalized_digits,
            "escaped_formula_cells": escaped_formulas,
            "trimmed_cells": trimmed_cells,
            "forms_b_warning_cells": len(forms_b_warnings),
        },
        "forms_b_warnings": forms_b_warnings,
        "source_sha256": _sha256_obj(raw_rows),
        "sanitized_sha256": _sha256_obj(sanitized),
        "records": sanitized,
        "review_required": True,
        "execution_authorized": False,
    }


def export_clean_table(
    source: Sequence[Dict[str, Any]] | str | Path,
    destination: str | Path,
    *,
    sheet: str | None = None,
    digit_fields: Sequence[str] | None = None,
    rtl: bool = True,
) -> Dict[str, Any]:
    """Sanitize and export to a NEW .csv or .xlsx file with strict readback verification."""
    raw_dest = portable_guard.reject_symlink_path(destination)
    if raw_dest.is_symlink() or any(p.is_symlink() for p in raw_dest.parents):
        raise ValueError(f"symlink path forbidden: {raw_dest}")
    dest = raw_dest.resolve()
    if dest.exists():
        raise FileExistsError(f"Refusing to overwrite existing file: {dest}")
    suf = dest.suffix.lower()
    if suf not in (".csv", ".xlsx"):
        raise ValueError(f"Unsupported export extension: {suf!r}. Use .csv or .xlsx")

    rows = load_tabular_records(source, sheet=sheet)
    res = sanitize_records(rows, digit_fields=digit_fields, escape_formulas=True)
    headers = res["columns"]
    clean_rows = res["records"]
    dest.parent.mkdir(parents=True, exist_ok=True)

    if suf == ".csv":
        safe_headers = [safe_cell(h) for h in headers]
        if len(set(safe_headers)) != len(safe_headers):
            raise ValueError("Duplicate headers after formula neutralization")
        safe_rows = [{safe_cell(h): r[h] for h in headers} for r in clean_rows]
        with dest.open("x", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=safe_headers)
            w.writeheader()
            w.writerows(safe_rows)
        with dest.open("r", encoding="utf-8-sig", newline="") as fh:
            readback = list(csv.DictReader(fh))
        if readback != safe_rows:
            dest.unlink(missing_ok=True)
            raise IOError("CSV readback verification failed")
    else:
        if not headers:
            raise ValueError("Cannot export empty dataset with no columns to XLSX")
        from openpyxl import Workbook, load_workbook
        from openpyxl.styles import Alignment, Font, PatternFill

        wb = Workbook()
        ws = wb.active
        ws.title = "Sanitized"
        if rtl:
            ws.sheet_view.rightToLeft = True
        ws.freeze_panes = "A2"
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill("solid", fgColor="17365D")
        align = Alignment(horizontal="right" if rtl else "left")

        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(1, col_idx, safe_cell(h))
            c.data_type = "s"
            c.font = header_font
            c.fill = header_fill
            c.alignment = align
            ws.column_dimensions[c.column_letter].width = 22

        for row_idx, rec in enumerate(clean_rows, start=2):
            for col_idx, h in enumerate(headers, start=1):
                c = ws.cell(row_idx, col_idx, rec[h])
                c.data_type = "s"
                c.number_format = "@"
                c.alignment = align

        if headers:
            ws.auto_filter.ref = ws.dimensions
        wb.save(dest)
        wb.close()

        chk = load_workbook(dest, read_only=True, data_only=False)
        try:
            ws_chk = chk["Sanitized"]
            actual = [tuple("" if v is None else str(v) for v in r) for r in ws_chk.iter_rows(values_only=True)]
            expected = [tuple(safe_cell(h) for h in headers)] + [tuple(r[h] for h in headers) for r in clean_rows]
            if actual != expected or any(cell.data_type == "f" for row in ws_chk.iter_rows() for cell in row):
                dest.unlink(missing_ok=True)
                raise IOError("XLSX readback verification failed")
        finally:
            chk.close()

    receipt = {k: v for k, v in res.items() if k != "records"}
    receipt["exported_path"] = str(dest)
    receipt["exported_format"] = suf.lstrip(".")
    receipt["exported_sha256"] = _sha256_file(dest)
    receipt["verified_readback"] = True
    return receipt


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Non-destructive tabular sanitizer & safe CSV/RTL-XLSX exporter.")
    ap.add_argument("input_path", help="Path to input .csv, .json, or .xlsx file.")
    ap.add_argument("--out", default=None, help="Optional NEW .csv or .xlsx output path (omit for dry-run).")
    ap.add_argument("--sheet", default=None, help="Optional sheet name when reading multi-sheet .xlsx.")
    ap.add_argument("--digit-fields", nargs="*", default=None, help="Optional explicit list of columns for digit normalization.")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)

    if args.out:
        out_obj = export_clean_table(args.input_path, args.out, sheet=args.sheet, digit_fields=args.digit_fields)
    else:
        rows = load_tabular_records(args.input_path, sheet=args.sheet)
        res = sanitize_records(rows, digit_fields=args.digit_fields)
        out_obj = {k: v for k, v in res.items() if k != "records"}
        out_obj["dry_run"] = True

    if args.compact:
        print(json.dumps(out_obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(out_obj, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
