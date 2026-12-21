#!/usr/bin/env python3
"""
Unified CLI entry point for the strict-data-entry skill toolkit.

Subcommands:
  extract          Extract data verbatim from any supported document/image/folder.
  verify           Compare source vs target verbatim (table or text mode).
  validate         Validate tabular data against a JSON schema.
  validate-id      Verify Kuwait Civil ID, IBAN (MOD-97), GCC phone, or email.
  passport         Parse & verify a single ICAO Doc 9303 passport/ID MRZ.
  passports-batch  Batch-export a folder of passports to Excel (.xlsx) or CSV.
  fill             Fill {{placeholder}} values in a .docx or .xlsx template.
  audit            Run verification and append a SHA-256 JSONL audit entry.

Usage:
    python3 strict_entry.py <subcommand> [args...]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent

COMMANDS = {
    "extract": "extract_office_pdf.py",
    "verify": "verify_data_entry.py",
    "validate": "validate_schema.py",
    "validate-id": "validate_ids.py",
    "passport": "parse_passport_mrz.py",
    "passports-batch": "batch_passports_to_excel.py",
    "fill": "fill_template.py",
    "audit": "audit_log.py",
}


def print_help() -> None:
    print("strict-data-entry unified CLI")
    print("Usage: python3 strict_entry.py <command> [args...]\n")
    print("Commands:")
    for cmd, script in COMMANDS.items():
        print(f"  {cmd:<16} -> scripts/{script}")


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print_help()
        return 0

    sub = sys.argv[1]
    script_name = COMMANDS.get(sub)
    if not script_name:
        print(f"Unknown command: {sub!r}\n", file=sys.stderr)
        print_help()
        return 2

    target = SCRIPTS_DIR / script_name
    proc = subprocess.run([sys.executable, str(target), *sys.argv[2:]])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
