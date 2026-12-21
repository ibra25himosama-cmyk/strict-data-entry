#!/usr/bin/env python3
"""
Strict JSON-schema & business-rule validator for tabular data files.

Works on any file supported by extract_office_pdf.py (.csv, .tsv, .json, .xlsx,
.xlsm, .xls, .ods, .docx, .pptx, .pdf, .html, .xml, .md).

Supported per-column rules in schema JSON:
  - required (bool): must be non-empty
  - exact_length (int) / min_length (int) / max_length (int)
  - pattern (str regex): fullmatch against raw string value
  - enum (list[str]): value must be in allowed list
  - date_format (str strptime): e.g. "%Y-%m-%d" or "%d/%m/%Y"
  - numeric_min / numeric_max (float): validate numeric range (if non-empty)
  - unique (bool): flag duplicate values (never drops rows)

Usage:
    python3 validate_schema.py <data_file> <schema_json> [--sheet NAME_OR_IDX] [--table IDX] [--json-report]
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402


def validate_table(data: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    if data.get("kind") != "table":
        raise ValueError(f"Expected tabular data, got kind={data.get('kind')!r}. Pass --mode table if needed.")

    headers: list[str] = data["headers"]
    rows: list[list[str]] = data["rows"]
    columns_spec: dict[str, dict[str, Any]] = schema.get("columns", {})
    strict_columns: bool = bool(schema.get("strict_columns", True))
    flags: list[dict[str, Any]] = []

    expected_cols = list(columns_spec.keys())
    missing_cols = [c for c in expected_cols if c not in headers]
    extra_cols = [c for c in headers if c not in columns_spec]

    for c in missing_cols:
        flags.append({"type": "missing_column", "column": c})
    if strict_columns:
        for c in extra_cols:
            flags.append({"type": "unexpected_column", "column": c})

    col_index = {h: i for i, h in enumerate(headers)}
    seen_unique: dict[str, dict[str, int]] = {
        c: {} for c, rules in columns_spec.items() if rules.get("unique")
    }

    for r_idx, row in enumerate(rows):
        excel_row = r_idx + 2  # 1-indexed including header
        for col, rules in columns_spec.items():
            if col not in col_index:
                continue
            c_idx = col_index[col]
            val = row[c_idx] if c_idx < len(row) else ""

            if rules.get("required") and val == "":
                flags.append({"type": "required_missing", "row": excel_row, "column": col, "value": val})
                continue

            if val == "":
                continue

            if "exact_length" in rules and len(val) != int(rules["exact_length"]):
                flags.append({
                    "type": "exact_length_failed",
                    "row": excel_row,
                    "column": col,
                    "value": val,
                    "expected": int(rules["exact_length"]),
                })
            if "min_length" in rules and len(val) < int(rules["min_length"]):
                flags.append({
                    "type": "min_length_failed",
                    "row": excel_row,
                    "column": col,
                    "value": val,
                    "expected_min": int(rules["min_length"]),
                })
            if "max_length" in rules and len(val) > int(rules["max_length"]):
                flags.append({
                    "type": "max_length_failed",
                    "row": excel_row,
                    "column": col,
                    "value": val,
                    "expected_max": int(rules["max_length"]),
                })
            if "pattern" in rules and not re.fullmatch(rules["pattern"], val):
                flags.append({
                    "type": "pattern_failed",
                    "row": excel_row,
                    "column": col,
                    "value": val,
                    "pattern": rules["pattern"],
                })
            if "enum" in rules and val not in rules["enum"]:
                flags.append({
                    "type": "enum_failed",
                    "row": excel_row,
                    "column": col,
                    "value": val,
                    "allowed": rules["enum"],
                })
            if "date_format" in rules:
                try:
                    datetime.datetime.strptime(val, rules["date_format"])
                except ValueError:
                    flags.append({
                        "type": "date_format_failed",
                        "row": excel_row,
                        "column": col,
                        "value": val,
                        "expected_format": rules["date_format"],
                    })
            if "numeric_min" in rules or "numeric_max" in rules:
                try:
                    num = float(val)
                    if "numeric_min" in rules and num < float(rules["numeric_min"]):
                        flags.append({
                            "type": "numeric_min_failed",
                            "row": excel_row,
                            "column": col,
                            "value": val,
                            "min": float(rules["numeric_min"]),
                        })
                    if "numeric_max" in rules and num > float(rules["numeric_max"]):
                        flags.append({
                            "type": "numeric_max_failed",
                            "row": excel_row,
                            "column": col,
                            "value": val,
                            "max": float(rules["numeric_max"]),
                        })
                except ValueError:
                    flags.append({"type": "not_numeric", "row": excel_row, "column": col, "value": val})
            if rules.get("unique"):
                prev = seen_unique[col].get(val)
                if prev is not None:
                    flags.append({
                        "type": "duplicate_value",
                        "row": excel_row,
                        "first_row": prev,
                        "column": col,
                        "value": val,
                    })
                else:
                    seen_unique[col][val] = excel_row

    return {
        "valid": len(flags) == 0,
        "row_count": len(rows),
        "column_count": len(headers),
        "violation_count": len(flags),
        "warnings": data.get("warnings", []),
        "flags": flags,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate tabular data against a JSON schema.")
    parser.add_argument("data_file", type=Path, help="Data file (.csv, .xlsx, .json, .docx, .pdf, etc.)")
    parser.add_argument("schema_file", type=Path, help="Schema JSON file path")
    parser.add_argument("--sheet", default=None, help="Sheet name or index for Excel/ODS files.")
    parser.add_argument("--table", type=int, default=0, help="0-based table index for Word/PPTX/PDF.")
    parser.add_argument("--json-report", action="store_true", help="Print JSON report.")
    args = parser.parse_args()

    data = load_any(args.data_file, sheet=args.sheet, table_idx=args.table, mode="table")
    schema = json.loads(args.schema_file.read_text(encoding="utf-8-sig"))
    result = validate_table(data, schema)

    if args.json_report:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "PASS (all schema rules satisfied)" if result["valid"] else "FAIL (schema violations found)"
        print(f"Status: {status}")
        print(f"Rows: {result['row_count']} | Columns: {result['column_count']} | Violations: {result['violation_count']}")
        for f in result["flags"]:
            loc = f"Row {f['row']}, " if "row" in f else ""
            print(f"  - [{f['type']}] {loc}Column '{f.get('column', '')}': value={f.get('value', '')!r}")

    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
