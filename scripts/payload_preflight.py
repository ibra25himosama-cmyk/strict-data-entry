"""Pre-fill validator and Leave-Blank audit helper for kuwait-forms-master/fill-payload/v1."""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import validate_kuwait

PHONE_RE = re.compile(r"^(?:\+?965)?[2569]\d{7}$")
DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
UNIFORM_RE = re.compile(r"^\d{9}$")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _to_ascii_digits(val: Any) -> str:
    return str(val or "").translate(_AR_DIGITS).strip()


_FORMULA_TRIGGER_CHARS = ("=", "+", "-", "\u2212", "\u2795", "\u2796", "@", "|")
_PLAIN_NEGATIVE_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _has_formula_injection_risk(raw_s: str) -> bool:
    if not raw_s:
        return False
    norm_s = unicodedata.normalize("NFKC", raw_s)
    if raw_s[0] in ("\t", "\r", "\n") or norm_s[0] in ("\t", "\r", "\n"):
        return True
    for line in norm_s.splitlines():
        stripped = line.strip()
        if stripped and _PLAIN_NEGATIVE_NUM_RE.fullmatch(stripped):
            continue
        cleaned = line.lstrip()
        while cleaned and unicodedata.category(cleaned[0]) in ("Cc", "Cf", "Cs", "Zs"):
            cleaned = cleaned[1:]
        if cleaned and cleaned[0] in _FORMULA_TRIGGER_CHARS:
            return True
    return False


def _is_valid_kuwait_phone_value(key_name: str, raw_s: str) -> bool:
    return (
        key_name.lower() in ("phone", "mobile", "phone_kw")
        and bool(raw_s)
        and not (raw_s[0].isspace() or unicodedata.category(raw_s[0]) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs"))
        and not any(c in raw_s for c in ("\t", "\r", "\n"))
        and bool(PHONE_RE.match(re.sub(r"[ \-]+", "", _to_ascii_digits(raw_s))))
    )


def _scan_nested_formula_risk(val: Any, path: str, issues: list[str]) -> None:
    if isinstance(val, dict):
        for sub_k, sub_v in val.items():
            _scan_nested_formula_risk(sub_v, f"{path}.{sub_k}", issues)
    elif isinstance(val, list):
        for idx, item in enumerate(val):
            _scan_nested_formula_risk(item, f"{path}[{idx}]", issues)
    elif val is not None:
        raw_sub = str(val)
        if raw_sub.strip():
            leaf_key = path.rsplit(".", 1)[-1].split("[", 1)[0]
            if not _is_valid_kuwait_phone_value(leaf_key, raw_sub) and _has_formula_injection_risk(raw_sub):
                issues.append(f"{path}:formula_injection_risk")


def preflight_payload(data: dict[str, Any], *, explicit_user_override: bool = False) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {
            "schema": "kuwait-forms-master/preflight-report/v1",
            "ok": False,
            "status": "FAIL",
            "form_id": None,
            "template_match": None,
            "filled_fields": [],
            "filled_fields_count": 0,
            "leave_blank_fields": [],
            "empty_unmarked_fields": [],
            "errors": ["invalid_payload_type:expected_object"],
            "validation_issues": ["invalid_payload_type:expected_object"],
            "return_to_stage": "03",
            "execution_authorized": False,
        }

    import pipeline_v8
    blocked_err = pipeline_v8.check_blocked_apps_policy(data, explicit_user_override=explicit_user_override)
    if blocked_err:
        return {
            "schema": "kuwait-forms-master/preflight-report/v1",
            "ok": False,
            "status": "FAIL",
            "form_id": data.get("form_id"),
            "template_match": None,
            "filled_fields": [],
            "filled_fields_count": 0,
            "leave_blank_fields": [],
            "empty_unmarked_fields": [],
            "errors": [blocked_err],
            "validation_issues": [blocked_err],
            "return_to_stage": "03",
            "execution_authorized": False,
        }

    # Support direct semantic form payloads for the 4 calibrated official government templates
    _OFFICIAL_SEMANTIC_SCHEMAS = {
        "smartforms/pifss-102-sample/v1": ("pifss_form_102_bayanat_furu", ["employer_name"], []),
        "smartforms/paci-sakan-sample/v1": ("paci_iqrar_sakan", ["area", "person_1_name"], ["person_1_civil_id", "concerned_civil_id", "declarant_civil_id", "owner_civil_id"]),
        "smartforms/baladia-form1-sample/v1": ("baladia_form_1_ittila", ["applicant_name", "civil_id"], ["civil_id"]),
        "smartforms/moj-grievance-sample/v1": ("moj_grievance", ["applicant_name", "civil_id"], ["civil_id"]),
    }
    schema_id = str(data.get("schema", "")).strip()
    if schema_id in _OFFICIAL_SEMANTIC_SCHEMAS:
        import validate_kuwait as _vk
        import template_vault as _tv
        fid, req_keys, cid_keys = _OFFICIAL_SEMANTIC_SCHEMAS[schema_id]
        src_f = data.get("fields", data) if isinstance(data.get("fields"), dict) else data
        errs: list[str] = []
        filled = [k for k, v in src_f.items() if k != "schema" and v is not None and str(v).strip() != ""]
        for rk in req_keys:
            if not str(src_f.get(rk, "") or "").strip():
                errs.append(f"missing_required_field:{rk}")
        for ck in cid_keys:
            raw_cid = str(src_f.get(ck, "") or "").strip()
            if raw_cid:
                c_res = _vk.validate_paci(_to_ascii_digits(raw_cid))
                if not c_res.get("valid", False):
                    errs.append(f"invalid_civil_id:{ck}")
        tv_m = _tv.resolve_template(fid)
        if not tv_m.get("matched"):
            errs.append(f"template_not_found:{fid}")
        ok_sem = not errs
        return {
            "schema": "kuwait-forms-master/preflight-report/v1",
            "ok": ok_sem,
            "status": "PASS" if ok_sem else "FAIL",
            "ready_for_fill": ok_sem,
            "form_id": fid,
            "template_match": tv_m.get("local_path"),
            "filled_fields": filled,
            "filled_fields_count": len(filled),
            "leave_blank_fields": [],
            "empty_unmarked_fields": [],
            "errors": errs,
            "validation_issues": errs,
            "return_to_stage": None if ok_sem else "03",
            "execution_authorized": False,
        }

    # Normalize Arabic-Indic digits for civil_id before intake validation
    norm_data = dict(data)
    raw_payload = data.get("payload") or {}
    if isinstance(raw_payload, dict) and raw_payload.get("civil_id"):
        norm_payload = dict(raw_payload)
        norm_payload["civil_id"] = _to_ascii_digits(raw_payload["civil_id"])
        norm_data["payload"] = norm_payload

    try:
        intake = pipeline_v8.from_bridge_payload(norm_data, explicit_user_override=explicit_user_override)
    except ValueError as exc:
        return {
            "schema": "kuwait-forms-master/preflight-report/v1",
            "ok": False,
            "status": "FAIL",
            "form_id": norm_data.get("form_id"),
            "template_match": None,
            "filled_fields": [],
            "filled_fields_count": 0,
            "leave_blank_fields": [],
            "empty_unmarked_fields": [],
            "errors": [str(exc)],
            "validation_issues": [str(exc)],
            "return_to_stage": "03",
            "execution_authorized": False,
        }
    payload = norm_data.get("payload") or {}
    leave_blank = list(dict.fromkeys(intake.get("leave_blank_fields") or []))
    issues = list(intake.get("validation_issues") or [])

    filled_fields: list[str] = []
    empty_unmarked: list[str] = []
    for k, v in payload.items():
        if isinstance(v, (dict, list)):
            if not v:
                if k not in leave_blank:
                    empty_unmarked.append(k)
            else:
                filled_fields.append(k)
                _scan_nested_formula_risk(v, k, issues)
            continue
        raw_s = "" if v is None else str(v)
        s = raw_s.strip()
        if not s:
            if k not in leave_blank:
                empty_unmarked.append(k)
        else:
            filled_fields.append(k)
            if not _is_valid_kuwait_phone_value(k, raw_s) and _has_formula_injection_risk(raw_s):
                issues.append(f"{k}:formula_injection_risk")

    # Extra Kuwait field sanity checks (phone, uniform_number, calendar dates)
    for phone_key in ("phone", "mobile", "phone_kw"):
        if payload.get(phone_key):
            raw_p = re.sub(r"[\s\-]+", "", _to_ascii_digits(payload[phone_key]))
            if not PHONE_RE.match(raw_p):
                issues.append(f"{phone_key}:invalid_kuwait_phone")

    if payload.get("uniform_number"):
        u = _to_ascii_digits(payload["uniform_number"])
        if not UNIFORM_RE.match(u):
            issues.append("uniform_number:must_be_9_digits")

    for k, v in payload.items():
        kl = k.lower()
        if v and ("date" in kl or "expiry" in kl or "dob" in kl):
            sv = _to_ascii_digits(v)
            if DATE_RE.match(sv):
                try:
                    datetime.datetime.strptime(sv, "%d/%m/%Y")
                except ValueError:
                    issues.append(f"{k}:invalid_calendar_date")
            elif ISO_DATE_RE.match(sv):
                try:
                    datetime.datetime.strptime(sv, "%Y-%m-%d")
                except ValueError:
                    issues.append(f"{k}:invalid_calendar_date")
            elif kl.endswith("_yymmdd") and len(sv) == 6 and sv.isdigit():
                yy, mm, dd = int(sv[0:2]), int(sv[2:4]), int(sv[4:6])
                valid_cal = False
                for _cent in (1900, 2000):
                    try:
                        datetime.date(_cent + yy, mm, dd)
                        valid_cal = True
                        break
                    except ValueError:
                        continue
                if not valid_cal:
                    issues.append(f"{k}:invalid_calendar_date")
            else:
                issues.append(f"{k}:expected_dd_mm_yyyy")

    ok = len(issues) == 0 and bool(intake.get("template_match"))
    total_considered = len(filled_fields) + len(leave_blank) + len(empty_unmarked)
    completion_pct = round((len(filled_fields) / total_considered) * 100.0, 1) if total_considered else 0.0
    return {
        "schema": "kuwait-forms-master/preflight-report/v1",
        "ok": ok,
        "status": "PASS" if ok else "FAIL",
        "ready_for_fill": ok and len(filled_fields) > 0,
        "completion_pct": completion_pct,
        "form_id": intake.get("form_id"),
        "template_match": intake.get("template_match"),
        "filled_fields": filled_fields,
        "filled_fields_count": len(filled_fields),
        "leave_blank_fields": leave_blank,
        "empty_unmarked_fields": empty_unmarked,
        "errors": [] if ok else list(issues),
        "validation_issues": issues,
        "return_to_stage": None if ok else "03",
        "execution_authorized": False,
    }


def audit_identifier_batch(records: list[dict]) -> dict:
    """Validate a batch of Kuwait Civil IDs and Kuwait IBANs (read-only)."""
    _sdir = str(Path(__file__).resolve().parent)
    if _sdir not in sys.path:
        sys.path.insert(0, _sdir)
    import validate_kuwait as _vk
    invalid = []
    checked = 0
    for idx, rec in enumerate(records, 1):
        if not isinstance(rec, dict):
            invalid.append({"row": idx, "error": "invalid_record_type"})
            continue
        checked += 1
        cid = rec.get("civil_id")
        if cid is not None and str(cid).strip():
            r_cid = _vk.validate_paci(str(cid))
            if not (r_cid.get("valid") if isinstance(r_cid, dict) else bool(r_cid)):
                invalid.append({"row": idx, "field": "civil_id", "value": str(cid)})
        iban = rec.get("iban")
        if iban is not None and str(iban).strip():
            r_ib = _vk.validate_kuwait_iban(str(iban))
            if not (r_ib.get("valid") if isinstance(r_ib, dict) else bool(r_ib)):
                invalid.append({"row": idx, "field": "iban", "value": str(iban)})
    return {
        "schema": "kuwait-forms-master/id-batch-audit/v1",
        "status": "PASS" if not invalid else "FAIL",
        "checked_records": checked,
        "invalid_count": len(invalid),
        "invalid_items": invalid,
        "execution_authorized": False,
    }


def preflight_batch_payloads(batch_data: Any, *, explicit_user_override: bool = False) -> dict[str, Any]:
    """Read-only batch preflight validator for kuwait-forms-master/batch-fill-payload/v1 or list of fill-payload/v1."""
    import pipeline_v8

    if isinstance(batch_data, dict):
        blocked_err = pipeline_v8.check_blocked_apps_policy(batch_data, explicit_user_override=explicit_user_override)
        if blocked_err:
            return {
                "schema": "kuwait-forms-master/batch-preflight-report/v1",
                "ok": False,
                "status": "FAIL",
                "total_payloads": 0,
                "passed_count": 0,
                "failed_count": 0,
                "ready_for_fill_count": 0,
                "reports": [],
                "errors": [blocked_err],
                "execution_authorized": False,
            }
        raw_list = batch_data.get("payloads")
        default_fid = batch_data.get("form_id")
    elif isinstance(batch_data, list):
        raw_list = batch_data
        default_fid = None
    else:
        raw_list = None
        default_fid = None

    if not isinstance(raw_list, list) or not raw_list:
        return {
            "schema": "kuwait-forms-master/batch-preflight-report/v1",
            "ok": False,
            "status": "FAIL",
            "total_payloads": 0,
            "passed_count": 0,
            "failed_count": 0,
            "ready_for_fill_count": 0,
            "reports": [],
            "errors": ["invalid_batch_payloads:expected_non_empty_list"],
            "execution_authorized": False,
        }

    reports: list[dict[str, Any]] = []
    passed_count = 0
    failed_count = 0
    ready_count = 0
    top_errors: list[str] = []

    for idx, item in enumerate(raw_list):
        if isinstance(item, dict) and default_fid and not item.get("form_id"):
            item_in = dict(item)
            item_in["form_id"] = default_fid
        else:
            item_in = item
        rep = preflight_payload(item_in, explicit_user_override=explicit_user_override)
        rep_with_idx = dict(rep, index=idx)
        reports.append(rep_with_idx)
        if rep.get("ok"):
            passed_count += 1
        else:
            failed_count += 1
            for e in rep.get("errors") or []:
                top_errors.append(f"item_{idx}:{e}")
        if rep.get("ready_for_fill"):
            ready_count += 1

    ok = failed_count == 0 and len(reports) > 0
    return {
        "schema": "kuwait-forms-master/batch-preflight-report/v1",
        "ok": ok,
        "status": "PASS" if ok else "FAIL",
        "total_payloads": len(reports),
        "passed_count": passed_count,
        "failed_count": failed_count,
        "ready_for_fill_count": ready_count,
        "reports": reports,
        "errors": top_errors,
        "execution_authorized": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preflight validator for fill-payload/v1 and batch-fill-payload/v1")
    parser.add_argument("--file", required=True, help="Path to fill-payload/v1 or batch JSON file")
    parser.add_argument("--batch", action="store_true", help="Validate a batch-fill-payload/v1 or list of payloads")
    parser.add_argument("--batch-ids", action="store_true", help="Audit a batch of Kuwait Civil IDs and IBANs")
    parser.add_argument("--summary-only", action="store_true", help="Emit concise fill-readiness summary only")
    parser.add_argument("--compact", action="store_true", help="Compact JSON output")
    args = parser.parse_args(argv)
    _pg_root = str(Path(__file__).resolve().parent.parent)
    if _pg_root not in sys.path:
        sys.path.insert(0, _pg_root)
    import portable_guard
    def _emit(obj: dict) -> None:
        if args.compact:
            print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(obj, ensure_ascii=False, indent=2))
    try:
        target = portable_guard.reject_symlink_path(args.file)
        data = json.loads(target.read_text(encoding="utf-8"))
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        _emit({
            "schema": "kuwait-forms-master/preflight-report/v1",
            "ok": False,
            "status": "FAIL",
            "errors": [f"invalid_input:{exc}"],
            "execution_authorized": False,
        })
        return 2
    if args.batch_ids:
        recs = data if isinstance(data, list) else (data.get("records") if isinstance(data, dict) else [])
        res = audit_identifier_batch(recs if isinstance(recs, list) else [])
        _emit(res)
        return 0 if res["status"] == "PASS" else 2
    if args.batch or (isinstance(data, dict) and data.get("schema") == "kuwait-forms-master/batch-fill-payload/v1") or isinstance(data, list):
        brep = preflight_batch_payloads(data)
        if args.summary_only:
            _emit({
                "schema": brep["schema"],
                "status": brep["status"],
                "total_payloads": brep["total_payloads"],
                "passed_count": brep["passed_count"],
                "failed_count": brep["failed_count"],
                "ready_for_fill_count": brep["ready_for_fill_count"],
                "execution_authorized": False,
            })
        else:
            _emit(brep)
        return 0 if brep["ok"] else 2
    report = preflight_payload(data)
    if args.summary_only:
        _emit({
            "schema": report["schema"],
            "status": report["status"],
            "ready_for_fill": report["ready_for_fill"],
            "completion_pct": report["completion_pct"],
            "filled_fields_count": report["filled_fields_count"],
            "issue_count": len(report["validation_issues"]),
            "execution_authorized": False,
        })
    else:
        _emit(report)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
