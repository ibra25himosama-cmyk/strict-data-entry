"""Read-only before/after batch change & regression auditor for administrative registers (v10.9.0).

Compares a baseline dataset against an incoming batch on a shared key field,
reporting added, removed, modified (field-by-field diffs), unchanged records,
duplicate/missing keys, critical-field changes, and formula-injection risks
with `review_required: True` and `execution_authorized: False`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import portable_guard
from validate import DIGITS, safe_cell, strip_bidi_controls

DEFAULT_CRITICAL_FIELDS: tuple[str, ...] = (
    "full_name",
    "name",
    "name_ar",
    "iban",
    "passport_number",
    "salary",
    "amount",
    "expiry_date",
    "residency_expiry",
)

_WS_RE = re.compile(r"\s+")


def _sha256(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _norm_key(val: Any) -> str:
    s = strip_bidi_controls(str(val or "")).translate(DIGITS).strip().upper()
    return _WS_RE.sub("", s)


def _norm_val(val: Any) -> str:
    if val is None:
        return ""
    return _WS_RE.sub(" ", strip_bidi_controls(str(val)).translate(DIGITS).strip())


def _load_rows(source: Sequence[Dict[str, Any]] | str | Path) -> List[Dict[str, Any]]:
    if isinstance(source, (str, Path)):
        p = portable_guard.reject_symlink_path(source)
        if p.suffix.lower() == ".csv":
            with p.open("r", encoding="utf-8-sig", newline="") as fh:
                return [dict(r) for r in csv.DictReader(fh)]
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [dict(r) for r in data]
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return [dict(r) for r in data["records"]]
        raise ValueError(f"Expected JSON list or object with 'records': {p}")
    return [dict(r) for r in source]


def _index_rows(rows: Sequence[Dict[str, Any]], key_field: str) -> tuple[Dict[str, Dict[str, Any]], List[int], List[str]]:
    indexed: Dict[str, Dict[str, Any]] = {}
    missing_rows: List[int] = []
    duplicate_keys: List[str] = []
    for idx, rec in enumerate(rows):
        k = _norm_key(rec.get(key_field, ""))
        if not k:
            missing_rows.append(idx)
            continue
        if k in indexed:
            if k not in duplicate_keys:
                duplicate_keys.append(k)
            continue
        indexed[k] = rec
    return indexed, missing_rows, sorted(duplicate_keys)


def diff_batches(
    baseline: Sequence[Dict[str, Any]] | str | Path,
    incoming: Sequence[Dict[str, Any]] | str | Path,
    *,
    key_field: str = "civil_id",
    ignore_fields: Sequence[str] | None = None,
    critical_fields: Sequence[str] = DEFAULT_CRITICAL_FIELDS,
) -> Dict[str, Any]:
    """Deterministically compare baseline vs. incoming administrative batches (read-only)."""
    base_rows = _load_rows(baseline)
    inc_rows = _load_rows(incoming)
    ignored = set(ignore_fields or ())
    crit_set = set(critical_fields)

    base_map, base_missing, base_dups = _index_rows(base_rows, key_field)
    inc_map, inc_missing, inc_dups = _index_rows(inc_rows, key_field)

    base_keys = set(base_map.keys())
    inc_keys = set(inc_map.keys())

    added_keys = sorted(inc_keys - base_keys)
    removed_keys = sorted(base_keys - inc_keys)
    common_keys = sorted(base_keys & inc_keys)

    added: List[Dict[str, Any]] = [{"key": k, "record": inc_map[k]} for k in added_keys]
    removed: List[Dict[str, Any]] = [{"key": k, "record": base_map[k]} for k in removed_keys]
    modified: List[Dict[str, Any]] = []
    unchanged_keys: List[str] = []
    critical_changes: List[Dict[str, Any]] = []
    formula_risks: List[Dict[str, Any]] = []

    for k in added_keys:
        for col, val in inc_map[k].items():
            s = "" if val is None else str(val)
            if s and safe_cell(s) != s:
                formula_risks.append({"key": k, "field": col, "source": "added"})

    for k in common_keys:
        b_rec = base_map[k]
        i_rec = inc_map[k]
        cols = sorted((set(b_rec.keys()) | set(i_rec.keys())) - ignored - {key_field})
        changes: Dict[str, Dict[str, str]] = {}
        for col in cols:
            bv = _norm_val(b_rec.get(col))
            iv = _norm_val(i_rec.get(col))
            raw_iv = "" if i_rec.get(col) is None else str(i_rec.get(col))
            if raw_iv and safe_cell(raw_iv) != raw_iv:
                formula_risks.append({"key": k, "field": col, "source": "modified"})
            if bv != iv:
                changes[col] = {"before": bv, "after": iv}
                if col in crit_set:
                    critical_changes.append({"key": k, "field": col, "before": bv, "after": iv})
        if changes:
            modified.append({"key": k, "changes": changes})
        else:
            unchanged_keys.append(k)

    has_findings = bool(
        added or removed or modified or base_missing or inc_missing or base_dups or inc_dups or formula_risks
    )
    return {
        "schema": "data-entry-master/batch-diff/v1",
        "status": "REVIEW" if has_findings else "PASS",
        "key_field": key_field,
        "summary": {
            "baseline_count": len(base_rows),
            "incoming_count": len(inc_rows),
            "added_count": len(added),
            "removed_count": len(removed),
            "modified_count": len(modified),
            "unchanged_count": len(unchanged_keys),
            "critical_change_count": len(critical_changes),
            "formula_risk_count": len(formula_risks),
            "baseline_duplicate_keys": base_dups,
            "incoming_duplicate_keys": inc_dups,
            "baseline_missing_key_rows": base_missing,
            "incoming_missing_key_rows": inc_missing,
        },
        "added": added,
        "removed": removed,
        "modified": modified,
        "critical_changes": critical_changes,
        "formula_risks": formula_risks,
        "baseline_sha256": _sha256(base_rows),
        "incoming_sha256": _sha256(inc_rows),
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only before/after batch diff & regression auditor.")
    ap.add_argument("baseline", help="Baseline CSV/JSON file, or a single bundle JSON with 'baseline' and 'incoming'.")
    ap.add_argument("incoming", nargs="?", default=None, help="Incoming CSV/JSON file (omit if baseline is a bundle JSON).")
    ap.add_argument("--key-field", default=None, help="Shared key column name (default: civil_id).")
    ap.add_argument("--ignore-fields", nargs="*", default=None, help="Optional column names to ignore in diff.")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)

    if args.incoming is None:
        bundle = json.loads(portable_guard.reject_symlink_path(args.baseline).read_text(encoding="utf-8"))
        if not isinstance(bundle, dict) or "baseline" not in bundle or "incoming" not in bundle:
            ap.error("Single-file mode requires JSON with 'baseline' and 'incoming' lists.")
        res = diff_batches(
            bundle["baseline"],
            bundle["incoming"],
            key_field=args.key_field or bundle.get("key_field", "civil_id"),
            ignore_fields=args.ignore_fields or bundle.get("ignore_fields"),
        )
    else:
        res = diff_batches(
            args.baseline,
            args.incoming,
            key_field=args.key_field or "civil_id",
            ignore_fields=args.ignore_fields,
        )

    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
