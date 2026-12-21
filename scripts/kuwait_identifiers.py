#!/usr/bin/env python3
"""
kuwait-forms-master v50.0.0 — Standalone Kuwait Identifier Validators.
Deterministic PACI 12-digit Civil ID (Mod-11 + DOB), Kuwait 30-char IBAN (ISO 13616 MOD 97-10 + bank registry),
and Passport number validation.
"""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, Optional

PACI_WEIGHTS = [2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_PACI_12_RE = re.compile(r"\d{12}")
_SEP_CLEAN_RE = re.compile(r"[\s\-]+")
_IBAN_RE = re.compile(r"KW\d{2}[A-Z]{4}[A-Z0-9]{22}")
_PASSPORT_RE = re.compile(r"[A-Z0-9]{6,9}")

KUWAIT_IBAN_BANKS: Dict[str, str] = {
    "NBOK": "بنك الكويت الوطني (NBK)",
    "KFHO": "بيت التمويل الكويتي (بيتك - KFH)",
    "BBYN": "بنك بوبيان",
    "BRGN": "بنك برقان",
    "GULB": "بنك الخليج",
    "COMB": "البنك التجاري الكويتي",
    "ABKK": "البنك الأهلي الكويتي",
    "WRBA": "بنك وربة",
    "KWIB": "بنك الكويت الدولي (KIB)",
    "BKME": "البنك الأهلي المتحد",
    "CBKU": "بنك الكويت المركزي",
    "BBKU": "بنك البحرين والكويت (BBK)",
    "QNBA": "بنك قطر الوطني — الكويت (QNB)",
    "RJHI": "مصرف الراجحي — الكويت",
    "MSHQ": "بنك المشرق — الكويت",
    "NBAD": "بنك أبوظبي الأول — الكويت (FAB)",
    "CITI": "سيتي بنك — الكويت",
    "HSBC": "بنك HSBC — الكويت",
}


def _to_ascii_digits(s: str) -> str:
    return str(s).translate(_DIGIT_TRANS).strip()


def validate_paci(civil_id: str, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    raw = re.sub(r"[\s\-]+", "", _to_ascii_digits(civil_id or ""))
    res: Dict[str, Any] = {"valid": False, "civil_id": raw, "dob": None, "age": None, "error": None}
    if not _PACI_12_RE.fullmatch(raw):
        res["error"] = f"الرقم المدني يجب أن يتكون من 12 رقماً بالضبط (المُدخل: {len(raw)})."
        return res
    century_digit = raw[0]
    if century_digit not in ("2", "3"):
        res["error"] = f"خانة القرن في الرقم المدني غير صالحة ({century_digit})؛ يجب أن تكون 2 أو 3."
        return res
    year = (1900 if century_digit == "2" else 2000) + int(raw[1:3])
    month = int(raw[3:5])
    day = int(raw[5:7])
    try:
        dob = datetime.date(year, month, day)
    except ValueError:
        res["error"] = f"تاريخ الميلاد داخل الرقم المدني غير صالح ({year:04d}-{month:02d}-{day:02d})."
        return res
    total = sum(int(raw[i]) * PACI_WEIGHTS[i] for i in range(11))
    check = 11 - (total % 11)
    if check in (10, 11) or check != int(raw[11]):
        res["error"] = f"فشل رقم التحقق PACI (المتوقع {check}، الموجود {raw[11]})."
        return res
    ref_today = today or datetime.date.today()
    if dob > ref_today:
        res["error"] = f"تاريخ الميلاد داخل الرقم المدني في المستقبل ({dob.isoformat()}) ولا يمكن أن يتجاوز {ref_today.isoformat()}."
        return res
    age = ref_today.year - dob.year - ((ref_today.month, ref_today.day) < (dob.month, dob.day))
    res.update({
        "valid": True,
        "dob": dob.strftime("%d/%m/%Y"),
        "dob_iso": dob.isoformat(),
        "age": age,
    })
    return res


def validate_kuwait_iban(iban_raw: str) -> Dict[str, Any]:
    """Validate Kuwait IBAN (30 chars, KW prefix, ISO 13616 MOD 97-10) and identify bank."""
    cleaned = _SEP_CLEAN_RE.sub("", _to_ascii_digits(str(iban_raw or ""))).upper()
    if not cleaned:
        return {"valid": False, "iban": "", "error": "رقم الآيبان فارغ."}
    if not cleaned.startswith("KW"):
        return {"valid": False, "iban": cleaned, "error": "الآيبان الكويتي يجب أن يبدأ بـ KW."}
    if len(cleaned) != 30 or not _IBAN_RE.fullmatch(cleaned):
        return {"valid": False, "iban": cleaned, "error": f"الآيبان الكويتي يجب أن يكون 30 خانة قياسية (الموجود: {len(cleaned)})."}
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    ok = (int(numeric) % 97) == 1
    bank_code = cleaned[4:8]
    bank_name = KUWAIT_IBAN_BANKS.get(bank_code, f"بنك غير مدرج ({bank_code})")
    return {
        "valid": ok,
        "iban": cleaned,
        "bank_code": bank_code,
        "bank_name_ar": bank_name,
        "error": None if ok else "فشل رقم التحقق الرياضي للآيبان (ISO 13616 MOD 97-10).",
    }


def validate_passport_number(raw: str) -> Dict[str, Any]:
    """Normalize and validate passport number format (6-9 alphanumeric Latin chars)."""
    cleaned = _SEP_CLEAN_RE.sub("", _to_ascii_digits(str(raw or ""))).upper()
    if not cleaned:
        return {"valid": False, "passport_number": "", "error": "رقم جواز السفر فارغ."}
    ok = bool(_PASSPORT_RE.fullmatch(cleaned)) and any(c.isdigit() for c in cleaned)
    return {
        "valid": ok,
        "passport_number": cleaned,
        "error": None if ok else f"صيغة رقم جواز السفر غير قياسية ({cleaned})؛ يُشترط 6-9 أحرف/أرقام لاتينية.",
    }
