#!/usr/bin/env python3
"""
kuwait-forms-master v49.0.0 — Standalone Kuwait Residency/Visit/Driving Fee & Fine Calculator.
Aligned with Kuwait Law 114/2024 (3-decimal KWD Decimal arithmetic, PACI 5.000 KWD included by default).
"""
from __future__ import annotations

import datetime
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Optional

_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _to_ascii_digits(text: str) -> str:
    return text.translate(_DIGIT_TRANS)


def _parse_date(raw: Optional[str]) -> Optional[datetime.date]:
    if not raw or not isinstance(raw, str):
        return None
    s = _to_ascii_digits(raw).strip()
    m_iso = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        try:
            return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None
    m_dmy = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", s)
    if m_dmy:
        try:
            return datetime.date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            return None
    return None


def calculate_kuwait_residency_fees(
    article: str,
    expiry_date_str: Optional[str] = None,
    renewal_date_str: Optional[str] = None,
    years: int = 1,
    include_civil_id: bool = True,
) -> Dict[str, Any]:
    """
    حاسبة تقديرية موحّدة لرسوم تجديد الإقامة/الوثائق الكويتية وغرامات التأخير اليومية
    متوافقة بالكامل مع kuwait-government-master:
    - المواد المدعومة: 17 / 18 / 19 / 20 / 22 / 22_parents / 24 + visit_visa + driving_license
    - غرامة التأخير: 2.000 د.ك/يوم للمواد ورخصة القيادة، و10.000 د.ك/يوم لسمة الزيارة (بحد أقصى 600.000 د.ك).
    - تشمل رسم البطاقة المدنية (5.000 د.ك) افتراضياً (باستثناء visit_visa) وتعيد قيم Decimal بـ 3 منازل عشرية.
    """
    raw_art = _to_ascii_digits(str(article or "")).strip() if not isinstance(article, bool) else ""
    low_art = raw_art.lower()
    if low_art in ("visit_visa", "visit", "زيارة", "سمة زيارة"):
        art = "visit_visa"
    elif low_art in ("driving_license", "driving", "رخصة قيادة", "القيادة"):
        art = "driving_license"
    elif re.fullmatch(
        r"(?:(?:ال)?مادة|article[_\s]*|art\.?\s*)?\s*22(?:[_\s\-]+(?:parents|parent|والدين|الوالدين))",
        raw_art,
        flags=re.IGNORECASE,
    ):
        art = "22_parents"
    else:
        m_art = re.fullmatch(r"(?:(?:ال)?مادة|article[_\s]*|art\.?\s*)?\s*(\d+)", raw_art, flags=re.IGNORECASE)
        art = m_art.group(1) if m_art else ""

    d_exp = _parse_date(expiry_date_str) if expiry_date_str else None
    d_ren = _parse_date(renewal_date_str) if renewal_date_str else datetime.date.today()
    if expiry_date_str and not d_exp:
        return {"valid": False, "error": "تاريخ انتهاء غير صالح."}
    if renewal_date_str and not d_ren:
        return {"valid": False, "error": "تاريخ تجديد غير صالح."}

    if isinstance(years, bool):
        return {"valid": False, "error": "عدد السنوات يجب أن يكون عدداً صحيحاً بين 1 و 10."}
    if isinstance(years, str):
        norm_y = _to_ascii_digits(years).strip()
        if not norm_y or not norm_y.isdigit():
            return {"valid": False, "error": "عدد السنوات يجب أن يكون عدداً صحيحاً بين 1 و 10."}
        yrs = int(norm_y)
    elif isinstance(years, int):
        yrs = years
    else:
        return {"valid": False, "error": "عدد السنوات يجب أن يكون عدداً صحيحاً بين 1 و 10."}
    if yrs <= 0 or yrs > 10:
        return {"valid": False, "error": "عدد السنوات يجب أن يكون عدداً صحيحاً بين 1 و 10."}

    annual_fee_map = {
        "17": Decimal("10.000"),
        "18": Decimal("10.000"),
        "19": Decimal("10.000"),
        "20": Decimal("10.000"),
        "22": Decimal("10.000"),
        "22_parents": Decimal("200.000"),
        "24": Decimal("500.000"),
        "driving_license": Decimal("2.000"),
    }
    q = Decimal("0.001")
    if art not in annual_fee_map and art != "visit_visa":
        return {
            "valid": False,
            "error": f"مادة الإقامة أو نوع الوثيقة غير مدعوم لحساب الرسوم: {article} (المدعوم: 17، 18، 19، 20، 22، 22_parents، 24، visit_visa، driving_license).",
        }
    if art == "visit_visa":
        renewal_fee = Decimal("3.000")
        daily_fine = Decimal("10.000")
    else:
        renewal_fee = (annual_fee_map[art] * Decimal(yrs)).quantize(q, rounding=ROUND_HALF_UP)
        daily_fine = Decimal("2.000")

    overdue_days = max(0, (d_ren - d_exp).days) if (d_exp and d_ren) else 0
    fine_kwd = min(Decimal("600.000"), (Decimal(overdue_days) * daily_fine).quantize(q, rounding=ROUND_HALF_UP))
    apply_civil_id = bool(include_civil_id) and art not in ("visit_visa", "driving_license")
    civil_id_fee = Decimal("5.000") if apply_civil_id else Decimal("0.000")
    total_kwd = (renewal_fee + fine_kwd + civil_id_fee).quantize(q, rounding=ROUND_HALF_UP)
    total_with_civil_id = (renewal_fee + fine_kwd + (Decimal("0.000") if art in ("visit_visa", "driving_license") else Decimal("5.000"))).quantize(q, rounding=ROUND_HALF_UP)
    note = (
        "رسوم استرشادية تشمل رسم البطاقة المدنية (5.000 د.ك) ولا تشمل الضمان الصحي."
        if apply_civil_id
        else "رسوم استرشادية أساسية لا تشمل الضمان الصحي أو رسوم البطاقة المدنية (PACI)."
    )
    return {
        "valid": True,
        "article": art or str(article),
        "years": yrs,
        "overdue_days": overdue_days,
        "daily_fine_kwd": f"{daily_fine:.3f}",
        "renewal_fee_kwd": float(renewal_fee),
        "late_fine_kwd": float(fine_kwd),
        "civil_id_fee_kwd": float(civil_id_fee),
        "total_kwd": float(total_kwd),
        "renewal_fee_kwd_str": f"{renewal_fee:.3f}",
        "late_fine_kwd_str": f"{fine_kwd:.3f}",
        "civil_id_fee_kwd_str": f"{civil_id_fee:.3f}",
        "total_kwd_str": f"{total_kwd:.3f}",
        "total_with_civil_id_kwd_str": f"{total_with_civil_id:.3f}",
        "include_civil_id": apply_civil_id,
        "currency": "KWD",
        "review_required": True,
        "execution_authorized": False,
        "note": note,
    }
