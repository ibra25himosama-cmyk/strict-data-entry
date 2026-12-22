#!/usr/bin/env python3
"""
Advisory fuzzy duplicate detector for Arabic & English names/entities.

Uses RapidFuzz when installed, with a zero-dependency stdlib difflib fallback.
Applies temporary normalization ONLY for similarity scoring (Arabic hamza/taa
marbuta/yaa/diacritics + uppercase Latin) — NEVER modifies or deletes source data!

Usage:
    python3 fuzzy_dedup.py <data_file> --column <COL>
        [--threshold 85] [--sheet S] [--json-report]
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402

AR_DIACRITICS = re.compile(r"[\u064b-\u065f\u0670\u0640]")


def normalize_for_match(text: str) -> str:
    s = AR_DIACRITICS.sub("", text)
    s = re.sub(r"[أإآٱ]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[\s_\-]+", " ", s).strip().lower()
    return s


def similarity_score(a: str, b: str) -> float:
    try:
        from rapidfuzz import fuzz  # type: ignore

        return float(fuzz.token_sort_ratio(a, b))
    except ImportError:
        return round(difflib.SequenceMatcher(None, a, b).ratio() * 100.0, 2)


def find_fuzzy_duplicates(
    data_file: Path,
    column: str,
    *,
    threshold: float = 85.0,
    sheet: str | int | None = None,
) -> dict[str, Any]:
    table = load_any(data_file, sheet=sheet, mode="table")
    headers: list[str] = table["headers"]
    rows: list[list[str]] = table["rows"]
    if column not in headers:
        raise ValueError(f"Column {column!r} not found. Available columns: {headers}")
    c_idx = headers.index(column)

    values = [row[c_idx] if c_idx < len(row) else "" for row in rows]
    norms = [normalize_for_match(v) for v in values]

    pairs: list[dict[str, Any]] = []
    for i in range(len(values)):
        if not norms[i]:
            continue
        for j in range(i + 1, len(values)):
            if not norms[j]:
                continue
            score = similarity_score(norms[i], norms[j])
            if score >= threshold:
                pairs.append({
                    "row_a": i + 2,  # 1-indexed including header
                    "row_b": j + 2,
                    "value_a": values[i],
                    "value_b": values[j],
                    "similarity": round(score, 2),
                    "exact_match": values[i] == values[j],
                    "review_required": True,
                })

    pairs.sort(key=lambda p: -p["similarity"])
    return {
        "file": str(data_file),
        "column": column,
        "threshold": threshold,
        "row_count": len(rows),
        "suspected_pair_count": len(pairs),
        "review_required": len(pairs) > 0,
        "pairs": pairs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Find probable duplicate names/entities without deleting rows.")
    parser.add_argument("data_file", type=Path)
    parser.add_argument("--column", required=True, help="Column name to check for fuzzy duplicates.")
    parser.add_argument("--threshold", type=float, default=85.0, help="Similarity threshold 0..100 (default: 85).")
    parser.add_argument("--sheet", default=None)
    parser.add_argument("--json-report", action="store_true")
    args = parser.parse_args()

    res = find_fuzzy_duplicates(args.data_file, args.column, threshold=args.threshold, sheet=args.sheet)
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "CLEAN (no suspected duplicates)" if res["suspected_pair_count"] == 0 else f"REVIEW ({res['suspected_pair_count']} suspected pair(s))"
        print(f"Status: {status} | Column: {res['column']} | Threshold: {res['threshold']}")
        for p in res["pairs"]:
            tag = "EXACT" if p["exact_match"] else f"{p['similarity']}%"
            print(f"  - [{tag}] Row {p['row_a']} ({p['value_a']!r}) <-> Row {p['row_b']} ({p['value_b']!r})")
    return 0 if res["suspected_pair_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
