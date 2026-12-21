"""Unified read-only pre-commit audit gate for data-entry-master v10.9.0.

Orchestrates schema compatibility, tabular QA profiling, duplicate & Arabic
orthography conflict detection, optional expiry auditing, and optional baseline
diffing across CSV, JSON, and XLSX files into a single deterministic
PASS / REVIEW / BLOCK decision with `review_required: True` and
`execution_authorized: False`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import portable_guard
import batch_diff_audit as bda
import duplicate_reconcile as dr
import entity_dedup_audit as eda
import expiry_audit as ea
import sanitize_export as se
import schema_contract_check as scc


def _sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _extract_headers(rows: Sequence[Dict[str, Any]]) -> List[str]:
    headers: List[str] = []
    seen = set()
    for r in rows:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                headers.append(str(k))
    return headers


def run_audit_gate(
    records_or_path: Sequence[Dict[str, Any]] | str | Path,
    *,
    key_field: str = "civil_id",
    name_field: str = "full_name",
    schema: Dict[str, Any] | str | Path | None = None,
    as_of: str | None = None,
    baseline: Sequence[Dict[str, Any]] | str | Path | None = None,
    sheet: str | None = None,
    warn_days: int = 90,
    critical_days: int = 30,
) -> Dict[str, Any]:
    """Run all applicable read-only audits and emit a deterministic PASS/REVIEW/BLOCK gate."""
    if isinstance(records_or_path, (str, Path)):
        portable_guard.reject_symlink_path(records_or_path)
    if isinstance(schema, (str, Path)):
        portable_guard.reject_symlink_path(schema)
    if isinstance(baseline, (str, Path)):
        portable_guard.reject_symlink_path(baseline)
    try:
        rows = se.load_tabular_records(records_or_path, sheet=sheet)
    except (zipfile.BadZipFile, OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {
            "schema": "data-entry-master/audit-gate/v1",
            "decision": "BLOCK",
            "score_pct": 0,
            "record_count": 0,
            "source_sha256": _sha256_obj({"error": str(exc)}),
            "blocker_count": 1,
            "warning_count": 0,
            "blockers": [
                {
                    "module": "input_loader",
                    "code": "input_load_error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            ],
            "warnings": [],
            "checks": {},
            "review_required": True,
            "execution_authorized": False,
        }
    headers = _extract_headers(rows)

    blockers: List[Dict[str, Any]] = []
    if not rows:
        blockers.append({"module": "input_loader", "code": "empty_dataset", "message": "Dataset contains 0 records."})
    warnings: List[Dict[str, Any]] = []
    checks: Dict[str, Any] = {}

    # 1. Optional schema compatibility check
    if schema is not None:
        if isinstance(schema, (str, Path)):
            schema_path = portable_guard.reject_symlink_path(schema)
            schema_obj = json.loads(schema_path.read_text(encoding="utf-8"))
        else:
            schema_obj = schema
        sc_res = scc.check_dataset_against_schema(schema_obj, headers)
        checks["schema"] = {
            "ok": sc_res["ok"],
            "required_coverage_pct": sc_res["required_coverage_pct"],
            "missing_required_fields": sc_res["missing_required_fields"],
            "unmapped_columns": sc_res["unmapped_columns"],
        }
        if not sc_res["contract_ok"]:
            blockers.append({"module": "schema", "code": "invalid_schema_contract", "details": sc_res["contract_issues"]})
        if sc_res["missing_required_fields"]:
            blockers.append({"module": "schema", "code": "missing_required_fields", "fields": sc_res["missing_required_fields"]})
        if sc_res["unmapped_columns"]:
            warnings.append({"module": "schema", "code": "unmapped_columns", "columns": sc_res["unmapped_columns"]})

    # 2. Tabular QA profile
    key_list = [key_field] if key_field in headers else None
    prof = eda.profile_tabular_dataset(rows, key_fields=key_list)
    checks["tabular_qa"] = {
        "ok": prof["ok"],
        "row_count": prof["row_count"],
        "column_count": prof["column_count"],
        "summary": prof["summary"],
        "kuwait_id_checks": prof["kuwait_id_checks"],
    }
    if prof["summary"]["formula_injection_cells"] > 0:
        blockers.append({
            "module": "tabular_qa",
            "code": "formula_injection_risk",
            "count": prof["summary"]["formula_injection_cells"],
        })
    for col, stats in prof["kuwait_id_checks"].items():
        if stats["invalid_count"] > 0:
            blockers.append({
                "module": "tabular_qa",
                "code": "invalid_kuwait_identifier",
                "column": col,
                "invalid_count": stats["invalid_count"],
            })
    if prof["summary"]["arabic_hygiene_cells"] > 0:
        warnings.append({
            "module": "tabular_qa",
            "code": "arabic_hygiene_issue",
            "count": prof["summary"]["arabic_hygiene_cells"],
        })

    # 3. Duplicate & Arabic orthography conflict detection
    dup = dr.detect_duplicates({"key_field": key_field, "name_field": name_field, "records": rows})
    checks["duplicates"] = {
        "status": dup["status"],
        "unique_keys": dup["unique_keys"],
        "exact_duplicate_count": len(dup["exact_duplicates"]),
        "normalized_duplicate_count": len(dup["normalized_duplicates"]),
        "conflicting_record_count": len(dup["conflicting_records"]),
        "missing_key_count": len(dup["missing_key_rows"]),
    }
    if dup["conflicting_records"]:
        blockers.append({
            "module": "duplicates",
            "code": "conflicting_names_same_key",
            "count": len(dup["conflicting_records"]),
        })
    if dup["exact_duplicates"]:
        warnings.append({
            "module": "duplicates",
            "code": "exact_duplicates",
            "count": len(dup["exact_duplicates"]),
        })
    if dup["normalized_duplicates"]:
        warnings.append({
            "module": "duplicates",
            "code": "normalized_orthography_duplicates",
            "count": len(dup["normalized_duplicates"]),
        })
    if dup["missing_key_rows"]:
        warnings.append({
            "module": "duplicates",
            "code": "missing_key_rows",
            "count": len(dup["missing_key_rows"]),
        })

    # 4. Optional expiry audit
    if as_of is not None:
        exp = ea.audit_expiries(
            rows,
            as_of=as_of,
            warn_days=warn_days,
            critical_days=critical_days,
            id_field=key_field,
            name_field=name_field,
        )
        checks["expiry"] = {
            "status": exp["status"],
            "as_of": exp["as_of"],
            "checked_fields": exp["checked_fields"],
            "summary": exp["summary"],
        }
        if exp["summary"]["expired_count"] > 0:
            blockers.append({
                "module": "expiry",
                "code": "expired_documents",
                "count": exp["summary"]["expired_count"],
            })
        if exp["summary"]["critical_count"] > 0:
            warnings.append({
                "module": "expiry",
                "code": "critical_expiries",
                "count": exp["summary"]["critical_count"],
            })
        if exp["summary"]["upcoming_count"] > 0:
            warnings.append({
                "module": "expiry",
                "code": "upcoming_expiries",
                "count": exp["summary"]["upcoming_count"],
            })
        if exp["summary"]["invalid_date_count"] > 0:
            warnings.append({
                "module": "expiry",
                "code": "invalid_dates",
                "count": exp["summary"]["invalid_date_count"],
            })

    # 5. Optional baseline diff
    if baseline is not None:
        base_rows = se.load_tabular_records(baseline, sheet=sheet)
        diff = bda.diff_batches(base_rows, rows, key_field=key_field)
        checks["batch_diff"] = {
            "status": diff["status"],
            "summary": diff["summary"],
        }
        if diff["summary"]["critical_change_count"] > 0:
            warnings.append({
                "module": "batch_diff",
                "code": "critical_field_changes",
                "count": diff["summary"]["critical_change_count"],
            })
        if diff["summary"]["removed_count"] > 0:
            warnings.append({
                "module": "batch_diff",
                "code": "removed_records",
                "count": diff["summary"]["removed_count"],
            })

    if blockers:
        decision = "BLOCK"
    elif warnings:
        decision = "REVIEW"
    else:
        decision = "PASS"

    total_records = len(rows)
    if total_records == 0 and any(b.get("code") == "empty_dataset" for b in blockers):
        penalty = 100.0
    else:
        penalty = 0.0
        denom = max(1, total_records)
        for b in blockers:
            affected = b.get("count", b.get("invalid_count"))
            if isinstance(affected, (int, float)):
                ratio = min(1.0, max(0.0, float(affected)) / denom)
                penalty += 10.0 + 30.0 * ratio
            else:
                penalty += 35.0
        for w in warnings:
            affected = w.get("count", w.get("invalid_count"))
            if isinstance(affected, (int, float)):
                ratio = min(1.0, max(0.0, float(affected)) / denom)
                penalty += 2.0 + 13.0 * ratio
            else:
                penalty += 5.0
    penalty = min(100.0, penalty)
    score_pct = max(0, min(100, round(100.0 - penalty)))
    if (blockers or warnings) and score_pct == 100:
        score_pct = 99

    return {
        "schema": "data-entry-master/audit-gate/v1",
        "decision": decision,
        "score_pct": score_pct,
        "record_count": len(rows),
        "source_sha256": _sha256_obj(rows),
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "blockers": blockers,
        "warnings": warnings,
        "checks": checks,
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Unified read-only pre-commit audit gate (CSV/JSON/XLSX).")
    ap.add_argument("input_path", help="Path to JSON array/object, CSV, or XLSX dataset.")
    ap.add_argument("--sheet", default=None, help="Optional sheet name for multi-sheet XLSX files.")
    ap.add_argument("--key-field", default="civil_id", help="Key column name (default: civil_id).")
    ap.add_argument("--name-field", default="full_name", help="Name column name (default: full_name).")
    ap.add_argument("--schema", default=None, help="Optional *.schema.json path for contract validation.")
    ap.add_argument("--as-of", default=None, help="Optional reference ISO date (YYYY-MM-DD) to run expiry audit.")
    ap.add_argument("--baseline", default=None, help="Optional baseline JSON/CSV/XLSX path to run batch diff.")
    ap.add_argument("--warn-days", type=int, default=90, help="Expiry warning window (default: 90).")
    ap.add_argument("--critical-days", type=int, default=30, help="Expiry critical window (default: 30).")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)

    try:
        res = run_audit_gate(
            args.input_path,
            key_field=args.key_field,
            name_field=args.name_field,
            schema=args.schema,
            as_of=args.as_of,
            baseline=args.baseline,
            sheet=args.sheet,
            warn_days=args.warn_days,
            critical_days=args.critical_days,
        )
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        err_payload = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "review_required": True,
            "execution_authorized": False,
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=None if args.compact else 2))
        return 1
    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    if any(b.get("code") == "input_load_error" for b in res.get("blockers", [])):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
