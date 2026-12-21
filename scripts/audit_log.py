#!/usr/bin/env python3
"""
Audit trail generator for strict-data-entry operations.

Computes SHA-256 checksums of source and target files, runs verbatim verification
via verify_data_entry.py, and writes/appends a timestamped JSON audit record.

Usage:
    python3 audit_log.py <source> <target> --log-file audit.jsonl
        [--source-sheet S] [--target-sheet T] [--mode auto|table|text]
        [--operator NAME] [--note TEXT]
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_data_entry import verify  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate SHA-256 verified audit log for data entry.")
    parser.add_argument("source", type=Path, help="Source file path")
    parser.add_argument("target", type=Path, help="Target file path")
    parser.add_argument("--log-file", type=Path, default=Path("audit_trail.jsonl"), help="Output JSONL log file")
    parser.add_argument("--source-sheet", default=None)
    parser.add_argument("--target-sheet", default=None)
    parser.add_argument("--source-table", type=int, default=0)
    parser.add_argument("--target-table", type=int, default=0)
    parser.add_argument("--mode", choices=["auto", "table", "text"], default="auto")
    parser.add_argument("--operator", default="agent")
    parser.add_argument("--note", default="")
    args = parser.parse_args()

    result = verify(
        args.source,
        args.target,
        source_sheet=args.source_sheet,
        target_sheet=args.target_sheet,
        source_table=args.source_table,
        target_table=args.target_table,
        mode=args.mode,
    )

    entry: dict[str, Any] = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "operator": args.operator,
        "note": args.note,
        "source": {
            "path": str(args.source),
            "size_bytes": args.source.stat().st_size,
            "sha256": sha256_file(args.source),
        },
        "target": {
            "path": str(args.target),
            "size_bytes": args.target.stat().st_size,
            "sha256": sha256_file(args.target),
        },
        "verification": result,
    }

    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    with args.log_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    status = "PASS" if result["exact_match"] else "FAIL"
    print(f"Audit entry recorded ({status}) -> {args.log_file}")
    print(f"  source sha256: {entry['source']['sha256'][:16]}...")
    print(f"  target sha256: {entry['target']['sha256'][:16]}...")
    return 0 if result["exact_match"] else 1


if __name__ == "__main__":
    sys.exit(main())
