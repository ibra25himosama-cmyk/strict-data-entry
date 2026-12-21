#!/usr/bin/env python3
"""
Batch passport/travel document MRZ extractor -> Excel (.xlsx) or CSV exporter.

Reads every supported document/image in a directory, parses & verifies its ICAO Doc 9303
MRZ (TD3, TD2, TD1), and writes a structured table with all identifier columns formatted
as Text ('@') so leading zeros are never stripped.

Usage:
    python3 batch_passports_to_excel.py <input_dir> <output.xlsx|output.csv>
        [--ocr-lang eng] [--current-year YYYY]
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import IMAGE_EXTENSIONS, SUPPORTED_EXTENSIONS, load_any  # noqa: E402
from parse_passport_mrz import parse_mrz_text  # noqa: E402

BASE_COLUMNS = [
    "source_file",
    "verification_status",
    "format",
    "document_type",
    "issuing_state",
    "surname",
    "given_names",
    "full_name",
    "document_number",
    "nationality",
    "date_of_birth",
    "sex",
    "expiry_date",
    "optional_data",
    "raw_mrz_line1",
    "raw_mrz_line2",
    "raw_mrz_line3",
    "flags",
    "warnings",
]


def process_file(
    path: Path,
    ocr_lang: str,
    current_year: int | None,
    *,
    arabize_name: bool = False,
    dict_path: Path | None = None,
) -> dict[str, str]:
    mrz_ocr_args = [
        "--psm", "6",
        "-c", "tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<",
    ]
    extracted = load_any(
        path,
        mode="text",
        ocr_lang=ocr_lang,
        tesseract_extra_args=mrz_ocr_args if path.suffix.lower() in IMAGE_EXTENSIONS else None,
    )
    res = parse_mrz_text(
        extracted.get("text", ""),
        current_year=current_year,
        source_warnings=extracted.get("warnings", []),
    )
    if not res["detected"] and path.suffix.lower() in IMAGE_EXTENSIONS:
        extracted_fb = load_any(path, mode="text", ocr_lang=ocr_lang)
        res_fb = parse_mrz_text(
            extracted_fb.get("text", ""),
            current_year=current_year,
            source_warnings=extracted_fb.get("warnings", []),
        )
        if res_fb["detected"]:
            res = res_fb

    fields: dict[str, Any] = res.get("fields", {})
    raw_lines: list[str] = res.get("raw_mrz", [])
    given = str(fields.get("given_names", ""))
    surname = str(fields.get("surname", ""))
    full_name = str(fields.get("full_name", "") or " ".join(p for p in (given, surname) if p))
    record: dict[str, str] = {
        "source_file": path.name,
        "verification_status": "PASS" if res["all_checks_valid"] else "FAIL",
        "format": str(res.get("format", "")),
        "document_type": str(fields.get("document_type", "")),
        "issuing_state": str(fields.get("issuing_state", "")),
        "surname": surname,
        "given_names": given,
        "full_name": full_name,
        "document_number": str(fields.get("document_number", "")),
        "nationality": str(fields.get("nationality", "")),
        "date_of_birth": "" if fields.get("date_of_birth") is None else str(fields.get("date_of_birth", "")),
        "sex": str(fields.get("sex", "")),
        "expiry_date": "" if fields.get("expiry_date") is None else str(fields.get("expiry_date", "")),
        "optional_data": str(fields.get("optional_data", "")),
        "raw_mrz_line1": raw_lines[0] if len(raw_lines) > 0 else "",
        "raw_mrz_line2": raw_lines[1] if len(raw_lines) > 1 else "",
        "raw_mrz_line3": raw_lines[2] if len(raw_lines) > 2 else "",
        "flags": " | ".join(res.get("flags", [])),
        "warnings": " | ".join(res.get("warnings", [])),
    }

    if arabize_name:
        full_latin = f"{record['given_names']} {record['surname']}".strip()
        if full_latin:
            from transliterate_ar import transliterate_name  # noqa: E402

            tr = transliterate_name(full_latin, dict_path=dict_path)
            record["arabic_name_suggested"] = tr["arabic_suggested"]
            record["arabic_review_required"] = "YES"
        else:
            record["arabic_name_suggested"] = ""
            record["arabic_review_required"] = ""

    return record


def write_xlsx(records: list[dict[str, str]], out_path: Path, columns: list[str]) -> None:
    import openpyxl  # type: ignore

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Passports"

    for c_idx, col in enumerate(columns, start=1):
        cell = ws.cell(1, c_idx, col)
        cell.number_format = "@"

    for r_idx, rec in enumerate(records, start=2):
        for c_idx, col in enumerate(columns, start=1):
            cell = ws.cell(r_idx, c_idx, rec.get(col, ""))
            # Force Text format on every cell so leading zeros and dates stay verbatim
            cell.number_format = "@"

    ws.freeze_panes = "A2"
    wb.save(out_path)


def write_csv(records: list[dict[str, str]], out_path: Path, columns: list[str]) -> None:
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(records)


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch export passport MRZ records to Excel/CSV.")
    parser.add_argument("input_dir", type=Path, help="Directory containing passport files/images.")
    parser.add_argument("output", type=Path, help="Output file path (.xlsx or .csv).")
    parser.add_argument("--ocr-lang", default="eng", help="OCR language for MRZ images (default: eng).")
    parser.add_argument("--current-year", type=int, default=None, help="Reference year for YY century pivot.")
    parser.add_argument(
        "--arabize-name",
        action="store_true",
        help="Append advisory arabic_name_suggested and arabic_review_required columns.",
    )
    parser.add_argument("--dict", dest="dict_path", type=Path, default=None, help="Optional extra Arabic names JSON dictionary.")
    args = parser.parse_args()

    files = sorted(
        p for p in args.input_dir.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        print(f"No supported passport files found in {args.input_dir}", file=sys.stderr)
        return 1

    columns = list(BASE_COLUMNS)
    if args.arabize_name:
        columns.extend(["arabic_name_suggested", "arabic_review_required"])

    records = [
        process_file(
            f,
            ocr_lang=args.ocr_lang,
            current_year=args.current_year,
            arabize_name=args.arabize_name,
            dict_path=args.dict_path,
        )
        for f in files
    ]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.suffix.lower() == ".xlsx":
        write_xlsx(records, args.output, columns)
    elif args.output.suffix.lower() == ".csv":
        write_csv(records, args.output, columns)
    else:
        raise ValueError(f"Unsupported output extension '{args.output.suffix}'. Use .xlsx or .csv.")

    passed = sum(1 for r in records if r["verification_status"] == "PASS")
    failed = len(records) - passed
    print(f"Exported {len(records)} passport record(s) to {args.output} (PASS={passed}, FAIL={failed})")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
