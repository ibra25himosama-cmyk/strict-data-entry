#!/usr/bin/env python3
"""
Universal AcroForm PDF inspector & strict filler for any fillable PDF form.

Expands form filling beyond built-in templates so the skill can inspect, fill, and
verify ANY fillable PDF (Arabic or English) strictly without guessing.

Usage:
    python3 smart_fill_pdf.py inspect <form.pdf> [--json-report]
    python3 smart_fill_pdf.py fill <form.pdf> <data.json> <output.pdf> [--strict] [--flatten] [--json-report]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def inspect_pdf_fields(pdf_path: Path) -> dict[str, Any]:
    from pypdf import PdfReader  # type: ignore

    reader = PdfReader(str(pdf_path))
    raw_fields = reader.get_fields() or {}
    fields: list[dict[str, Any]] = []
    for name, meta in raw_fields.items():
        ft = str(meta.get("/FT", ""))
        val = meta.get("/V", "")
        opts = meta.get("/Opt", [])
        fields.append({
            "name": name,
            "type": ft,
            "value": "" if val is None else str(val),
            "options": [str(o) for o in opts] if isinstance(opts, list) else [],
        })
    return {
        "file": str(pdf_path),
        "pages": len(reader.pages),
        "field_count": len(fields),
        "is_fillable": len(fields) > 0,
        "fields": fields,
    }


def fill_pdf_form(
    template_path: Path,
    data: dict[str, str],
    output_path: Path,
    *,
    flatten: bool = False,
) -> dict[str, Any]:
    from pypdf import PdfReader, PdfWriter  # type: ignore

    reader = PdfReader(str(template_path))
    raw_fields = reader.get_fields() or {}
    if not raw_fields:
        return {
            "ok": False,
            "filled_count": 0,
            "unknown_keys": sorted(data.keys()),
            "unfilled_fields": [],
            "mismatches": [],
            "warning": "NON_FILLABLE_PDF: No AcroForm fields found. Use overlay/flat PDF filling (fill_engine.py) instead.",
        }

    writer = PdfWriter()
    writer.clone_document_from_reader(reader)

    known_names = set(raw_fields.keys())
    to_fill = {k: str(v) for k, v in data.items() if k in known_names}
    unknown_keys = sorted(k for k in data.keys() if k not in known_names)
    unfilled_fields = sorted(k for k in known_names if k not in data)

    for page in writer.pages:
        if to_fill:
            writer.update_page_form_field_values(page, to_fill, auto_regenerate=False)

    if flatten:
        for page in writer.pages:
            annots = page.get("/Annots")
            if annots:
                for annot_ref in annots:
                    annot = annot_ref.get_object()
                    if annot.get("/Subtype") == "/Widget":
                        # Set ReadOnly flag (bit 1)
                        flags = int(annot.get("/Ff", 0))
                        annot["/Ff"] = flags | 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as f:
        writer.write(f)

    # Strict post-fill read-back verification
    verify_reader = PdfReader(str(output_path))
    after_fields = verify_reader.get_fields() or {}
    mismatches: list[dict[str, str]] = []
    for k, expected in to_fill.items():
        actual_raw = (after_fields.get(k) or {}).get("/V", "")
        actual = "" if actual_raw is None else str(actual_raw)
        if actual != expected:
            mismatches.append({"field": k, "expected": expected, "actual": actual})

    return {
        "ok": len(mismatches) == 0,
        "output": str(output_path),
        "filled_count": len(to_fill),
        "unknown_keys": unknown_keys,
        "unfilled_fields": unfilled_fields,
        "mismatches": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect and fill any AcroForm fillable PDF.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="List all fillable fields in a PDF.")
    p_ins.add_argument("pdf", type=Path)
    p_ins.add_argument("--json-report", action="store_true")

    p_fill = sub.add_parser("fill", help="Fill an AcroForm PDF from a JSON object.")
    p_fill.add_argument("pdf", type=Path)
    p_fill.add_argument("data_json", type=Path)
    p_fill.add_argument("output", type=Path)
    p_fill.add_argument("--flatten", action="store_true", help="Mark filled fields read-only.")
    p_fill.add_argument("--strict", action="store_true", help="Exit 1 on unknown keys or mismatches.")
    p_fill.add_argument("--json-report", action="store_true")

    args = parser.parse_args()

    if args.command == "inspect":
        res = inspect_pdf_fields(args.pdf)
        if args.json_report:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"PDF: {res['file']} | Pages: {res['pages']} | Fillable: {res['is_fillable']} | Fields: {res['field_count']}")
            for f in res["fields"]:
                print(f"  - {f['name']} (type={f['type']}, value={f['value']!r})")
        return 0

    raw_data = json.loads(args.data_json.read_text(encoding="utf-8-sig"))
    if not isinstance(raw_data, dict):
        raise ValueError("data_json must be a JSON object.")
    data = {str(k): ("" if v is None else str(v)) for k, v in raw_data.items()}
    res = fill_pdf_form(args.pdf, data, args.output, flatten=args.flatten)

    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(f"Status: {status} | Filled: {res['filled_count']} -> {res.get('output', '')}")
        if res.get("warning"):
            print(f"WARNING: {res['warning']}")
        if res["unknown_keys"]:
            print(f"Unknown keys (ignored): {res['unknown_keys']}")
        if res["unfilled_fields"]:
            print(f"Unfilled PDF fields (left blank): {res['unfilled_fields']}")
        for m in res["mismatches"]:
            print(f"MISMATCH: {m['field']}: expected={m['expected']!r} actual={m['actual']!r}")

    if not res["ok"]:
        return 1
    if args.strict and res["unknown_keys"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
