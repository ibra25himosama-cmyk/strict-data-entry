#!/usr/bin/env python3
"""Batch directory OCR extractor for ocr-universal-core 8.13.0.

Processes all supported images/PDFs in a directory through optional `ocr_preflight`
and `ocr_core.extract()`, packaging them into `data-entry-master/batch-intake/v1`
with document-type summary counts, advisory duplicate detection (exact file SHA-256
and normalized text fingerprint), and optional JSON/CSV/Markdown/Excel/Word export.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List

import ocr_core
import ocr_preflight

SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".pdf"}


def _detect_duplicates(intakes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect exact file duplicates (file_sha256) and text near-duplicates (text_fingerprint)."""
    by_file_hash: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_text_fp: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for item in intakes:
        fhash = item.get("file_sha256")
        if fhash:
            by_file_hash[fhash].append(item)
        tfp = item.get("text_fingerprint")
        if tfp and (item.get("raw_text") or "").strip():
            by_text_fp[tfp].append(item)

    groups: List[Dict[str, Any]] = []
    seen_pairs = set()

    for fhash, items in by_file_hash.items():
        if len(items) > 1:
            files = [i.get("source_file", "") for i in items]
            groups.append({
                "match_type": "exact_file_sha256",
                "fingerprint": fhash,
                "count": len(items),
                "files": files,
                "review_required": True,
            })
            seen_pairs.add(tuple(sorted(files)))
            for i in items:
                warns = list(i.get("warnings") or [])
                msg = f"Duplicate file detected (exact_file_sha256:{fhash[:12]})"
                if msg not in warns:
                    warns.append(msg)
                    i["warnings"] = sorted(set(warns))

    for tfp, items in by_text_fp.items():
        if len(items) > 1:
            files = [i.get("source_file", "") for i in items]
            key = tuple(sorted(files))
            if key in seen_pairs:
                continue
            groups.append({
                "match_type": "normalized_text_fingerprint",
                "fingerprint": tfp,
                "count": len(items),
                "files": files,
                "review_required": True,
            })
            for i in items:
                warns = list(i.get("warnings") or [])
                msg = f"Duplicate text content detected (text_fingerprint:{tfp})"
                if msg not in warns:
                    warns.append(msg)
                    i["warnings"] = sorted(set(warns))

    return groups


def extract_directory_to_intake(
    input_dir: str | Path,
    *,
    source_label: str = "ocr",
    lang: str = "ara+eng",
    recursive: bool = False,
    preflight: bool = True,
    auto_orient: bool = False,
    deskew: bool = False,
    tables: bool = False,
    qr: bool = False,
    barcode: bool = False,
    file_glob: str | None = None,
    max_files: int | None = None,
    fail_fast: bool = False,
) -> Dict[str, Any]:
    """Extract all supported files in input_dir into a unified batch intake envelope."""
    root = Path(str(input_dir))
    if not root.is_dir():
        raise NotADirectoryError(f"Input directory not found: {root}")

    pattern = file_glob or "*"
    iterator = root.rglob(pattern) if recursive else root.glob(pattern)
    files = sorted(p for p in iterator if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)
    if max_files is not None:
        if max_files < 1:
            raise ValueError("max_files must be >= 1")
        files = files[:max_files]
    intakes: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    for fp in files:
        try:
            if preflight:
                pf = ocr_preflight.preflight_file(fp)
                if not pf["ok"]:
                    errors.append({
                        "file": str(fp),
                        "error": f"PreflightFailed: {', '.join(pf['issues'])}",
                    })
                    if fail_fast:
                        break
                    continue
            raw = ocr_core.extract(
                str(fp),
                lang=lang,
                auto_orient=auto_orient,
                deskew=deskew,
                tables=tables,
                qr=qr,
                barcode=barcode,
            )
            intake = ocr_core.to_data_entry_intake(raw, source_file=str(fp), source_label=source_label)
            intakes.append(intake)
        except Exception as exc:
            errors.append({"file": str(fp), "error": f"{type(exc).__name__}: {exc}"})
            if fail_fast:
                break

    duplicate_groups = _detect_duplicates(intakes)
    type_counts = dict(Counter(i.get("document_type_candidate", "general_document") for i in intakes))
    canonical = json.dumps({"files": [str(f) for f in files], "count": len(intakes)}, sort_keys=True).encode("utf-8")
    return {
        "schema": "data-entry-master/batch-intake/v1",
        "source_skill": "ocr-universal-core",
        "input_dir": str(root),
        "total_files": len(files),
        "succeeded": len(intakes),
        "failed": len(errors),
        "document_type_counts": type_counts,
        "expiry_alert_count": sum(
            1 for i in intakes
            if any(e.get("status") in ("expired", "expiring_soon") for e in (i.get("expiry_diagnostics") or []))
        ),
        "duplicate_groups": duplicate_groups,
        "intakes": intakes,
        "errors": errors,
        "batch_sha256": hashlib.sha256(canonical).hexdigest(),
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Batch directory OCR extractor (v8.13.0)")
    ap.add_argument("input_dir", help="Directory containing images or PDFs")
    ap.add_argument("--lang", default="ara+eng")
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--no-preflight", action="store_true")
    ap.add_argument("--auto-orient", action="store_true")
    ap.add_argument("--deskew", action="store_true")
    ap.add_argument("--tables", action="store_true")
    ap.add_argument("--qr", action="store_true")
    ap.add_argument("--barcode", action="store_true")
    ap.add_argument("--glob", dest="file_glob", default=None, help="Optional filename glob filter, e.g. '*.pdf'")
    ap.add_argument("--max-files", type=int, default=None, help="Optional cap on number of files to process")
    ap.add_argument("--fail-fast", action="store_true", help="Stop batch on first error")
    ap.add_argument("--export-json", help="Optional output JSON file path")
    ap.add_argument("--export-csv", help="Optional output CSV file path")
    ap.add_argument("--export-md", help="Optional output Markdown file path")
    ap.add_argument("--export-xlsx", help="Optional output Excel (.xlsx) file path")
    ap.add_argument("--export-docx", help="Optional output Word (.docx) file path")
    ap.add_argument("--export-html", help="Optional output RTL HTML audit report path")
    args = ap.parse_args(argv)

    try:
        res = extract_directory_to_intake(
            args.input_dir,
            lang=args.lang,
            recursive=args.recursive,
            preflight=not args.no_preflight,
            auto_orient=args.auto_orient,
            deskew=args.deskew,
            tables=args.tables,
            qr=args.qr,
            barcode=args.barcode,
            file_glob=args.file_glob,
            max_files=args.max_files,
            fail_fast=args.fail_fast,
        )
        exports = []
        if args.export_json or args.export_csv or args.export_md or args.export_xlsx or args.export_docx or args.export_html:
            import export_utils
            if args.export_json:
                exports.append(export_utils.export_to_json(res, args.export_json))
            if args.export_csv:
                exports.append(export_utils.export_to_csv(res, args.export_csv))
            if args.export_md:
                exports.append(export_utils.export_to_markdown(res, args.export_md))
            if args.export_xlsx:
                exports.append(export_utils.export_to_excel(res, args.export_xlsx))
            if args.export_docx:
                exports.append(export_utils.export_to_word(res, args.export_docx))
            if args.export_html:
                exports.append(export_utils.export_to_html(res, args.export_html))
            res["exports"] = exports
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
