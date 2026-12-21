#!/usr/bin/env python3
"""
Deterministic verifier for strict-data-entry tasks across Office, PDF, and data files.

Supports comparing any pair of:
  .csv, .tsv, .json, .xlsx, .xlsm, .xls, .docx, .pptx, .pdf

Reuses extract_office_pdf.py so leading zeros, exact Arabic/Unicode characters,
punctuation, whitespace, row order, and schema order are checked verbatim.

Usage:
    python3 verify_data_entry.py <source> <target>
        [--source-sheet NAME_OR_IDX] [--target-sheet NAME_OR_IDX]
        [--source-table IDX] [--target-table IDX]
        [--mode auto|table|text]
        [--ignore-trailing-ws] [--json-report]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# Ensure sibling extractor module is importable regardless of cwd
sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402


def normalize(val: str, strip_trailing_ws: bool) -> str:
    return val.rstrip() if strip_trailing_ws else val


def verify_tables(
    src_data: dict[str, Any],
    tgt_data: dict[str, Any],
    strip_trailing_ws: bool = False,
    max_mismatches: int = 50,
) -> dict[str, Any]:
    src_headers: list[str] = src_data["headers"]
    src_rows: list[list[str]] = src_data["rows"]
    tgt_headers: list[str] = tgt_data["headers"]
    tgt_rows: list[list[str]] = tgt_data["rows"]

    flags: list[dict[str, Any]] = []

    schema_match = (
        [normalize(h, strip_trailing_ws) for h in src_headers]
        == [normalize(h, strip_trailing_ws) for h in tgt_headers]
    )
    if not schema_match:
        flags.append(
            {
                "type": "schema_mismatch",
                "source_headers": src_headers,
                "target_headers": tgt_headers,
            }
        )

    row_count_match = len(src_rows) == len(tgt_rows)
    if not row_count_match:
        flags.append(
            {
                "type": "row_count_mismatch",
                "source_rows": len(src_rows),
                "target_rows": len(tgt_rows),
            }
        )

    src_dupes = {
        idx: count
        for idx, count in Counter(tuple(r) for r in src_rows).items()
        if count > 1
    }
    tgt_dupes = {
        idx: count
        for idx, count in Counter(tuple(r) for r in tgt_rows).items()
        if count > 1
    }

    cell_mismatches = 0
    truncated = False
    common_rows = min(len(src_rows), len(tgt_rows))
    for r_idx in range(common_rows):
        s_row = src_rows[r_idx]
        t_row = tgt_rows[r_idx]
        max_cols = max(len(s_row), len(t_row))
        for c_idx in range(max_cols):
            s_val = s_row[c_idx] if c_idx < len(s_row) else "<MISSING_COL>"
            t_val = t_row[c_idx] if c_idx < len(t_row) else "<MISSING_COL>"
            if normalize(s_val, strip_trailing_ws) != normalize(t_val, strip_trailing_ws):
                cell_mismatches += 1
                if len(flags) < max_mismatches + 10:
                    col_name = (
                        src_headers[c_idx]
                        if c_idx < len(src_headers)
                        else (tgt_headers[c_idx] if c_idx < len(tgt_headers) else f"col_{c_idx + 1}")
                    )
                    flags.append(
                        {
                            "type": "cell_mismatch",
                            "row": r_idx + 2,  # 1-indexed including header row
                            "column": col_name,
                            "source": s_val,
                            "target": t_val,
                        }
                    )
                else:
                    truncated = True

    exact_match = schema_match and row_count_match and cell_mismatches == 0
    return {
        "mode": "table",
        "exact_match": exact_match,
        "source_rows": len(src_rows),
        "target_rows": len(tgt_rows),
        "source_columns": len(src_headers),
        "target_columns": len(tgt_headers),
        "schema_match": schema_match,
        "row_count_match": row_count_match,
        "cell_mismatches": cell_mismatches,
        "source_duplicate_row_groups": len(src_dupes),
        "target_duplicate_row_groups": len(tgt_dupes),
        "flags_truncated": truncated,
        "warnings": src_data.get("warnings", []) + tgt_data.get("warnings", []),
        "flags": flags,
    }


def verify_text(
    src_data: dict[str, Any],
    tgt_data: dict[str, Any],
    strip_trailing_ws: bool = False,
    max_mismatches: int = 50,
) -> dict[str, Any]:
    src_lines = src_data["text"].splitlines()
    tgt_lines = tgt_data["text"].splitlines()
    flags: list[dict[str, Any]] = []

    line_count_match = len(src_lines) == len(tgt_lines)
    if not line_count_match:
        flags.append(
            {
                "type": "line_count_mismatch",
                "source_lines": len(src_lines),
                "target_lines": len(tgt_lines),
            }
        )

    line_mismatches = 0
    truncated = False
    for idx in range(min(len(src_lines), len(tgt_lines))):
        s_line = normalize(src_lines[idx], strip_trailing_ws)
        t_line = normalize(tgt_lines[idx], strip_trailing_ws)
        if s_line != t_line:
            line_mismatches += 1
            if len(flags) < max_mismatches + 10:
                flags.append(
                    {
                        "type": "line_mismatch",
                        "line": idx + 1,
                        "source": src_lines[idx],
                        "target": tgt_lines[idx],
                    }
                )
            else:
                truncated = True

    exact_match = line_count_match and line_mismatches == 0
    return {
        "mode": "text",
        "exact_match": exact_match,
        "source_lines": len(src_lines),
        "target_lines": len(tgt_lines),
        "line_mismatches": line_mismatches,
        "flags_truncated": truncated,
        "warnings": src_data.get("warnings", []) + tgt_data.get("warnings", []),
        "flags": flags,
    }


def verify(
    source_path: Path,
    target_path: Path,
    *,
    source_sheet: str | int | None = None,
    target_sheet: str | int | None = None,
    source_table: int = 0,
    target_table: int = 0,
    mode: str = "auto",
    strip_trailing_ws: bool = False,
    max_mismatches: int = 50,
) -> dict[str, Any]:
    src_data = load_any(source_path, sheet=source_sheet, table_idx=source_table, mode=mode)
    tgt_data = load_any(target_path, sheet=target_sheet, table_idx=target_table, mode=mode)

    if src_data["kind"] == "table" and tgt_data["kind"] == "table":
        return verify_tables(src_data, tgt_data, strip_trailing_ws=strip_trailing_ws, max_mismatches=max_mismatches)
    if src_data["kind"] == "text" and tgt_data["kind"] == "text":
        return verify_text(src_data, tgt_data, strip_trailing_ws=strip_trailing_ws, max_mismatches=max_mismatches)
    raise ValueError(
        f"Kind mismatch: source extracted as '{src_data['kind']}', target extracted as '{tgt_data['kind']}'. "
        "Pass --mode table or --mode text explicitly."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify verbatim data entry accuracy across Office/PDF/data files.")
    parser.add_argument("source", type=Path, help="Source file path")
    parser.add_argument("target", type=Path, help="Target file path")
    parser.add_argument("--source-sheet", default=None, help="Sheet name or 0-based index for source Excel file.")
    parser.add_argument("--target-sheet", default=None, help="Sheet name or 0-based index for target Excel file.")
    parser.add_argument("--source-table", type=int, default=0, help="0-based table index for source Word/PPTX/PDF.")
    parser.add_argument("--target-table", type=int, default=0, help="0-based table index for target Word/PPTX/PDF.")
    parser.add_argument("--mode", choices=["auto", "table", "text"], default="auto", help="Comparison mode.")
    parser.add_argument(
        "--ignore-trailing-ws",
        action="store_true",
        help="Ignore trailing whitespace only (off by default for strict mode).",
    )
    parser.add_argument("--json-report", action="store_true", help="Print structured JSON report.")
    args = parser.parse_args()

    result = verify(
        args.source,
        args.target,
        source_sheet=args.source_sheet,
        target_sheet=args.target_sheet,
        source_table=args.source_table,
        target_table=args.target_table,
        mode=args.mode,
        strip_trailing_ws=args.ignore_trailing_ws,
    )

    if args.json_report:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "PASS (100% verbatim match)" if result["exact_match"] else "FAIL (discrepancies found)"
        print(f"Status: {status}")
        print(f"Mode: {result['mode']}")
        if result["mode"] == "table":
            print(f"Rows: source={result['source_rows']} target={result['target_rows']}")
            print(f"Columns: source={result['source_columns']} target={result['target_columns']}")
            print(f"Cell mismatches: {result['cell_mismatches']}")
            if result["source_duplicate_row_groups"] or result["target_duplicate_row_groups"]:
                print(
                    f"Duplicate row groups (kept): "
                    f"source={result['source_duplicate_row_groups']} "
                    f"target={result['target_duplicate_row_groups']}"
                )
        else:
            print(f"Lines: source={result['source_lines']} target={result['target_lines']}")
            print(f"Line mismatches: {result['line_mismatches']}")

        if result["warnings"]:
            print("\nWarnings:")
            for w in result["warnings"]:
                print(f"  - {w}")

        if result["flags"]:
            print("\nFlags:")
            for flag in result["flags"]:
                ft = flag["type"]
                if ft == "schema_mismatch":
                    print(f"  - SCHEMA: source={flag['source_headers']} | target={flag['target_headers']}")
                elif ft == "row_count_mismatch":
                    print(f"  - ROW_COUNT: source={flag['source_rows']} | target={flag['target_rows']}")
                elif ft == "cell_mismatch":
                    print(
                        f"  - Row {flag['row']}, Column '{flag['column']}': "
                        f"source={flag['source']!r} | target={flag['target']!r}"
                    )
                elif ft == "line_count_mismatch":
                    print(f"  - LINE_COUNT: source={flag['source_lines']} | target={flag['target_lines']}")
                elif ft == "line_mismatch":
                    print(
                        f"  - Line {flag['line']}: "
                        f"source={flag['source']!r} | target={flag['target']!r}"
                    )
            if result["flags_truncated"]:
                print("  ... (additional mismatches truncated)")

    return 0 if result["exact_match"] else 1


if __name__ == "__main__":
    sys.exit(main())
