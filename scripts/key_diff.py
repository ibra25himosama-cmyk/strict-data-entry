#!/usr/bin/env python3
"""
Key-based tabular diff tool (inspired by simonw/csv-diff).

Compares any two supported tabular files (.csv, .tsv, .json, .xlsx, .ods, .docx, etc.)
by a specified key column — independent of row ordering!
Reports:
  - added rows (in target, not in source)
  - removed rows (in source, not in target)
  - changed cells (exact before/after values per key & column)
  - duplicate key warnings (never silently drops duplicate rows)

Usage:
    python3 key_diff.py <source> <target> --key <COL>
        [--source-sheet S] [--target-sheet T] [--json-report]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402


def _index_by_key(headers: list[str], rows: list[list[str]], key_col: str) -> tuple[dict[str, list[dict[str, str]]], list[str]]:
    if key_col not in headers:
        raise ValueError(f"Key column {key_col!r} not found. Available columns: {headers}")
    k_idx = headers.index(key_col)
    index: dict[str, list[dict[str, str]]] = {}
    dupes: list[str] = []
    for row in rows:
        rec = {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
        key_val = rec[key_col]
        if key_val in index:
            if key_val not in dupes:
                dupes.append(key_val)
        index.setdefault(key_val, []).append(rec)
    return index, dupes


def diff_by_key(
    src_path: Path,
    tgt_path: Path,
    key_col: str,
    *,
    source_sheet: str | int | None = None,
    target_sheet: str | int | None = None,
) -> dict[str, Any]:
    src = load_any(src_path, sheet=source_sheet, mode="table")
    tgt = load_any(tgt_path, sheet=target_sheet, mode="table")

    src_headers: list[str] = src["headers"]
    tgt_headers: list[str] = tgt["headers"]
    src_idx, src_dupes = _index_by_key(src_headers, src["rows"], key_col)
    tgt_idx, tgt_dupes = _index_by_key(tgt_headers, tgt["rows"], key_col)

    src_keys = set(src_idx.keys())
    tgt_keys = set(tgt_idx.keys())

    added_keys = sorted(tgt_keys - src_keys)
    removed_keys = sorted(src_keys - tgt_keys)
    common_keys = sorted(src_keys & tgt_keys)

    all_cols = list(dict.fromkeys(src_headers + tgt_headers))
    changed: list[dict[str, Any]] = []
    for k in common_keys:
        s_rec = src_idx[k][0]
        t_rec = tgt_idx[k][0]
        diffs: dict[str, dict[str, str]] = {}
        for col in all_cols:
            sv = s_rec.get(col, "<MISSING_COL>")
            tv = t_rec.get(col, "<MISSING_COL>")
            if sv != tv:
                diffs[col] = {"source": sv, "target": tv}
        if diffs:
            changed.append({"key": k, "changes": diffs})

    is_equal = (
        not added_keys
        and not removed_keys
        and not changed
        and not src_dupes
        and not tgt_dupes
    )
    return {
        "equal": is_equal,
        "key_column": key_col,
        "source_rows": len(src["rows"]),
        "target_rows": len(tgt["rows"]),
        "added_count": len(added_keys),
        "removed_count": len(removed_keys),
        "changed_count": len(changed),
        "source_duplicate_keys": src_dupes,
        "target_duplicate_keys": tgt_dupes,
        "added": [tgt_idx[k][0] for k in added_keys],
        "removed": [src_idx[k][0] for k in removed_keys],
        "changed": changed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Diff two tabular files by a primary key column.")
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--key", required=True, help="Key column name (e.g. id, document_number).")
    parser.add_argument("--source-sheet", default=None)
    parser.add_argument("--target-sheet", default=None)
    parser.add_argument("--json-report", action="store_true")
    args = parser.parse_args()

    res = diff_by_key(
        args.source,
        args.target,
        args.key,
        source_sheet=args.source_sheet,
        target_sheet=args.target_sheet,
    )
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS (no differences by key)" if res["equal"] else "DIFF (changes detected)"
        print(f"Status: {status} | Key: {res['key_column']}")
        print(
            f"Added: {res['added_count']} | Removed: {res['removed_count']} | "
            f"Changed: {res['changed_count']}"
        )
        if res["source_duplicate_keys"] or res["target_duplicate_keys"]:
            print(
                f"Duplicate keys (kept): source={res['source_duplicate_keys']} "
                f"target={res['target_duplicate_keys']}"
            )
        for ch in res["changed"]:
            print(f"  * Key {ch['key']!r}:")
            for col, d in ch["changes"].items():
                print(f"      {col}: {d['source']!r} -> {d['target']!r}")
        for row in res["added"]:
            print(f"  + Added key {row.get(res['key_column'])!r}")
        for row in res["removed"]:
            print(f"  - Removed key {row.get(res['key_column'])!r}")

    return 0 if res["equal"] else 1


if __name__ == "__main__":
    sys.exit(main())
