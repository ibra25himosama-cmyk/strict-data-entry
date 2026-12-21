#!/usr/bin/env python3
"""
SmartForms v6.3 — Deterministic Kuwait Validation & Normalization Engine
Validates PACI Civil ID (12-digit), ICAO 9303 TD3 MRZ, Kuwait phone numbers,
Kuwait Labor Law 6/2010 bounds, dates, Arabic naming, and governorate spellings.
"""
import argparse
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

PACI_WEIGHTS = [2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
MRZ_WEIGHTS = [7, 3, 1]

JAWZAT_GOV_MAP = {
    "محافظة العاصمة": "محافظة العاصمة",
    "العاصمة": "محافظة العاصمة",
    "محافظة حولي": "محافطة حولي",
    "محافطة حولي": "محافطة حولي",
    "حولي": "محافطة حولي",
    "محافظة الفروانية": "محافطة الفروانية",
    "محافطة الفروانية": "محافطة الفروانية",
    "الفروانية": "محافطة الفروانية",
    "محافظة مبارك الكبير": "محافطة مبارك الكبير",
    "محافطة مبارك الكبير": "محافطة مبارك الكبير",
    "مبارك الكبير": "محافطة مبارك الكبير",
    "محافظة الأحمدي": "محافطة الأحمدي",
    "محافظة الاحمدي": "محافطة الأحمدي",
    "محافطة الأحمدي": "محافطة الأحمدي",
    "الأحمدي": "محافطة الأحمدي",
    "الاحمدي": "محافطة الأحمدي",
    "محافظة الجهراء": "محافطة الجهراء",
    "محافطة الجهراء": "محافطة الجهراء",
    "الجهراء": "محافطة الجهراء",
}

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_FAST_DMY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_WS_RE = re.compile(r"\s+")
_PACI_12_RE = re.compile(r"\d{12}")
_PACI_ADDR_8_RE = re.compile(r"\d{8}")
_YYMMDD_RE = re.compile(r"\d{6}")
_PHONE_CLEAN_RE = re.compile(r"[\s\-\+\(\)]+")
_DASH_US_RE = re.compile(r"[-_]+")
_MD_RE = re.compile(r"\bMD\.?\b", flags=re.IGNORECASE)
_DROP_SUF_RE = re.compile(r"\s*[-–—]\s*\d+\s*$")
_DROP_PRE_RE = re.compile(r"^\s*\d+\s*[-–—]\s*")
_SEP_CLEAN_RE = re.compile(r"[\s\-]+")
_IBAN_RE = re.compile(r"KW\d{2}[A-Z]{4}[A-Z0-9]{22}")
_PASSPORT_RE = re.compile(r"[A-Z0-9]{6,9}")
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
_DATE_SEP_RE = re.compile(r"[\.\s]+")
_NON_DIGIT_RE = re.compile(r"\D")


def to_ascii_digits(s: str) -> str:
    return str(s).translate(ARABIC_DIGITS).strip()


from kuwait_identifiers import validate_paci


def _mrz_char_val(ch: str) -> int:
    if ch == "<":
        return 0
    if "0" <= ch <= "9":
        return ord(ch) - ord("0")
    if "A" <= ch <= "Z":
        return ord(ch) - ord("A") + 10
    raise ValueError(f"Invalid MRZ character: {ch!r}")


def mrz_check_digit(data: str) -> int:
    return sum(_mrz_char_val(c) * MRZ_WEIGHTS[i % 3] for i, c in enumerate(data)) % 10


def parse_mrz_td3(line1: str, line2: str, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    l1 = _WS_RE.sub("", (line1 or "").upper())
    l2 = _WS_RE.sub("", (line2 or "").upper())
    res: Dict[str, Any] = {"valid": False, "errors": [], "warnings": [], "fields": {}}
    if len(l1) != 44 or len(l2) != 44:
        res["errors"].append(f"طول سطري MRZ TD3 يجب أن يكون 44 حرفاً لكل سطر (الحالي: {len(l1)}, {len(l2)}).")
        return res
    doc_type = l1[0:2].replace("<", "")
    issuing = l1[2:5].replace("<", "")
    names_raw = l1[5:44]
    parts = names_raw.split("<<", 1)
    surname = parts[0].replace("<", " ").strip()
    given = parts[1].replace("<", " ").strip() if len(parts) > 1 else ""

    pass_no_raw = l2[0:9]
    pass_cd = l2[9]
    nat = l2[10:13].replace("<", "")
    dob_raw = l2[13:19]
    dob_cd = l2[19]
    sex = l2[20]
    if sex not in ("M", "F", "<"):
        res["errors"].append(f"رمز الجنس في MRZ غير صالح ({sex})؛ القيم المسموحة: M أو F أو <.")
    exp_raw = l2[21:27]
    exp_cd = l2[27]
    personal_raw = l2[28:42]
    personal_cd = l2[42]
    comp_cd = l2[43]

    checks = [
        ("رقم الجواز", pass_no_raw, pass_cd),
        ("تاريخ الميلاد", dob_raw, dob_cd),
        ("تاريخ الانتهاء", exp_raw, exp_cd),
    ]
    if personal_raw.replace("<", "") or personal_cd.isdigit():
        checks.append(("الرقم الشخصي", personal_raw, personal_cd))
    comp_str = l2[0:10] + l2[13:20] + l2[21:43]
    checks.append(("التحقق الشامل", comp_str, comp_cd))

    for label, field_str, cd_char in checks:
        try:
            expected_cd = mrz_check_digit(field_str)
        except ValueError as exc:
            res["errors"].append(f"محرف غير صالح في MRZ لحقل ({label}): {exc}")
            continue
        if not cd_char.isdigit() or expected_cd != int(cd_char):
            res["errors"].append(f"فشل رقم التحقق في MRZ لحقل ({label}).")

    ref_today = today or datetime.date.today()

    def _parse_yymmdd(yymmdd: str, is_expiry: bool) -> Optional[datetime.date]:
        if not _YYMMDD_RE.fullmatch(yymmdd):
            return None
        yy, mm, dd = int(yymmdd[0:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
        if is_expiry:
            yyyy = 2000 + yy if yy <= 79 else 1900 + yy
        else:
            cur_yy = ref_today.year % 100
            yyyy = 2000 + yy if yy <= cur_yy else 1900 + yy
        try:
            return datetime.date(yyyy, mm, dd)
        except ValueError:
            return None

    dob = _parse_yymmdd(dob_raw, is_expiry=False)
    exp = _parse_yymmdd(exp_raw, is_expiry=True)
    if dob is None:
        res["errors"].append("تاريخ الميلاد في MRZ غير صالح.")
    if exp is None:
        res["errors"].append("تاريخ الانتهاء في MRZ غير صالح.")
    else:
        days_left = (exp - ref_today).days
        if days_left < 0:
            res["warnings"].append(f"الجواز منتهي الصلاحية منذ {abs(days_left)} يوماً ({exp.strftime('%d/%m/%Y')}).")
        elif days_left < 180:
            res["warnings"].append(f"صلاحية الجواز أقل من 6 أشهر (متبقي {days_left} يوماً حتى {exp.strftime('%d/%m/%Y')}).")

    res["fields"] = {
        "doc_type": doc_type,
        "issuing_country": issuing,
        "surname": surname,
        "given_names": given,
        "full_name_en": clean_name(f"{given} {surname}"),
        "passport_no": pass_no_raw.replace("<", ""),
        "nationality_code": nat,
        "dob": dob.strftime("%d/%m/%Y") if dob else None,
        "sex": "ذكر" if sex == "M" else ("أنثى" if sex == "F" else sex),
        "expiry_date": exp.strftime("%d/%m/%Y") if exp else None,
        "expiry_days_left": (exp - ref_today).days if exp else None,
    }
    res["valid"] = len(res["errors"]) == 0
    return res




def parse_mrz_td1(line1: str, line2: str, line3: str, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Parse & deterministically verify ICAO 9303 TD1 (3 lines x 30 chars, e.g., Kuwait Civil ID / Residency)."""
    l1 = _WS_RE.sub("", (line1 or "").upper())
    l2 = _WS_RE.sub("", (line2 or "").upper())
    l3 = _WS_RE.sub("", (line3 or "").upper())
    res: Dict[str, Any] = {"valid": False, "errors": [], "warnings": [], "fields": {}}
    if len(l1) != 30 or len(l2) != 30 or len(l3) != 30:
        res["errors"].append(f"طول أسطر MRZ TD1 يجب أن يكون 30 حرفاً لكل سطر (الحالي: {len(l1)}, {len(l2)}, {len(l3)}).")
        return res

    doc_type = l1[0:2].replace("<", "")
    issuing = l1[2:5].replace("<", "")
    doc_no_raw = l1[5:14]
    doc_cd = l1[14]
    opt1 = l1[15:30]

    dob_raw = l2[0:6]
    dob_cd = l2[6]
    sex = l2[7]
    exp_raw = l2[8:14]
    exp_cd = l2[14]
    nat = l2[15:18].replace("<", "")
    opt2 = l2[18:29]
    comp_cd = l2[29]

    parts = l3.split("<<", 1)
    surname = parts[0].replace("<", " ").strip()
    given = parts[1].replace("<", " ").strip() if len(parts) > 1 else ""

    comp_str = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
    checks = [
        ("رقم الوثيقة", doc_no_raw, doc_cd),
        ("تاريخ الميلاد", dob_raw, dob_cd),
        ("تاريخ الانتهاء", exp_raw, exp_cd),
        ("التحقق الشامل", comp_str, comp_cd),
    ]
    for label, field_str, cd_char in checks:
        try:
            expected_cd = mrz_check_digit(field_str)
        except ValueError as exc:
            res["errors"].append(f"محرف غير صالح في MRZ TD1 لحقل ({label}): {exc}")
            continue
        if not cd_char.isdigit() or expected_cd != int(cd_char):
            res["errors"].append(f"فشل رقم التحقق في MRZ TD1 لحقل ({label}).")

    ref_today = today or datetime.date.today()

    def _parse_yymmdd(yymmdd: str, is_expiry: bool) -> Optional[datetime.date]:
        if not _YYMMDD_RE.fullmatch(yymmdd):
            return None
        yy, mm, dd = int(yymmdd[0:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
        if is_expiry:
            yyyy = 2000 + yy if yy <= 79 else 1900 + yy
        else:
            cur_yy = ref_today.year % 100
            yyyy = 2000 + yy if yy <= cur_yy else 1900 + yy
        try:
            return datetime.date(yyyy, mm, dd)
        except ValueError:
            return None

    dob = _parse_yymmdd(dob_raw, is_expiry=False)
    exp = _parse_yymmdd(exp_raw, is_expiry=True)
    if dob is None:
        res["errors"].append("تاريخ الميلاد في MRZ TD1 غير صالح.")
    if exp is None:
        res["errors"].append("تاريخ الانتهاء في MRZ TD1 غير صالح.")
    else:
        days_left = (exp - ref_today).days
        if days_left < 0:
            res["warnings"].append(f"البطاقة/الإقامة منتهية الصلاحية منذ {abs(days_left)} يوماً ({exp.strftime('%d/%m/%Y')}).")
        elif days_left <= 30:
            res["warnings"].append(f"البطاقة/الإقامة تنتهي قريباً جداً (متبقي {days_left} يوماً حتى {exp.strftime('%d/%m/%Y')}).")

    # Detect 12-digit Kuwait PACI Civil ID inside opt1/opt2/doc_no
    civil_id = None
    for chunk in (opt1, opt2, doc_no_raw + opt1):
        for m12 in re.findall(r"\d{12}", chunk):
            if validate_paci(m12, today=ref_today).get("valid"):
                civil_id = m12
                break
        if civil_id:
            break

    res["fields"] = {
        "doc_type": doc_type,
        "issuing_country": issuing,
        "document_no": doc_no_raw.replace("<", ""),
        "civil_id": civil_id,
        "surname": surname,
        "given_names": given,
        "full_name_en": clean_name(f"{given} {surname}"),
        "nationality_code": nat,
        "dob": dob.strftime("%d/%m/%Y") if dob else None,
        "sex": "ذكر" if sex == "M" else ("أنثى" if sex == "F" else sex),
        "expiry_date": exp.strftime("%d/%m/%Y") if exp else None,
        "expiry_days_left": (exp - ref_today).days if exp else None,
    }
    res["valid"] = len(res["errors"]) == 0
    return res




def parse_mrz_mrv(line1: str, line2: str, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Parse & deterministically verify ICAO 9303 MRV-A (2x44) and MRV-B (2x36) Visas."""
    l1 = _WS_RE.sub("", (line1 or "").upper())
    l2 = _WS_RE.sub("", (line2 or "").upper())
    res: Dict[str, Any] = {"valid": False, "format": None, "errors": [], "warnings": [], "fields": {}}
    if len(l1) == 44 and len(l2) == 44 and l1.startswith("V"):
        fmt = "MRV-A"
        opt_end = 44
    elif len(l1) == 36 and len(l2) == 36 and l1.startswith("V"):
        fmt = "MRV-B"
        opt_end = 36
    else:
        res["errors"].append(f"صيغة MRV غير صالحة؛ المتوقع MRV-A (2x44) أو MRV-B (2x36) وتبدأ بـ V (الحالي: {len(l1)}, {len(l2)}).")
        return res

    res["format"] = fmt
    doc_type = l1[0:2].replace("<", "")
    issuing = l1[2:5].replace("<", "")
    names_raw = l1[5:]
    parts = names_raw.split("<<", 1)
    surname = parts[0].replace("<", " ").strip()
    given = parts[1].replace("<", " ").strip() if len(parts) > 1 else ""

    visa_no_raw = l2[0:9]
    visa_cd = l2[9]
    nat = l2[10:13].replace("<", "")
    dob_raw = l2[13:19]
    dob_cd = l2[19]
    sex = l2[20]
    exp_raw = l2[21:27]
    exp_cd = l2[27]
    opt_data = l2[28:opt_end].replace("<", "")

    for label, field_str, cd_char in (
        ("رقم التأشيرة", visa_no_raw, visa_cd),
        ("تاريخ الميلاد", dob_raw, dob_cd),
        ("تاريخ الانتهاء", exp_raw, exp_cd),
    ):
        try:
            expected_cd = mrz_check_digit(field_str)
        except ValueError as exc:
            res["errors"].append(f"محرف غير صالح في {fmt} لحقل ({label}): {exc}")
            continue
        if not cd_char.isdigit() or expected_cd != int(cd_char):
            res["errors"].append(f"فشل رقم التحقق في {fmt} لحقل ({label}).")

    ref_today = today or datetime.date.today()

    def _parse_yymmdd(yymmdd: str, is_expiry: bool) -> Optional[datetime.date]:
        if not _YYMMDD_RE.fullmatch(yymmdd):
            return None
        yy, mm, dd = int(yymmdd[0:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
        yyyy = (2000 + yy if yy <= 79 else 1900 + yy) if is_expiry else (2000 + yy if yy <= (ref_today.year % 100) else 1900 + yy)
        try:
            return datetime.date(yyyy, mm, dd)
        except ValueError:
            return None

    dob = _parse_yymmdd(dob_raw, is_expiry=False)
    exp = _parse_yymmdd(exp_raw, is_expiry=True)
    if dob is None:
        res["errors"].append(f"تاريخ الميلاد في {fmt} غير صالح.")
    if exp is None:
        res["errors"].append(f"تاريخ الانتهاء في {fmt} غير صالح.")
    else:
        days_left = (exp - ref_today).days
        if days_left < 0:
            res["warnings"].append(f"التأشيرة منتهية الصلاحية منذ {abs(days_left)} يوماً ({exp.strftime('%d/%m/%Y')}).")

    res["fields"] = {
        "doc_type": doc_type,
        "issuing_country": issuing,
        "visa_no": visa_no_raw.replace("<", ""),
        "surname": surname,
        "given_names": given,
        "full_name_en": clean_name(f"{given} {surname}"),
        "nationality_code": nat,
        "dob": dob.strftime("%d/%m/%Y") if dob else None,
        "sex": "ذكر" if sex == "M" else ("أنثى" if sex == "F" else sex),
        "expiry_date": exp.strftime("%d/%m/%Y") if exp else None,
        "optional_data": opt_data,
    }
    res["valid"] = len(res["errors"]) == 0
    return res


def check_passport_expiry(expiry_str: str, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    ref_today = today or datetime.date.today()
    dt = parse_date(expiry_str)
    if not dt:
        return {"valid": False, "status": "invalid_date", "warning": f"تعذر قراءة تاريخ انتهاء الجواز: {expiry_str}"}
    days_left = (dt - ref_today).days
    if days_left < 0:
        return {"valid": True, "status": "expired", "days_left": days_left,
                "warning": f"الجواز منتهي الصلاحية ({dt.strftime('%d/%m/%Y')})."}
    if days_left < 180:
        return {"valid": True, "status": "expiring_soon", "days_left": days_left,
                "warning": f"تبقى لصلاحية الجواز أقل من 6 أشهر ({days_left} يوماً حتى {dt.strftime('%d/%m/%Y')})."}
    return {"valid": True, "status": "ok", "days_left": days_left, "warning": None}


_TEXT_MONTH_MAP: Dict[str, int] = {
    "يناير": 1, "كانون الثاني": 1, "جانفي": 1, "jan": 1, "january": 1,
    "فبراير": 2, "شباط": 2, "فيفري": 2, "feb": 2, "february": 2,
    "مارس": 3, "آذار": 3, "اذار": 3, "mar": 3, "march": 3,
    "أبريل": 4, "ابريل": 4, "نيسان": 4, "أفريل": 4, "apr": 4, "april": 4,
    "مايو": 5, "أيار": 5, "ايار": 5, "ماي": 5, "may": 5,
    "يونيو": 6, "حزيران": 6, "جوان": 6, "jun": 6, "june": 6,
    "يوليو": 7, "تموز": 7, "جويلية": 7, "jul": 7, "july": 7,
    "أغسطس": 8, "اغسطس": 8, "آب": 8, "اب": 8, "أوت": 8, "aug": 8, "august": 8,
    "سبتمبر": 9, "أيلول": 9, "ايلول": 9, "sep": 9, "sept": 9, "september": 9,
    "أكتوبر": 10, "اكتوبر": 10, "تشرين الأول": 10, "تشرين الاول": 10, "oct": 10, "october": 10,
    "نوفمبر": 11, "تشرين الثاني": 11, "nov": 11, "november": 11,
    "ديسمبر": 12, "كانون الأول": 12, "كانون الاول": 12, "dec": 12, "december": 12,
}
_TEXT_DATE_RE = re.compile(r"^(\d{1,2})[\s\-/]+([\u0600-\u06FFA-Za-z]+(?:\s+[\u0600-\u06FF]+)?)[\s,\-/]+(\d{4})$")


def parse_date(s: str) -> Optional[datetime.date]:
    if not s:
        return None
    s = to_ascii_digits(s)
    m = _FAST_DMY_RE.match(s)
    if m:
        try:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    mt = _TEXT_DATE_RE.match(_WS_RE.sub(" ", s.strip()))
    if mt:
        mon = _TEXT_MONTH_MAP.get(mt.group(2).strip().lower())
        if mon:
            try:
                return datetime.date(int(mt.group(3)), mon, int(mt.group(1)))
            except ValueError:
                return None
    return None


def validate_kuwait_phone(phone: str) -> Dict[str, Any]:
    raw = _PHONE_CLEAN_RE.sub("", to_ascii_digits(phone or ""))
    if raw.startswith("00965"):
        raw = raw[5:]
    elif raw.startswith("965") and len(raw) == 11:
        raw = raw[3:]
    if not _PACI_ADDR_8_RE.fullmatch(raw):
        return {"valid": False, "phone": raw, "error": "رقم الهاتف الكويتي يجب أن يتكون من 8 أرقام."}
    if raw[0] in ("5", "6", "9"):
        return {"valid": True, "phone": raw, "type": "mobile", "error": None}
    if raw[0] == "2":
        return {"valid": True, "phone": raw, "type": "landline", "error": None}
    return {"valid": False, "phone": raw, "error": f"بادئة الهاتف الكويتي غير معتادة ({raw[0]})."}


def validate_labor_contract(probation_days: Optional[int] = None, annual_leave_days: Optional[int] = None) -> List[str]:
    warnings: List[str] = []
    if probation_days is not None:
        if isinstance(probation_days, bool) or not isinstance(probation_days, (int, float)):
            warnings.append(f"قيمة فترة التجربة غير صالحة ({probation_days!r})؛ يجب إدخال عدد أيام صحيح غير سالب.")
        elif probation_days < 0:
            warnings.append(f"فترة التجربة ({probation_days} يوم) لا يمكن أن تكون سالبة.")
        elif probation_days > 100:
            warnings.append(f"فترة التجربة ({probation_days} يوم) تتجاوز الحد الأقصى في قانون العمل 6/2010 (100 يوم عمل).")
    if annual_leave_days is not None:
        if isinstance(annual_leave_days, bool) or not isinstance(annual_leave_days, (int, float)):
            warnings.append(f"قيمة الإجازة السنوية غير صالحة ({annual_leave_days!r})؛ يجب إدخال عدد أيام صحيح غير سالب.")
        elif annual_leave_days < 0:
            warnings.append(f"الإجازة السنوية ({annual_leave_days} يوم) لا يمكن أن تكون سالبة.")
        elif annual_leave_days < 30:
            warnings.append(f"الإجازة السنوية ({annual_leave_days} يوم) أقل من الحد الأدنى في قانون العمل 6/2010 (30 يوماً).")
    return warnings


def clean_name(name: str, is_bangladesh: bool = False) -> str:
    if not name:
        return ""
    s = _DASH_US_RE.sub(" ", str(name))
    s = _WS_RE.sub(" ", s).strip()
    if is_bangladesh:
        s = _MD_RE.sub("ام دي", s)
    return s


def strip_dropdown_code(val: str) -> str:
    if not val:
        return ""
    s = str(val).strip()
    if s.startswith("---"):
        return ""
    s = _DROP_SUF_RE.sub("", s)
    s = _DROP_PRE_RE.sub("", s)
    return s.strip()


def normalize_jawazat_governorate(gov: str) -> str:
    if not gov:
        return ""
    g = _WS_RE.sub(" ", str(gov).strip())
    return JAWZAT_GOV_MAP.get(g, g)


def validate_paci_address(paci_no: str) -> Dict[str, Any]:
    """Validate 8-digit Kuwait PACI Automated Address Number (الرقم الآلي للعنوان)."""
    raw = _SEP_CLEAN_RE.sub("", to_ascii_digits(paci_no or ""))
    ok = bool(_PACI_ADDR_8_RE.fullmatch(raw))
    return {
        "valid": ok,
        "paci_number": raw,
        "error": None if ok else f"الرقم الآلي للعنوان يجب أن يتكون من 8 أرقام بالضبط (المُدخل: {len(raw)}).",
    }


def check_residency_expiry(expiry_str: str, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Evaluate Kuwait residency / Civil ID expiry status."""
    ref_today = today or datetime.date.today()
    dt = parse_date(expiry_str)
    if not dt:
        return {"valid": False, "status": "invalid_date", "warning": f"تعذر قراءة تاريخ انتهاء الإقامة: {expiry_str}"}
    days_left = (dt - ref_today).days
    if days_left < 0:
        return {"valid": True, "status": "expired", "days_left": days_left,
                "warning": f"الإقامة منتهية الصلاحية منذ {abs(days_left)} يوماً ({dt.strftime('%d/%m/%Y')})."}
    if days_left <= 30:
        return {"valid": True, "status": "urgent", "days_left": days_left,
                "warning": f"الإقامة تنتهي قريباً جداً (متبقي {days_left} يوماً حتى {dt.strftime('%d/%m/%Y')})."}
    if days_left <= 90:
        return {"valid": True, "status": "expiring_soon", "days_left": days_left,
                "warning": f"الإقامة تنتهي خلال أقل من 90 يوماً ({days_left} يوماً حتى {dt.strftime('%d/%m/%Y')})."}
    return {"valid": True, "status": "ok", "days_left": days_left, "warning": None}


from kuwait_identifiers import KUWAIT_IBAN_BANKS


from kuwait_identifiers import validate_kuwait_iban


from kuwait_identifiers import validate_passport_number


# format_kwd_amount re-exported from kuwait_tafqeet


def normalize_kuwait_date(raw: Any) -> Dict[str, Any]:
    """Normalize any date string (Arabic/Latin digits, ISO/DMY/dots/dashes) to official DD/MM/YYYY + ISO."""
    s = to_ascii_digits(str(raw or "")).strip()
    if not s:
        return {"valid": False, "error": "التاريخ فارغ."}
    s_norm = _DATE_SEP_RE.sub("/", s).replace("-", "/")
    d = parse_date(s_norm) or parse_date(s)
    if not d:
        return {"valid": False, "raw": s, "error": f"صيغة تاريخ غير صالحة أو غير موجودة في التقويم: {s}"}
    return {
        "valid": True,
        "dmy": d.strftime("%d/%m/%Y"),
        "iso": d.strftime("%Y-%m-%d"),
        "year": d.year,
        "month": d.month,
        "day": d.day,
    }


def calculate_kuwait_leave_days(start_raw: Any, end_raw: Any) -> Dict[str, Any]:
    """Calculate inclusive leave duration between two dates with Kuwait Labor Law 6/2010 checks."""
    s_info = normalize_kuwait_date(start_raw)
    e_info = normalize_kuwait_date(end_raw)
    if not s_info["valid"]:
        return {"valid": False, "error": f"تاريخ بداية الإجازة غير صالح: {start_raw}"}
    if not e_info["valid"]:
        return {"valid": False, "error": f"تاريخ نهاية الإجازة غير صالح: {end_raw}"}
    d1 = datetime.date(s_info["year"], s_info["month"], s_info["day"])
    d2 = datetime.date(e_info["year"], e_info["month"], e_info["day"])
    if d2 < d1:
        return {"valid": False, "error": f"تاريخ نهاية الإجازة ({e_info['dmy']}) يسبق تاريخ البداية ({s_info['dmy']})."}
    days = (d2 - d1).days + 1
    warning = f"مدة الإجازة ({days} يوماً) تتجاوز الرصيد السنوي القياسي (30 يوماً) وفق قانون العمل 6/2010." if days > 30 else None
    return {
        "valid": True,
        "start_dmy": s_info["dmy"],
        "end_dmy": e_info["dmy"],
        "days": days,
        "warning": warning,
    }


_SF_PERSIAN_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_SF_BIDI_KASHIDA_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff\u0640]+")


def normalize_arabic_form_text(text: str, ascii_digits: bool = True) -> Dict[str, Any]:
    """
    تنظيف وتطبيع النصوص العربية قبل تعبئة النماذج الكويتية (إزالة الكشيدة ورموز الاتجاه الخفية وتوحيد الأرقام والمسافات).
    """
    raw = text or ""
    cleaned = _SF_BIDI_KASHIDA_RE.sub("", raw)
    if ascii_digits:
        cleaned = to_ascii_digits(cleaned).translate(_SF_PERSIAN_TRANS)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    return {"valid": bool(cleaned), "normalized": cleaned, "changed": cleaned != raw.strip()}


from kuwait_fees import calculate_kuwait_residency_fees

_UNIFORM_9_RE = re.compile(r"^\d{9}$")
_MOCI_CR_RE = re.compile(r"^\d{4,10}$")
_MOCI_LIC_RE = re.compile(r"^[A-Z0-9/]{4,20}$")
_PAM_FILE_RE = re.compile(r"^\d{5,12}$")
_PIFSS_NO_RE = re.compile(r"^\d{6,12}$")

KUWAIT_RESIDENCY_ARTICLES = {
    "1": {"label_ar": "مادة 1 — دبلوماسي/هيئة دبلوماسية", "jawazat_value": "1", "requires_sponsor": False},
    "14": {"label_ar": "مادة 14 — إقامة مؤقتة", "jawazat_value": "14", "requires_sponsor": True},
    "17": {"label_ar": "مادة 17 — قطاع حكومي", "jawazat_value": "17", "requires_sponsor": True},
    "18": {"label_ar": "مادة 18 — قطاع أهلي", "jawazat_value": "18", "requires_sponsor": True},
    "19": {"label_ar": "مادة 19 — شريك/مستثمر أجنبي", "jawazat_value": "19", "requires_sponsor": False},
    "20": {"label_ar": "مادة 20 — عمالة منزلية", "jawazat_value": "20", "requires_sponsor": True},
    "22": {"label_ar": "مادة 22 — التحاق بعائل", "jawazat_value": "22", "requires_sponsor": True},
    "23": {"label_ar": "مادة 23 — دراسة", "jawazat_value": "23", "requires_sponsor": True},
    "24": {"label_ar": "مادة 24 — كفيل نفسه", "jawazat_value": "24", "requires_sponsor": False},
}


def validate_kuwait_uniform_number(raw: Any) -> Dict[str, Any]:
    """Validate 9-digit Kuwait MOI/PACI Unified Number (الرقم الموحد)."""
    cleaned = _SEP_CLEAN_RE.sub("", to_ascii_digits(str(raw or "")))
    ok = bool(_UNIFORM_9_RE.fullmatch(cleaned))
    return {
        "valid": ok,
        "uniform_number": cleaned,
        "error": None if ok else f"الرقم الموحد الكويتي القياسي يتكون من 9 أرقام بالضبط (المُدخل: {len(cleaned)}).",
    }


def validate_residency_article(article: Any) -> Dict[str, Any]:
    """Validate Kuwait residency article (1, 14, 17, 18, 19, 20, 22, 23, 24) and return official metadata."""
    raw_s = to_ascii_digits(str(article or "")).strip()
    m = re.fullmatch(r"(?:(?:ال)?مادة|article|art\.?)?[\s\-_]*(\d+)", raw_s, re.IGNORECASE)
    art = m.group(1) if m else ""
    meta = KUWAIT_RESIDENCY_ARTICLES.get(art)
    if not meta:
        return {
            "valid": False,
            "article": art,
            "error": f"مادة الإقامة غير معتمدة ({article})؛ المواد المعتمدة: {', '.join(KUWAIT_RESIDENCY_ARTICLES.keys())}.",
        }
    return {
        "valid": True,
        "article": art,
        "label_ar": meta["label_ar"],
        "jawazat_value": meta["jawazat_value"],
        "requires_sponsor": meta["requires_sponsor"],
        "error": None,
    }


def validate_moci_cr(raw: Any) -> Dict[str, Any]:
    """Validate Kuwait MOCI Commercial Registration number (رقم السجل التجاري)."""
    cleaned = _SEP_CLEAN_RE.sub("", to_ascii_digits(str(raw or "")))
    ok = bool(_MOCI_CR_RE.fullmatch(cleaned))
    return {
        "valid": ok,
        "cr_no": cleaned,
        "error": None if ok else f"رقم السجل التجاري يجب أن يتكون من 4 إلى 10 أرقام (المُدخل: {cleaned or 'فارغ'}).",
    }


def validate_moci_license(raw: Any) -> Dict[str, Any]:
    """Validate Kuwait MOCI Commercial License number (رقم الترخيص التجاري، مثل 1234/2024)."""
    cleaned = _SEP_CLEAN_RE.sub("", to_ascii_digits(str(raw or ""))).upper()
    ok = bool(_MOCI_LIC_RE.fullmatch(cleaned)) and any(ch.isdigit() for ch in cleaned)
    return {
        "valid": ok,
        "license_no": cleaned,
        "error": None if ok else f"صيغة رقم الترخيص التجاري غير قياسية ({cleaned or 'فارغ'}).",
    }


def validate_pam_file_number(raw: Any) -> Dict[str, Any]:
    """Validate Kuwait PAM / Ashal Employer File Number (رقم ملف القوى العاملة)."""
    cleaned = _SEP_CLEAN_RE.sub("", to_ascii_digits(str(raw or "")))
    ok = bool(_PAM_FILE_RE.fullmatch(cleaned))
    return {
        "valid": ok,
        "file_number": cleaned,
        "error": None if ok else f"رقم ملف القوى العاملة يجب أن يتكون من 5 إلى 12 رقماً (المُدخل: {len(cleaned)}).",
    }


def validate_pifss_number(raw: Any) -> Dict[str, Any]:
    """Validate Kuwait PIFSS Insured / Employer Registration Number (رقم التأمينات الاجتماعية)."""
    cleaned = _SEP_CLEAN_RE.sub("", to_ascii_digits(str(raw or "")))
    ok = bool(_PIFSS_NO_RE.fullmatch(cleaned))
    return {
        "valid": ok,
        "pifss_number": cleaned,
        "error": None if ok else f"رقم التأمينات الاجتماعية يجب أن يتكون من 6 إلى 12 رقماً (المُدخل: {len(cleaned)}).",
    }


def parse_kuwait_qr_payload(qr_text: str) -> Dict[str, Any]:
    """
    Parse structured Kuwait Mobile ID (هويتي) / Sahel (سهل) / PACI Civil ID QR payloads:
      - Plain JSON objects (Arabic & English keys)
      - Base64-encoded JSON payloads
      - URL query strings (?cid=...&passport=...&exp=...)
      - Key:Value / Key=Value pipe, semicolon, comma, or newline delimited payloads
    """
    import base64
    from urllib.parse import parse_qs, urlparse

    out: Dict[str, Any] = {}
    s = (qr_text or "").strip()
    if not s:
        return out

    key_aliases = (
        ("civil_id", ("civil_id", "civilid", "cid", "paci", "الرقم_المدني", "الرقم المدني", "مدني")),
        ("passport_no", ("passport_no", "passportno", "passport", "passno", "رقم_الجواز", "رقم الجواز")),
        ("full_name_en", ("full_name_en", "name_en", "englishname", "name", "fullname")),
        ("arabic_name", ("arabic_name", "name_ar", "arabicname", "الاسم", "الاسم العربي")),
        ("expiry_date", ("expiry_date", "expirydate", "residency_expiry", "exp", "expiry", "تاريخ_الانتهاء", "تاريخ الانتهاء")),
        ("uniform_number", ("uniform_number", "uniformno", "ref", "الرقم_الموحد", "الرقم الموحد")),
        ("paci_number", ("paci_number", "pacino", "address_no", "الرقم_الآلي", "الرقم الآلي")),
        ("nationality", ("nationality", "nat", "الجنسية")),
    )

    def _absorb_dict(obj: Dict[str, Any]) -> None:
        lower_map = {str(k).strip().lower(): v for k, v in obj.items()}
        for k_dst, aliases in key_aliases:
            if k_dst in out:
                continue
            for al in aliases:
                v = lower_map.get(al.lower())
                if isinstance(v, list):
                    v = v[0] if v else None
                if v is not None and str(v).strip():
                    val_s = to_ascii_digits(str(v).strip())
                    if k_dst == "expiry_date":
                        dn = normalize_kuwait_date(val_s)
                        if dn.get("valid"):
                            out[k_dst] = dn["dmy"]
                    else:
                        out[k_dst] = val_s
                    break

    # 1. Try JSON directly
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                _absorb_dict(obj)
        except Exception:
            pass

    # 2. Try Base64-encoded JSON (common in Hawyti / Sahel QR)
    if not out and re.fullmatch(r"[A-Za-z0-9+/=_-]{16,}", s):
        try:
            padded = s + "=" * ((4 - len(s) % 4) % 4)
            decoded = base64.b64decode(padded.replace("-", "+").replace("_", "/")).decode("utf-8", errors="ignore").strip()
            if decoded.startswith("{") and decoded.endswith("}"):
                obj = json.loads(decoded)
                if isinstance(obj, dict):
                    _absorb_dict(obj)
        except Exception:
            pass

    # 3. Try URL query string
    if not out and ("?" in s and ("http://" in s.lower() or "https://" in s.lower() or "=" in s.split("?", 1)[1])):
        try:
            parsed_url = urlparse(s)
            qs = parse_qs(parsed_url.query)
            if qs:
                _absorb_dict(qs)
        except Exception:
            pass

    # 4. Try delimited Key:Value or Key=Value (English & Arabic keys)
    if not out:
        kv_pairs: Dict[str, str] = {}
        for m in re.finditer(r"([A-Za-z_\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+)?)\s*[:=]\s*([^|;,\n]+)", s):
            kv_pairs[m.group(1).strip()] = m.group(2).strip()
        if kv_pairs:
            _absorb_dict(kv_pairs)

    # Validate critical extracted identifiers
    if "civil_id" in out and not validate_paci(out["civil_id"]).get("valid"):
        out.pop("civil_id", None)
    if "uniform_number" in out and not validate_kuwait_uniform_number(out["uniform_number"]).get("valid"):
        out.pop("uniform_number", None)
    if "paci_number" in out and not validate_paci_address(out["paci_number"]).get("valid"):
        out.pop("paci_number", None)
    return out




# ---------------------------------------------------------------------------
# Kuwaiti Dinar Tafqeet (Arabic & English), Hijri <-> Gregorian & Civil ID Back Parser
# ---------------------------------------------------------------------------

from kuwait_tafqeet import (
    _AR_HUNDREDS,
    _AR_ONES,
    _AR_TEENS,
    _AR_TENS,
    _EN_ONES,
    _EN_TENS,
    _int_to_arabic,
    _int_to_english,
    format_kwd_amount,
    tafqeet_kwd,
)


_HIJRI_MONTHS_AR = [
    "", "محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة",
    "رجب", "شعبان", "رمضان", "شوال", "ذو القعدة", "ذو الحجة",
]


def _greg_to_jdn(y: int, m: int, d: int) -> int:
    a = (14 - m) // 12
    y2 = y + 4800 - a
    m2 = m + 12 * a - 3
    return d + (153 * m2 + 2) // 5 + 365 * y2 + y2 // 4 - y2 // 100 + y2 // 400 - 32045


def _jdn_to_greg(jdn: int) -> datetime.date:
    a = jdn + 32044
    b = (4 * a + 3) // 146097
    c = a - (146097 * b) // 4
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = 100 * b + d - 4800 + m // 10
    return datetime.date(year, month, day)


def _hijri_to_jdn(hy: int, hm: int, hd: int) -> int:
    return hd + ((295 * (hm - 1) + 9) // 10) + (hy - 1) * 354 + (3 + 11 * hy) // 30 + 1948439


def _jdn_to_hijri(jdn: int) -> Tuple[int, int, int]:
    l = jdn - 1948440 + 10632
    n = (l - 1) // 10631
    l = l - 10631 * n + 354
    j = ((10985 - l) // 5316) * ((50 * l) // 17719) + (l // 5670) * ((43 * l) // 15238)
    l = l - ((30 - j) // 15) * ((17719 * j) // 50) - (j // 16) * ((15238 * j) // 43) + 29
    hm = (24 * l) // 709
    hd = l - (709 * hm) // 24
    hy = 30 * n + j - 30
    return hy, hm, hd


def hijri_to_gregorian(hijri_raw: str) -> Dict[str, Any]:
    """Convert a Hijri date (YYYY-MM-DD, DD/MM/YYYY, or YYYY/MM/DD) to Gregorian DD/MM/YYYY + ISO."""
    s = to_ascii_digits(str(hijri_raw or "")).strip()
    parts = [p for p in re.split(r"[/\-\.\s]+", s) if p.isdigit()]
    if len(parts) != 3:
        return {"valid": False, "error": f"صيغة تاريخ هجري غير صالحة: {hijri_raw}"}
    p0, p1, p2 = int(parts[0]), int(parts[1]), int(parts[2])
    if p0 > 1200:
        hy, hm, hd = p0, p1, p2
    elif p2 > 1200:
        hd, hm, hy = p0, p1, p2
    else:
        return {"valid": False, "error": f"تعذر تحديد السنة الهجرية في: {hijri_raw}"}
    if not (1 <= hm <= 12 and 1 <= hd <= 30 and 1200 <= hy <= 1600):
        return {"valid": False, "error": f"قيم التاريخ الهجري خارج النطاق: {hy}/{hm:02d}/{hd:02d}"}
    g = _jdn_to_greg(_hijri_to_jdn(hy, hm, hd))
    return {
        "valid": True,
        "hijri": f"{hd:02d}/{hm:02d}/{hy}",
        "hijri_month_ar": _HIJRI_MONTHS_AR[hm],
        "gregorian_dmy": g.strftime("%d/%m/%Y"),
        "gregorian_iso": g.strftime("%Y-%m-%d"),
    }


def gregorian_to_hijri(greg_raw: str) -> Dict[str, Any]:
    """Convert a Gregorian date string to Kuwaiti tabular Hijri date (DD/MM/YYYY + Arabic month)."""
    dn = normalize_kuwait_date(greg_raw)
    if not dn.get("valid"):
        return dn
    hy, hm, hd = _jdn_to_hijri(_greg_to_jdn(dn["year"], dn["month"], dn["day"]))
    return {
        "valid": True,
        "gregorian_dmy": dn["dmy"],
        "gregorian_iso": dn["iso"],
        "hijri_dmy": f"{hd:02d}/{hm:02d}/{hy}",
        "hijri_iso": f"{hy:04d}-{hm:02d}-{hd:02d}",
        "hijri_month_ar": _HIJRI_MONTHS_AR[hm] if 1 <= hm <= 12 else "",
    }


def parse_kuwait_civil_id_back(raw_text: str) -> Dict[str, Any]:
    """Parse structured address, sponsor, residency article, and PACI number from the back of a Kuwait Civil ID."""
    norm = normalize_arabic_form_text(raw_text or "", ascii_digits=True)["normalized"]
    out: Dict[str, Any] = {}
    warnings: List[str] = []

    m_paci = re.search(r"(?:الرقم\s*الآلي|الرقم\s*الالي|PACI(?:\s*No\.?)?)\s*[:#\-]?\s*(\d{8})\b", norm, re.I)
    if m_paci:
        pa = validate_paci_address(m_paci.group(1))
        out["paci_number"] = pa["paci_number"]

    m_uno = re.search(r"(?:الرقم\s*الموحد|Unified\s*No\.?)\s*[:#\-]?\s*(\d{9})\b", norm, re.I)
    if m_uno:
        out["uniform_number"] = m_uno.group(1)

    for g_key in JAWZAT_GOV_MAP:
        if g_key in norm:
            out["governorate"] = normalize_jawazat_governorate(g_key).replace("محافطة", "محافظة")
            break

    for key, pat in (
        ("area", r"(?:المنطقة|منطقة|Area)\s*[:#\-]?\s*([\u0600-\u06FFa-zA-Z]+(?:\s+[\u0600-\u06FFa-zA-Z]+){0,2})"),
        ("block", r"(?:القطعة|قطعة|Block)\s*[:#\-]?\s*([0-9A-Za-zأ-ي]{1,5})"),
        ("street", r"(?:الشارع|شارع|Street)\s*[:#\-]?\s*([\u0600-\u06FF0-9A-Za-z]+(?:\s+[\u0600-\u06FF0-9A-Za-z]+){0,2})"),
        ("building", r"(?:القسيمة|المبنى|مبنى|قسيمة|منزل|Building|House)\s*[:#\-]?\s*([0-9A-Za-zأ-ي\-]{1,8})"),
        ("floor", r"(?:الدور|الطابق|دور|Floor)\s*[:#\-]?\s*([\u0600-\u06FF0-9A-Za-z]{1,8})"),
        ("unit", r"(?:الوحدة|الشقة|شقة|وحدة|Unit|Flat)\s*[:#\-]?\s*([0-9A-Za-zأ-ي\-]{1,8})"),
    ):
        m = re.search(pat, norm, re.I)
        if m:
            val = m.group(1).strip()
            stop_words = {"قطعة", "القطعة", "شارع", "الشارع", "قسيمة", "القسيمة", "مبنى", "المبنى", "الدور", "دور", "شقة", "الشقة", "الوحدة", "الرقم", "الكفيل", "مادة"}
            clean_toks = []
            for w in val.split():
                if w in stop_words:
                    break
                clean_toks.append(w)
            if clean_toks:
                out[key] = " ".join(clean_toks)

    m_sp = re.search(r"(?:اسم\s*الكفيل|الكفيل|صاحب\s*العمل|Sponsor)\s*[:#\-]?\s*([^\n|;]+)", norm, re.I)
    if m_sp:
        sp_val = re.split(r"(?:مادة|فصيلة|الرقم|تاريخ|هاتف|القطعة)", m_sp.group(1))[0].strip(" :-")
        if sp_val:
            out["sponsor_name"] = sp_val

    m_art = re.search(r"(?:مادة(?:\s*الإقامة|\s*الاقامة)?|Article)\s*[:#\-]?\s*(\d{1,2})\b", norm, re.I)
    if m_art:
        ra = validate_residency_article(m_art.group(1))
        if ra["valid"]:
            out["residency_article"] = ra["article"]
            out["residency_article_label_ar"] = ra["label_ar"]
        else:
            warnings.append(ra["error"])

    m_bt = re.search(r"(?:فصيلة(?:\s*الدم)?|Blood)\s*[:#\-]?\s*(AB|A|B|O)\s*([+\-])", norm, re.I)
    if m_bt:
        out["blood_type"] = m_bt.group(1).upper() + m_bt.group(2)

    addr_parts = []
    if out.get("governorate"):
        addr_parts.append(out["governorate"])
    if out.get("area"):
        addr_parts.append(f"منطقة {out['area']}")
    if out.get("block"):
        addr_parts.append(f"قطعة {out['block']}")
    if out.get("street"):
        addr_parts.append(f"شارع {out['street']}")
    if out.get("building"):
        addr_parts.append(f"مبنى {out['building']}")
    if out.get("floor"):
        addr_parts.append(f"دور {out['floor']}")
    if out.get("unit"):
        addr_parts.append(f"وحدة {out['unit']}")
    if addr_parts:
        out["full_address_ar"] = " - ".join(addr_parts)

    return {"ok": bool(out), "fields": out, "warnings": warnings}



KUWAIT_LEGAL_ENTITY_TYPES: Tuple[str, ...] = (
    "ذات مسؤولية محدودة",
    "شركة شخص واحد",
    "مؤسسة فردية",
    "مساهمة مقفلة",
    "مساهمة عامة",
    "تضامنية",
    "توصية بسيطة",
    "توصية بالأسهم",
    "W.L.L",
    "K.S.C.C",
    "K.S.C.P",
    "S.P.C",
)


def parse_kuwait_company_auth(raw_text: str) -> Dict[str, Any]:
    """Deterministically parse Kuwait Commercial License (MOCI) & Signature Authorization (اعتماد التوقيع)."""
    txt = to_ascii_digits(str(raw_text or "")).strip()
    if not txt:
        return {"ok": False, "error": "نص الترخيص أو اعتماد التوقيع فارغ"}

    out: Dict[str, Any] = {}

    # Company Name (AR / EN)
    m_co_ar = re.search(
        r"(?:اسم\s*(?:الشركة|المؤسسة|الجهة|الكفيل|صاحب\s*العمل)|الشركة|المؤسسة)\s*[:：\-]?\s*([^\n,|،؛;]+)",
        txt,
    )
    if m_co_ar:
        out["company_name_ar"] = re.sub(r"\s+", " ", m_co_ar.group(1)).strip(" .:-")

    m_co_en = re.search(
        r"(?:Company\s*Name|Trade\s*Name|Establishment)\s*[:：\-]?\s*([A-Za-z0-9 &.,'\-]+)",
        txt,
        re.IGNORECASE,
    )
    if m_co_en:
        out["company_name_en"] = re.sub(r"\s+", " ", m_co_en.group(1)).strip(" .:-")

    # Legal Entity
    for ent_type in KUWAIT_LEGAL_ENTITY_TYPES:
        if ent_type.lower() in txt.lower():
            out["legal_entity"] = ent_type
            break

    # Company Civil ID (الرقم المدني للجهة)
    m_ccid = re.search(
        r"(?:الرقم\s*المدني\s*(?:للجهة|للشركة|للمؤسسة)|الرقم\s*المدني\s*الآلي\s*للجهة|Company\s*Civil\s*ID)\s*[:：\-]?\s*(\d{8,12})",
        txt,
        re.IGNORECASE,
    )
    if m_ccid:
        out["company_civil_id"] = m_ccid.group(1)

    # PAM / Ashal File Number (رقم الملف)
    m_file = re.search(
        r"(?:رقم\s*(?:الملف|ملف\s*القوى\s*العاملة|ملف\s*الشؤون)|PAM\s*File(?:\s*No)?|File\s*No)\s*[:：\-]?\s*([0-9\-/]{5,14})",
        txt,
        re.IGNORECASE,
    )
    if m_file:
        pf = validate_pam_file_number(m_file.group(1))
        out["file_number"] = pf.get("file_number", m_file.group(1))
        out["file_number_valid"] = pf.get("valid", False)

    # MOCI License Number (رقم الترخيص التجاري)
    m_lic = re.search(
        r"(?:رقم\s*(?:الترخيص(?:\s*التجاري)?|الرخصة(?:\s*التجارية)?)|License\s*(?:No|Number))\s*[:：\-]?\s*([A-Za-z0-9\-/]{4,20})",
        txt,
        re.IGNORECASE,
    )
    if m_lic:
        lc = validate_moci_license(m_lic.group(1))
        out["license_no"] = lc.get("license_no", m_lic.group(1))
        out["license_valid"] = lc.get("valid", False)

    # MOCI CR Number (السجل التجاري)
    m_cr = re.search(
        r"(?:(?:رقم\s*)?(?:السجل\s*التجاري)|رقم\s*السجل|CR\s*(?:No|Number)|Commercial\s*Reg)\s*[:：\-]?\s*([0-9]{4,10})",
        txt,
        re.IGNORECASE,
    )
    if m_cr:
        cr = validate_moci_cr(m_cr.group(1))
        out["cr_no"] = cr.get("cr_no", m_cr.group(1))
        out["cr_valid"] = cr.get("valid", False)

    # Central Number (الرقم المركزي)
    m_cen = re.search(
        r"(?:الرقم\s*المركزي|Central\s*(?:No|Number))\s*[:：\-]?\s*(\d{5,10})",
        txt,
        re.IGNORECASE,
    )
    if m_cen:
        out["central_no"] = m_cen.group(1)

    # PIFSS Number (رقم تسجيل التأمينات)
    m_pif = re.search(
        r"(?:رقم\s*(?:التأمينات|تسجيل\s*التأمينات)|PIFSS(?:\s*No)?)\s*[:：\-]?\s*([0-9\-]{5,12})",
        txt,
        re.IGNORECASE,
    )
    if m_pif:
        pi = validate_pifss_number(m_pif.group(1))
        out["pifss_number"] = pi.get("pifss_number", m_pif.group(1))
        out["pifss_valid"] = pi.get("valid", False)

    # License / Authorization Expiry Date
    m_exp = re.search(
        r"(?:تاريخ\s*(?:انتهاء\s*(?:الترخيص|الرخصة|الاعتماد)|الانتهاء)|Expiry\s*Date)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_exp:
        nd = normalize_kuwait_date(m_exp.group(1))
        if nd.get("valid"):
            out["license_expiry"] = nd["dmy"]

    # Authorized Signatories (المفوضون بالتوقيع)
    signatories: List[Dict[str, Any]] = []
    sig_patterns = re.finditer(
        r"(?:المفوض\s*بالتوقيع|المخول\s*بالتوقيع|المدير\s*المفوض|Authorized\s*Signatory)\s*[:：\-]?\s*([^\n؛;]+)",
        txt,
        re.IGNORECASE,
    )
    _sig_stop_re = re.compile(
        r"(?:تاريخ\s*(?:انتهاء|الانتهاء)|رقم\s*(?:الملف|الترخيص|الرخصة|السجل|التأمينات)|السجل\s*التجاري|"
        r"الرقم\s*المدني\s*(?:للجهة|للشركة|للمؤسسة)|الرقم\s*المركزي|المفوض\s*بالتوقيع|المخول\s*بالتوقيع|"
        r"المدير\s*المفوض|Authorized\s*Signatory|Expiry\s*Date|License\s*(?:No|Number)|CR\s*(?:No|Number))",
        re.IGNORECASE,
    )
    for ms in sig_patterns:
        raw_sig = _sig_stop_re.split(ms.group(1), maxsplit=1)[0].strip()
        auth = "غير محدد"
        if re.search(r"منفرد|منفرداً|منفردة|sole|individually", raw_sig, re.IGNORECASE):
            auth = "منفرد"
        elif re.search(r"مجتمع|مجتمعين|مجتمعة|joint|jointly", raw_sig, re.IGNORECASE):
            auth = "مجتمع"
        cid_m = re.search(r"\b(\d{12})\b", raw_sig)
        sig_cid = cid_m.group(1) if cid_m else None
        clean_sig_name = re.sub(r"\([^)]*\)", " ", raw_sig)
        clean_sig_name = re.sub(r"\([^)]*$", "", clean_sig_name)
        clean_sig_name = re.split(
            r"(?:\b\d{12}\b|(?:^|[\s\-،,/|])(?:الرقم\s*المدني|مدني|Civil\s*ID|منفرداً?|منفردة|مجتمع(?:ين|ة)?|sole|joint(?:ly)?|individually)(?=$|[\s\-،,/|():]))",
            clean_sig_name,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        clean_sig_name = re.sub(r"[\-:：,،/()\[\]|]+$", "", clean_sig_name).strip(" .:-،,()[]|")
        if clean_sig_name:
            entry: Dict[str, Any] = {"name": re.sub(r"\s+", " ", clean_sig_name), "authority": auth}
            if sig_cid:
                entry["civil_id"] = sig_cid
                entry["civil_id_valid"] = validate_paci(sig_cid).get("valid", False)
            signatories.append(entry)

    if signatories:
        out["signatories"] = signatories
        out["primary_signatory"] = signatories[0]["name"]
        out["signatory_authority"] = signatories[0]["authority"]

    return {"ok": len(out) > 0, "fields_extracted": len(out), "parsed": out}


def check_kuwait_compliance_gate(
    payload: Dict[str, Any],
    template_name: str = "",
    today: Optional[datetime.date] = None,
) -> Dict[str, Any]:
    """Deterministic Kuwaiti legal validity & compliance checks (6-month passport rule, expiries, PACI age gates)."""
    ref_today = today or datetime.date.today()
    alerts: List[Dict[str, Any]] = []
    age_years: Optional[int] = None

    # 1. Passport 6-month rule (essential for Kuwait residency renewal & visit visas)
    pp_exp = payload.get("passport_expiry") or payload.get("pp_expiry")
    if pp_exp:
        pe = check_passport_expiry(str(pp_exp), today=ref_today)
        pe_st = str(pe.get("status", "")).lower()
        if pe_st == "expired":
            alerts.append({
                "severity": "critical",
                "code": "PASSPORT_EXPIRED",
                "message_ar": f"جواز السفر منتهي الصلاحية ({pp_exp})؛ لا يمكن إتمام معاملات الإقامة أو الزيارة.",
            })
        elif pe_st in ("expiring_soon", "lt_6_months"):
            alerts.append({
                "severity": "warning",
                "code": "PASSPORT_LT_6_MONTHS",
                "message_ar": f"صلاحية الجواز أقل من 6 أشهر ({pe.get('days_left')} يوماً متبقياً حتى {pp_exp})؛ تشترط الداخلية 6 أشهر على الأقل لتجديد الإقامة والزيارة.",
            })

    # 2. Residency / Civil ID / License Expiries
    expiry_checks = [
        ("residency_expiry", "الإقامة"),
        ("civil_id_expiry", "البطاقة المدنية"),
        ("license_expiry", "الترخيص التجاري"),
        ("driving_license_expiry", "رخصة القيادة"),
    ]
    for key, label_ar in expiry_checks:
        val = payload.get(key)
        if not val:
            continue
        dt = parse_date(str(val))
        if dt is None:
            continue
        days_rem = (dt - ref_today).days
        if days_rem < 0:
            alerts.append({
                "severity": "critical",
                "code": f"{key.upper()}_EXPIRED",
                "message_ar": f"{label_ar} منتهية منذ {abs(days_rem)} يوماً ({dt.strftime('%d/%m/%Y')}).",
            })
        elif days_rem <= 30:
            alerts.append({
                "severity": "warning",
                "code": f"{key.upper()}_EXPIRING_SOON",
                "message_ar": f"{label_ar} قريبة الانتهاء خلال {days_rem} يوماً ({dt.strftime('%d/%m/%Y')}).",
            })

    # 3. Age gate from 12-digit PACI Civil ID or dob
    dob_dt: Optional[datetime.date] = None
    cid = payload.get("civil_id")
    if cid:
        paci = validate_paci(str(cid), today=ref_today)
        if paci.get("valid") and paci.get("dob"):
            dob_dt = parse_date(paci["dob"])
    if dob_dt is None and payload.get("dob"):
        dob_dt = parse_date(str(payload["dob"]))

    if dob_dt is not None:
        age_years = ref_today.year - dob_dt.year - ((ref_today.month, ref_today.day) < (dob_dt.month, dob_dt.day))
        t_low = (template_name or "").lower()
        if age_years < 18:
            if any(k in t_low for k in ("rukhsat", "qiyada", "driving", "aqd", "amal", "labor", "work")):
                alerts.append({
                    "severity": "critical",
                    "code": "AGE_UNDER_18_LEGAL_GATE",
                    "message_ar": f"العمر المحسوب ({age_years} سنة) أقل من السن القانوني (18 سنة) لإصدار رخصة القيادة أو عقود العمل.",
                })
            else:
                alerts.append({
                    "severity": "info",
                    "code": "MINOR_APPLICANT",
                    "message_ar": f"المتقدم قاصر ({age_years} سنة)؛ يتطلب توقيع ولي الأمر أو الكفيل عند التقديم.",
                })
        elif age_years >= 60:
            alerts.append({
                "severity": "warning",
                "code": "PAM_AGE_60_PLUS_RULE",
                "message_ar": f"العمر المحسوب ({age_years} سنة) يبلغ 60 عاماً فأكثر؛ يُراعى التحقق من ضوابط القوى العاملة والتأمين الصحي الخاص لفئة 60+.",
            })

    critical_count = sum(1 for a in alerts if a["severity"] == "critical")
    warning_count = sum(1 for a in alerts if a["severity"] == "warning")
    return {
        "ok": True,
        "compliant": critical_count == 0,
        "age_years": age_years,
        "critical_count": critical_count,
        "warning_count": warning_count,
        "alerts": alerts,
    }


def cross_verify_documents(sources: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Cross-verify up to 4 Kuwaiti document sources (passport, civil_id, contract_or_salary, company_auth)
    to detect conflicts in DOB, Civil ID, Passport No, Sponsor/Company, PAM File No, or Salary before filling."""
    pp = sources.get("passport") or {}
    cid_doc = sources.get("civil_id") or {}
    contract = sources.get("contract_or_salary") or {}
    co = sources.get("company_auth") or {}

    checked = [k for k, v in sources.items() if isinstance(v, dict) and v]
    critical: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    # 1. DOB check (Passport vs Civil ID)
    pp_dob = parse_date(str(pp.get("dob", ""))) if pp.get("dob") else None
    cid_dob = parse_date(str(cid_doc.get("dob", ""))) if cid_doc.get("dob") else None
    if cid_dob is None and cid_doc.get("civil_id"):
        p_res = validate_paci(str(cid_doc["civil_id"]))
        if p_res.get("valid") and p_res.get("dob"):
            cid_dob = parse_date(p_res["dob"])
    if pp_dob and cid_dob and pp_dob != cid_dob:
        critical.append({
            "field": "dob",
            "sources": ["passport", "civil_id"],
            "values": [pp_dob.strftime("%d/%m/%Y"), cid_dob.strftime("%d/%m/%Y")],
            "message_ar": f"تعارض تاريخ الميلاد بين الجواز ({pp_dob.strftime('%d/%m/%Y')}) والبطاقة المدنية ({cid_dob.strftime('%d/%m/%Y')})؛ يُعتمد الجواز بعد المراجعة.",
        })

    # 2. Civil ID consistency (Civil ID doc vs Contract/Salary)
    c1 = to_ascii_digits(str(cid_doc.get("civil_id", ""))).strip()
    c2 = to_ascii_digits(str(contract.get("civil_id", ""))).strip()
    if c1 and c2 and c1 != c2:
        critical.append({
            "field": "civil_id",
            "sources": ["civil_id", "contract_or_salary"],
            "values": [c1, c2],
            "message_ar": f"تعارض الرقم المدني بين البطاقة المدنية ({c1}) والعقد/شهادة الراتب ({c2}).",
        })

    # 3. Passport number consistency (Passport vs Contract/Salary)
    p1 = str(pp.get("passport_no", "")).strip().upper()
    p2 = str(contract.get("passport_no", "")).strip().upper()
    if p1 and p2 and p1 != p2:
        critical.append({
            "field": "passport_no",
            "sources": ["passport", "contract_or_salary"],
            "values": [p1, p2],
            "message_ar": f"تعارض رقم الجواز بين الجواز ({p1}) والعقد/الشهادة ({p2}).",
        })

    # 4. Sponsor / Company name consistency
    def _norm_co(s: str) -> str:
        s = re.sub(r"[\s\-_،,./]+", " ", str(s or "")).strip()
        s = re.sub(r"^(?:شركة|مؤسسة)\s+", "", s)
        return s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه")

    co_names = {}
    if cid_doc.get("sponsor_name"):
        co_names["civil_id"] = str(cid_doc["sponsor_name"]).strip()
    if contract.get("sponsor_name") or contract.get("company_name"):
        co_names["contract_or_salary"] = str(contract.get("sponsor_name") or contract.get("company_name")).strip()
    if co.get("company_name_ar") or co.get("sponsor_name"):
        co_names["company_auth"] = str(co.get("company_name_ar") or co.get("sponsor_name")).strip()

    if len(co_names) >= 2:
        norm_set = {_norm_co(v) for v in co_names.values() if _norm_co(v)}
        if len(norm_set) > 1:
            # Check substring containment to avoid false alarm on full vs short name
            norm_list = sorted(norm_set, key=len)
            if not all(norm_list[0] in other for other in norm_list[1:]):
                warnings.append({
                    "field": "sponsor_name",
                    "sources": list(co_names.keys()),
                    "values": co_names,
                    "message_ar": f"اختلاف اسم الكفيل/الشركة بين المستندات: {co_names}.",
                })

    # 5. PAM File Number consistency
    f_vals = {}
    for k, d in (("contract_or_salary", contract), ("company_auth", co)):
        if d.get("file_number"):
            f_vals[k] = re.sub(r"\D", "", to_ascii_digits(str(d["file_number"])))
    if len(f_vals) == 2 and len(set(f_vals.values())) > 1:
        warnings.append({
            "field": "file_number",
            "sources": list(f_vals.keys()),
            "values": f_vals,
            "message_ar": f"اختلاف رقم ملف القوى العاملة بين العقد والترخيص: {f_vals}.",
        })

    # 6. Salary consistency if both contract_salary and payroll_salary provided
    if contract.get("salary_kwd") is not None and contract.get("payroll_salary_kwd") is not None:
        raw_s1 = contract["salary_kwd"]
        raw_s2 = contract["payroll_salary_kwd"]
        if not isinstance(raw_s1, bool) and not isinstance(raw_s2, bool):
            try:
                s1 = Decimal(to_ascii_digits(str(raw_s1)).replace(",", "").strip())
                s2 = Decimal(to_ascii_digits(str(raw_s2)).replace(",", "").strip())
                if s1.is_finite() and s2.is_finite():
                    s1_q = s1.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                    s2_q = s2.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                    if abs(s1_q - s2_q) >= Decimal("0.001"):
                        warnings.append({
                            "field": "salary_kwd",
                            "sources": ["contract_or_salary"],
                            "values": [f"{s1_q:.3f}", f"{s2_q:.3f}"],
                            "message_ar": f"فارق راتب بين العقد ({s1_q:.3f} د.ك) وكشف الرواتب ({s2_q:.3f} د.ك).",
                        })
            except (InvalidOperation, ValueError):
                pass

    consistent = len(critical) == 0
    summary_ar = (
        f"المطابقة المتقاطعة ({len(checked)} مصادر): "
        f"تعارضات حرجة: {len(critical)} | تنبيهات: {len(warnings)}"
    )
    return {
        "ok": True,
        "consistent": consistent,
        "sources_checked": checked,
        "critical_conflicts": critical,
        "warnings": warnings,
        "summary_ar": summary_ar,
    }


def mask_sensitive_text(text: str) -> Dict[str, Any]:
    """Partially mask Kuwaiti PII (12-digit Civil ID, 30-char IBAN, 8-digit phone, passport no) for safe review."""
    raw = str(text or "")
    masked = raw
    counts = {"iban": 0, "civil_id": 0, "phone": 0, "passport": 0}

    def _mask_iban(m: re.Match) -> str:
        counts["iban"] += 1
        s = re.sub(r"\s+", "", m.group(0))
        return s[:8] + ("*" * (len(s) - 12)) + s[-4:]

    def _mask_cid(m: re.Match) -> str:
        counts["civil_id"] += 1
        s = m.group(0)
        return s[:4] + "****" + s[-4:]

    def _mask_phone(m: re.Match) -> str:
        counts["phone"] += 1
        s = re.sub(r"[-\s]", "", m.group(0))
        return s[:2] + "****" + s[-2:]

    def _mask_pp(m: re.Match) -> str:
        counts["passport"] += 1
        s = m.group(0)
        return s[:2] + ("*" * max(2, len(s) - 4)) + s[-2:]

    masked = re.sub(r"\bKW\d{2}(?:\s?[A-Z]){4}(?:\s?[A-Z0-9]){22}\b", _mask_iban, masked, flags=re.IGNORECASE)
    masked = re.sub(r"(?<!\d)[123]\d{11}(?!\d)", _mask_cid, masked)
    masked = re.sub(r"(?<![٠-٩])[١٢٣][٠-٩]{11}(?![٠-٩])", _mask_cid, masked)
    masked = re.sub(r"(?<!\d)[5692]\d{3}[-\s]?\d{4}(?!\d)", _mask_phone, masked)
    masked = re.sub(r"\b(?!(?:KW|KD))[A-Z]{1,2}\d{6,8}\b", _mask_pp, masked)

    return {"ok": True, "masked_text": masked, "redacted_counts": counts, "total_redacted": sum(counts.values())}


KUWAIT_AREA_LOOKUP: Dict[str, Tuple[str, str]] = {
    "السالمية": ("السالمية", "محافظة حولي"),
    "السالميه": ("السالمية", "محافظة حولي"),
    "سالمية": ("السالمية", "محافظة حولي"),
    "salmiya": ("السالمية", "محافظة حولي"),
    "حولي": ("حولي", "محافظة حولي"),
    "hawalli": ("حولي", "محافظة حولي"),
    "hawally": ("حولي", "محافظة حولي"),
    "الجابرية": ("الجابرية", "محافظة حولي"),
    "الجابريه": ("الجابرية", "محافظة حولي"),
    "jabriya": ("الجابرية", "محافظة حولي"),
    "سلوى": ("سلوى", "محافظة حولي"),
    "salwa": ("سلوى", "محافظة حولي"),
    "الرميثية": ("الرميثية", "محافظة حولي"),
    "ميدان حولي": ("ميدان حولي", "محافظة حولي"),
    "الفروانية": ("الفروانية", "محافظة الفروانية"),
    "الفروانيه": ("الفروانية", "محافظة الفروانية"),
    "farwaniya": ("الفروانية", "محافظة الفروانية"),
    "خيطان": ("خيطان", "محافظة الفروانية"),
    "khaitan": ("خيطان", "محافظة الفروانية"),
    "جليب الشيوخ": ("جليب الشيوخ", "محافظة الفروانية"),
    "الجليب": ("جليب الشيوخ", "محافظة الفروانية"),
    "jleeb": ("جليب الشيوخ", "محافظة الفروانية"),
    "العارضية": ("العارضية", "محافظة الفروانية"),
    "الرقعي": ("الرقعي", "محافظة الفروانية"),
    "شرق": ("شرق", "محافظة العاصمة"),
    "sharq": ("شرق", "محافظة العاصمة"),
    "المرقاب": ("المرقاب", "محافظة العاصمة"),
    "mirqab": ("المرقاب", "محافظة العاصمة"),
    "القبلة": ("القبلة", "محافظة العاصمة"),
    "جبلة": ("القبلة", "محافظة العاصمة"),
    "الشويخ": ("الشويخ", "محافظة العاصمة"),
    "shuwaikh": ("الشويخ", "محافظة العاصمة"),
    "الدسمة": ("الدسمة", "محافظة العاصمة"),
    "الفحيحيل": ("الفحيحيل", "محافظة الأحمدي"),
    "فحيحيل": ("الفحيحيل", "محافظة الأحمدي"),
    "fahaheel": ("الفحيحيل", "محافظة الأحمدي"),
    "المنقف": ("المنقف", "محافظة الأحمدي"),
    "mangaf": ("المنقف", "محافظة الأحمدي"),
    "أبو حليفة": ("أبو حليفة", "محافظة الأحمدي"),
    "ابو حليفة": ("أبو حليفة", "محافظة الأحمدي"),
    "المهبولة": ("المهبولة", "محافظة الأحمدي"),
    "mahboula": ("المهبولة", "محافظة الأحمدي"),
    "الأحمدي": ("الأحمدي", "محافظة الأحمدي"),
    "الجهراء": ("الجهراء", "محافظة الجهراء"),
    "jahra": ("الجهراء", "محافظة الجهراء"),
    "سعد العبدالله": ("سعد العبدالله", "محافظة الجهراء"),
    "صباح السالم": ("صباح السالم", "محافظة مبارك الكبير"),
    "sabah al-salem": ("صباح السالم", "محافظة مبارك الكبير"),
    "القرين": ("القرين", "محافظة مبارك الكبير"),
    "مبارك الكبير": ("مبارك الكبير", "محافظة مبارك الكبير"),
}

KUWAIT_NATIONALITY_LOOKUP: Dict[str, str] = {
    "كويتي": "الكويت", "كويتية": "الكويت", "الكويت": "الكويت", "kwt": "الكويت", "kuwait": "الكويت", "kuwaiti": "الكويت",
    "مصري": "مصر", "مصرية": "مصر", "مصر": "مصر", "egy": "مصر", "egypt": "مصر", "egyptian": "مصر",
    "هندي": "الهند", "هندية": "الهند", "الهند": "الهند", "ind": "الهند", "india": "الهند", "indian": "الهند",
    "فلبيني": "الفلبين", "فلبينية": "الفلبين", "الفلبين": "الفلبين", "phl": "الفلبين", "philippines": "الفلبين", "filipino": "الفلبين",
    "سوري": "سوريا", "سورية": "سوريا", "سوريا": "سوريا", "syr": "سوريا", "syria": "سوريا", "syrian": "سوريا",
    "أردني": "الأردن", "اردني": "الأردن", "أردنية": "الأردن", "الأردن": "الأردن", "jor": "الأردن", "jordan": "الأردن",
    "لبناني": "لبنان", "لبنانية": "لبنان", "لبنان": "لبنان", "lbn": "لبنان", "lebanon": "لبنان",
    "باكستاني": "باكستان", "باكستانية": "باكستان", "باكستان": "باكستان", "pak": "باكستان", "pakistan": "باكستان",
    "بنغالي": "بنجلاديش", "بنغلاديشي": "بنجلاديش", "بنجلاديشي": "بنجلاديش", "بنجلاديش": "بنجلاديش", "bgd": "بنجلاديش", "bangladesh": "بنجلاديش",
    "سعودي": "السعودية", "سعودية": "السعودية", "السعودية": "السعودية", "sau": "السعودية", "saudi": "السعودية",
    "نيبالي": "نيبال", "نيبال": "نيبال", "npl": "نيبال", "nepal": "نيبال",
    "سريلانكي": "سريلانكا", "سريلانكا": "سريلانكا", "lka": "سريلانكا", "sri lanka": "سريلانكا",
    "يمني": "اليمن", "اليمن": "اليمن", "yem": "اليمن", "yemen": "اليمن",
    "سوداني": "السودان", "السودان": "السودان", "sdn": "السودان", "sudan": "السودان",
}

KUWAIT_JOB_LOOKUP: Dict[str, str] = {
    "pro": "مندوب معاملات", "مندوب": "مندوب معاملات", "مراسل": "مندوب معاملات", "معقب": "مندوب معاملات",
    "driver": "سائق", "سائق": "سائق", "سايق": "سائق", "سائق خاص": "سائق خاص",
    "accountant": "محاسب", "محاسب": "محاسب", "محاسبة": "محاسب",
    "engineer": "مهندس", "مهندس": "مهندس",
    "sales": "مندوب مبيعات", "بائع": "بائع", "مبيعات": "مندوب مبيعات",
    "secretary": "سكرتير", "سكرتير": "سكرتير", "سكرتيرة": "سكرتير",
    "technician": "فني", "فني": "فني",
    "manager": "مدير", "مدير": "مدير",
    "clerk": "كاتب إداري", "إداري": "موظف إداري", "اداري": "موظف إداري",
    "cook": "طباخ", "طباخ": "طباخ", "شيف": "طباخ",
    "nurse": "ممرض", "ممرض": "ممرض", "ممرضة": "ممرض",
    "worker": "عامل", "عامل": "عامل",
}

KUWAIT_BANK_LOOKUP: Dict[str, str] = {
    "nbk": "بنك الكويت الوطني", "الوطني": "بنك الكويت الوطني", "بنك الكويت الوطني": "بنك الكويت الوطني",
    "kfh": "بيت التمويل الكويتي", "بيتك": "بيت التمويل الكويتي", "التمويل": "بيت التمويل الكويتي", "بيت التمويل": "بيت التمويل الكويتي",
    "cbk": "البنك التجاري الكويتي", "التجاري": "البنك التجاري الكويتي",
    "gbk": "بنك الخليج", "الخليج": "بنك الخليج",
    "boubyan": "بنك بوبيان", "بوبيان": "بنك بوبيان",
    "burgan": "بنك برقان", "برقان": "بنك برقان",
    "warba": "بنك وربة", "وربة": "بنك وربة", "وربه": "بنك وربة",
    "abk": "البنك الأهلي الكويتي", "الأهلي": "البنك الأهلي الكويتي", "الاهلي": "البنك الأهلي الكويتي",
    "kib": "بنك الكويت الدولي", "الدولي": "بنك الكويت الدولي",
}


def normalize_kuwait_official_lookup(kind: str, value: str) -> Dict[str, Any]:
    """Normalize Kuwaiti areas, nationalities, job titles, and bank names to official MOI/PAM dropdown values."""
    k = str(kind or "").strip().lower()
    raw = str(value or "").strip()
    norm_key = re.sub(r"\s+", " ", raw).strip().lower()
    if not raw:
        return {"ok": False, "kind": k, "matched": False, "original": raw}

    if k == "area":
        hit = KUWAIT_AREA_LOOKUP.get(norm_key) or KUWAIT_AREA_LOOKUP.get(raw)
        if hit:
            return {"ok": True, "kind": "area", "matched": True, "area": hit[0], "governorate": hit[1], "original": raw}
        return {"ok": True, "kind": "area", "matched": False, "area": raw, "governorate": None, "original": raw}

    if k == "nationality":
        hit = KUWAIT_NATIONALITY_LOOKUP.get(norm_key) or KUWAIT_NATIONALITY_LOOKUP.get(raw)
        return {"ok": True, "kind": "nationality", "matched": bool(hit), "official": hit or raw, "original": raw}

    if k == "job":
        hit = KUWAIT_JOB_LOOKUP.get(norm_key) or KUWAIT_JOB_LOOKUP.get(raw)
        return {"ok": True, "kind": "job", "matched": bool(hit), "official": hit or raw, "original": raw}

    if k == "bank":
        hit = KUWAIT_BANK_LOOKUP.get(norm_key) or KUWAIT_BANK_LOOKUP.get(raw)
        return {"ok": True, "kind": "bank", "matched": bool(hit), "official": hit or raw, "original": raw}

    return {"ok": False, "error": f"نوع التطبيع غير مدعوم: {kind} (المتاح: area, nationality, job, bank)"}


def parse_kuwait_work_permit_and_dhaman(raw_text: str) -> Dict[str, Any]:
    """Deterministically extract Kuwait PAM/Ashal Work Permit & Dhaman Health Insurance receipt fields."""
    txt = to_ascii_digits(str(raw_text or "")).strip()
    if not txt:
        return {"ok": False, "error": "نص إذن العمل أو إيصال الضمان الصحي فارغ"}

    out: Dict[str, Any] = {}

    # Work permit number
    m_wp = re.search(
        r"(?:رقم\s*إذن\s*العمل|رقم\s*اذن\s*العمل|Work\s*Permit\s*(?:No|Number))\s*[:：\-]?\s*([A-Za-z0-9\-/]{5,20})",
        txt,
        re.IGNORECASE,
    )
    if m_wp:
        out["work_permit_no"] = m_wp.group(1).strip()

    # Work permit start & expiry
    m_wps = re.search(
        r"(?:تاريخ\s*(?:بداية|إصدار|اصدار)\s*(?:إذن\s*العمل|اذن\s*العمل|الإذن)|Permit\s*Start)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_wps:
        nd = normalize_kuwait_date(m_wps.group(1))
        if nd.get("valid"):
            out["work_permit_start"] = nd["dmy"]

    m_wpe = re.search(
        r"(?:تاريخ\s*(?:انتهاء|نهاية)\s*(?:إذن\s*العمل|اذن\s*العمل|الإذن)|Permit\s*Expiry)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_wpe:
        nd = normalize_kuwait_date(m_wpe.group(1))
        if nd.get("valid"):
            out["work_permit_expiry"] = nd["dmy"]

    # Approved PAM job title
    m_job = re.search(
        r"(?:المهنة\s*(?:المعتمدة)?|الوظيفة\s*(?:المعتمدة)?|Profession|Occupation)\s*[:：\-]?\s*([^\n,|،؛;]+)",
        txt,
        re.IGNORECASE,
    )
    if m_job:
        raw_j = re.sub(r"\s+", " ", m_job.group(1)).strip(" .:-")
        norm_j = normalize_kuwait_official_lookup("job", raw_j)
        out["pam_job_title"] = norm_j.get("official", raw_j)

    # Registered salary in KWD
    m_sal = re.search(
        r"(?:الراتب\s*(?:المسجل|الأساسي|الاساسي|الشهري)?|الأجر|الاجر|Salary)\s*[:：\-]?\s*([0-9]+(?:\.[0-9]{1,3})?)",
        txt,
        re.IGNORECASE,
    )
    if m_sal:
        kwd = format_kwd_amount(m_sal.group(1))
        if kwd.get("valid"):
            out["registered_salary_kwd"] = kwd["formatted"]

    # Employer PAM file number
    m_file = re.search(
        r"(?:رقم\s*(?:الملف|ملف\s*القوى\s*العاملة)|PAM\s*File(?:\s*No)?)\s*[:：\-]?\s*([0-9\-/]{5,14})",
        txt,
        re.IGNORECASE,
    )
    if m_file:
        pf = validate_pam_file_number(m_file.group(1))
        out["file_number"] = pf.get("file_number", m_file.group(1))

    # Dhaman Health Insurance policy/receipt number & expiry
    m_dh = re.search(
        r"(?:رقم\s*(?:وثيقة\s*الضمان|إيصال\s*الضمان|ايصال\s*الضمان|التأمين\s*الصحي|الضمان\s*الصحي)|Dhaman\s*(?:No|Policy|Receipt))\s*[:：\-]?\s*([A-Za-z0-9\-/]{5,24})",
        txt,
        re.IGNORECASE,
    )
    if m_dh:
        out["dhaman_policy_no"] = m_dh.group(1).strip()

    m_dhe = re.search(
        r"(?:انتهاء\s*(?:الضمان(?:\s*الصحي)?|التأمين(?:\s*الصحي)?)|تاريخ\s*انتهاء\s*(?:الضمان|التأمين)|Dhaman\s*Expiry)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_dhe:
        nd = normalize_kuwait_date(m_dhe.group(1))
        if nd.get("valid"):
            out["dhaman_expiry"] = nd["dmy"]

    # Civil ID if present
    m_cid = re.search(r"\b([23]\d{11})\b", txt)
    if m_cid:
        pv = validate_paci(m_cid.group(1))
        if pv.get("valid"):
            out["civil_id"] = m_cid.group(1)

    return {"ok": len(out) > 0, "fields_extracted": len(out), "parsed": out}


def parse_hawyti_digital_card(raw_text: str) -> Dict[str, Any]:
    """Extract structured fields from Kuwait Mobile ID (هويتي) exported PDF or screen text."""
    txt = to_ascii_digits(str(raw_text or "")).strip()
    if not txt:
        return {"ok": False, "error": "نص بطاقة هويتي الرقمية فارغ"}

    out: Dict[str, Any] = {}
    # Reuse back-side parser for address/sponsor/article/blood/unified
    back = parse_kuwait_civil_id_back(txt)
    if back.get("ok"):
        out.update(back.get("fields", {}))

    # 12-digit PACI Civil ID
    m_cid = re.search(r"\b([23]\d{11})\b", txt)
    if m_cid:
        pv = validate_paci(m_cid.group(1))
        out["civil_id"] = m_cid.group(1)
        out["civil_id_valid"] = pv.get("valid", False)
        if pv.get("dob"):
            out["dob"] = pv["dob"]

    # Arabic Full Name
    m_ar = re.search(r"(?:الاسم\s*بالعربية|الاسم\s*الكامل|الاسم)\s*[:：\-]?\s*([\u0600-\u06FF\s]{6,80})", txt)
    if m_ar:
        out["arabic_name"] = re.sub(r"\s+", " ", m_ar.group(1)).strip()

    # English Full Name
    m_en = re.search(r"(?:Full\s*Name|English\s*Name|Name)\s*[:：\-]?\s*([A-Za-z][A-Za-z\s'\-]{4,70})", txt, re.IGNORECASE)
    if m_en:
        out["english_name"] = clean_name(m_en.group(1))

    # Passport Number
    m_pp = re.search(r"(?:رقم\s*الجواز|جواز\s*السفر|Passport(?:\s*No)?)\s*[:：\-]?\s*([A-Z0-9]{6,12})", txt, re.IGNORECASE)
    if m_pp:
        out["passport_no"] = m_pp.group(1).upper()

    # Nationality
    m_nat = re.search(r"(?:الجنسية|Nationality)\s*[:：\-]?\s*([^\n,|،؛;]+)", txt, re.IGNORECASE)
    if m_nat:
        raw_nat = m_nat.group(1).strip()
        norm_nat = normalize_kuwait_official_lookup("nationality", raw_nat)
        out["nationality"] = norm_nat.get("official", raw_nat)

    # Card / Residency Expiry
    m_exp = re.search(r"(?:تاريخ\s*الانتهاء|انتهاء\s*البطاقة|Expiry\s*Date)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})", txt, re.IGNORECASE)
    if m_exp:
        nd = normalize_kuwait_date(m_exp.group(1))
        if nd.get("valid"):
            out["civil_id_expiry"] = nd["dmy"]

    return {"ok": len(out) > 0, "fields_extracted": len(out), "fields": out}


def validate_wps_payroll(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Deterministically validate a Kuwait WPS bank salary transfer batch (PACI, IBAN Mod-97, duplicates, 3-decimal net math)."""
    from decimal import Decimal, InvalidOperation

    def _parse_dec(v: Any, field_name: str, field_ar: str, row_idx: int) -> Tuple[Decimal, bool]:
        if v is None or (isinstance(v, str) and v.strip() == ""):
            return Decimal("0.000"), True
        if isinstance(v, bool):
            errors.append({
                "row": row_idx,
                "code": "INVALID_SALARY_VALUE",
                "field": field_name,
                "message_ar": f"صف {row_idx}: قيمة {field_ar} غير رقمية أو غير صالحة ({v!r}).",
            })
            return Decimal("0.000"), False
        s = to_ascii_digits(str(v)).replace(",", "").strip()
        if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", s):
            errors.append({
                "row": row_idx,
                "code": "INVALID_SALARY_VALUE",
                "field": field_name,
                "message_ar": f"صف {row_idx}: قيمة {field_ar} غير رقمية أو غير صالحة ({v!r}).",
            })
            return Decimal("0.000"), False
        try:
            d = Decimal(s)
        except (InvalidOperation, ValueError):
            errors.append({
                "row": row_idx,
                "code": "INVALID_SALARY_VALUE",
                "field": field_name,
                "message_ar": f"صف {row_idx}: قيمة {field_ar} غير رقمية أو غير صالحة ({v!r}).",
            })
            return Decimal("0.000"), False
        if not d.is_finite() or d < Decimal("0"):
            errors.append({
                "row": row_idx,
                "code": "INVALID_SALARY_VALUE",
                "field": field_name,
                "message_ar": f"صف {row_idx}: قيمة {field_ar} يجب أن تكون رقماً غير سالب ({v!r}).",
            })
            return Decimal("0.000"), False
        return d.quantize(Decimal("0.001")), True

    errors: List[Dict[str, Any]] = []
    seen_cids: Dict[str, int] = {}
    seen_ibans: Dict[str, int] = {}
    total_net = Decimal("0.000")

    for idx, rec in enumerate(records or [], start=1):
        cid = to_ascii_digits(str(rec.get("civil_id", ""))).strip()
        iban = str(rec.get("iban", "")).replace(" ", "").upper().strip()
        if cid:
            pv = validate_paci(cid)
            if not pv.get("valid"):
                errors.append({"row": idx, "code": "INVALID_CIVIL_ID", "message_ar": f"صف {idx}: {pv.get('error')}"})
            elif cid in seen_cids:
                errors.append({"row": idx, "code": "DUPLICATE_CIVIL_ID", "message_ar": f"صف {idx}: تكرار الرقم المدني ({cid}) مع الصف {seen_cids[cid]}."})
            else:
                seen_cids[cid] = idx
        else:
            errors.append({"row": idx, "code": "MISSING_CIVIL_ID", "message_ar": f"صف {idx}: الرقم المدني مفقود."})

        if iban:
            iv = validate_kuwait_iban(iban)
            if not iv.get("valid"):
                errors.append({"row": idx, "code": "INVALID_IBAN", "message_ar": f"صف {idx}: {iv.get('error')}"})
            elif iban in seen_ibans:
                errors.append({"row": idx, "code": "DUPLICATE_IBAN", "message_ar": f"صف {idx}: تكرار الآيبان ({iban[:10]}...) مع الصف {seen_ibans[iban]}."})
            else:
                seen_ibans[iban] = idx
        else:
            errors.append({"row": idx, "code": "MISSING_IBAN", "message_ar": f"صف {idx}: رقم الآيبان الكويتي مفقود."})

        basic, ok_b = _parse_dec(rec.get("basic_salary"), "basic_salary", "الراتب الأساسي", idx)
        allow, ok_a = _parse_dec(rec.get("allowances"), "allowances", "البدلات", idx)
        deduct, ok_d = _parse_dec(rec.get("deductions"), "deductions", "الاستقطاعات", idx)
        net_raw = rec.get("net_salary")
        net_given, ok_n = _parse_dec(net_raw, "net_salary", "صافي الراتب", idx)
        expected_net = (basic + allow - deduct).quantize(Decimal("0.001"))
        if ok_b and ok_a and ok_d and ok_n and net_raw is not None and str(net_raw).strip() != "":
            if abs(net_given - expected_net) >= Decimal("0.001"):
                errors.append({
                    "row": idx,
                    "code": "NET_SALARY_MISMATCH",
                    "message_ar": f"صف {idx}: عدم تطابق صافي الراتب (المذكور {net_given} د.ك != المحسوب {expected_net} د.ك).",
                })
        if ok_b and ok_a and ok_d and ok_n:
            total_net += net_given if (net_raw is not None and str(net_raw).strip() != "") else expected_net

    ok = len(errors) == 0
    return {
        "ok": ok,
        "records_count": len(records or []),
        "error_count": len(errors),
        "total_net_kwd": f"{total_net:.3f}",
        "errors": errors,
        "summary_ar": f"تدقيق كشف تحويل الرواتب (WPS): {'سليم' if ok else 'يوجد أخطاء'} | السجلات: {len(records or [])} | الأخطاء: {len(errors)} | الإجمالي: {total_net:.3f} د.ك",
    }


def parse_kuwait_family_docs(raw_text: str) -> Dict[str, Any]:
    """Deterministically parse Kuwait marriage contract or birth certificate text for Visit Visa / Article 22 family forms."""
    txt = to_ascii_digits(str(raw_text or "")).strip()
    if not txt:
        return {"ok": False, "error": "نص وثيقة الأسرة فارغ"}

    out: Dict[str, Any] = {}
    if any(k in txt for k in ("عقد زواج", "وثيقة زواج", "الزوجة", "الزوج", "Marriage")):
        out["doc_type"] = "عقد زواج"
    elif any(k in txt for k in ("شهادة ميلاد", "المولود", "Birth Certificate")):
        out["doc_type"] = "شهادة ميلاد"

    m_no = re.search(
        r"(?:رقم\s*(?:الوثيقة|العقد|الشهادة|القيد)|Document\s*No|Certificate\s*No)\s*[:：\-]?\s*([A-Za-z0-9\-/]{4,24})",
        txt,
        re.IGNORECASE,
    )
    if m_no:
        out["document_no"] = m_no.group(1).strip()

    m_dt = re.search(
        r"(?:تاريخ\s*(?:الزواج|العقد|الميلاد|الولادة)|Marriage\s*Date|Date\s*of\s*Birth)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_dt:
        nd = normalize_kuwait_date(m_dt.group(1))
        if nd.get("valid"):
            out["event_date"] = nd["dmy"]

    name_fields = [
        ("husband_name", r"(?:اسم\s*الزوج|الزوج|Husband)\s*[:：\-]?\s*([^\n,|،؛;]+)"),
        ("wife_name", r"(?:اسم\s*الزوجة|الزوجة|Wife)\s*[:：\-]?\s*([^\n,|،؛;]+)"),
        ("child_name", r"(?:اسم\s*(?:المولود|الطفل|الابن|الابنة)|Child\s*Name)\s*[:：\-]?\s*([^\n,|،؛;]+)"),
        ("father_name", r"(?:اسم\s*الأب|اسم\s*الاب|Father)\s*[:：\-]?\s*([^\n,|،؛;]+)"),
        ("mother_name", r"(?:اسم\s*الأم|اسم\s*الام|Mother)\s*[:：\-]?\s*([^\n,|،؛;]+)"),
    ]
    for key, pat in name_fields:
        m = re.search(pat, txt, re.IGNORECASE)
        if m:
            val = re.sub(r"\s+", " ", m.group(1)).strip(" .:-")
            if val:
                out[key] = val

    m_rel = re.search(r"(?:صلة\s*القرابة|القرابة|Relationship)\s*[:：\-]?\s*([^\n,|،؛;]+)", txt, re.IGNORECASE)
    if m_rel:
        out["relationship"] = m_rel.group(1).strip(" .:-")
    elif out.get("doc_type") == "عقد زواج":
        out["relationship"] = "زوجة"
    elif out.get("doc_type") == "شهادة ميلاد":
        out["relationship"] = "ابن/ابنة"

    m_nat = re.search(r"(?:الجنسية|Nationality)\s*[:：\-]?\s*([^\n,|،؛;]+)", txt, re.IGNORECASE)
    if m_nat:
        raw_nat = m_nat.group(1).strip()
        out["nationality"] = normalize_kuwait_official_lookup("nationality", raw_nat).get("official", raw_nat)

    return {"ok": len(out) > 0, "fields_extracted": len(out), "parsed": out}


def clean_arabic_ocr_noise(raw_text: str) -> Dict[str, Any]:
    """Deterministically clean common Arabic/numeric OCR noise (O/0, I/l/1 in IDs/IBANs, zero-width chars, junk runs)
    while preserving MRZ '<<<' lines and English names."""
    orig = str(raw_text or "")
    if not orig.strip():
        return {"ok": True, "cleaned_text": "", "fixes_applied": 0}

    fixes = 0
    txt = orig

    # 1. Remove invisible BiDi/zero-width control characters
    cleaned_zw, n_zw = re.subn(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", txt)
    if n_zw:
        fixes += n_zw
        txt = cleaned_zw

    # 2. Normalize Arabic-Indic digits to ASCII
    ascii_txt = to_ascii_digits(txt)
    if ascii_txt != txt:
        fixes += 1
        txt = ascii_txt

    # 3. Fix O/o -> 0 and I/l/| -> 1 inside labeled numeric ID / phone fields & Kuwait IBANs
    def _fix_num_token(tok: str) -> str:
        return tok.replace("O", "0").replace("o", "0").replace("I", "1").replace("l", "1").replace("|", "1")

    def _repl_labeled(m: re.Match) -> str:
        nonlocal fixes
        prefix, tok = m.group(1), m.group(2)
        fixed = _fix_num_token(tok)
        if fixed != tok:
            fixes += 1
        return prefix + fixed

    txt = re.sub(
        r"((?:الرقم\s*المدني|المدني|الرقم\s*الموحد|الرقم\s*الآلي|الهاتف|هاتف|Civil\s*ID|Mobile|Phone)\s*[:：\-]?\s*)([0-9OoIl|]{7,14})",
        _repl_labeled,
        txt,
        flags=re.IGNORECASE,
    )

    def _repl_iban(m: re.Match) -> str:
        nonlocal fixes
        raw_ib = m.group(0)
        head = raw_ib[:8]
        tail = _fix_num_token(raw_ib[8:])
        fixed = head + tail
        if fixed != raw_ib:
            fixes += 1
        return fixed

    txt = re.sub(r"\bKW[0-9OoIl]{2}[A-Z]{4}[A-Za-z0-9OoIl|]{22}\b", _repl_iban, txt)

    # 4. Strip repeated junk OCR symbols (keep MRZ '<' intact) and collapse excess blank lines
    out_lines: List[str] = []
    for line in txt.splitlines():
        if "<<<" in line:
            out_lines.append(line.strip())
            continue
        l_clean, n_j = re.subn(r"[~|_*=]{3,}", " ", line)
        if n_j:
            fixes += n_j
        l_clean = re.sub(r"[ \t]{2,}", " ", l_clean).strip()
        if l_clean:
            out_lines.append(l_clean)

    cleaned_final = "\n".join(out_lines)
    return {"ok": True, "cleaned_text": cleaned_final, "fixes_applied": fixes}

_MONTH_MAP_EN = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def parse_kuwait_vehicle_and_license(raw_text: str) -> Dict[str, Any]:
    """Deterministically parse Kuwait Vehicle Registration (دفتر السيارة) & Driving License (رخصة القيادة) text."""
    txt = to_ascii_digits(str(raw_text or "")).strip()
    if not txt:
        return {"ok": False, "error": "نص دفتر المركبة أو رخصة القيادة فارغ"}

    out: Dict[str, Any] = {}

    m_plate = re.search(
        r"(?:رقم\s*(?:اللوحة|اللوحه)|اللوحة|Plate\s*(?:No|Number))\s*[:：\-]?\s*([0-9]{1,2}\s*[-/]\s*[0-9]{3,6}|[0-9]{4,7})",
        txt,
        re.IGNORECASE,
    )
    if m_plate:
        out["plate_number"] = re.sub(r"\s+", "", m_plate.group(1))

    m_vin = re.search(
        r"(?:رقم\s*(?:الشاصي|الشاسي|القاعدة|الهيكل)|VIN|Chassis\s*(?:No|Number)?)\s*[:：\-]?\s*([A-HJ-NPR-Z0-9]{11,17})",
        txt,
        re.IGNORECASE,
    )
    if m_vin:
        out["chassis_number"] = m_vin.group(1).upper()

    m_make = re.search(
        r"(?:نوع\s*المركبة|الماركة|الطراز|السيارة|Make\s*/?\s*Model|Vehicle\s*Make|Model)\s*[:：\-]?\s*([^\n,|،؛;]{2,60})",
        txt,
        re.IGNORECASE,
    )
    if m_make:
        out["vehicle_make_model"] = re.sub(r"\s+", " ", m_make.group(1)).strip(" .:-")

    m_yr = re.search(
        r"(?:سنة\s*الصنع|الموديل|Model\s*Year|Year)\s*[:：\-]?\s*(19[7-9]\d|20[0-3]\d)\b",
        txt,
        re.IGNORECASE,
    )
    if m_yr:
        out["model_year"] = m_yr.group(1)

    m_col = re.search(
        r"(?:اللون|لون\s*المركبة|Color|Colour)\s*[:：\-]?\s*([^\n,|،؛;]{2,30})",
        txt,
        re.IGNORECASE,
    )
    if m_col:
        out["vehicle_color"] = re.sub(r"\s+", " ", m_col.group(1)).strip(" .:-")

    m_reg_exp = re.search(
        r"(?:انتهاء\s*(?:الدفتر|التسيير|الترخيص|التسجيل)|Registration\s*Expiry)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_reg_exp:
        nd = normalize_kuwait_date(m_reg_exp.group(1))
        if nd.get("valid"):
            out["registration_expiry"] = nd["dmy"]

    m_ins_exp = re.search(
        r"(?:انتهاء\s*التأمين|تاريخ\s*انتهاء\s*التأمين|Insurance\s*Expiry)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_ins_exp:
        nd = normalize_kuwait_date(m_ins_exp.group(1))
        if nd.get("valid"):
            out["insurance_expiry"] = nd["dmy"]

    m_ins_co = re.search(
        r"(?:شركة\s*التأمين|المؤمّن|Insurance\s*Company)\s*[:：\-]?\s*([^\n,|،؛;]{2,60})",
        txt,
        re.IGNORECASE,
    )
    if m_ins_co:
        out["insurance_company"] = re.sub(r"\s+", " ", m_ins_co.group(1)).strip(" .:-")

    m_dlic = re.search(
        r"(?:رقم\s*(?:رخصة\s*القيادة|الرخصة)|License\s*(?:No|Number))\s*[:：\-]?\s*([A-Za-z0-9\-]{5,18})",
        txt,
        re.IGNORECASE,
    )
    if m_dlic:
        out["driving_license_no"] = m_dlic.group(1).strip()

    m_cat = re.search(
        r"(?:فئة\s*الرخصة|نوع\s*الرخصة|الفئة|License\s*Category|Category)\s*[:：\-]?\s*([^\n,|،؛;]{2,35})",
        txt,
        re.IGNORECASE,
    )
    if m_cat:
        out["license_category"] = re.sub(r"\s+", " ", m_cat.group(1)).strip(" .:-")

    m_lic_exp = re.search(
        r"(?:انتهاء\s*الرخصة|تاريخ\s*انتهاء\s*الرخصة|License\s*Expiry)\s*[:：\-]?\s*(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
        txt,
        re.IGNORECASE,
    )
    if m_lic_exp:
        nd = normalize_kuwait_date(m_lic_exp.group(1))
        if nd.get("valid"):
            out["license_expiry"] = nd["dmy"]

    m_rest = re.search(
        r"(?:القيود|قيود\s*الرخصة|Restrictions?)\s*[:：\-]?\s*([^\n,|،؛;]{2,50})",
        txt,
        re.IGNORECASE,
    )
    if m_rest:
        out["license_restrictions"] = re.sub(r"\s+", " ", m_rest.group(1)).strip(" .:-")

    m_own = re.search(
        r"(?:اسم\s*(?:المالك|صاحب\s*المركبة|السائق)|المالك|Owner\s*Name|Driver\s*Name)\s*[:：\-]?\s*([^\n,|،؛;]{2,80})",
        txt,
        re.IGNORECASE,
    )
    if m_own:
        out["owner_name"] = re.sub(r"\s+", " ", m_own.group(1)).strip(" .:-")

    m_cid = re.search(
        r"(?:الرقم\s*المدني|مدني|Civil\s*ID)\s*[:：\-]?\s*(\d{12})\b",
        txt,
        re.IGNORECASE,
    )
    if m_cid:
        paci = validate_paci(m_cid.group(1))
        out["civil_id"] = m_cid.group(1)
        out["civil_id_valid"] = paci.get("valid", False)

    return {"ok": len(out) > 0, "fields_extracted": len(out), "parsed": out}


def _parse_flexible_date(raw: Any) -> Optional[datetime.date]:
    """Parse DD/MM/YYYY, YYYY-MM-DD, Arabic-Indic dates, or '09 Dec 2026' / 'Dec 9, 2026'."""
    s = to_ascii_digits(str(raw or "")).strip()
    if not s:
        return None
    d = parse_date(s)
    if d:
        return d
    m1 = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]{3,9})[,\s]+(\d{4})", s)
    if m1:
        mo = _MONTH_MAP_EN.get(m1.group(2).lower())
        if mo:
            try:
                return datetime.date(int(m1.group(3)), mo, int(m1.group(1)))
            except ValueError:
                return None
    m2 = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2})[,\s]+(\d{4})", s)
    if m2:
        mo = _MONTH_MAP_EN.get(m2.group(1).lower())
        if mo:
            try:
                return datetime.date(int(m2.group(3)), mo, int(m2.group(2)))
            except ValueError:
                return None
    return None


def normalize_form_values(
    values: Dict[str, Any],
    date_format: str = "dmy",
    include_tafqeet: bool = True,
) -> Dict[str, Any]:
    """Deterministically normalize dates (incl. Arabic digits & English month names), KWD 3-decimal amounts (+tafqeet),
    Kuwait 8-digit phones (+965/00965), IBANs, and Civil IDs before template filling."""
    if not isinstance(values, dict):
        return {"ok": False, "error": "values must be a dict"}

    norm: Dict[str, Any] = {}
    warnings: List[str] = []
    changes = 0

    for k, v in values.items():
        if v is None:
            norm[k] = v
            continue
        kl = str(k).lower()
        raw_s = str(v).strip()

        # 1. Dates
        if any(tok in kl for tok in ("date", "dob", "expiry", "issue", "start", "end", "تاريخ", "ميلاد", "انتهاء", "إصدار", "بداية", "نهاية")):
            dt = _parse_flexible_date(raw_s)
            if dt:
                formatted = dt.strftime("%Y-%m-%d") if date_format == "iso" else dt.strftime("%d/%m/%Y")
                if formatted != raw_s:
                    changes += 1
                norm[k] = formatted
                continue

        # 2. KWD Amounts / Salaries / Fees
        if any(tok in kl for tok in ("salary", "amount", "fee", "allowance", "basic", "total", "راتب", "مبلغ", "بدل", "رسوم", "قيمة", "إجمالي", "صافي")):
            if isinstance(v, bool):
                warnings.append(f"قيمة منطقية غير صالحة كمبلغ للحقل {k}: {v!r}")
                norm[k] = None
                continue
            cleaned_num = re.sub(r"(?:د\.?ك\.?|KWD|KD|دينار|كويتي|,|،|\s)", "", to_ascii_digits(raw_s), flags=re.IGNORECASE)
            try:
                raw_dec = Decimal(cleaned_num)
                if not raw_dec.is_finite():
                    warnings.append(f"قيمة مالية غير منتهية (NaN/Infinity) للحقل {k}: {raw_s}")
                    norm[k] = None
                    continue
                if raw_dec < 0:
                    warnings.append(f"المبلغ السالب غير مسموح به للحقل {k}: {raw_s}")
                    norm[k] = None
                    continue
                dec = raw_dec.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                formatted_amt = f"{dec:,.3f}"
                if formatted_amt != raw_s:
                    changes += 1
                norm[k] = formatted_amt
                if include_tafqeet:
                    tf = tafqeet_kwd(str(dec))
                    if tf.get("valid"):
                        norm[f"{k}_tafqeet_ar"] = tf["arabic_words"]
                        norm[f"{k}_tafqeet_en"] = tf["english_words"]
                continue
            except (InvalidOperation, ValueError):
                warnings.append(f"تعذر تطبيع المبلغ للحقل {k}: {raw_s}")
                norm[k] = None
                continue

        # 3. Kuwait Phone Numbers
        if any(tok in kl for tok in ("phone", "mobile", "tel", "هاتف", "نقال", "جوال", "موبايل")):
            digits = re.sub(r"\D", "", to_ascii_digits(raw_s))
            if digits.startswith("00965"):
                digits = digits[5:]
            elif digits.startswith("965") and len(digits) == 11:
                digits = digits[3:]
            ph = validate_kuwait_phone(digits)
            if ph.get("valid"):
                if digits != raw_s:
                    changes += 1
                norm[k] = digits
                continue
            else:
                warnings.append(f"رقم الهاتف للحقل {k} غير مطابق لصيغة الكويت (8 أرقام): {raw_s}")

        # 4. IBAN
        if any(tok in kl for tok in ("iban", "آيبان", "ايبان")):
            ib_clean = re.sub(r"\s+", "", to_ascii_digits(raw_s)).upper()
            if ib_clean != raw_s:
                changes += 1
            norm[k] = ib_clean
            continue

        # 5. Civil ID
        if any(tok in kl for tok in ("civil_id", "الرقم_المدني", "مدني")):
            cid_clean = re.sub(r"\D", "", to_ascii_digits(raw_s))
            if cid_clean and cid_clean != raw_s:
                changes += 1
            norm[k] = cid_clean or raw_s
            continue

        # Default string whitespace cleanup
        if isinstance(v, str):
            ws_clean = re.sub(r"\s+", " ", v).strip()
            if ws_clean != v:
                changes += 1
            norm[k] = ws_clean
        else:
            norm[k] = v

    return {
        "ok": True,
        "normalized": norm,
        "changes_count": changes,
        "warnings": warnings,
        "summary_ar": f"تم تطبيع القيم: {changes} تعديل | تحذيرات: {len(warnings)}",
    }


def _norm_ar_name(s: str) -> str:
    t = to_ascii_digits(str(s or "")).strip().lower()
    t = re.sub(r"[أإآ]", "ا", t)
    t = t.replace("ة", "ه").replace("ى", "ي")
    t = re.sub(r"[\u064b-\u065f\u0670]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def check_signatory_authority(
    company_auth_data: Any,
    proposed_signatories: Any,
    check_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify proposed signatory/signatories against Kuwaiti Signature Authorization (اعتماد التوقيع):
    checks license expiry, authorized name/Civil ID match, and sole (منفرد) vs joint (مجتمع) signing rules."""
    if isinstance(company_auth_data, str):
        parsed_res = parse_kuwait_company_auth(company_auth_data)
        auth_obj = parsed_res.get("parsed", {}) if parsed_res.get("ok") else {}
    elif isinstance(company_auth_data, dict):
        auth_obj = company_auth_data.get("parsed", company_auth_data)
    else:
        return {"ok": False, "error": "بيانات اعتماد التوقيع غير صالحة"}

    if isinstance(proposed_signatories, str):
        proposed_list = [x.strip() for x in re.split(r"[,،;؛\n]+", proposed_signatories) if x.strip()]
    elif isinstance(proposed_signatories, list):
        proposed_list = [str(x).strip() for x in proposed_signatories if str(x).strip()]
    else:
        proposed_list = []

    if not proposed_list:
        return {"ok": False, "error": "لم يتم تحديد اسم الموقّع المقترح"}

    today = parse_date(check_date) if check_date else datetime.date.today()
    blockers: List[str] = []
    warnings: List[str] = []

    # 1. Check license/authorization expiry
    license_status = "unknown"
    exp_str = auth_obj.get("license_expiry")
    if exp_str:
        exp_dt = parse_date(exp_str)
        if exp_dt:
            days_left = (exp_dt - today).days
            if days_left < 0:
                license_status = "expired"
                blockers.append(f"اعتماد التوقيع/الترخيص منتهي الصلاحية بتاريخ {exp_dt.strftime('%d/%m/%Y')} (منذ {abs(days_left)} يوماً).")
            elif days_left <= 30:
                license_status = "expiring_soon"
                warnings.append(f"اعتماد التوقيع/الترخيص ينتهي قريباً بتاريخ {exp_dt.strftime('%d/%m/%Y')} (متبقي {days_left} يوماً).")
            else:
                license_status = "active"

    # 2. Match proposed signatories against authorized list
    auth_sigs = auth_obj.get("signatories") or []
    if not auth_sigs and auth_obj.get("primary_signatory"):
        auth_sigs = [{
            "name": auth_obj["primary_signatory"],
            "authority": auth_obj.get("signatory_authority", "غير محدد"),
        }]

    if not auth_sigs:
        blockers.append("لا توجد قائمة مفوّضين بالتوقيع داخل بيانات الاعتماد المقدّمة.")

    matched: List[Dict[str, Any]] = []
    unmatched: List[str] = []
    for prop in proposed_list:
        prop_norm = _norm_ar_name(prop)
        prop_digits = re.sub(r"\D", "", to_ascii_digits(prop))
        found = None
        for a in auth_sigs:
            a_name = str(a.get("name") or "")
            a_norm = _norm_ar_name(a_name)
            a_cid = str(a.get("civil_id") or "")
            if (prop_digits and len(prop_digits) == 12 and a_cid == prop_digits) or (
                prop_norm and a_norm and (prop_norm == a_norm or prop_norm in a_norm or a_norm in prop_norm)
            ):
                found = a
                break
        if found:
            matched.append({
                "proposed": prop,
                "authorized_name": found.get("name"),
                "authority": found.get("authority", "غير محدد"),
                "civil_id": found.get("civil_id"),
            })
        else:
            unmatched.append(prop)
            blockers.append(f"الموقّع «{prop}» غير مدرج ضمن المفوّضين في اعتماد التوقيع.")

    # 3. Sole vs Joint authority rule
    if matched and not unmatched:
        has_sole = any(m.get("authority") == "منفرد" for m in matched)
        has_joint = any(m.get("authority") == "مجتمع" for m in matched)
        if has_joint and not has_sole and len(matched) < 2:
            blockers.append(
                f"صلاحية الموقّع «{matched[0]['authorized_name']}» هي توقيع «مجتمع» وتتطلب موقّعاً ثانياً مخوّلاً لإتمام المعاملة."
            )
        elif not has_sole and not has_joint:
            warnings.append("نوع صلاحية التوقيع (منفرد/مجتمع) غير محدد صراحةً في نص الاعتماد؛ يُنصح بالتأكد قبل التوقيع.")

    authorized = len(blockers) == 0 and len(matched) > 0
    summary_ar = (
        f"تدقيق صلاحية التوقيع: {'مخوّل ومطابق' if authorized else 'موقوف — توجد مخالفات'} | "
        f"موقّعون مطابقون: {len(matched)}/{len(proposed_list)} | موانع: {len(blockers)}"
    )
    return {
        "ok": True,
        "authorized": authorized,
        "license_status": license_status,
        "matched_signatories": matched,
        "unmatched_signatories": unmatched,
        "blockers": blockers,
        "warnings": warnings,
        "summary_ar": summary_ar,
    }


def validate_record(payload: Dict[str, Any]) -> Dict[str, Any]:
    today = parse_date(payload.get("today")) if payload.get("today") else datetime.date.today()
    errors: List[str] = []
    warnings: List[str] = []
    normalized: Dict[str, Any] = {}

    if payload.get("civil_id"):
        p = validate_paci(payload["civil_id"], today=today)
        normalized["paci"] = p
        if not p["valid"]:
            errors.append(p["error"])

    if payload.get("sponsor_civil_id"):
        sp = validate_paci(payload["sponsor_civil_id"], today=today)
        normalized["sponsor_paci"] = sp
        if not sp["valid"]:
            errors.append(f"الرقم المدني للكفيل: {sp['error']}")

    if payload.get("mrz_line1") and payload.get("mrz_line2"):
        m = parse_mrz_td3(payload["mrz_line1"], payload["mrz_line2"], today=today)
        normalized["mrz"] = m
        errors.extend(m["errors"])
        warnings.extend(m["warnings"])
    elif payload.get("mrz_td1_line1") and payload.get("mrz_td1_line2") and payload.get("mrz_td1_line3"):
        mt1 = parse_mrz_td1(payload["mrz_td1_line1"], payload["mrz_td1_line2"], payload["mrz_td1_line3"], today=today)
        normalized["mrz_td1"] = mt1
        errors.extend(mt1["errors"])
        warnings.extend(mt1["warnings"])
    elif payload.get("passport_expiry"):
        pe = check_passport_expiry(payload["passport_expiry"], today=today)
        normalized["passport_expiry"] = pe
        if pe.get("warning"):
            warnings.append(pe["warning"])

    if payload.get("phone"):
        ph = validate_kuwait_phone(payload["phone"])
        normalized["phone"] = ph
        if not ph["valid"]:
            warnings.append(ph["error"])

    if payload.get("passport_number"):
        pn = validate_passport_number(payload["passport_number"])
        normalized["passport_number"] = pn
        if not pn["valid"]:
            warnings.append(pn["error"])

    if payload.get("iban"):
        ib = validate_kuwait_iban(payload["iban"])
        normalized["iban"] = ib
        if not ib["valid"]:
            errors.append(ib["error"])

    if payload.get("governorate"):
        normalized["jawazat_governorate"] = normalize_jawazat_governorate(payload["governorate"])

    if payload.get("paci_number"):
        pa = validate_paci_address(payload["paci_number"])
        normalized["paci_address"] = pa
        if not pa["valid"]:
            warnings.append(pa["error"])

    if payload.get("residency_expiry"):
        re_chk = check_residency_expiry(payload["residency_expiry"], today=today)
        normalized["residency_expiry"] = re_chk
        if re_chk.get("warning"):
            warnings.append(re_chk["warning"])

    # Cross-check PACI DOB vs Passport DOB (Passport is first & final reference)
    paci_dob = (normalized.get("paci") or {}).get("dob")
    pass_dob = (normalized.get("mrz") or {}).get("fields", {}).get("dob") or payload.get("passport_dob")
    if paci_dob and pass_dob:
        d1, d2 = parse_date(paci_dob), parse_date(pass_dob)
        if d1 and d2 and d1 != d2:
            errors.append(
                f"تعارض جوهري في تاريخ الميلاد بين الجواز ({d2.strftime('%d/%m/%Y')}) والرقم المدني ({d1.strftime('%d/%m/%Y')})."
            )

    if payload.get("uniform_number"):
        un = validate_kuwait_uniform_number(payload["uniform_number"])
        normalized["uniform_number"] = un
        if not un["valid"]:
            warnings.append(un["error"])

    if payload.get("residency_article"):
        ra = validate_residency_article(payload["residency_article"])
        normalized["residency_article"] = ra
        if not ra["valid"]:
            warnings.append(ra["error"])

    if payload.get("cr_no"):
        cr = validate_moci_cr(payload["cr_no"])
        normalized["moci_cr"] = cr
        if not cr["valid"]:
            warnings.append(cr["error"])

    if payload.get("license_no"):
        lic = validate_moci_license(payload["license_no"])
        normalized["moci_license"] = lic
        if not lic["valid"]:
            warnings.append(lic["error"])

    if payload.get("file_number"):
        pf = validate_pam_file_number(payload["file_number"])
        normalized["pam_file"] = pf
        if not pf["valid"]:
            warnings.append(pf["error"])

    if payload.get("pifss_number"):
        pi = validate_pifss_number(payload["pifss_number"])
        normalized["pifss"] = pi
        if not pi["valid"]:
            warnings.append(pi["error"])

    if payload.get("probation_days") is not None or payload.get("annual_leave_days") is not None:
        warnings.extend(validate_labor_contract(payload.get("probation_days"), payload.get("annual_leave_days")))

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings, "normalized": normalized}


def main() -> None:
    parser = argparse.ArgumentParser(description="SmartForms v6.3 Kuwait Deterministic Validator")
    parser.add_argument("--civil-id", help="Validate 12-digit PACI Civil ID")
    parser.add_argument("--mrz1", help="ICAO TD3 MRZ Line 1")
    parser.add_argument("--mrz2", help="ICAO TD3 MRZ Line 2")
    parser.add_argument("--passport-expiry", help="Passport expiry date (DD/MM/YYYY or YYYY-MM-DD)")
    parser.add_argument("--phone", help="Kuwait 8-digit phone")
    parser.add_argument("--iban", help="Validate 30-char Kuwait IBAN")
    parser.add_argument("--uniform-number", help="Validate 9-digit Kuwait Unified Number (الرقم الموحد)")
    parser.add_argument("--residency-article", help="Validate Kuwait residency article (1/14/17/18/19/20/22/23/24)")
    parser.add_argument("--paci-address", help="Validate 8-digit PACI Automated Address Number")
    parser.add_argument("--pifss", help="Validate Kuwait PIFSS registration number")
    parser.add_argument("--moci-cr", help="Validate Kuwait MOCI CR number")
    parser.add_argument("--moci-license", help="Validate Kuwait MOCI commercial license number")
    parser.add_argument("--pam-file", help="Validate Kuwait PAM/Ashal employer file number")
    parser.add_argument("--qr", help="Parse Kuwait Mobile ID / Sahel QR payload string")
    parser.add_argument("--tafqeet", help="Convert KWD amount to formal Arabic & English words")
    parser.add_argument("--hijri-to-greg", help="Convert Hijri date (YYYY-MM-DD or DD/MM/YYYY) to Gregorian")
    parser.add_argument("--greg-to-hijri", help="Convert Gregorian date to Hijri")
    parser.add_argument("--civil-id-back", help="Parse Kuwait Civil ID back-side address & sponsor text")
    parser.add_argument("--company-auth", help="Parse Kuwait Commercial License & Signature Authorization text")
    parser.add_argument("--compliance-check", action="store_true", help="Run Kuwait expiry & age compliance gate on provided fields or --json-in")
    parser.add_argument("--template-name", default="", help="Optional template name for --compliance-check")
    parser.add_argument("--cross-verify-json", help="Path to JSON file with multi-document sources for cross-verification")
    parser.add_argument("--mask-pii", help="Partially mask Kuwaiti PII (Civil ID, IBAN, phone, passport) in text")
    parser.add_argument("--work-permit", help="Parse Kuwait PAM/Ashal Work Permit & Dhaman Health Insurance receipt text")
    parser.add_argument("--normalize-lookup", nargs=2, metavar=("KIND", "VALUE"), help="Normalize Kuwaiti official lookup (area|nationality|job|bank)")
    parser.add_argument("--hawyti-card", help="Parse Kuwait Mobile ID (هويتي) digital card text")
    parser.add_argument("--validate-wps-json", help="Validate Kuwait WPS payroll JSON array (PACI, IBAN, duplicates, 3-decimal net math)")
    parser.add_argument("--family-doc", help="Parse Kuwait marriage contract or birth certificate text")
    parser.add_argument("--clean-ocr", help="Clean Arabic/numeric OCR noise while preserving MRZ lines")
    parser.add_argument("--vehicle-doc", help="Parse Kuwait Vehicle Registration (دفتر المركبة) & Driving License text")
    parser.add_argument("--normalize-values-json", help="Path to JSON dict of form values to normalize (dates, 3-dec KWD, Kuwait phone, IBAN)")
    parser.add_argument("--date-format", choices=["dmy", "iso"], default="dmy", help="Target date format for --normalize-values-json")
    parser.add_argument("--check-signatory-json", help="Path to JSON with {company_auth, proposed_signatories, check_date} to verify signatory authority")
    parser.add_argument("--json-in", help="Path to JSON payload to validate")
    parser.add_argument("--leave-days", nargs=2, metavar=("START", "END"), help="Calculate inclusive Kuwait leave days between START and END")
    parser.add_argument("--residency-fees", nargs=2, metavar=("ARTICLE", "EXPIRY"), help="Calculate Kuwait residency renewal fees & late fines (article, expiry date)")
    parser.add_argument("--renewal-date", default=None, help="Optional renewal date for --residency-fees (DD/MM/YYYY or YYYY-MM-DD)")
    parser.add_argument("--years", type=int, default=1, help="Renewal years for --residency-fees (default: 1)")
    parser.add_argument("--compact", action="store_true", help="Emit minified single-line JSON")
    args = parser.parse_args()

    def _emit(obj: Any) -> None:
        if args.compact:
            print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(obj, ensure_ascii=False, indent=2))

    if args.leave_days:
        res = calculate_kuwait_leave_days(args.leave_days[0], args.leave_days[1])
        _emit(res)
        sys.exit(0 if res.get("valid") else 2)

    if args.residency_fees:
        res = calculate_kuwait_residency_fees(
            args.residency_fees[0], args.residency_fees[1],
            renewal_date_str=args.renewal_date, years=args.years,
        )
        _emit(res)
        sys.exit(0 if res.get("valid") else 2)

    if args.qr:
        res = parse_kuwait_qr_payload(args.qr)
        _emit({"ok": bool(res), "parsed": res})
        sys.exit(0 if res else 2)

    if args.tafqeet:
        res = tafqeet_kwd(args.tafqeet)
        _emit(res)
        sys.exit(0 if res.get("valid") else 2)

    if args.hijri_to_greg:
        res = hijri_to_gregorian(args.hijri_to_greg)
        _emit(res)
        sys.exit(0 if res.get("valid") else 2)

    if args.greg_to_hijri:
        res = gregorian_to_hijri(args.greg_to_hijri)
        _emit(res)
        sys.exit(0 if res.get("valid") else 2)

    if args.civil_id_back:
        res = parse_kuwait_civil_id_back(args.civil_id_back)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.company_auth:
        res = parse_kuwait_company_auth(args.company_auth)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.cross_verify_json:
        with open(args.cross_verify_json, "r", encoding="utf-8") as cf:
            src_payload = json.load(cf)
        res = cross_verify_documents(src_payload)
        _emit(res)
        sys.exit(0 if res.get("consistent") else 2)

    if args.mask_pii is not None:
        res = mask_sensitive_text(args.mask_pii)
        _emit(res)
        sys.exit(0)

    if args.work_permit:
        res = parse_kuwait_work_permit_and_dhaman(args.work_permit)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.normalize_lookup:
        res = normalize_kuwait_official_lookup(args.normalize_lookup[0], args.normalize_lookup[1])
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.hawyti_card:
        res = parse_hawyti_digital_card(args.hawyti_card)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.family_doc:
        res = parse_kuwait_family_docs(args.family_doc)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.clean_ocr is not None:
        res = clean_arabic_ocr_noise(args.clean_ocr)
        _emit(res)
        sys.exit(0)

    if args.vehicle_doc:
        res = parse_kuwait_vehicle_and_license(args.vehicle_doc)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.normalize_values_json:
        with open(args.normalize_values_json, "r", encoding="utf-8") as nf:
            nv_payload = json.load(nf)
        res = normalize_form_values(nv_payload, date_format=args.date_format)
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.check_signatory_json:
        with open(args.check_signatory_json, "r", encoding="utf-8") as sf:
            cs_payload = json.load(sf)
        res = check_signatory_authority(
            cs_payload.get("company_auth"),
            cs_payload.get("proposed_signatories"),
            check_date=cs_payload.get("check_date"),
        )
        _emit(res)
        sys.exit(0 if res.get("authorized") else 2)

    if args.validate_wps_json:
        with open(args.validate_wps_json, "r", encoding="utf-8") as wf:
            wps_recs = json.load(wf)
        res = validate_wps_payroll(wps_recs if isinstance(wps_recs, list) else wps_recs.get("records", []))
        _emit(res)
        sys.exit(0 if res.get("ok") else 2)

    if args.json_in:
        with open(args.json_in, "r", encoding="utf-8") as f:
            payload = json.load(f)
    else:
        payload = {
            "civil_id": args.civil_id,
            "mrz_line1": args.mrz1,
            "mrz_line2": args.mrz2,
            "passport_expiry": args.passport_expiry,
            "phone": args.phone,
            "iban": args.iban,
            "uniform_number": args.uniform_number,
            "residency_article": args.residency_article,
            "paci_number": args.paci_address,
            "pifss_number": args.pifss,
            "cr_no": args.moci_cr,
            "license_no": args.moci_license,
            "file_number": args.pam_file,
        }
    if args.compliance_check:
        res = check_kuwait_compliance_gate(payload, template_name=args.template_name)
        _emit(res)
        sys.exit(0 if res.get("compliant") else 2)

    result = validate_record(payload)
    _emit(result)
    sys.exit(0 if result["ok"] else 2)


if __name__ == "__main__":
    main()
