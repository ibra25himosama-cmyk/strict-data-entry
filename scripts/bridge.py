"""Cross-skill intake and export bridge for data-entry-master v10.9.0."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import sys
from pathlib import Path
from typing import Any

_SKILL_ROOT = str(Path(__file__).resolve().parent.parent)
if _SKILL_ROOT not in sys.path:
    sys.path.insert(0, _SKILL_ROOT)

from scripts.validate import DIGITS, inspect_arabic_hygiene, strip_bidi_controls
from scripts.expiry_audit import parse_explicit_date

PRIORITY_RANK = {"user": 5, "passport": 4, "civil_id": 3, "residency": 2, "ocr": 1, "other": 0}
CIVIL_ID_WEIGHTS = (2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
DATE_CHECK_FIELDS = ("expiry_date", "residency_expiry", "passport_expiry", "civil_id_expiry", "birth_date", "dob")


def _sha256(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _valid_civil_id(cid: str) -> bool:
    try:
        from scripts import validate_kuwait as _vk
        return bool(_vk.validate_paci(str(cid or "")).get("valid"))
    except Exception:
        return False


def _valid_iban(iban: str) -> bool:
    try:
        from scripts import validate_kuwait as _vk
        return bool(_vk.validate_kuwait_iban(str(iban or "")).get("valid"))
    except Exception:
        return False


_CURRENCY_TOKEN = r"(?:KWD|KD|USD|EUR|SAR|AED|BHD|OMR|QAR|GBP|د\.?ك\.?|دينار(?:كويتي)?|\$|€|£)"


def _clean_amount_str(val: Any) -> str:
    s = strip_bidi_controls(str(val or "")).translate(DIGITS).strip()
    s = s.replace(",", "").replace("،", "").replace(" ", "")
    s = re.sub(rf"^{_CURRENCY_TOKEN}+", "", s, flags=re.IGNORECASE)
    s = re.sub(rf"{_CURRENCY_TOKEN}+$", "", s, flags=re.IGNORECASE)
    return s.strip()


def _yymmdd_to_iso(yymmdd: str, *, is_birth_date: bool = False) -> str | None:
    import datetime as _dt
    s = str(yymmdd or "").strip().translate(DIGITS)
    if len(s) != 6 or not s.isdigit():
        return None
    yy, mm, dd = int(s[0:2]), int(s[2:4]), int(s[4:6])
    ref_yy = _dt.date.today().year % 100
    century = (2000 if yy <= ref_yy else 1900) if is_birth_date else (1900 if yy >= 80 else 2000)
    try:
        return _dt.date(century + yy, mm, dd).isoformat()
    except ValueError:
        return None


def from_ocr_intake(intake_payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize data-entry-master/intake/v1 (from ocr-universal-core) into validated record/v1."""
    if not isinstance(intake_payload, dict):
        raise ValueError("intake_payload must be a dict")
    raw_rec = intake_payload.get("record") or intake_payload.get("fields") or {}
    if not isinstance(raw_rec, dict):
        raise ValueError("intake_payload.record must be a dict")

    clean: dict[str, Any] = {}
    for k, v in raw_rec.items():
        if v is None:
            continue
        s = str(v).strip().translate(DIGITS) if isinstance(v, str) else v
        if s != "":
            clean[str(k).strip()] = s

    # Auto-derive canonical ISO dates from MRZ 6-digit YYMMDD fields when missing
    if clean.get("dob_yymmdd") and not clean.get("birth_date"):
        iso_dob = _yymmdd_to_iso(str(clean["dob_yymmdd"]), is_birth_date=True)
        if iso_dob:
            clean["birth_date"] = iso_dob
    if clean.get("expiry_yymmdd") and not clean.get("expiry_date"):
        iso_exp = _yymmdd_to_iso(str(clean["expiry_yymmdd"]), is_birth_date=False)
        if iso_exp:
            clean["expiry_date"] = iso_exp

    validations: dict[str, Any] = {}
    warnings = list(intake_payload.get("warnings") or [])
    hygiene_issues: dict[str, list[str]] = {}
    for fk, fv in clean.items():
        if isinstance(fv, str):
            h = inspect_arabic_hygiene(fv)
            if not h["clean"]:
                hygiene_issues[fk] = h["issues"]
                warnings.append(f"Arabic hygiene issue in {fk}: {', '.join(h['issues'])}")
    if hygiene_issues:
        validations["arabic_hygiene_issues"] = hygiene_issues
    if clean.get("civil_id"):
        ok_cid = _valid_civil_id(str(clean["civil_id"]))
        validations["civil_id_valid"] = ok_cid
        if not ok_cid:
            warnings.append("Invalid Kuwait Civil ID checksum")
    if clean.get("iban"):
        ok_iban = _valid_iban(str(clean["iban"]))
        validations["iban_valid"] = ok_iban
        if not ok_iban:
            warnings.append("Invalid Kuwait IBAN checksum")
    invalid_dates: list[str] = []
    for df in DATE_CHECK_FIELDS:
        if clean.get(df):
            parsed = parse_explicit_date(clean[df])
            if parsed is None:
                invalid_dates.append(df)
                warnings.append(f"Unrecognized or invalid date in {df}")
    if invalid_dates:
        validations["invalid_date_fields"] = invalid_dates

    return {
        "schema": "data-entry-master/record/v1",
        "source_skill": "ocr-universal-core",
        "target_skill": "data-entry-master",
        "source_file": intake_payload.get("source_file", ""),
        "document_type_candidate": str(intake_payload.get("document_type_candidate") or "").strip(),
        "record": clean,
        "field_sources": dict(intake_payload.get("field_sources") or {}),
        "validations": validations,
        "warnings": sorted(set(warnings)),
        "provenance_sha256": _sha256(intake_payload),
        "review_required": True,
        "execution_authorized": False,
    }


def to_kuwait_forms_payload(
    records: list[dict[str, Any]],
    form_id: str,
    required_fields: list[str] | None = None,
    user_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map validated records into kuwait-forms-master/fill-payload/v1 using Leave-Blank policy."""
    if not isinstance(records, list) or not records:
        raise ValueError("records must be a non-empty list")
    if not isinstance(form_id, str) or not form_id.strip():
        raise ValueError("form_id is required")

    merged: dict[str, Any] = {}
    chosen_source: dict[str, str] = {}
    conflicts: list[dict[str, Any]] = []

    for rec in records:
        if not isinstance(rec, dict):
            raise ValueError("Each record must be a dict")
        src = str(rec.get("source", "other")).lower()
        rank = PRIORITY_RANK.get(src, 0)
        data = rec.get("fields") or rec.get("record") or rec
        for k, v in data.items():
            if k in ("source", "fields", "record"):
                continue
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            val = v.strip().translate(DIGITS) if isinstance(v, str) else v
            if k not in merged:
                merged[k] = val
                chosen_source[k] = src
            else:
                prev_rank = PRIORITY_RANK.get(chosen_source[k], 0)
                if merged[k] != val:
                    conflicts.append({
                        "field": k,
                        "existing": merged[k],
                        "existing_source": chosen_source[k],
                        "incoming": val,
                        "incoming_source": src,
                    })
                if rank > prev_rank:
                    merged[k] = val
                    chosen_source[k] = src

    if isinstance(user_overrides, dict):
        for k, v in user_overrides.items():
            if v is not None and (not isinstance(v, str) or v.strip()):
                merged[k] = v.strip().translate(DIGITS) if isinstance(v, str) else v
                chosen_source[k] = "user"

    leave_blank = []
    payload = dict(merged)
    # Strip raw MRZ YYMMDD keys when canonical ISO dates are already present
    if payload.get("birth_date") and "dob_yymmdd" in payload:
        payload.pop("dob_yymmdd", None)
    if payload.get("expiry_date") and "expiry_yymmdd" in payload:
        payload.pop("expiry_yymmdd", None)
    for req in (required_fields or []):
        if req not in payload or payload[req] in ("", None):
            payload[req] = ""
            leave_blank.append(req)

    validations: dict[str, Any] = {}
    if payload.get("civil_id"):
        validations["civil_id_valid"] = _valid_civil_id(str(payload["civil_id"]))
    if payload.get("iban"):
        validations["iban_valid"] = _valid_iban(str(payload["iban"]))

    return {
        "schema": "kuwait-forms-master/fill-payload/v1",
        "source_skill": "data-entry-master",
        "target_skill": "kuwait-forms-master",
        "form_id": form_id.strip(),
        "policy": "Leave-Blank; priority: user > passport > civil_id > residency > ocr > other",
        "payload": payload,
        "field_sources": chosen_source,
        "leave_blank_fields": leave_blank,
        "conflicts": conflicts,
        "validations": validations,
        "provenance_sha256": _sha256({"records": records, "user_overrides": user_overrides or {}}),
        "review_required": True,
        "execution_authorized": False,
    }


def to_accounting_batch(
    records: list[dict[str, Any]],
    default_currency: str = "KWD",
    debit_account: str = "5100_expenses",
    credit_account: str = "2100_accounts_payable",
) -> dict[str, Any]:
    """Convert validated invoice/expense rows into a balanced journal-batch/v1 payload."""
    if not isinstance(records, list) or not records:
        raise ValueError("records must be a non-empty list")

    currencies: set[str] = set()
    for idx, row in enumerate(records, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"Row {idx} must be a dict")
        cur = str(row.get("currency", default_currency)).upper().strip()
        currencies.add(cur)
        if len(currencies) > 1:
            raise ValueError(f"Mixed currencies prohibited: {sorted(currencies)}")

    batch_cur = next(iter(currencies))
    if batch_cur in {"KWD", "BHD", "OMR", "JOD", "TND"}:
        places = 3
    elif batch_cur in {"JPY", "KRW"}:
        places = 0
    else:
        places = 2
    q = Decimal("1") if places == 0 else Decimal("1." + "0" * places)
    zero = Decimal("0").quantize(q)
    total_debit = zero
    total_credit = zero
    entries: list[dict[str, Any]] = []

    for idx, row in enumerate(records, start=1):
        try:
            _d = Decimal(_clean_amount_str(row.get("amount")))
            if not _d.is_finite():
                raise ValueError(f"Non-finite amount in row {idx}: {row.get('amount')!r}")
            amt = _d.quantize(q, rounding=ROUND_HALF_UP)
        except (InvalidOperation, AttributeError) as exc:
            raise ValueError(f"Invalid amount in row {idx}: {row.get('amount')!r}") from exc
        if amt <= zero:
            raise ValueError(f"Row {idx} amount must be positive: {amt}")
        ref = str(row.get("id") or row.get("invoice_no") or f"ROW-{idx}").strip()
        desc = str(row.get("description") or row.get("vendor") or f"Entry {ref}").strip()
        dr_acc = str(row.get("debit_account") or debit_account).strip()
        cr_acc = str(row.get("credit_account") or credit_account).strip()
        entries.append({"ref": ref, "account": dr_acc, "debit": str(amt), "credit": str(zero), "description": desc})
        entries.append({"ref": ref, "account": cr_acc, "debit": str(zero), "credit": str(amt), "description": desc})
        total_debit += amt
        total_credit += amt

    return {
        "schema": "journal-batch/v1",
        "source_skill": "data-entry-master",
        "target_skill": "accounting-export",
        "currency": next(iter(currencies)),
        "decimal_places": places,
        "balanced": total_debit == total_credit,
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "entry_count": len(entries),
        "entries": entries,
        "provenance_sha256": _sha256(records),
        "review_required": True,
        "execution_authorized": False,
    }


def run_ocr_to_downstream_pipeline(
    ocr_intake: dict[str, Any],
    *,
    target: str = "accounting",
    form_id: str = "residency_renewal",
    required_fields: list[str] | None = None,
    currency: str = "KWD",
) -> dict[str, Any]:
    """Unified OCR intake -> validation -> accounting batch or Kuwait forms fill payload."""
    normalized = from_ocr_intake(ocr_intake)
    t = str(target or "accounting").strip().lower()
    if t == "accounting":
        rec = dict(normalized.get("record") or {})
        amt = rec.get("amount") or rec.get("amount_kwd") or rec.get("total")
        if not amt:
            raise ValueError("Missing amount field in normalized OCR record for accounting pipeline")
        batch = to_accounting_batch([{
            "invoice_no": rec.get("invoice_no") or rec.get("ref") or "OCR-001",
            "vendor": rec.get("vendor") or rec.get("full_name") or "مورد غير محدد",
            "amount": str(amt),
            "currency": rec.get("currency") or currency,
        }])
        return {
            "schema": "data-entry-master/downstream-pipeline/v1",
            "target": "accounting",
            "normalized": normalized,
            "downstream": batch,
            "review_required": True,
            "execution_authorized": False,
        }
    if t == "kuwait_forms":
        rec = dict(normalized.get("record") or {})
        payload = to_kuwait_forms_payload(
            [{"source": "ocr", "fields": rec}],
            form_id=form_id,
            required_fields=required_fields,
        )
        return {
            "schema": "data-entry-master/downstream-pipeline/v1",
            "target": "kuwait_forms",
            "normalized": normalized,
            "downstream": payload,
            "review_required": True,
            "execution_authorized": False,
        }
    raise ValueError(f"Unsupported pipeline target: {target!r}. Use 'accounting' or 'kuwait_forms'.")


def from_ocr_batch_intake(batch_intake: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Normalize data-entry-master/batch-intake/v1 (from ocr-universal-core) into batch-record/v1."""
    if isinstance(batch_intake, list):
        intakes = batch_intake
    elif isinstance(batch_intake, dict):
        intakes = batch_intake.get("intakes")
        if intakes is None and isinstance(batch_intake.get("records"), list):
            intakes = batch_intake.get("records")
        if not isinstance(intakes, list):
            raise ValueError("batch_intake must contain an 'intakes' list")
    else:
        raise ValueError("batch_intake must be a dict or list of intake dicts")

    normalized_records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warning_count = 0

    for idx, item in enumerate(intakes):
        try:
            rec = from_ocr_intake(item)
            normalized_records.append(rec)
            warning_count += len(rec.get("warnings") or [])
        except Exception as exc:
            errors.append({"index": idx, "error": str(exc)})

    return {
        "schema": "data-entry-master/batch-record/v1",
        "source_skill": "ocr-universal-core",
        "target_skill": "data-entry-master",
        "total_intakes": len(intakes),
        "normalized_count": len(normalized_records),
        "failed_count": len(errors),
        "warning_count": warning_count,
        "records": normalized_records,
        "errors": errors,
        "provenance_sha256": _sha256(batch_intake),
        "review_required": True,
        "execution_authorized": False,
    }


def batch_to_kuwait_forms_payloads(
    records: list[dict[str, Any]] | dict[str, Any],
    form_id: str,
    required_fields: list[str] | None = None,
    user_overrides_by_index: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Map a batch of validated records into kuwait-forms-master/batch-fill-payload/v1."""
    if isinstance(records, dict) and isinstance(records.get("records"), list):
        items = records["records"]
    elif isinstance(records, list):
        items = records
    else:
        raise ValueError("records must be a non-empty list or a batch-record/v1 dict")
    if not items:
        raise ValueError("records must be a non-empty list")
    if not isinstance(form_id, str) or not form_id.strip():
        raise ValueError("form_id is required")

    overrides_map = user_overrides_by_index if isinstance(user_overrides_by_index, dict) else {}
    payloads: list[dict[str, Any]] = []
    valid_count = 0
    invalid_count = 0
    total_conflicts = 0
    total_leave_blank = 0

    for idx, item in enumerate(items):
        if isinstance(item, dict) and isinstance(item.get("records"), list):
            item_records = item["records"]
        elif isinstance(item, list):
            item_records = item
        elif isinstance(item, dict):
            src = item.get("source")
            if not src and item.get("source_skill") == "ocr-universal-core":
                src = "ocr"
            rec_dict = dict(item)
            if src and "source" not in rec_dict:
                rec_dict["source"] = src
            item_records = [rec_dict]
        else:
            raise ValueError(f"Batch item {idx} must be a dict or list of dicts")

        p = to_kuwait_forms_payload(
            item_records,
            form_id=form_id,
            required_fields=required_fields,
            user_overrides=overrides_map.get(idx),
        )
        payloads.append(p)
        vals = p.get("validations") or {}
        has_invalid_id = any(v is False for v in vals.values())
        total_conflicts += len(p.get("conflicts") or [])
        total_leave_blank += len(p.get("leave_blank_fields") or [])
        if has_invalid_id or p.get("conflicts"):
            invalid_count += 1
        else:
            valid_count += 1

    return {
        "schema": "kuwait-forms-master/batch-fill-payload/v1",
        "source_skill": "data-entry-master",
        "target_skill": "kuwait-forms-master",
        "form_id": form_id.strip(),
        "total_records": len(payloads),
        "valid_count": valid_count,
        "invalid_count": invalid_count,
        "total_conflicts": total_conflicts,
        "total_leave_blank": total_leave_blank,
        "payloads": payloads,
        "provenance_sha256": _sha256({"items": items, "form_id": form_id.strip()}),
        "review_required": True,
        "execution_authorized": False,
    }



def run_ocr_batch_to_downstream_pipeline(
    batch_intake: dict[str, Any] | list[dict[str, Any]],
    *,
    target: str = "kuwait_forms",
    form_id: str = "namoudhaj_jawazat",
    required_fields: list[str] | None = None,
    currency: str = "KWD",
) -> dict[str, Any]:
    """Unified batch OCR intake -> batch normalization -> Kuwait forms batch payload or accounting batch."""
    normalized_batch = from_ocr_batch_intake(batch_intake)
    t = str(target or "kuwait_forms").strip().lower()
    if t == "kuwait_forms":
        downstream = batch_to_kuwait_forms_payloads(
            normalized_batch,
            form_id=form_id,
            required_fields=required_fields,
        )
        return {
            "schema": "data-entry-master/batch-downstream-pipeline/v1",
            "target": "kuwait_forms",
            "normalized_batch": normalized_batch,
            "downstream": downstream,
            "review_required": True,
            "execution_authorized": False,
        }
    if t == "accounting":
        rows = []
        for idx, item in enumerate(normalized_batch.get("records") or [], start=1):
            rec = dict(item.get("record") or {})
            amt = rec.get("amount") or rec.get("amount_kwd") or rec.get("total")
            if not amt:
                raise ValueError(f"Missing amount field in batch record {idx} for accounting pipeline")
            rows.append({
                "invoice_no": rec.get("invoice_no") or rec.get("ref") or f"OCR-{idx:03d}",
                "vendor": rec.get("vendor") or rec.get("full_name") or "مورد غير محدد",
                "amount": str(amt),
                "currency": rec.get("currency") or currency,
            })
        downstream = to_accounting_batch(rows, default_currency=currency)
        return {
            "schema": "data-entry-master/batch-downstream-pipeline/v1",
            "target": "accounting",
            "normalized_batch": normalized_batch,
            "downstream": downstream,
            "review_required": True,
            "execution_authorized": False,
        }
    raise ValueError(f"Unsupported batch pipeline target: {target!r}. Use 'kuwait_forms' or 'accounting'.")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import portable_guard

    ap = argparse.ArgumentParser(description="Read-only cross-skill bridge CLI for data-entry-master (v10.9.0)")
    ap.add_argument("input_json", help="Path to input JSON file")
    ap.add_argument(
        "--mode",
        choices=["ocr-intake", "ocr-batch", "kuwait-forms", "kuwait-forms-batch", "accounting"],
        default="ocr-intake",
        help="Bridge transformation mode",
    )
    ap.add_argument("--form-id", default="residency_renewal", help="Target Kuwait form ID (for kuwait-forms modes)")
    ap.add_argument("--required-fields", default="", help="Comma-separated required fields for Leave-Blank policy")
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON")
    args = ap.parse_args(argv)

    dump_kw = {"ensure_ascii": False} if args.compact else {"ensure_ascii": False, "indent": 2}
    try:
        in_path = Path(args.input_json)
        portable_guard.reject_symlink_path(in_path)
        data = json.loads(in_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL", "execution_authorized": False, "error": str(exc)}, **dump_kw))
        return 1

    req_fields = [f.strip() for f in args.required_fields.split(",") if f.strip()] or None
    try:
        if args.mode == "ocr-intake":
            out = from_ocr_intake(data)
        elif args.mode == "ocr-batch":
            out = from_ocr_batch_intake(data)
        elif args.mode == "kuwait-forms":
            recs = data if isinstance(data, list) else (data.get("records") if isinstance(data, dict) and isinstance(data.get("records"), list) else [data])
            out = to_kuwait_forms_payload(recs, form_id=args.form_id, required_fields=req_fields)
        elif args.mode == "kuwait-forms-batch":
            out = batch_to_kuwait_forms_payloads(data, form_id=args.form_id, required_fields=req_fields)
        else:
            recs = data if isinstance(data, list) else (data.get("records") if isinstance(data, dict) else [])
            out = to_accounting_batch(recs)
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "execution_authorized": False, "error": str(exc)}, **dump_kw))
        return 1

    print(json.dumps(out, **dump_kw))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
