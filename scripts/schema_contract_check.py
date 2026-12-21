"""Read-only schema & dataset contract checker for data-entry-master v10.9.0.

Validates schema JSON contracts (fields, unique_key, date_order, alias collisions)
and optionally checks CSV/JSON dataset header/alias compatibility against any schema
without mutating files or executing formulas.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_SKILL_ROOT = str(Path(__file__).resolve().parent.parent)
if _SKILL_ROOT not in sys.path:
    sys.path.insert(0, _SKILL_ROOT)
import portable_guard


def _norm_header(value: str) -> str:
    return " ".join(str(value or "").strip().lower().replace("_", " ").split())


def validate_schema_contract(schema: Dict[str, Any]) -> Dict[str, Any]:
    issues: List[str] = []
    warnings: List[str] = []
    fields = schema.get("fields")
    if not isinstance(fields, dict) or not fields:
        return {
            "schema": "data-entry-master/schema-contract/v1",
            "ok": False,
            "issues": ["missing_or_empty_fields"],
            "warnings": [],
            "field_count": 0,
            "required_fields": [],
            "alias_map": {},
            "review_required": True,
            "execution_authorized": False,
        }

    alias_to_field: Dict[str, str] = {}
    alias_collisions: List[Dict[str, Any]] = []
    required_fields: List[str] = []

    for fname, spec in fields.items():
        if not isinstance(spec, dict):
            issues.append(f"invalid_field_spec:{fname}")
            continue
        if spec.get("required"):
            required_fields.append(fname)
        if "pattern" in spec and spec["pattern"] is not None:
            pat = spec["pattern"]
            if not isinstance(pat, str):
                issues.append(f"invalid_pattern_type:{fname}")
            else:
                try:
                    re.compile(pat)
                except re.error:
                    issues.append(f"invalid_pattern_regex:{fname}")
        candidates = [fname] + list(spec.get("aliases") or [])
        for raw_alias in candidates:
            norm = _norm_header(raw_alias)
            if not norm:
                warnings.append(f"empty_alias_in:{fname}")
                continue
            prev = alias_to_field.get(norm)
            if prev and prev != fname:
                alias_collisions.append({"alias": raw_alias, "fields": [prev, fname]})
            else:
                alias_to_field[norm] = fname

    if alias_collisions:
        issues.append(f"alias_collisions:{len(alias_collisions)}")

    unique_key = schema.get("unique_key") or []
    if not isinstance(unique_key, list):
        issues.append("invalid_unique_key_type")
    else:
        for uk in unique_key:
            if uk not in fields:
                issues.append(f"unique_key_missing_from_fields:{uk}")

    date_order = schema.get("date_order") or []
    if not isinstance(date_order, list):
        issues.append("invalid_date_order_type")
    else:
        for pair in date_order:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                issues.append(f"invalid_date_order_pair:{pair}")
            else:
                for df in pair:
                    if df not in fields:
                        issues.append(f"date_order_field_missing:{df}")

    return {
        "schema": "data-entry-master/schema-contract/v1",
        "ok": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "field_count": len(fields),
        "required_fields": required_fields,
        "alias_collisions": alias_collisions,
        "alias_map": alias_to_field,
        "review_required": True,
        "execution_authorized": False,
    }


def _load_headers(data_path: Path) -> List[str]:
    data_path = portable_guard.reject_symlink_path(data_path)
    if data_path.suffix.lower() == ".csv":
        with data_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, [])
            return [str(h) for h in header]
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        keys: List[str] = []
        seen = set()
        for row in payload:
            if isinstance(row, dict):
                for k in row.keys():
                    if k not in seen:
                        seen.add(k)
                        keys.append(str(k))
        return keys
    if isinstance(payload, dict):
        if isinstance(payload.get("record"), dict):
            return [str(k) for k in payload["record"].keys()]
        if isinstance(payload.get("rows"), list) and payload["rows"] and isinstance(payload["rows"][0], dict):
            return [str(k) for k in payload["rows"][0].keys()]
        return [str(k) for k in payload.keys()]
    return []


def check_dataset_against_schema(
    schema: Dict[str, Any],
    headers: Sequence[str],
) -> Dict[str, Any]:
    contract = validate_schema_contract(schema)
    alias_map = contract.get("alias_map", {})
    matched_fields: Dict[str, str] = {}
    unmapped_columns: List[str] = []

    for h in headers:
        norm = _norm_header(h)
        target = alias_map.get(norm)
        if target:
            matched_fields[h] = target
        else:
            unmapped_columns.append(h)

    mapped_targets = set(matched_fields.values())
    required = contract.get("required_fields", [])
    missing_required = [rf for rf in required if rf not in mapped_targets]

    req_score = 100.0 if not required else round(100.0 * (len(required) - len(missing_required)) / len(required), 1)
    ok = contract["ok"] and len(missing_required) == 0

    return {
        "schema": "data-entry-master/schema-compatibility/v1",
        "ok": ok,
        "contract_ok": contract["ok"],
        "contract_issues": contract["issues"],
        "matched_fields": matched_fields,
        "missing_required_fields": missing_required,
        "unmapped_columns": unmapped_columns,
        "required_coverage_pct": req_score,
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only schema & dataset contract checker (v10.9.0)")
    parser.add_argument("schema_path", help="Path to *.schema.json")
    parser.add_argument("--data", help="Optional CSV or JSON dataset path to check header compatibility")
    parser.add_argument("--compact", action="store_true", help="Emit compact single-line JSON")
    args = parser.parse_args(argv)

    schema_obj = json.loads(portable_guard.reject_symlink_path(args.schema_path).read_text(encoding="utf-8"))
    if args.data:
        headers = _load_headers(Path(args.data))
        res = check_dataset_against_schema(schema_obj, headers)
    else:
        res = validate_schema_contract(schema_obj)
        res.pop("alias_map", None)

    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
