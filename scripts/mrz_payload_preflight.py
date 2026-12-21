"""Read-only ICAO 9303 MRZ geometry & check-digit preflight validator."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

WEIGHTS = (7, 3, 1)


def yymmdd_to_iso(yymmdd: str, *, is_birth_date: bool = False, reference_year: int | None = None) -> str | None:
    """Resolve 6-digit ICAO 9303 YYMMDD date into canonical ISO YYYY-MM-DD."""
    import datetime as _dt
    if not isinstance(yymmdd, str) or len(yymmdd) != 6 or not yymmdd.isdigit():
        return None
    yy, mm, dd = int(yymmdd[0:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    ref_year = reference_year if isinstance(reference_year, int) else _dt.date.today().year
    ref_yy = ref_year % 100
    if is_birth_date:
        century = 2000 if yy <= ref_yy else 1900
    else:
        century = 1900 if yy >= 80 else 2000
    try:
        return _dt.date(century + yy, mm, dd).isoformat()
    except ValueError:
        for alt_century in (2000, 1900):
            try:
                return _dt.date(alt_century + yy, mm, dd).isoformat()
            except ValueError:
                continue
        return None


def icao_check_digit(field: str) -> str:
    total = 0
    for i, ch in enumerate(field):
        if "0" <= ch <= "9":
            val = ord(ch) - ord("0")
        elif "A" <= ch <= "Z":
            val = ord(ch) - ord("A") + 10
        else:
            val = 0
        total += val * WEIGHTS[i % 3]
    return str(total % 10)


def validate_mrz_lines(lines: Any) -> Dict[str, Any]:
    if not isinstance(lines, list):
        return {
            "status": "FAIL",
            "execution_authorized": False,
            "format": "UNKNOWN",
            "line_count": 0,
            "errors": ["invalid_lines_type:expected_list"],
        }
    errors: List[str] = []
    fmt = "UNKNOWN"
    clean = [str(x).strip().upper() for x in lines if isinstance(x, str) and x.strip()]
    if len(clean) == 3 and all(len(x) == 30 for x in clean):
        fmt = "TD1"
    elif len(clean) == 2 and all(len(x) == 36 for x in clean):
        fmt = "MRV-B" if clean[0].startswith("V") else "TD2"
    elif len(clean) == 2 and all(len(x) == 44 for x in clean):
        fmt = "MRV-A" if clean[0].startswith("V") else "TD3"
    else:
        errors.append("invalid_mrz_dimensions")

    if not errors:
        import re as _re
        for idx, ln in enumerate(clean, 1):
            if not _re.fullmatch(r"[A-Z0-9<]+", ln):
                errors.append(f"line_{idx}_invalid_icao_charset")

    def _valid_yymmdd(s: str) -> bool:
        if len(s) != 6 or not s.isdigit():
            return False
        yy, mm, dd = int(s[0:2]), int(s[2:4]), int(s[4:6])
        if not (1 <= mm <= 12 and 1 <= dd <= 31):
            return False
        import datetime as _dt
        for century in (1900, 2000):
            try:
                _dt.date(century + yy, mm, dd)
                return True
            except ValueError:
                continue
        return False

    if not errors:
        if fmt in ("TD3", "MRV-A"):
            l2 = clean[1]
            if not _valid_yymmdd(l2[13:19]):
                errors.append(f"{fmt.lower().replace('-', '_')}_invalid_dob_calendar_date")
            if not _valid_yymmdd(l2[21:27]):
                errors.append(f"{fmt.lower().replace('-', '_')}_invalid_expiry_calendar_date")
        elif fmt == "TD1":
            l2 = clean[1]
            if not _valid_yymmdd(l2[0:6]):
                errors.append("td1_invalid_dob_calendar_date")
            if not _valid_yymmdd(l2[8:14]):
                errors.append("td1_invalid_expiry_calendar_date")
        elif fmt in ("TD2", "MRV-B"):
            l2 = clean[1]
            if not _valid_yymmdd(l2[13:19]):
                errors.append(f"{fmt.lower().replace('-', '_')}_invalid_dob_calendar_date")
            if not _valid_yymmdd(l2[21:27]):
                errors.append(f"{fmt.lower().replace('-', '_')}_invalid_expiry_calendar_date")

        if fmt == "TD3":
            l2 = clean[1]
            if l2[9] != icao_check_digit(l2[0:9]):
                errors.append("td3_doc_number_check_digit_mismatch")
            if l2[19] != icao_check_digit(l2[13:19]):
                errors.append("td3_dob_check_digit_mismatch")
            if l2[27] != icao_check_digit(l2[21:27]):
                errors.append("td3_expiry_check_digit_mismatch")
            opt_field = l2[28:42]
            opt_chk = l2[42]
            if not (set(opt_field) == {"<"} and opt_chk in ("<", "0")):
                if opt_chk != icao_check_digit(opt_field):
                    errors.append("td3_optional_data_check_digit_mismatch")
            comp_str = l2[0:10] + l2[13:20] + l2[21:43]
            if l2[43] != icao_check_digit(comp_str):
                errors.append("td3_composite_check_digit_mismatch")
        elif fmt == "TD1":
            l1, l2 = clean[0], clean[1]
            if l1[14] != icao_check_digit(l1[5:14]):
                errors.append("td1_doc_number_check_digit_mismatch")
            if l2[6] != icao_check_digit(l2[0:6]):
                errors.append("td1_dob_check_digit_mismatch")
            if l2[14] != icao_check_digit(l2[8:14]):
                errors.append("td1_expiry_check_digit_mismatch")
            comp_str = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
            if l2[29] != icao_check_digit(comp_str):
                errors.append("td1_composite_check_digit_mismatch")
        elif fmt == "TD2":
            l2 = clean[1]
            if l2[9] != icao_check_digit(l2[0:9]):
                errors.append("td2_doc_number_check_digit_mismatch")
            if l2[19] != icao_check_digit(l2[13:19]):
                errors.append("td2_dob_check_digit_mismatch")
            if l2[27] != icao_check_digit(l2[21:27]):
                errors.append("td2_expiry_check_digit_mismatch")
            comp_str = l2[0:10] + l2[13:20] + l2[21:35]
            if l2[35] != icao_check_digit(comp_str):
                errors.append("td2_composite_check_digit_mismatch")
        elif fmt in ("MRV-A", "MRV-B"):
            l2 = clean[1]
            pfx = fmt.lower().replace("-", "_")
            if l2[9] != icao_check_digit(l2[0:9]):
                errors.append(f"{pfx}_doc_number_check_digit_mismatch")
            if l2[19] != icao_check_digit(l2[13:19]):
                errors.append(f"{pfx}_dob_check_digit_mismatch")
            if l2[27] != icao_check_digit(l2[21:27]):
                errors.append(f"{pfx}_expiry_check_digit_mismatch")

    parsed_fields: Dict[str, Any] | None = None
    if not errors and fmt in ("TD3", "MRV-A", "TD2", "MRV-B") and len(clean) == 2:
        l1, l2 = clean[0], clean[1]
        name_end = 44 if fmt in ("TD3", "MRV-A") else 36
        name_raw = l1[5:name_end]
        surname_part, _, given_part = name_raw.partition("<<")
        parsed_fields = {
            "document_type": l1[0:2].replace("<", ""),
            "issuing_country": l1[2:5].replace("<", ""),
            "surname": surname_part.replace("<", " ").strip(),
            "given_names": given_part.replace("<", " ").strip(),
            "document_number": l2[0:9].replace("<", ""),
            "nationality": l2[10:13].replace("<", ""),
            "date_of_birth_yymmdd": l2[13:19],
            "date_of_birth_iso": yymmdd_to_iso(l2[13:19], is_birth_date=True),
            "sex": l2[20].replace("<", "unspecified"),
            "expiry_date_yymmdd": l2[21:27],
            "expiry_date_iso": yymmdd_to_iso(l2[21:27], is_birth_date=False),
        }
    elif not errors and fmt == "TD1" and len(clean) == 3:
        l1, l2, l3 = clean[0], clean[1], clean[2]
        surname_part, _, given_part = l3.partition("<<")
        parsed_fields = {
            "document_type": l1[0:2].replace("<", ""),
            "issuing_country": l1[2:5].replace("<", ""),
            "document_number": l1[5:14].replace("<", ""),
            "date_of_birth_yymmdd": l2[0:6],
            "date_of_birth_iso": yymmdd_to_iso(l2[0:6], is_birth_date=True),
            "sex": l2[7].replace("<", "unspecified"),
            "expiry_date_yymmdd": l2[8:14],
            "expiry_date_iso": yymmdd_to_iso(l2[8:14], is_birth_date=False),
            "nationality": l2[15:18].replace("<", ""),
            "surname": surname_part.replace("<", " ").strip(),
            "given_names": given_part.replace("<", " ").strip(),
        }

    return {
        "status": "PASS" if not errors else "FAIL",
        "execution_authorized": False,
        "format": fmt,
        "line_count": len(clean),
        "parsed_fields": parsed_fields,
        "errors": errors,
    }


def export_data_entry_record(mrz_result: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a validated MRZ preflight result into a data-entry-master/record/v1 handoff."""
    pf = mrz_result.get("parsed_fields")
    if mrz_result.get("status") != "PASS" or not isinstance(pf, dict):
        return {"status": "FAIL", "execution_authorized": False, "record": None, "errors": mrz_result.get("errors", ["invalid_mrz"])}
    full_name = f"{pf.get('given_names', '')} {pf.get('surname', '')}".strip()
    return {
        "schema": "data-entry-master/record/v1",
        "source_skill": "ocr-universal-core",
        "status": "PASS",
        "execution_authorized": False,
        "record": {
            "mrz_format": mrz_result.get("format"),
            "document_type": pf.get("document_type"),
            "document_number": pf.get("document_number"),
            "passport_number": pf.get("document_number"),
            "full_name_en": full_name,
            "issuing_country": pf.get("issuing_country"),
            "nationality": pf.get("nationality"),
            "birth_date": pf.get("date_of_birth_iso"),
            "expiry_date": pf.get("expiry_date_iso"),
            "dob_yymmdd": pf.get("date_of_birth_yymmdd"),
            "expiry_yymmdd": pf.get("expiry_date_yymmdd"),
            "sex": pf.get("sex"),
        },
    }


def validate_mrz_batch(items: Any, *, export_data_entry: bool = False) -> Dict[str, Any]:
    """Validate a batch of MRZ blocks and optionally emit data-entry-master/batch-intake/v1."""
    if not isinstance(items, list) or not items:
        return {
            "schema": "data-entry-master/batch-intake/v1" if export_data_entry else "ocr-universal-core/mrz-batch-preflight/v1",
            "status": "FAIL",
            "total": 0,
            "passed": 0,
            "failed": 0,
            "intakes" if export_data_entry else "results": [],
            "errors": ["invalid_batch_items:expected_non_empty_list"],
            "execution_authorized": False,
        }
    results: List[Dict[str, Any]] = []
    passed = 0
    failed = 0
    for idx, item in enumerate(items):
        lines = item.get("lines") if isinstance(item, dict) else item
        source_file = item.get("source_file", f"mrz_item_{idx + 1}") if isinstance(item, dict) else f"mrz_item_{idx + 1}"
        res = validate_mrz_lines(lines)
        if res["status"] == "PASS":
            passed += 1
        else:
            failed += 1
        if export_data_entry:
            rec = export_data_entry_record(res)
            rec["source_file"] = source_file
            rec["document_type_candidate"] = "passport" if res.get("format") == "TD3" else ("visa" if str(res.get("format", "")).startswith("MRV") else "id_card")
            results.append(rec)
        else:
            results.append(dict(res, index=idx, source_file=source_file))
    if export_data_entry:
        return {
            "schema": "data-entry-master/batch-intake/v1",
            "source_skill": "ocr-universal-core",
            "status": "PASS" if failed == 0 else "FAIL",
            "total_files": len(results),
            "succeeded": passed,
            "failed": failed,
            "intakes": results,
            "review_required": True,
            "execution_authorized": False,
        }
    return {
        "schema": "ocr-universal-core/mrz-batch-preflight/v1",
        "status": "PASS" if failed == 0 else "FAIL",
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "results": results,
        "execution_authorized": False,
    }


def main(argv: List[str] | None = None) -> int:
    import sys as _sys
    ap = argparse.ArgumentParser(description="Read-only MRZ payload preflight validator.")
    ap.add_argument("json_path")
    ap.add_argument("--batch", action="store_true", help="Validate a batch list or {'items': [...]} of MRZ blocks.")
    ap.add_argument("--export-data-entry", action="store_true", help="Emit data-entry-master/record/v1 (or batch-intake/v1 with --batch).")
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON.")
    args = ap.parse_args(argv)
    dump_kw = {"ensure_ascii": False} if args.compact else {"ensure_ascii": False, "indent": 2}
    _root = str(Path(__file__).resolve().parent.parent)
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    import portable_guard
    try:
        in_path = Path(args.json_path)
        portable_guard.reject_symlink_path(in_path)
        data = json.loads(in_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "execution_authorized": False, "errors": [f"invalid_json_or_file:{exc}"]}, **dump_kw))
        return 1
    if args.batch or isinstance(data, list) or (isinstance(data, dict) and isinstance(data.get("items"), list)):
        items = data if isinstance(data, list) else (data.get("items") if isinstance(data, dict) else [])
        out = validate_mrz_batch(items, export_data_entry=args.export_data_entry)
        print(json.dumps(out, **dump_kw))
        return 0 if out["status"] == "PASS" else 1
    if not isinstance(data, dict):
        print(json.dumps({"status": "FAIL", "execution_authorized": False, "errors": ["invalid_payload_type:expected_object"]}, **dump_kw))
        return 1
    res = validate_mrz_lines(data.get("lines"))
    out = export_data_entry_record(res) if args.export_data_entry else res
    print(json.dumps(out, **dump_kw))
    return 0 if out["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
