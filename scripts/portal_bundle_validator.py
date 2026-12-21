"""Read-only Kuwait government portal submission bundle readiness validator."""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import validate_kuwait

SUPPORTED_PORTALS = {"sahel", "ashal", "moi", "moci", "pifss", "municipality"}
PORTAL_MAX_MB = {
    "sahel": 1.0,
    "moi": 1.0,
    "pifss": 1.0,
    "ashal": 2.0,
    "moci": 2.0,
    "municipality": 2.0,
}
ALLOWED_EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".xbrl", ".xml"}
DANGEROUS_EXTS = {".exe", ".bat", ".cmd", ".sh", ".js", ".ps1", ".vbs", ".msi", ".dll", ".com", ".scr", ".html", ".htm", ".svg", ".php", ".jsp", ".asp", ".aspx", ".py", ".rb", ".pl", ".jar", ".hta"}
CIVIL_ID_RE = re.compile(r"^[23]\d{11}$")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _match_required_attachments(req_list: List[str], atts: Any, label_ar: str) -> Dict[str, Any]:
    att_names = [
        (str(x.get("filename", "")) + " " + str(x.get("label", ""))).lower()
        for x in (atts if isinstance(atts, list) else [])
        if isinstance(x, dict)
    ]
    _kw_groups = [
        (("البطاقة المدنية", "المدنية"), ("civil", "paci", "madani", "مدنية", "مدنيه", "بطاقة", "بطاقه", "هوية", "هويه", "id")),
        (("جواز",), ("passport", "jawaz", "جواز")),
        (("صورة شخصية",), ("photo", "portrait", "صورة", "صوره")),
        (("اعتماد التوقيع", "نموذج التوقيعات", "التوقيعات"), ("sign", "signature", "etimad", "اعتماد", "توقيع")),
        (("عقد الإيجار", "وثيقة الملكية", "الرقم الآلي", "العقار"), ("lease", "rent", "address", "sakan", "deed", "ايجار", "إيجار", "سكن", "عنوان", "ملكية", "ملكيه", "عقار")),
        (("عقد العمل", "إذن العمل"), ("contract", "work_permit", "aqd", "عقد", "اذن", "إذن", "عمل")),
        (("شهادة الراتب", "شهادة راتب", "قرار التعيين"), ("salary", "ratib", "راتب", "تعيين", "خدمة", "خدمه")),
        (("السجل التجاري", "الترخيص التجاري", "التراخيص", "محضر"), ("license", "cr", "commercial", "trukhs", "سجل", "ترخيص", "تراخيص", "تجاري", "محضر", "تأسيس")),
        (("الوكالة", "تفويض"), ("poa", "wakala", "وكالة", "وكاله", "تفويض")),
        (("عقد الزواج", "الميلاد"), ("marriage", "birth", "زواج", "ميلاد")),
        (("التقرير الطبي", "المؤهلات", "فحص"), ("medical", "degree", "report", "طبي", "تقرير", "مؤهل", "فحص")),
        (("رخصة القيادة", "الرخصة"), ("driving", "license", "رخصة", "رخصه", "قيادة", "قياده")),
        (("القرار", "تظلم", "إداري", "رفض"), ("decision", "grievance", "قرار", "تظلم", "رفض")),
        (("براءة ذمة", "مخالصة", "إجازة"), ("clearance", "settlement", "leave", "ذمة", "ذمه", "مخالصة", "مخالصه", "إجازة", "اجازه")),
    ]
    matched_req: List[str] = []
    missing_req: List[str] = []
    for req_item in req_list:
        found = False
        for triggers, hints in _kw_groups:
            if any(t in req_item for t in triggers):
                if any(any(h in fn_s for h in hints) for fn_s in att_names):
                    found = True
                    break
        if found:
            matched_req.append(req_item)
        else:
            missing_req.append(req_item)
    comp_pct = round((len(matched_req) / len(req_list)) * 100.0, 1) if req_list else 100.0
    req_msg = (
        f"يرجى تزويدنا بالمرفقات الناقصة لمعاملة {label_ar} قبل الرفع: " + "، ".join(missing_req) + "."
        if missing_req else ""
    )
    return {
        "required_attachments_ar": req_list,
        "matched_attachments_ar": matched_req,
        "missing_attachments_ar": missing_req,
        "completeness_pct": comp_pct,
        "ready_arabic_request": req_msg,
    }


def validate_portal_bundle(payload: Dict[str, Any], authority: str | None = None, pack: str | None = None) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {
            "status": "FAIL",
            "execution_authorized": False,
            "portal": "",
            "attachments_count": 0,
            "total_size_mb": 0.0,
            "errors": ["invalid_payload_type:expected_object"],
        }
    errors: List[str] = []
    portal = str(payload.get("portal", "")).strip().lower()
    if portal not in SUPPORTED_PORTALS:
        errors.append(f"unsupported_portal:{portal}")

    cid = str(payload.get("civil_id", "")).translate(_AR_DIGITS).strip()
    if not CIVIL_ID_RE.match(cid):
        errors.append("invalid_civil_id")
    else:
        cid_res = validate_kuwait.validate_paci(cid)
        if not cid_res.get("valid", False):
            errors.append("invalid_civil_id_checksum")

    atts = payload.get("attachments") or []
    total_size_mb = 0.0
    seen_filenames: set[str] = set()
    if not isinstance(atts, list) or not atts:
        errors.append("missing_attachments")
    else:
        for idx, a in enumerate(atts, 1):
            if not isinstance(a, dict):
                errors.append(f"att_{idx}_invalid_entry")
                continue
            fn = str(a.get("filename", "")).strip()
            raw_path = str(a.get("path", "")).strip() if a.get("path") is not None else ""

            _pg_root = str(Path(__file__).resolve().parent.parent)
            if _pg_root not in sys.path:
                sys.path.insert(0, _pg_root)
            import portable_guard as _pg
            if not fn or any(tok in fn for tok in ("/", "\\", "..", "\x00")):
                errors.append(f"att_{idx}_unsafe_filename:{fn}")
            else:
                try:
                    _pg.portable_path(fn)
                except ValueError:
                    errors.append(f"att_{idx}_unsafe_filename:{fn}")
                fn_key = fn.lower()
                if fn_key in seen_filenames:
                    errors.append(f"duplicate_filename:{fn}")
                else:
                    seen_filenames.add(fn_key)
            path_unsafe = False
            if raw_path:
                if (
                    Path(raw_path).is_absolute()
                    or raw_path.startswith(("/", "\\"))
                    or bool(re.match(r"^[A-Za-z]:", raw_path))
                    or any(tok in raw_path for tok in ("..", "\x00"))
                ):
                    errors.append(f"att_{idx}_unsafe_path:{raw_path}")
                    path_unsafe = True
            has_sym = bool(
                (raw_path and _pg.has_symlink_in_path(raw_path))
                or (fn and _pg.has_symlink_in_path(fn))
            )
            if has_sym:
                errors.append(f"att_{idx}_symlink_not_allowed")

            suffixes = [s.lower() for s in Path(fn).suffixes]
            ext = suffixes[-1] if suffixes else ""
            if any(s in DANGEROUS_EXTS for s in suffixes):
                errors.append(f"att_{idx}_dangerous_extension:{''.join(suffixes)}")
            elif len(suffixes) > 1 and re.fullmatch(r"\.[a-z0-9]{2,5}", suffixes[-2]) and not re.fullmatch(r"\.v\d+", suffixes[-2]):
                errors.append(f"att_{idx}_double_extension:{''.join(suffixes)}")
            elif ext not in ALLOWED_EXTS:
                errors.append(f"att_{idx}_unsupported_ext:{ext}")

            raw_sz = a.get("size_mb", 0)
            if isinstance(raw_sz, bool):
                errors.append(f"att_{idx}_invalid_size_type:bool")
                continue
            try:
                sz = float(raw_sz)
            except (TypeError, ValueError):
                errors.append(f"att_{idx}_invalid_size:{raw_sz}")
                continue
            portal_limit = PORTAL_MAX_MB.get(portal, 2.0)
            limit = min(1.0, portal_limit) if ext in {".jpg", ".jpeg", ".png"} else portal_limit
            if math.isfinite(sz) and sz > 0:
                total_size_mb += sz
            if not math.isfinite(sz) or sz <= 0 or sz > limit:
                errors.append(f"att_{idx}_size_out_of_bounds:{sz}MB_max_{limit}MB")
            if raw_path and not path_unsafe and not has_sym:
                rp = Path(raw_path)
                if rp.is_file() and not rp.is_symlink():
                    actual_mb = rp.stat().st_size / (1024.0 * 1024.0)
                    if actual_mb <= 0 or actual_mb > limit:
                        errors.append(f"att_{idx}_actual_size_out_of_bounds:{actual_mb:.4f}MB_max_{limit}MB")
                    elif math.isfinite(sz) and sz > 0 and abs(actual_mb - sz) > max(0.05, sz * 0.25):
                        errors.append(f"att_{idx}_size_mismatch:declared_{sz}MB_actual_{actual_mb:.4f}MB")

    out: Dict[str, Any] = {
        "status": "PASS" if not errors else "FAIL",
        "execution_authorized": False,
        "portal": portal,
        "attachments_count": len(atts) if isinstance(atts, list) else 0,
        "total_size_mb": round(total_size_mb, 4),
        "errors": errors,
    }
    auth_q = (authority or (payload.get("authority") if isinstance(payload, dict) else "") or "").strip().lower()
    if auth_q:
        cat_file = Path(__file__).resolve().parent.parent / "references" / "official_kuwait_forms_catalog.json"
        if cat_file.is_file():
            cat = json.loads(cat_file.read_text(encoding="utf-8"))
            for a in cat.get("authorities", []):
                if auth_q in a.get("code", "").lower() or auth_q in a.get("name_ar", "").lower() or auth_q in a.get("name_en", "").lower():
                    rec_p = a.get("recommended_portal", "")
                    req_list = a.get("required_attachments_ar", [])
                    m_info = _match_required_attachments(req_list, atts, str(a.get("name_ar") or ""))
                    out["authority_checklist"] = {
                        "authority_code": a.get("code"),
                        "authority_name_ar": a.get("name_ar"),
                        "recommended_portal": rec_p,
                        "portal_matches_recommended": (portal == rec_p) if rec_p else True,
                        **m_info,
                        "local_vault_template_keys": a.get("local_vault_template_keys", []),
                    }
                    break
    pack_q = (pack or (payload.get("pack") if isinstance(payload, dict) else "") or "").strip()
    if pack_q:
        try:
            _scripts_dir = str(Path(__file__).resolve().parent)
            if _scripts_dir not in sys.path:
                sys.path.insert(0, _scripts_dir)
            import pipeline_v8 as _p8
            p_meta = _p8.TRANSACTION_PACKS.get(pack_q)
            if p_meta:
                req_p = list(p_meta.get("required_attachments_ar") or [])
                pm_info = _match_required_attachments(req_p, atts, str(p_meta.get("label_ar") or pack_q))
                out["pack_checklist"] = {
                    "pack": pack_q,
                    "label_ar": p_meta.get("label_ar", ""),
                    "templates": list(p_meta.get("templates") or []),
                    **pm_info,
                }
            else:
                errors.append(f"unknown_pack:{pack_q}")
                out["status"] = "FAIL"
                out["errors"] = errors
        except Exception as exc:
            errors.append(f"pack_lookup_error:{exc}")
            out["status"] = "FAIL"
            out["errors"] = errors
    return out


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only Kuwait portal bundle validator.")
    ap.add_argument("json_path")
    ap.add_argument("--authority", default=None, help="Authority code or name")
    ap.add_argument("--pack", default=None, help="Transaction pack key")
    ap.add_argument("--compact", action="store_true", help="Compact JSON output")
    args = ap.parse_args(argv)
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
        data = json.loads(portable_guard.reject_symlink_path(args.json_path).read_text(encoding="utf-8"))
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        _emit({"status": "FAIL", "execution_authorized": False, "errors": [f"invalid_input:{exc}"]})
        return 1
    res = validate_portal_bundle(data, authority=args.authority, pack=args.pack)
    _emit(res)
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
