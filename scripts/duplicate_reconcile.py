"""Read-only cross-batch duplicate & conflicting-name detector for administrative records (v10.9.0).

Supports JSON payloads, CSV files, and XLSX spreadsheets, normalizes
Arabic/Persian digits in keys, normalizes Arabic orthography & BiDi controls
when comparing names, distinguishes exact duplicates, orthography variants
(`normalized_duplicates`), true name conflicts (`conflicting_records`), and
tracks missing-key rows.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import sanitize_export as se
from validate import DIGITS, strip_bidi_controls

_AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_ALEF_RE = re.compile(r"[أإآٱ]")
_WS_RE = re.compile(r"\s+")


def _norm_key(val: Any) -> str:
    s = strip_bidi_controls(str(val or "")).translate(DIGITS).strip().upper()
    return re.sub(r"[\s\-]+", "", s)


def _clean_raw_name(val: Any) -> str:
    return _WS_RE.sub(" ", strip_bidi_controls(str(val or "")).strip())


def _norm_name(val: Any) -> str:
    s = _clean_raw_name(val).translate(DIGITS)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cf")
    if not s:
        return ""
    s = _AR_DIACRITICS_RE.sub("", s)
    s = _ALEF_RE.sub("ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    return _WS_RE.sub(" ", s.lower()).strip()


def detect_duplicates(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Detect exact duplicates, Arabic-orthography variants, and conflicting names per key."""
    key_field = str(payload.get("key_field", "civil_id"))
    name_field = str(payload.get("name_field", "full_name"))
    records = payload.get("records") or []

    seen: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    missing_key_rows: List[int] = []

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            missing_key_rows.append(idx)
            continue
        k = _norm_key(rec.get(key_field, ""))
        raw_n = _clean_raw_name(rec.get(name_field, ""))
        norm_n = _norm_name(raw_n)
        if not k:
            missing_key_rows.append(idx)
            continue
        seen[k].append({"row": idx, "raw_name": raw_n, "norm_name": norm_n, "record": rec})

    exact_dups: List[Dict[str, Any]] = []
    normalized_dups: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []

    for k, entries in sorted(seen.items()):
        if len(entries) <= 1:
            continue
        rows = [e["row"] for e in entries]
        unique_raw = sorted({e["raw_name"] for e in entries})
        unique_norm = sorted({e["norm_name"] for e in entries if e["norm_name"]})
        all_other_fields = sorted({
            f for e in entries for f in e["record"].keys() if f not in (key_field, name_field)
        })
        field_conflicts: Dict[str, List[str]] = {}
        for f in all_other_fields:
            raw_vals = [
                _clean_raw_name(e["record"].get(f, ""))
                for e in entries
                if f in e["record"] and e["record"].get(f) is not None and str(e["record"].get(f)).strip() != ""
            ]
            norm_vals = sorted({_norm_name(v) for v in raw_vals if _norm_name(v)})
            if len(norm_vals) > 1:
                field_conflicts[f] = sorted(set(raw_vals))
        if len(unique_norm) > 1 or field_conflicts:
            conflict_entry: Dict[str, Any] = {
                "key": k,
                "names": unique_raw,
                "normalized_names": unique_norm,
                "rows": rows,
            }
            if field_conflicts:
                conflict_entry["field_conflicts"] = field_conflicts
            conflicts.append(conflict_entry)
        elif len(unique_raw) > 1:
            normalized_dups.append({
                "key": k,
                "count": len(entries),
                "raw_variants": unique_raw,
                "normalized_name": unique_norm[0] if unique_norm else "",
                "rows": rows,
            })
        else:
            exact_dups.append({
                "key": k,
                "count": len(entries),
                "name": unique_raw[0] if unique_raw else "",
                "rows": rows,
            })

    has_issues = bool(exact_dups or normalized_dups or conflicts or missing_key_rows)
    return {
        "schema": "data-entry-master/duplicate-reconcile/v2",
        "status": "PASS" if not has_issues else "REVIEW",
        "review_required": True,
        "execution_authorized": False,
        "key_field": key_field,
        "name_field": name_field,
        "total_records": len(records),
        "unique_keys": len(seen),
        "missing_key_rows": missing_key_rows,
        "exact_duplicates": exact_dups,
        "normalized_duplicates": normalized_dups,
        "conflicting_records": conflicts,
    }


def _load_payload(path: Path, key_field: str | None, name_field: str | None, sheet: str | None = None) -> Dict[str, Any]:
    if path.suffix.lower() in (".csv", ".xlsx"):
        rows = se.load_tabular_records(path, sheet=sheet)
        return {
            "key_field": key_field or "civil_id",
            "name_field": name_field or "full_name",
            "records": rows,
        }
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = {"records": data}
    if key_field:
        data["key_field"] = key_field
    if name_field:
        data["name_field"] = name_field
    return data


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only duplicate & conflict detector (JSON/CSV/XLSX).")
    ap.add_argument("input_path", help="Path to JSON payload/array, CSV, or XLSX file.")
    ap.add_argument("--sheet", default=None, help="Optional sheet name for multi-sheet .xlsx.")
    ap.add_argument("--key-field", default=None, help="Override key column name (default: civil_id).")
    ap.add_argument("--name-field", default=None, help="Override name column name (default: full_name).")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)
    import portable_guard
    in_p = Path(args.input_path)
    portable_guard.reject_symlink_path(in_p)
    payload = _load_payload(in_p, args.key_field, args.name_field, args.sheet)
    res = detect_duplicates(payload)
    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
