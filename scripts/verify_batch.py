#!/usr/bin/env python3
"""
Batch-fill integrity & verbatim content verifier (verify-batch).

Verifies an output directory produced by batch_fill.py against its
'audit manifest.json' and the original tabular source file:
  - Checks SHA-256 hash of every generated file (catches missing or tampered files).
  - Extracts text/fields from each generated .docx, .xlsx/.xlsm, or AcroForm .pdf.
  - Confirms every non-empty value for that row appears verbatim in the output file.

Usage:
    python3 verify_batch.py <batch_output_dir> [--data-file SRC] [--sheet S] [--json-report]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_searchable_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from docx import Document  # type: ignore

        doc = Document(str(path))
        parts: list[str] = [p.text for p in doc.paragraphs]
        for tbl in doc.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    parts.append(cell.text)
        for section in doc.sections:
            for container in (section.header, section.footer):
                parts.extend(p.text for p in container.paragraphs)
        return "\n".join(parts)

    if suffix in (".xlsx", ".xlsm"):
        import openpyxl  # type: ignore

        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        try:
            parts = []
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    for val in row:
                        if val is not None:
                            parts.append(str(val))
            return "\n".join(parts)
        finally:
            wb.close()

    if suffix == ".pdf":
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        parts = []
        fields = reader.get_fields() or {}
        for meta in fields.values():
            v = meta.get("/V")
            if v is not None:
                parts.append(str(v))
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        return "\n".join(parts)

    return path.read_text(encoding="utf-8-sig", errors="replace")


def verify_batch(
    output_dir: Path,
    *,
    data_file: Path | None = None,
    sheet: str | int | None = None,
) -> dict[str, Any]:
    manifest_path = output_dir / "audit manifest.json"
    if not manifest_path.is_file():
        return {
            "ok": False,
            "checked_files": 0,
            "flags": [f"MANIFEST_MISSING: {manifest_path} not found."],
        }

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    src_path = data_file if data_file is not None else Path(manifest["data_file"])
    flags: list[str] = []

    if not src_path.is_file():
        flags.append(f"SOURCE_MISSING: {src_path} not found.")
        return {"ok": False, "checked_files": 0, "flags": flags}

    expected_data_sha = manifest.get("data_sha256", "")
    actual_data_sha = sha256_file(src_path)
    if expected_data_sha and actual_data_sha != expected_data_sha:
        flags.append(f"SOURCE_SHA256_MISMATCH: expected={expected_data_sha[:16]}... actual={actual_data_sha[:16]}...")

    table = load_any(src_path, sheet=sheet, mode="table")
    headers: list[str] = table["headers"]
    rows: list[list[str]] = table["rows"]

    checked = 0
    for item in manifest.get("files", []):
        row_num = int(item.get("row", 0))  # 1-indexed including header (first data row = 2)
        out_name = str(item.get("output_file", ""))
        out_path = output_dir / out_name
        checked += 1

        if not out_path.is_file():
            flags.append(f"FILE_MISSING: row={row_num} file={out_name!r}")
            continue

        expected_sha = str(item.get("sha256", ""))
        actual_sha = sha256_file(out_path)
        if expected_sha and actual_sha != expected_sha:
            flags.append(f"FILE_SHA256_MISMATCH: row={row_num} file={out_name!r}")

        row_idx = row_num - 2
        if 0 <= row_idx < len(rows):
            text = extract_searchable_text(out_path)
            row_vals = rows[row_idx]
            for c_idx, col in enumerate(headers):
                val = row_vals[c_idx] if c_idx < len(row_vals) else ""
                if val and val not in text:
                    flags.append(f"VALUE_NOT_FOUND: row={row_num} file={out_name!r} column={col!r} value={val!r}")

    return {
        "ok": len(flags) == 0,
        "output_dir": str(output_dir),
        "checked_files": checked,
        "flags_count": len(flags),
        "flags": flags,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify batch-fill outputs against manifest and source data.")
    parser.add_argument("output_dir", type=Path, help="Directory generated by batch_fill.py.")
    parser.add_argument("--data-file", type=Path, default=None, help="Optional override path to original source file.")
    parser.add_argument("--sheet", default=None, help="Sheet name/index for Excel data sources.")
    parser.add_argument("--json-report", action="store_true", help="Output structured JSON report.")
    args = parser.parse_args()

    res = verify_batch(args.output_dir, data_file=args.data_file, sheet=args.sheet)
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS (100% batch integrity & verbatim values verified)" if res["ok"] else "FAIL (discrepancies found)"
        print(f"Status: {status}")
        print(f"Checked files: {res['checked_files']} | Flags: {res.get('flags_count', len(res['flags']))}")
        for f in res["flags"]:
            print(f"  - {f}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
