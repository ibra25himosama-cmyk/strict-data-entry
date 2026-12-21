"""Read-only document expiry & renewal window auditor for administrative records (v10.9.0).

Evaluates expiry dates (passports, residency, civil IDs, licenses, contracts)
across CSV, JSON, and XLSX files against an explicit `as_of` date, normalizes
Arabic/Persian digits, rejects ambiguous/malformed dates without guessing, and
groups records into expired, critical, upcoming, valid, invalid_date, and
missing_date buckets.
"""
from __future__ import annotations

import argparse
import datetime as dt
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

import sanitize_export as se
from validate import DIGITS, strip_bidi_controls

DEFAULT_DATE_FIELDS: tuple[str, ...] = (
    "expiry_date",
    "residency_expiry",
    "passport_expiry",
    "civil_id_expiry",
    "license_expiry",
)

_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DMY_SLASH_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_DMY_DASH_RE = re.compile(r"^(\d{2})-(\d{2})-(\d{4})$")


def parse_explicit_date(raw: Any) -> dt.date | None:
    """Parse unambiguous YYYY-MM-DD or DD/MM/YYYY or DD-MM-YYYY dates; return None if invalid."""
    s = strip_bidi_controls(str(raw or "")).translate(DIGITS).strip()
    if not s:
        return None
    m = _ISO_RE.match(s) or re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = _DMY_SLASH_RE.match(s) or _DMY_DASH_RE.match(s)
        if not m:
            return None
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 1900:
        return None
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def audit_expiries(
    records_or_path: Sequence[Dict[str, Any]] | str | Path,
    *,
    as_of: str,
    date_fields: Sequence[str] | None = None,
    warn_days: int = 90,
    critical_days: int = 30,
    id_field: str = "civil_id",
    name_field: str = "full_name",
    sheet: str | None = None,
) -> Dict[str, Any]:
    """Audit administrative document expiry dates against `as_of` without mutating data."""
    ref_date = dt.date.fromisoformat(str(as_of).translate(DIGITS).strip())
    if critical_days < 0 or warn_days < critical_days:
        raise ValueError("Require 0 <= critical_days <= warn_days")

    records = se.load_tabular_records(records_or_path, sheet=sheet)
    fields_to_check: List[str]
    if date_fields:
        fields_to_check = [str(f) for f in date_fields]
    else:
        present = {k for r in records for k in r.keys()}
        fields_to_check = [f for f in DEFAULT_DATE_FIELDS if f in present] or ["expiry_date"]

    expired: List[Dict[str, Any]] = []
    critical: List[Dict[str, Any]] = []
    upcoming: List[Dict[str, Any]] = []
    valid: List[Dict[str, Any]] = []
    invalid_dates: List[Dict[str, Any]] = []
    missing_dates: List[Dict[str, Any]] = []

    for idx, rec in enumerate(records):
        rec_id = strip_bidi_controls(str(rec.get(id_field) or rec.get("id") or "")).translate(DIGITS).strip()
        rec_name = strip_bidi_controls(str(rec.get(name_field) or rec.get("name") or rec.get("company_name") or "")).strip()
        for field in fields_to_check:
            raw_val = rec.get(field)
            raw_str = "" if raw_val is None else str(raw_val).strip()
            item_base = {
                "row": idx,
                "id": rec_id,
                "name": rec_name,
                "field": field,
                "raw_date": raw_str,
            }
            if not raw_str:
                missing_dates.append(item_base)
                continue
            parsed = parse_explicit_date(raw_str)
            if parsed is None:
                invalid_dates.append({**item_base, "reason": "unrecognized_or_invalid_date"})
                continue
            days_left = (parsed - ref_date).days
            entry = {
                **item_base,
                "iso_date": parsed.isoformat(),
                "days_remaining": days_left,
            }
            if days_left < 0:
                expired.append(entry)
            elif days_left <= critical_days:
                critical.append(entry)
            elif days_left <= warn_days:
                upcoming.append(entry)
            else:
                valid.append(entry)

    expired.sort(key=lambda x: x["days_remaining"])
    critical.sort(key=lambda x: x["days_remaining"])
    upcoming.sort(key=lambda x: x["days_remaining"])

    needs_attention = bool(expired or critical or upcoming or invalid_dates or missing_dates)
    return {
        "schema": "data-entry-master/expiry-audit/v1",
        "status": "REVIEW" if needs_attention else "PASS",
        "as_of": ref_date.isoformat(),
        "thresholds": {"critical_days": critical_days, "warn_days": warn_days},
        "checked_fields": fields_to_check,
        "summary": {
            "total_records": len(records),
            "expired_count": len(expired),
            "critical_count": len(critical),
            "upcoming_count": len(upcoming),
            "valid_count": len(valid),
            "invalid_date_count": len(invalid_dates),
            "missing_date_count": len(missing_dates),
        },
        "expired": expired,
        "critical": critical,
        "upcoming": upcoming,
        "invalid_dates": invalid_dates,
        "missing_dates": missing_dates,
        "review_required": True,
        "execution_authorized": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only document expiry & renewal window auditor (JSON/CSV/XLSX).")
    ap.add_argument("input_path", help="Path to JSON array/object, CSV, or XLSX file.")
    ap.add_argument("--sheet", default=None, help="Optional sheet name for multi-sheet .xlsx.")
    ap.add_argument("--as-of", required=True, help="Reference ISO date (YYYY-MM-DD).")
    ap.add_argument("--date-fields", nargs="*", default=None, help="Explicit date column names to audit.")
    ap.add_argument("--warn-days", type=int, default=90, help="Upcoming renewal warning window in days (default: 90).")
    ap.add_argument("--critical-days", type=int, default=30, help="Critical renewal window in days (default: 30).")
    ap.add_argument("--id-field", default="civil_id", help="Identifier column name (default: civil_id).")
    ap.add_argument("--name-field", default="full_name", help="Name column name (default: full_name).")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)
    import portable_guard
    portable_guard.reject_symlink_path(Path(args.input_path))

    res = audit_expiries(
        args.input_path,
        as_of=args.as_of,
        date_fields=args.date_fields,
        warn_days=args.warn_days,
        critical_days=args.critical_days,
        id_field=args.id_field,
        name_field=args.name_field,
        sheet=args.sheet,
    )
    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
