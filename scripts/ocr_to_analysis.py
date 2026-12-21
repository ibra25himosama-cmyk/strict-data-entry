#!/usr/bin/env python3
"""Bridge between OCR Universal Core outputs and the embedded Data Analysis & Cleaning Suite (v8.13.0).

Converts OCR extract(), to_data_entry_intake(), or batch_extract() payloads (or exported CSV/XLSX files)
into clean UTF-8 tabular datasets ready for DuckDB read-only SQL (scripts/analyze.py),
dataset profiling (scripts/profile.py), 7-phase cleaning (scripts/clean.py), and
multilingual quality report rendering (scripts/quality_report.py).

All extracted text and tabular values are treated as untrusted data. Leading zeros on
identifiers (Civil IDs, IBANs, PACI numbers, phones) and 3-decimal KWD precision are preserved.
Outputs always carry review_required=True and execution_authorized=False.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

import export_utils
import portable_guard

_ID_PROTECTED_SCHEMA: Dict[str, str] = {
    "source_file": "str",
    "document_type": "str",
    "field_type": "str",
    "field_value": "str",
    "currency": "str",
    "bank_hint": "str",
    "checksum_valid": "str",
    "review_required": "str",
}


def _load_ocr_json(path: Union[str, Path]) -> Dict[str, Any]:
    p = portable_guard.reject_symlink_path(path)
    if not p.is_file():
        raise FileNotFoundError(f"OCR JSON input not found: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("OCR JSON input must be a JSON object")
    return data


def _extract_flat_rows(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten single-doc extract(), intake, or batch intake dict into analysis-ready rows."""
    intakes = export_utils._normalize_to_intakes(data)
    rows: List[Dict[str, Any]] = []
    for intake in intakes:
        src = str(intake.get("source_file", ""))
        doc_type = str(intake.get("document_type_candidate") or "unknown")
        mean_conf = intake.get("mean_confidence")
        fields = intake.get("candidate_fields") or []
        if not fields and isinstance(intake.get("record"), dict):
            rec = intake["record"]
            for rk, rv in rec.items():
                if rv is None or str(rv).strip() == "":
                    continue
                item_dict: Dict[str, Any] = {"type": str(rk), "value": str(rv)}
                if "amount" in str(rk).lower() or "total" in str(rk).lower():
                    item_dict["numeric_value"] = str(rv)
                fields.append(item_dict)
        safe_mc = "" if mean_conf is None else export_utils._safe_spreadsheet_text(str(mean_conf))
        if not fields:
            rows.append({
                "source_file": export_utils._safe_spreadsheet_text(src),
                "document_type": export_utils._safe_spreadsheet_text(doc_type),
                "mean_confidence": safe_mc,
                "page": "",
                "field_type": "no_fields_detected",
                "field_value": "",
                "numeric_amount": "",
                "currency": "",
                "bank_hint": "",
                "checksum_valid": "",
                "review_required": "true",
            })
            continue
        for item in fields:
            if not isinstance(item, dict):
                continue
            ftype = str(item.get("type", ""))
            fval = str(item.get("value", ""))
            numeric_amount = ""
            if ftype == "amount_candidate":
                raw_num = str(item.get("numeric_value", "")).strip()
                if raw_num:
                    numeric_amount = export_utils._safe_spreadsheet_text(raw_num)
            chk = item.get("checksum_valid")
            rows.append({
                "source_file": export_utils._safe_spreadsheet_text(src),
                "document_type": export_utils._safe_spreadsheet_text(doc_type),
                "mean_confidence": safe_mc,
                "page": "" if item.get("page") is None else export_utils._safe_spreadsheet_text(str(item.get("page"))),
                "field_type": export_utils._safe_spreadsheet_text(ftype),
                "field_value": export_utils._safe_spreadsheet_text(fval),
                "numeric_amount": numeric_amount,
                "currency": export_utils._safe_spreadsheet_text(item.get("currency", "")),
                "bank_hint": export_utils._safe_spreadsheet_text(item.get("bank_hint", "")),
                "checksum_valid": "" if chk is None else str(bool(chk)).lower(),
                "review_required": "true",
            })
    return rows


def ocr_payload_to_tabular_csv(
    data: Dict[str, Any],
    out_csv: Union[str, Path],
    *,
    include_tables: bool = True,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Write OCR candidate fields (and optional extracted tables) to UTF-8 CSV(s) for DuckDB/pandas."""
    target = export_utils._prepare_output_path(out_csv, overwrite=overwrite)
    rows = _extract_flat_rows(data)
    fieldnames = [
        "source_file",
        "document_type",
        "mean_confidence",
        "page",
        "field_type",
        "field_value",
        "numeric_amount",
        "currency",
        "bank_hint",
        "checksum_valid",
        "review_required",
    ]
    with target.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    table_csvs: List[str] = []
    if include_tables:
        tables = export_utils._collect_tables(data)
        for idx, tbl in enumerate(tables, 1):
            tpath = target.with_name(f"{target.stem}_table_{idx}.csv")
            tpath = export_utils._prepare_output_path(tpath, overwrite=overwrite)
            with tpath.open("w", encoding="utf-8", newline="") as tfh:
                tw = csv.writer(tfh)
                for trow in tbl.get("rows") or []:
                    if isinstance(trow, (list, tuple)):
                        tw.writerow([export_utils._safe_spreadsheet_text(c) for c in trow])
            table_csvs.append(str(tpath))

    return {
        "fields_csv": str(target),
        "row_count": len(rows),
        "table_csvs": table_csvs,
        "review_required": True,
        "execution_authorized": False,
    }


def _resolve_tabular_path(data_or_path: Union[Dict[str, Any], str, Path], tmp_dir: Path) -> Path:
    if isinstance(data_or_path, dict):
        staged = tmp_dir / "ocr_fields.csv"
        ocr_payload_to_tabular_csv(data_or_path, staged, include_tables=False, overwrite=True)
        return staged
    p = Path(data_or_path)
    if not p.is_file():
        raise FileNotFoundError(f"Input file not found: {p}")
    if p.suffix.lower() == ".json":
        payload = _load_ocr_json(p)
        staged = tmp_dir / f"{p.stem}_fields.csv"
        ocr_payload_to_tabular_csv(payload, staged, include_tables=False, overwrite=True)
        return staged
    return p


def profile_ocr_export(data_or_path: Union[Dict[str, Any], str, Path]) -> Dict[str, Any]:
    """Run scripts/profile.py on an OCR payload dict, OCR JSON file, or exported CSV/XLSX."""
    from scripts.profile import _read, profile

    with tempfile.TemporaryDirectory() as td:
        target = _resolve_tabular_path(data_or_path, Path(td))
        df = _read(target)
        prof = profile(df)
    return {
        "profile": prof,
        "review_required": True,
        "execution_authorized": False,
    }


def clean_ocr_export(
    data_or_path: Union[Dict[str, Any], str, Path],
    *,
    schema_rules: Optional[Dict[str, str]] = None,
    semantic_rules: Optional[Dict[str, Any]] = None,
    missing_rules: Optional[Dict[str, Any]] = None,
    outlier_rules: Optional[Dict[str, Any]] = None,
    round_decimals: Optional[int] = None,
    output_dir: Optional[Union[str, Path]] = None,
    source_stem: str = "ocr_extracted",
    report_lang: str = "ar",
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Run DataPipelineCleaner (scripts/clean.py) + quality_report.py on OCR tabular output."""
    from scripts.clean import DataPipelineCleaner
    from scripts.quality_report import render

    effective_schema = dict(_ID_PROTECTED_SCHEMA)
    if schema_rules:
        effective_schema.update(schema_rules)

    cleaner = DataPipelineCleaner()
    with tempfile.TemporaryDirectory() as td:
        target = _resolve_tabular_path(data_or_path, Path(td))
        cleaned_df, audit = cleaner.execute(
            file_path=target,
            schema_rules=effective_schema,
            semantic_rules=semantic_rules,
            missing_rules=missing_rules,
            outlier_rules=outlier_rules,
            round_decimals=round_decimals,
        )
        saved_paths: Dict[str, str] = {}
        if output_dir is not None:
            bundle = cleaner.build_artifacts(cleaned_df, audit, source_stem=source_stem)
            saved_paths = cleaner.save_artifacts(
                bundle,
                output_dir=Path(output_dir),
                source_stem=source_stem,
                overwrite=overwrite,
            )
    report_md = render(audit, lang=report_lang)
    return {
        "rows": int(len(cleaned_df)),
        "columns": [str(c) for c in cleaned_df.columns],
        "audit": audit,
        "saved_artifacts": saved_paths,
        "quality_report_markdown": report_md,
        "review_required": True,
        "execution_authorized": False,
    }


def query_ocr_export(
    data_or_path: Union[Dict[str, Any], str, Path],
    sql: str,
    *,
    all_varchar: bool = True,
    output_file: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Run a read-only DuckDB SQL query (scripts/analyze.py) over OCR tabular output."""
    from scripts.analyze import action_query, open_analysis_cache

    with tempfile.TemporaryDirectory() as td:
        target = _resolve_tabular_path(data_or_path, Path(td))
        input_list = [str(target)]
        with open_analysis_cache(input_list, all_varchar=all_varchar) as (con, tmap):
            result_text = action_query(
                con,
                sql,
                tmap,
                output_file=str(output_file) if output_file else None,
                input_files=input_list,
            )
    return {
        "tables": tmap,
        "result": result_text,
        "output_file": str(output_file) if output_file else None,
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Bridge OCR Universal Core outputs into DuckDB SQL, profiling, and cleaning (v8.13.0)"
    )
    ap.add_argument("--input", required=True, help="Path to OCR JSON payload or exported CSV/XLSX file")
    ap.add_argument(
        "--action",
        required=True,
        choices=("export-csv", "profile", "clean", "query"),
        help="Bridge action to execute",
    )
    ap.add_argument("--out-csv", help="Output CSV path for --action export-csv")
    ap.add_argument("--output-dir", help="Output directory for --action clean")
    ap.add_argument("--output-file", help="Optional output file (.csv/.json/.md) for --action query")
    ap.add_argument("--sql", help="Read-only SQL query for --action query")
    ap.add_argument("--lang", default="ar", choices=("ar", "en", "zh"), help="Quality report language")
    ap.add_argument("--overwrite", action="store_true", help="Allow overwriting existing output files")
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON")
    args = ap.parse_args(argv)

    if args.action == "export-csv":
        if not args.out_csv:
            ap.error("--out-csv is required for --action export-csv")
        payload = _load_ocr_json(args.input)
        res = ocr_payload_to_tabular_csv(payload, args.out_csv, overwrite=args.overwrite)
    elif args.action == "profile":
        res = profile_ocr_export(args.input)
    elif args.action == "clean":
        res = clean_ocr_export(
            args.input,
            output_dir=args.output_dir,
            source_stem=Path(args.input).stem,
            report_lang=args.lang,
            overwrite=args.overwrite,
        )
    else:
        if not args.sql:
            ap.error("--sql is required for --action query")
        res = query_ocr_export(args.input, args.sql, output_file=args.output_file)

    print(json.dumps(res, ensure_ascii=False) if args.compact else json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
