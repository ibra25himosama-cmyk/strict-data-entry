#!/usr/bin/env python3
"""
kuwait-forms-master v48.0.0 — Standalone Kuwaiti Dinar (KWD) Formatting & Tafqeet Engine.
Exact Decimal(0.001) fils arithmetic + formal Arabic & English word conversion up to trillions.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List

_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _to_ascii_digits(text: str) -> str:
    return text.translate(_DIGIT_TRANS)


def format_kwd_amount(raw: Any) -> Dict[str, Any]:
    """Normalize and format Kuwaiti Dinar amount to 3 decimal places (fils) with exact Decimal arithmetic."""
    if isinstance(raw, bool) or raw is None:
        return {"valid": False, "error": f"قيمة المبلغ غير صالحة: {raw}"}
    s = _to_ascii_digits(str(raw)).replace("\u066b", ".").replace("\u066c", "").replace(",", "").strip()
    s_clean = re.sub(
        r"^(?:د\.ك\.?|دك|دينار\s+كويتي|دينار|kwd|kd)\s+|\s+(?:د\.ك\.?|دك|دينار\s+كويتي|دينار|kwd|kd)$",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", s_clean):
        return {"valid": False, "error": f"قيمة المبلغ غير صالحة: {raw}"}
    try:
        dec = Decimal(s_clean)
    except InvalidOperation:
        return {"valid": False, "error": f"قيمة المبلغ غير صالحة: {raw}"}
    if not dec.is_finite() or dec < Decimal("0"):
        return {"valid": False, "error": "المبلغ لا يمكن أن يكون سالباً أو غير صالح."}
    q = dec.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    dinars = int(q)
    fils = int((q - Decimal(dinars)) * Decimal(1000))
    formatted = f"{q:,.3f}"
    return {
        "valid": True,
        "amount": float(q),
        "amount_decimal": str(q),
        "dinars": dinars,
        "fils": fils,
        "formatted": formatted,
        "display_ar": f"{formatted} د.ك",
    }


_AR_ONES = ["", "واحد", "اثنان", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة"]
_AR_TENS = ["", "عشرة", "عشرون", "ثلاثون", "أربعون", "خمسون", "ستون", "سبعون", "ثمانون", "تسعون"]
_AR_TEENS = ["عشرة", "أحد عشر", "اثنا عشر", "ثلاثة عشر", "أربعة عشر", "خمسة عشر", "ستة عشر", "سبعة عشر", "ثمانية عشر", "تسعة عشر"]
_AR_HUNDREDS = ["", "مائة", "مائتان", "ثلاثمائة", "أربعمائة", "خمسمائة", "ستمائة", "سبعمائة", "ثمانمائة", "تسعمائة"]

_EN_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
            "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_EN_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _int_to_arabic(n: int) -> str:
    if n == 0:
        return "صفر"

    def _under_1000(x: int) -> str:
        parts: List[str] = []
        h, rem = divmod(x, 100)
        if h:
            parts.append(_AR_HUNDREDS[h])
        if rem:
            if rem < 10:
                parts.append(_AR_ONES[rem])
            elif rem < 20:
                parts.append(_AR_TEENS[rem - 10])
            else:
                t, o = divmod(rem, 10)
                if o:
                    parts.append(f"{_AR_ONES[o]} و{_AR_TENS[t]}")
                else:
                    parts.append(_AR_TENS[t])
        return " و".join(parts)

    parts: List[str] = []
    trillions, rem_t = divmod(n, 1_000_000_000_000)
    billions, rem_b = divmod(rem_t, 1_000_000_000)
    millions, rem = divmod(rem_b, 1_000_000)
    thousands, rest = divmod(rem, 1_000)
    if trillions:
        if trillions == 1:
            parts.append("تريليون")
        elif trillions == 2:
            parts.append("تريليونان")
        elif 3 <= trillions <= 10:
            parts.append(f"{_under_1000(trillions)} تريليونات")
        else:
            parts.append(f"{_under_1000(trillions)} تريليون")
    if billions:
        if billions == 1:
            parts.append("مليار")
        elif billions == 2:
            parts.append("ملياران")
        elif 3 <= billions <= 10:
            parts.append(f"{_under_1000(billions)} مليارات")
        else:
            parts.append(f"{_under_1000(billions)} مليار")
    if millions:
        if millions == 1:
            parts.append("مليون")
        elif millions == 2:
            parts.append("مليونان")
        elif 3 <= millions <= 10:
            parts.append(f"{_under_1000(millions)} ملايين")
        else:
            parts.append(f"{_under_1000(millions)} مليون")
    if thousands:
        if thousands == 1:
            parts.append("ألف")
        elif thousands == 2:
            parts.append("ألفان")
        elif 3 <= thousands <= 10:
            parts.append(f"{_under_1000(thousands)} آلاف")
        else:
            parts.append(f"{_under_1000(thousands)} ألف")
    if rest:
        parts.append(_under_1000(rest))
    return " و".join(parts)


def _int_to_english(n: int) -> str:
    if n == 0:
        return "Zero"

    def _under_1000(x: int) -> str:
        parts: List[str] = []
        h, rem = divmod(x, 100)
        if h:
            parts.append(f"{_EN_ONES[h]} Hundred")
        if rem:
            if rem < 20:
                parts.append(_EN_ONES[rem])
            else:
                t, o = divmod(rem, 10)
                parts.append(f"{_EN_TENS[t]} {_EN_ONES[o]}".strip())
        return " ".join(parts)

    parts: List[str] = []
    trillions, rem_t = divmod(n, 1_000_000_000_000)
    billions, rem_b = divmod(rem_t, 1_000_000_000)
    millions, rem = divmod(rem_b, 1_000_000)
    thousands, rest = divmod(rem, 1_000)
    if trillions:
        parts.append(f"{_under_1000(trillions)} Trillion")
    if billions:
        parts.append(f"{_under_1000(billions)} Billion")
    if millions:
        parts.append(f"{_under_1000(millions)} Million")
    if thousands:
        parts.append(f"{_under_1000(thousands)} Thousand")
    if rest:
        parts.append(_under_1000(rest))
    return " ".join(parts)


def tafqeet_kwd(raw: Any) -> Dict[str, Any]:
    """Convert a Kuwaiti Dinar amount (up to 3 decimals / fils) to formal Arabic and English words."""
    fmt = format_kwd_amount(raw)
    if not fmt.get("valid"):
        return fmt
    dinars = int(fmt["dinars"])
    fils = int(fmt["fils"])
    if dinars < 0 or dinars >= 10**15:
        return {"valid": False, "error": "المبلغ خارج النطاق المدعوم للتفقيط (يجب أن يكون بين 0 وأقل من كوادريليون دينار)."}

    def _dinar_phrase(d: int) -> str:
        if d == 0:
            return ""
        if d == 1:
            return "دينار كويتي واحد"
        if d == 2:
            return "ديناران كويتيان"
        if 3 <= (d % 100) <= 10:
            return f"{_int_to_arabic(d)} دنانير كويتية"
        if 11 <= (d % 100) <= 99:
            return f"{_int_to_arabic(d)} ديناراً كويتياً"
        return f"{_int_to_arabic(d)} دينار كويتي"

    def _fils_phrase(f: int) -> str:
        if f == 0:
            return ""
        if f == 1:
            return "فلس واحد"
        if f == 2:
            return "فلسان"
        if 3 <= (f % 100) <= 10:
            return f"{_int_to_arabic(f)} فلوس"
        if 11 <= (f % 100) <= 99:
            return f"{_int_to_arabic(f)} فلساً"
        return f"{_int_to_arabic(f)} فلس"

    ar_parts = [p for p in (_dinar_phrase(dinars), _fils_phrase(fils)) if p]
    ar_words = f"فقط {' و'.join(ar_parts)} لا غير" if ar_parts else "فقط صفر دينار كويتي لا غير"

    en_parts: List[str] = []
    if dinars:
        en_parts.append(f"{_int_to_english(dinars)} Kuwaiti {'Dinar' if dinars == 1 else 'Dinars'}")
    if fils:
        en_parts.append(f"{_int_to_english(fils)} Fils")
    en_words = f"Only {' and '.join(en_parts)}" if en_parts else "Only Zero Kuwaiti Dinars"

    return {
        **fmt,
        "arabic_words": ar_words,
        "english_words": en_words,
    }
