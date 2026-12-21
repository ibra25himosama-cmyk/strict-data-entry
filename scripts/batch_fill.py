#!/usr/bin/env python3
"""
Batch template filler: generate one filled document per row from CSV/TSV/JSON/Excel.

Supports templates:
  - Word (.docx) with {{key}} placeholders
  - Excel (.xlsx/.xlsm) with {{key}} placeholders (Text '@' format preserved)
  - Fillable AcroForm PDF (.pdf) with matching field names

Every output filename is cleaned using rename_arabic.py (natural Arabic spaces,
no '_' or '-', no invalid OS chars, collision-safe 'نسخة 2').
Writes a SHA-256 audit manifest alongside the outputs and optionally bundles a ZIP.

Usage:
    python3 batch_fill.py <data_file> <template_file> <output_dir>
        [--name-col COL] [--prefix TEXT] [--sheet S]
        [--zip OUT.zip] [--flatten] [--json-report]
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402
from fill_template import fill_docx, fill_xlsx  # noqa: E402
from rename_arabic import clean_filename, unique_target  # noqa: E402
from smart_fill_pdf import fill_pdf_form  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_batch_fill(
    data_file: Path,
    template_file: Path,
    output_dir: Path,
    *,
    name_col: str | None = None,
    prefix: str = "",
    sheet: str | int | None = None,
    flatten: bool = False,
    zip_path: Path | None = None,
) -> dict[str, Any]:
    table = load_any(data_file, sheet=sheet, mode="table")
    if table.get("kind") != "table":
        raise ValueError(f"Expected tabular data in {data_file}, got kind={table.get('kind')!r}")

    headers: list[str] = table["headers"]
    rows: list[list[str]] = table["rows"]
    tpl_suffix = template_file.suffix.lower()
    if tpl_suffix not in (".docx", ".xlsx", ".xlsm", ".pdf"):
        raise ValueError(f"Unsupported template format '{tpl_suffix}'. Use .docx, .xlsx, .xlsm, or .pdf.")

    output_dir.mkdir(parents=True, exist_ok=True)
    generated: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for idx, row in enumerate(rows, start=1):
        record = {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
        label = ""
        if name_col and name_col in record and record[name_col].strip():
            label = record[name_col].strip()
        elif headers and record.get(headers[0], "").strip():
            label = record[headers[0]].strip()
        else:
            label = f"سجل {idx}"

        raw_name = f"{prefix} {label}{tpl_suffix}".strip()
        safe_name = clean_filename(raw_name)
        dest_path = unique_target(output_dir, safe_name)

        try:
            if tpl_suffix == ".docx":
                res = fill_docx(template_file, record, dest_path)
                ok = True
                unfilled = res.get("unfilled_keys", [])
            elif tpl_suffix in (".xlsx", ".xlsm"):
                res = fill_xlsx(template_file, record, dest_path)
                ok = True
                unfilled = res.get("unfilled_keys", [])
            else:
                res = fill_pdf_form(template_file, record, dest_path, flatten=flatten)
                ok = bool(res.get("ok"))
                unfilled = res.get("unfilled_fields", [])

            entry = {
                "row": idx + 1,
                "output_file": dest_path.name,
                "ok": ok,
                "sha256": sha256_file(dest_path) if dest_path.exists() else "",
                "unfilled": unfilled,
            }
            generated.append(entry)
            if not ok:
                errors.append({"row": idx + 1, "file": dest_path.name, "detail": res})
        except Exception as exc:
            errors.append({"row": idx + 1, "error": str(exc)})

    manifest = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "data_file": str(data_file),
        "data_sha256": sha256_file(data_file),
        "template_file": str(template_file),
        "template_sha256": sha256_file(template_file),
        "output_dir": str(output_dir),
        "total_rows": len(rows),
        "generated_count": len(generated),
        "error_count": len(errors),
        "files": generated,
        "errors": errors,
    }
    manifest_path = output_dir / "audit manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if zip_path is not None:
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in generated:
                fp = output_dir / item["output_file"]
                if fp.exists():
                    zf.write(fp, fp.name)
            zf.write(manifest_path, manifest_path.name)
        manifest["zip_path"] = str(zip_path)

    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch-fill a Word/Excel/AcroForm PDF template per data row.")
    parser.add_argument("data_file", type=Path, help="Tabular data file (.csv, .tsv, .json, .xlsx).")
    parser.add_argument("template_file", type=Path, help="Template file (.docx, .xlsx, .xlsm, .pdf).")
    parser.add_argument("output_dir", type=Path, help="Directory for generated files.")
    parser.add_argument("--name-col", default=None, help="Column to use for clean Arabic output filenames.")
    parser.add_argument("--prefix", default="", help="Optional prefix for output filenames (e.g. 'شهادة راتب').")
    parser.add_argument("--sheet", default=None, help="Sheet name/index for Excel data sources.")
    parser.add_argument("--flatten", action="store_true", help="Mark AcroForm PDF fields read-only.")
    parser.add_argument("--zip", dest="zip_path", type=Path, default=None, help="Optional ZIP archive path.")
    parser.add_argument("--json-report", action="store_true", help="Print full JSON manifest.")
    args = parser.parse_args()

    res = run_batch_fill(
        args.data_file,
        args.template_file,
        args.output_dir,
        name_col=args.name_col,
        prefix=args.prefix,
        sheet=args.sheet,
        flatten=args.flatten,
        zip_path=args.zip_path,
    )
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"Batch fill complete: {res['generated_count']}/{res['total_rows']} generated "
            f"(errors={res['error_count']}) -> {res['output_dir']}"
        )
        if res.get("zip_path"):
            print(f"ZIP bundle: {res['zip_path']}")
    return 0 if res["error_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
