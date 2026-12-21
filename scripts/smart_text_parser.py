#!/usr/bin/env python3
"""SmartForms v7.0 — Smart Arabic Text-to-Fields Parser, Name Arabizer & One-Shot Fill (Pure Python).

Converts messy Arabic/Kuwaiti/Egyptian free-text or WhatsApp messages directly into
validated, template-ready JSON payloads (or filled PDF/DOCX outputs via one-shot-fill):
  1. Neural Intent & Template Routing via arabic_form_entry_neural.py + 21-template Vault Router.
  2. Deterministic Kuwaiti Entity Extraction & Validation via validate_kuwait.py:
     - 12-digit PACI Civil ID (applicant & sponsor) with mod-11 check & DOB extraction
     - 8-digit PACI Automated Address Number & Kuwaiti 8-digit mobile/landline
     - 30-char Kuwaiti IBAN (MOD 97-10 + bank name), File Number, Uniform Number, Signatory
     - Passport number, dates (DD/MM/YYYY), KWD amounts (3-decimal fils -> amount_kwd)
     - Governorate normalization, Residency Article, Entry Type, Gender, Nationality, Place
  3. Complete Pre-Clear & Fill across bundled PDF/DOCX templates (including Vault templates).
  4. Strict L0/L1 Compliance: never guesses missing fields (leave-blank) and blocks invalid PACI.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import validate_kuwait as vk


ARABIC_COUNTRIES = [
    "الكويت", "مصر", "السعودية", "الأردن", "الاردن", "سوريا", "لبنان", "السودان",
    "اليمن", "العراق", "فلسطين", "تونس", "المغرب", "الجزائر", "البحرين", "قطر",
    "عمان", "الإمارات", "الامارات", "الهند", "باكستان", "بنجلاديش", "بنغلاديش",
    "الفلبين", "نيبال", "سريلانكا", "إثيوبيا", "اثيوبيا", "إندونيسيا", "اندونيسيا",
    "تركيا", "إيران", "ايران", "أفغانستان", "افغانستان", "أوغندا", "اوغندا", "كينيا",
]

GOVERNORATE_PATTERNS = [
    "محافظة العاصمة", "العاصمة",
    "محافظة حولي", "محافطة حولي", "حولي",
    "محافظة الفروانية", "محافطة الفروانية", "الفروانية",
    "محافظة مبارك الكبير", "محافطة مبارك الكبير", "مبارك الكبير",
    "محافظة الأحمدي", "محافظة الاحمدي", "محافطة الأحمدي", "الأحمدي", "الاحمدي",
    "محافظة الجهراء", "محافطة الجهراء", "الجهراء",
]

RESTYPE_MAP = {
    "1": " 1 إشعار مغادرة",
    "14": " 14 مؤقتة",
    "17": " 17 حكومة",
    "18": " 18 عمل أهلي",
    "19": " 19 شريك",
    "20": " 20 عمالة منزلية",
    "22": " 22 إلتحاق بعائل",
    "23": " 23 دراسة",
    "24": " 24 كفيل نفسه",
}

ENTRY_TYPE_MAP = [
    ("عمالة منزلية", " عمالة منزلية"),
    ("عامل منزلي", " عمالة منزلية"),
    ("زيارة عائلية", " زيارة عائلية"),
    ("زيارة تجارية", " زيارة تجارية"),
    ("زيارة حكومية", " زياره حكومية"),
    ("للسياحة", " للسياحة"),
    ("سياحة", " للسياحة"),
    ("للعلاج", " للعلاج"),
    ("للدراسة", " للدراسة"),
    ("عمل أهلي", " عمل أهلي"),
    ("عمل بالحكومة", " عمل بالحكومة"),
    ("التحاق بعائل", " إلتحاق بعائل"),
    ("إلتحاق بعائل", " إلتحاق بعائل"),
    ("سمة عودة", " سمة عودة"),
]

COMMON_NAME_MAP = {
    "MOHAMMED": "محمد", "MUHAMMAD": "محمد", "MOHAMED": "محمد", "MOHAMMAD": "محمد", "MOHD": "محمد",
    "AHMED": "أحمد", "AHMAD": "أحمد", "ALI": "علي", "HASSAN": "حسن", "HASAN": "حسن",
    "HUSSAIN": "حسين", "HUSSEIN": "حسين", "HOSSAIN": "حسين", "HOSSEN": "حسين", "HOSEN": "حسين",
    "IBRAHIM": "إبراهيم", "ISMAIL": "إسماعيل",
    "ABDUL": "عبد ال", "ABDULLAH": "عبد الله", "ABDULLA": "عبد الله", "RAHMAN": "الرحمن",
    "RAHIM": "الرحيم", "KARIM": "الكريم", "AZIZ": "العزيز", "LATIF": "اللطيف",
    "OMAR": "عمر", "UMAR": "عمر", "OSMAN": "عثمان", "USMAN": "عثمان",
    "YOUSUF": "يوسف", "YUSUF": "يوسف", "KHALID": "خالد", "SALEM": "سالم", "SALIM": "سالم",
    "NASSER": "ناصر", "NASIR": "ناصر", "FAHAD": "فهد", "FAISAL": "فيصل", "RASHID": "راشد",
    "TARIQ": "طارق", "MALIK": "مالك", "SYED": "سيد", "SHAIKH": "شيخ", "SHEIKH": "شيخ",
    "KUMAR": "كومار", "SINGH": "سينغ", "SHARMA": "شارما", "KHAN": "خان",
    "PATEL": "باتيل", "GUPTA": "غوبتا", "CHANDRA": "تشاندرا", "THOMAS": "توماس",
    "JOSEPH": "جوزيف", "JOHN": "جون", "MARIA": "ماريا", "SANTOS": "سانتوس",
    "CRUZ": "كروز", "REYES": "رييس", "GARCIA": "غارسيا", "ISLAM": "إسلام",
    "UDDIN": "الدين", "ALAM": "عالم", "MIA": "ميا", "MIAH": "ميا",
    "BEGUM": "بيجوم", "KHATUN": "خاتون", "AKTER": "أكتر", "AKHTAR": "أختر",
    "WALID": "وليد", "TAREK": "طارق", "SAMI": "سامي", "ADEL": "عادل", "JAMAL": "جمال",
    "NABIL": "نبيل", "MUSTAFA": "مصطفى", "MOSTAFA": "مصطفى", "MAHMOUD": "محمود",
    "ESSAM": "عصام", "HISHAM": "هشام", "SHERIF": "شريف", "ASHRAF": "أشرف",
    "AYMAN": "أيمن", "WAEL": "وائل", "AMR": "عمرو", "EMAD": "عماد", "SAMEH": "سامح",
    "SAAD": "سعد", "BADER": "بدر", "MISHARI": "مشاري", "NAWAF": "نواف",
    "JASSIM": "جاسم", "JASSEM": "جاسم", "YACOUB": "يعقوب", "SULAIMAN": "سليمان",
    "HAMAD": "حمد", "MANSOUR": "منصور", "TURKI": "تركي", "SAUD": "سعود",
    "IMRAN": "عمران", "SHAHID": "شاهد", "ZAHID": "زاهد", "SALMAN": "سلمان",
}

DIGRAPH_MAP = [
    ("SH", "ش"), ("CH", "تش"), ("TH", "ث"), ("PH", "ف"), ("KH", "خ"),
    ("GH", "غ"), ("OO", "و"), ("EE", "ي"), ("AA", "ا"),
]
CHAR_MAP = {
    "A": "ا", "B": "ب", "C": "ك", "D": "د", "E": "ي", "F": "ف", "G": "غ",
    "H": "ه", "I": "ي", "J": "ج", "K": "ك", "L": "ل", "M": "م", "N": "ن",
    "O": "و", "P": "ب", "Q": "ق", "R": "ر", "S": "س", "T": "ت", "U": "و",
    "V": "ف", "W": "و", "X": "كس", "Y": "ي", "Z": "ز",
}

_NON_ALPHA_RE = re.compile(r"[^A-Za-z]")
_WS_RE = re.compile(r"\s+")
_IBAN_RE = re.compile(r"\bKW\d{2}[A-Za-z0-9]{26}\b", re.I)
_CID12_RE = re.compile(r"(?<!\d)(\d{12})(?!\d)")
_SPONSOR_CID_RE = re.compile(r"(?:الرقم\s*المدني\s*للكفيل|مدني\s*الكفيل|كفيل\s*مدني|الرقم\s*المدني\s*للترخيص)\s*[:#\-]?\s*(\d{12})\b")
_FILE_NO_RE = re.compile(r"(?:رقم\s*الملف|ملف\s*رقم)\s*[:#\-]?\s*(\d{5,12})\b")
_UNIFORM_NO_RE = re.compile(r"(?:الرقم\s*الموحد|رقم\s*موحد)\s*[:#\-]?\s*(\d{6,12})\b")
_SIGNATORY_RE = re.compile(r"(?:المفوض\s*بالتوقيع|المفوض|التوقيع\s*باسم)\s*[:#\-]?\s*([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){1,4})")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PASS_RE = re.compile(r"(?:جواز(?:\s*سفر)?|باسبور|passport(?:\s*no\.?)?)\s*[:#\-]?\s*([A-Za-z0-9]{6,9})\b", re.I)
_PACI_ADDR_RE = re.compile(r"(?:الرقم\s*الآلي|الرقم\s*الالي|آلي|الي|paci)\s*(?:للعنوان)?\s*[:#\-]?\s*(\d{8})\b", re.I)
_PHONE_CUE_RE = re.compile(r"(?:هاتف|نقال|موبايل|تلفون|تليفون|جوال|tel|phone)\s*[:#\-]?\s*(\+?965[\s\-]?)?(\d{8})\b", re.I)
_PHONE_BARE_RE = re.compile(r"(?<!\d)([5692]\d{7})(?!\d)")
_PASS_EXP_RE = re.compile(r"(?:انتهاء\s*(?:الجواز)?|ينتهي|صلاحية\s*الجواز)\s*[:\-]?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})")
_PASS_ISS_RE = re.compile(r"(?:إصدار\s*الجواز|اصدار\s*الجواز|تاريخ\s*(?:الإصدار|الاصدار)|صادر\s*في)\s*[:\-]?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})")
_RES_EXP_RE = re.compile(r"(?:انتهاء\s*(?:الإقامة|الاقامة|البطاقة)|إقامة\s*تنتهي|اقامة\s*تنتهي)\s*[:\-]?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})")
_DOC_DATE_RE = re.compile(r"(?:التاريخ|تاريخ\s*الكتاب|تاريخ\s*الشهادة)\s*[:\-]?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})")
_DOB_RE = re.compile(r"(?:ميلاد|مواليد|تاريخ\s*الميلاد|dob)\s*[:\-]?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})", re.I)
_LEAVE_RE = re.compile(r"من\s*(?:تاريخ)?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})\s*(?:إلى|الى|حتى|-)\s*(?:تاريخ)?\s*(\d{1,4}[/\-\.]\d{1,2}[/\-\.]\d{1,4})")
_SAL_RE = re.compile(r"(?:راتب|الراتب|معاش|براتب|خصم|بقيمة|مبلغ)\s*[:\-]?\s*(\d+(?:[,\.]\d+)?)\s*(?:د\.?ك|دينار|kwd)?", re.I)
_ART_RE = re.compile(r"(?:مادة|ماده|إقامة|اقامة)\s*(18|20|22|24|17|19|14|23|1)\b")
_BLK_RE = re.compile(r"(?:قطعة|قطعه)\s*[:#\-]?\s*(\d{1,3}[أ-يA-Za-z]?)\b")
_STR_RE = re.compile(r"(?:شارع)\s*[:#\-]?\s*([\u0600-\u06FF0-9]+(?:\s+[\u0600-\u06FF0-9]+){0,2})")
_BLD_RE = re.compile(r"(?:مبنى|مبني|قسيمة|قسيمه|منزل|بيت)\s*[:#\-]?\s*(\d{1,5}[أ-يA-Za-z]?)\b")
_AREA_RE = re.compile(r"(?:منطقة|منطقه)\s*[:#\-]?\s*([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){0,2})")
_REG_NO_RE = re.compile(r"(?:رقم\s*التسجيل|تسجيل\s*رقم)\s*[:#\-]?\s*([A-Za-z0-9\-/]+)")
_DEP_NO_RE = re.compile(r"(?:رقم\s*الإيداع|رقم\s*الايداع|إيداع)\s*[:#\-]?\s*([A-Za-z0-9\-/]+)")
_CR_NO_RE = re.compile(r"(?:السجل\s*التجاري|سجل\s*تجاري)\s*[:#\-]?\s*(\d{4,12})")
_LIC_NO_RE = re.compile(r"(?:رقم\s*الترخيص|ترخيص\s*رقم)\s*[:#\-]?\s*([A-Za-z0-9\-/]+)")
_PIFSS_NO_RE = re.compile(r"(?:رقم\s*التأمينات|رقم\s*التامينات|رقم\s*المؤمن\s*عليه|رقم\s*المنشأة\s*بالتأمينات)\s*[:#\-]?\s*(\d{6,12})\b")
_CENTRAL_NO_RE = re.compile(r"(?:الرقم\s*المركزي|رقم\s*مركزي)\s*[:#\-]?\s*(\d{4,12})\b")
_FLOOR_RE = re.compile(r"(?:الدور|الطابق|دور)\s*[:#\-]?\s*([\u0600-\u06FF0-9]{1,10})")
_UNIT_RE = re.compile(r"(?:شقة|شقه|وحدة|وحده|محل|مكتب)\s*[:#\-]?\s*([A-Za-z0-9\u0600-\u06FF\-]{1,10})")
_TO_COMP_RE = re.compile(r"(?:إلى|الى)\s*(?:شركة|مؤسسة)?\s*[:\-]?\s*((?:شركة|مؤسسة)\s+[\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){0,4})")
_LABOR_DEPT_RE = re.compile(r"(?:إدارة\s*عمل|ادارة\s*عمل)\s*[:\-]?\s*([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){0,2})")
_ACTIVITY_RE = re.compile(r"(?:مجال|نشاط)\s*[:\-]?\s*\(?([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){0,3})\)?")
_OCC_RE = re.compile(r"(?:المهنة|المهنه|الوظيفة|الوظيفه|بوظيفة|بوظيفه)\s*[:#\-]?\s*([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){0,2})")
_BLOOD_RE = re.compile(r"(?:فصيلة\s*(?:الدم)?|الدم)\s*[:\-]?\s*(AB|A|B|O)\s*([+\-])", re.I)
_FEMALE_RE = re.compile(r"\b(?:أنثى|انثى|خادمة|عاملة|زوجة|ابنة|للموظفة|السيدة)\b")
_MALE_RE = re.compile(r"\b(?:ذكر|موظف|عامل|سائق|خادم|للموظف|السيد)\b")
_AR_NAME_RE = re.compile(r"(?:الاسم|اسم\s*(?:العامل|الموظف|المدير|صاحب\s*الطلب)?|للموظف|للموظفة|للعامل|للمدير)\s*[:\-]?\s*([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){1,4})")
_EN_NAME_RE = re.compile(r"\b([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){1,4})\b")
_COMP_RE = re.compile(r"(?:الكفيل|الشركة|شركة|مؤسسة)\s*[:\-]?\s*([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){0,4})")
_BAD_PATH_RE = re.compile(r'[\\/:*?"<>|]+')

_COUNTRIES_ALT = "|".join(re.escape(c) for c in ARABIC_COUNTRIES)
_COUNTRY_CUE_RE = re.compile(rf"(?:جنسية|الجنسية|جنسيته|جنسيتها)\s*[:\-]?\s*({_COUNTRIES_ALT})\b")
_COUNTRY_BARE_RE = re.compile(rf"(?<!\S)({_COUNTRIES_ALT})(?!\S)")
_PLACE_CUE_RE = re.compile(rf"(?:محل\s*الميلاد|مكان\s*الميلاد|مواليد)\s*[:\-]?\s*({_COUNTRIES_ALT})\b")

_SLOT_ENTITY_KEYS = {
    "civil_id_paci": ("civil_id",),
    "passport_mrz": ("passport_number", "passport_expiry"),
    "arabic_en_name": ("arabic_name", "english_name"),
    "nationality_dob": ("nationality", "dob", "dob_from_paci"),
    "sponsor_company": ("sponsor_name", "sponsor_civil_id"),
    "residency_article": ("residency_article",),
    "kuwait_address": ("governorate", "area", "block", "street", "building", "paci_address"),
    "phone_email": ("phone", "email"),
    "salary_iban": ("amount_kwd", "iban"),
    "leave_dates": ("leave_start", "leave_end"),
}


def arabize_english_name(en_name: str, is_bangladesh: bool = False) -> Dict[str, Any]:
    """Deterministic phonetic arabization following SmartForms rules (MD -> ام دي, no hyphens)."""
    cleaned = vk.clean_name(en_name or "", is_bangladesh=False)
    tokens = [t for t in cleaned.split() if t]
    ar_tokens: List[str] = []
    for tok in tokens:
        up = _NON_ALPHA_RE.sub("", tok).upper()
        if not up:
            continue
        if up == "MD" and is_bangladesh:
            ar_tokens.append("ام دي")
            continue
        if up in COMMON_NAME_MAP:
            ar_tokens.append(COMMON_NAME_MAP[up])
            continue
        out = []
        i = 0
        while i < len(up):
            matched = False
            if i + 2 <= len(up):
                pair = up[i : i + 2]
                for dg, ar_dg in DIGRAPH_MAP:
                    if pair == dg:
                        out.append(ar_dg)
                        i += 2
                        matched = True
                        break
            if not matched:
                out.append(CHAR_MAP.get(up[i], ""))
                i += 1
        ar_tokens.append("".join(out))
    ar_full = _WS_RE.sub(" ", " ".join(ar_tokens)).replace("عبد ال ال", "عبد ال").replace("عبد ال ", "عبد ال").strip()
    return {
        "english_clean": cleaned,
        "arabic_phonetic": ar_full,
        "slots_4_en": split_name_4_slots(cleaned),
        "slots_4_ar": split_name_4_slots(ar_full),
    }


def split_name_4_slots(full_name: str) -> Dict[str, str]:
    """Split a full name into 4 slots per PAM Ashal rule (2 parts -> first + last; 1 part -> first only)."""
    parts = [p for p in vk.clean_name(full_name or "").split() if p]
    if not parts:
        return {"first": "", "second": "", "third": "", "last": ""}
    if len(parts) == 1:
        return {"first": parts[0], "second": "", "third": "", "last": ""}
    if len(parts) == 2:
        return {"first": parts[0], "second": "", "third": "", "last": parts[1]}
    if len(parts) == 3:
        return {"first": parts[0], "second": parts[1], "third": "", "last": parts[2]}
    return {"first": parts[0], "second": parts[1], "third": parts[2], "last": " ".join(parts[3:])}


def _extract_entities(raw_text: str) -> Dict[str, Any]:
    norm_res = vk.normalize_arabic_form_text(raw_text, ascii_digits=True)
    text = norm_res["normalized"]
    ent: Dict[str, Any] = {}
    errors: List[str] = []
    warnings: List[str] = []

    m_iban = _IBAN_RE.search(text)
    if m_iban:
        ib = vk.validate_kuwait_iban(m_iban.group(0))
        ent["iban"] = ib["iban"]
        ent["bank_name_ar"] = ib.get("bank_name_ar")
        if not ib["valid"]:
            errors.append(ib["error"])

    m_sp_cid = _SPONSOR_CID_RE.search(text)
    explicit_sp = m_sp_cid.group(1) if m_sp_cid else None
    cids = _CID12_RE.findall(text)
    app_cids = [c for c in cids if c != explicit_sp]
    if app_cids:
        p1 = vk.validate_paci(app_cids[0])
        ent["civil_id"] = app_cids[0]
        if p1["valid"]:
            ent["dob_from_paci"] = p1["dob"]
            ent["age"] = p1["age"]
        else:
            errors.append(f"الرقم المدني ({app_cids[0]}): {p1['error']}")
    sp_cid = explicit_sp or (app_cids[1] if len(app_cids) >= 2 and app_cids[1] != app_cids[0] else None)
    if sp_cid:
        p2 = vk.validate_paci(sp_cid)
        ent["sponsor_civil_id"] = sp_cid
        if not p2["valid"]:
            errors.append(f"الرقم المدني للكفيل ({sp_cid}): {p2['error']}")

    m_fno = _FILE_NO_RE.search(text)
    if m_fno:
        ent["file_number"] = m_fno.group(1)
    m_reg = _REG_NO_RE.search(text)
    if m_reg:
        ent["reg_no"] = m_reg.group(1)
    m_dep = _DEP_NO_RE.search(text)
    if m_dep:
        ent["deposit_no"] = m_dep.group(1)
    m_cr = _CR_NO_RE.search(text)
    if m_cr:
        ent["cr_no"] = m_cr.group(1)
    m_lic = _LIC_NO_RE.search(text)
    if m_lic:
        ent["license_no"] = m_lic.group(1)
    m_tocomp = _TO_COMP_RE.search(text)
    if m_tocomp:
        ent["to_company"] = m_tocomp.group(1).strip()
    m_ld = _LABOR_DEPT_RE.search(text)
    if m_ld:
        ent["labor_dept"] = m_ld.group(1).strip()
    m_act = _ACTIVITY_RE.search(text)
    if m_act:
        act_words = [w for w in m_act.group(1).split() if w not in {"الرقم", "المدني", "راتب", "بمهنة", "المهنة"}]
        if act_words:
            ent["business_activity"] = " ".join(act_words)

    m_uno = _UNIFORM_NO_RE.search(text)
    if m_uno:
        un_v = vk.validate_kuwait_uniform_number(m_uno.group(1))
        ent["uniform_number"] = un_v["uniform_number"]
        if not un_v["valid"]:
            warnings.append(un_v["error"])

    m_pifss = _PIFSS_NO_RE.search(text)
    if m_pifss:
        pi_v = vk.validate_pifss_number(m_pifss.group(1))
        ent["pifss_number"] = pi_v["pifss_number"]
        if not pi_v["valid"]:
            warnings.append(pi_v["error"])

    m_cent = _CENTRAL_NO_RE.search(text)
    if m_cent:
        ent["central_no"] = m_cent.group(1)

    m_flr = _FLOOR_RE.search(text)
    if m_flr:
        ent["floor"] = m_flr.group(1)

    m_unit = _UNIT_RE.search(text)
    if m_unit:
        ent["unit"] = m_unit.group(1)

    m_sig = _SIGNATORY_RE.search(text)
    if m_sig:
        sig_words = [w for w in m_sig.group(1).split() if w not in {"الشركة", "المدني", "رقم", "هاتف"}]
        if len(sig_words) >= 2:
            ent["authorized_signatory"] = " ".join(sig_words)

    m_email = _EMAIL_RE.search(text)
    if m_email:
        ent["email"] = m_email.group(0)

    m_pass = _PASS_RE.search(text)
    if m_pass:
        pn = vk.validate_passport_number(m_pass.group(1))
        ent["passport_number"] = pn["passport_number"]
        if not pn["valid"]:
            warnings.append(pn["error"])

    m_paci_addr = _PACI_ADDR_RE.search(text)
    if m_paci_addr:
        pa = vk.validate_paci_address(m_paci_addr.group(1))
        ent["paci_address"] = pa["paci_number"]

    m_phone = _PHONE_CUE_RE.search(text)
    if m_phone:
        ph = vk.validate_kuwait_phone(m_phone.group(2))
        ent["phone"] = ph["phone"]
        if not ph["valid"]:
            warnings.append(ph["error"])
    else:
        for cand8 in _PHONE_BARE_RE.findall(text):
            if cand8 != ent.get("paci_address") and cand8 != ent.get("file_number"):
                ph = vk.validate_kuwait_phone(cand8)
                if ph["valid"]:
                    ent["phone"] = ph["phone"]
                    break

    m_iss = _PASS_ISS_RE.search(text)
    if m_iss:
        dn = vk.normalize_kuwait_date(m_iss.group(1))
        if dn["valid"]:
            ent["passport_issue_date"] = dn["dmy"]

    m_exp = _PASS_EXP_RE.search(text)
    if m_exp:
        dn = vk.normalize_kuwait_date(m_exp.group(1))
        if dn["valid"]:
            ent["passport_expiry"] = dn["dmy"]
            pe = vk.check_passport_expiry(dn["dmy"])
            if pe.get("warning"):
                warnings.append(pe["warning"])

    m_res_exp = _RES_EXP_RE.search(text)
    if m_res_exp:
        dn = vk.normalize_kuwait_date(m_res_exp.group(1))
        if dn["valid"]:
            ent["residency_expiry"] = dn["dmy"]
            re_chk = vk.check_residency_expiry(dn["dmy"])
            if re_chk.get("warning"):
                warnings.append(re_chk["warning"])

    m_doc_dt = _DOC_DATE_RE.search(text)
    if m_doc_dt:
        dn = vk.normalize_kuwait_date(m_doc_dt.group(1))
        if dn["valid"]:
            ent["doc_date"] = dn["dmy"]

    m_dob = _DOB_RE.search(text)
    if m_dob:
        dn = vk.normalize_kuwait_date(m_dob.group(1))
        if dn["valid"]:
            ent["dob"] = dn["dmy"]
            if ent.get("dob_from_paci") and ent["dob_from_paci"] != dn["dmy"]:
                errors.append(f"تعارض جوهري في تاريخ الميلاد بين النص ({dn['dmy']}) والرقم المدني ({ent['dob_from_paci']}).")

    m_lv = _LEAVE_RE.search(text)
    if m_lv:
        lv = vk.calculate_kuwait_leave_days(m_lv.group(1), m_lv.group(2))
        if lv["valid"]:
            ent["leave_start"] = lv["start_dmy"]
            ent["leave_end"] = lv["end_dmy"]
            ent["leave_days"] = lv["days"]
            if lv.get("warning"):
                warnings.append(lv["warning"])
        else:
            errors.append(lv["error"])

    m_sal = _SAL_RE.search(text)
    if m_sal:
        kw = vk.tafqeet_kwd(m_sal.group(1))
        if kw["valid"]:
            ent["amount_kwd"] = kw["formatted"]
            ent["amount_display_ar"] = kw["display_ar"]
            ent["amount_kwd_ar_words"] = kw["arabic_words"]
            ent["amount_kwd_en_words"] = kw["english_words"]

    m_art = _ART_RE.search(text)
    if m_art:
        ent["residency_article"] = m_art.group(1)
        ent["restype_jawazat"] = RESTYPE_MAP.get(m_art.group(1), "")

    for cue, mapped_et in ENTRY_TYPE_MAP:
        if cue in text:
            ent["entry_type_jawazat"] = mapped_et
            break

    for g in GOVERNORATE_PATTERNS:
        if g in text:
            ent["governorate"] = vk.normalize_jawazat_governorate(g)
            break

    m_blk = _BLK_RE.search(text)
    if m_blk:
        ent["block"] = m_blk.group(1)

    m_str = _STR_RE.search(text)
    if m_str:
        str_words = []
        for w in m_str.group(1).split():
            if w in {"قطعة", "قطعه", "منزل", "مبنى", "قسيمة", "قسيمه", "شقة", "شقه", "هاتف", "الرقم", "محافظة"}:
                break
            str_words.append(w)
        if str_words:
            ent["street"] = " ".join(str_words)

    m_bld = _BLD_RE.search(text)
    if m_bld:
        ent["building"] = m_bld.group(1)

    m_area = _AREA_RE.search(text)
    if m_area:
        area_words = []
        for w in m_area.group(1).split():
            if w in {"قطعة", "قطعه", "شارع", "مبنى", "قسيمة", "منزل", "هاتف", "الرقم", "محافظة"}:
                break
            area_words.append(w)
        if area_words:
            ent["area"] = " ".join(area_words)

    m_occ = _OCC_RE.search(text)
    if m_occ:
        occ_words = []
        for w in m_occ.group(1).split():
            if w in {"الرقم", "المدني", "جواز", "راتب", "براتب", "هاتف", "محافظة", "الكفيل", "الجنسية", "على", "كفالة"}:
                break
            occ_words.append(w)
        if occ_words:
            ent["occupation"] = " ".join(occ_words)

    m_bt = _BLOOD_RE.search(text)
    if m_bt:
        ent["blood_type"] = m_bt.group(1).upper() + m_bt.group(2)

    m_pl = _PLACE_CUE_RE.search(text)
    if m_pl:
        ent["place_of_birth"] = m_pl.group(1)

    m_nat = _COUNTRY_CUE_RE.search(text)
    if m_nat:
        ent["nationality"] = m_nat.group(1)
    else:
        for c in _COUNTRY_BARE_RE.findall(text):
            if c != "الكويت" or "جنسية" in text or "الجنسية" in text:
                ent["nationality"] = c
                break

    if _FEMALE_RE.search(text):
        ent["sex"] = "أنثى"
    elif _MALE_RE.search(text):
        ent["sex"] = "ذكر"

    m_ar_name = _AR_NAME_RE.search(text)
    if m_ar_name:
        cand = m_ar_name.group(1).strip()
        stop_words = {"الرقم", "المدني", "جواز", "رقم", "مادة", "راتب", "براتب", "هاتف", "محافظة", "الكفيل", "الجنسية", "المهنة", "بوظيفة", "من", "في"}
        clean_words = []
        for w in cand.split():
            if w in stop_words:
                break
            clean_words.append(w)
        if len(clean_words) >= 2:
            ent["arabic_name"] = " ".join(clean_words)

    m_en_name = _EN_NAME_RE.search(raw_text)
    if m_en_name and not m_en_name.group(1).upper().startswith("KW"):
        ent["english_name"] = vk.clean_name(m_en_name.group(1))
        if not ent.get("arabic_name"):
            ent["arabized_suggestion"] = arabize_english_name(
                ent["english_name"], is_bangladesh=(ent.get("nationality") in ("بنجلاديش", "بنغلاديش"))
            )

    m_comp = _COMP_RE.search(text)
    if m_comp:
        prefix = "شركة " if "شركة" in m_comp.group(0) and not m_comp.group(1).startswith("شركة") else ""
        comp_words = []
        for w in (prefix + m_comp.group(1)).split():
            if w in {"المدني", "رقم", "هاتف", "محافظة", "جواز", "مادة", "راتب", "ولا", "ممنوع", "بأن", "بان"}:
                break
            comp_words.append(w)
        if comp_words:
            ent["sponsor_name"] = " ".join(comp_words)

    # Enrich from Kuwait Commercial License / Signature Authorization cues if present
    if any(cue in text for cue in ("اعتماد التوقيع", "المفوض بالتوقيع", "المخول بالتوقيع", "الترخيص التجاري", "السجل التجاري", "الرقم المدني للجهة", "Authorized Signatory")):
        co_auth = vk.parse_kuwait_company_auth(raw_text)
        if co_auth.get("ok"):
            cp = co_auth["parsed"]
            if cp.get("company_name_ar") and not ent.get("sponsor_name"):
                ent["sponsor_name"] = cp["company_name_ar"]
            for k_src, k_dst in (
                ("company_civil_id", "company_civil_id"),
                ("file_number", "file_number"),
                ("license_no", "license_no"),
                ("cr_no", "cr_no"),
                ("central_no", "central_no"),
                ("pifss_number", "pifss_number"),
                ("legal_entity", "legal_entity"),
                ("license_expiry", "license_expiry"),
                ("primary_signatory", "authorized_signatory"),
                ("signatory_authority", "signatory_authority"),
            ):
                if cp.get(k_src) and not ent.get(k_dst):
                    ent[k_dst] = cp[k_src]
            if cp.get("signatories"):
                ent["signatories"] = cp["signatories"]

    # Enrich from Kuwait Work Permit / Dhaman Health Insurance cues if present
    if any(cue in text for cue in ("إذن العمل", "اذن العمل", "الضمان الصحي", "التأمين الصحي", "Work Permit", "Dhaman")):
        wp_res = vk.parse_kuwait_work_permit_and_dhaman(raw_text)
        if wp_res.get("ok"):
            wp = wp_res["parsed"]
            for k_src, k_dst in (
                ("work_permit_no", "work_permit_no"),
                ("work_permit_start", "work_permit_start"),
                ("work_permit_expiry", "work_permit_expiry"),
                ("pam_job_title", "job_title"),
                ("registered_salary_kwd", "salary_kwd"),
                ("file_number", "file_number"),
                ("dhaman_policy_no", "dhaman_policy_no"),
                ("dhaman_expiry", "dhaman_expiry"),
            ):
                if wp.get(k_src) and not ent.get(k_dst):
                    ent[k_dst] = wp[k_src]

    return {"entities": ent, "errors": errors, "warnings": warnings}


def _map_to_template_payload(template: str, ent: Dict[str, Any], pattern_id: str) -> Dict[str, Any]:
    """Map extracted entities to exact field-maps.md keys (pre-clearing old samples & leaving missing blank)."""
    fields: Dict[str, str] = {}
    radio: Dict[str, str] = {}

    if template == "namoudhaj_jawazat.pdf":
        if "visit" in pattern_id or "سمة" in pattern_id or ent.get("entry_type_jawazat"):
            radio["Group1"] = "/0"
            fields["Dropdown1"] = "إصدار"
            if ent.get("entry_type_jawazat"):
                fields["EntrType"] = ent["entry_type_jawazat"]
        elif "absence" in pattern_id:
            radio["Group1"] = "/2"
        else:
            radio["Group1"] = "/1"
            if "renew" in pattern_id:
                fields["Dropdown1"] = "تجديد"
            elif "issue" in pattern_id:
                fields["Dropdown1"] = "إصدار"
            elif "transfer" in pattern_id:
                fields["Dropdown1"] = "نقل كفالة"
            elif "cancel" in pattern_id:
                fields["Dropdown1"] = "إلغاء"
        if ent.get("restype_jawazat"):
            fields["restype"] = ent["restype_jawazat"]
        if ent.get("residency_article") == "20" or (ent.get("occupation") in ("عامل منزلي", "خادم", "خادمة", "سائق") and not ent.get("civil_id")):
            radio["Group1"] = "/0"
            fields["EntrType"] = " عمالة منزلية"
            fields["Dropdown1"] = "إصدار"
            if ent.get("sponsor_name"):
                fields["Occupation1"] = "سائق" if ent.get("occupation") == "سائق" else "عامل منزلي"
            fields["Relation"] = ""
        if ent.get("arabic_name"):
            fields["Arabic name"] = ent["arabic_name"]
        if ent.get("english_name"):
            fields["Full Name"] = ent["english_name"]
        if ent.get("civil_id"):
            fields["CID"] = ent["civil_id"]
        if ent.get("uniform_number"):
            fields["Ref"] = ent["uniform_number"]
        if ent.get("nationality"):
            fields["Nationality"] = ent["nationality"]
        if ent.get("place_of_birth") or ent.get("nationality"):
            fields["Place"] = ent.get("place_of_birth") or ent.get("nationality", "")
        if ent.get("dob") or ent.get("dob_from_paci"):
            fields["DOB"] = ent.get("dob") or ent.get("dob_from_paci")
        if ent.get("sex"):
            fields["Sex1"] = ent["sex"]
        if ent.get("passport_number"):
            fields["Pass No"] = ent["passport_number"]
            fields["Pass Type"] = "عادي"
        if ent.get("passport_issue_date"):
            fields["Issue date"] = ent["passport_issue_date"]
        if ent.get("passport_expiry"):
            fields["Exp date"] = ent["passport_expiry"]
        if ent.get("occupation"):
            fields["Occupation1"] = ent["occupation"]
        if ent.get("amount_kwd"):
            fields["salary"] = ent["amount_kwd"]
        if ent.get("email"):
            fields["Email"] = ent["email"]
        if ent.get("sponsor_name"):
            fields["Comp Name"] = ent["sponsor_name"]
            if ent["sponsor_name"].startswith(("شركة", "مؤسسة")):
                fields["Nationality 1"] = "الكويت"
                if ent.get("uniform_number"):
                    fields["Ref-2"] = ent["uniform_number"]
        if ent.get("sponsor_civil_id"):
            fields["CID-2"] = ent["sponsor_civil_id"]
        if ent.get("governorate"):
            fields["Dropdown2"] = ent["governorate"]
        if ent.get("area"):
            fields["Dropdown3"] = ent["area"]
        if ent.get("block"):
            fields["Block"] = ent["block"]
        if ent.get("street"):
            fields["Street"] = ent["street"]
        if ent.get("building"):
            fields["Building"] = ent["building"]
        if ent.get("paci_address"):
            fields["CID-building"] = ent["paci_address"]
        if ent.get("phone"):
            fields["Tel"] = ent["phone"]
        return {"template": template, "fields": fields, "radio_buttons": radio}

    if template in ("isdar_rukhsat_qiyada.pdf", "tajdeed_rukhsat_qiyada.pdf"):
        if ent.get("arabic_name"):
            p = ent["arabic_name"].split()
            keys = ["الإسم الأول", "إسم الأب", "إسم الجد", "الإسم الرابع", "الإسم الأخير"]
            for i, w in enumerate(p[:5]):
                fields[keys[i]] = w
        if ent.get("civil_id"):
            fields["الرقم المدني"] = ent["civil_id"]
        if ent.get("uniform_number"):
            fields["الرقم الموحد"] = ent["uniform_number"]
        if ent.get("nationality"):
            fields["الجنسية"] = ent["nationality"]
        if ent.get("occupation"):
            fields["المهنة"] = ent["occupation"]
        if ent.get("sex"):
            fields["الجنس"] = ent["sex"]
        if ent.get("blood_type"):
            fields["فصيلة الدم"] = ent["blood_type"]
        if ent.get("phone"):
            fields["رقم الهاتف النقال"] = ent["phone"]
        if ent.get("sponsor_name"):
            fields["إسم الكفيل"] = ent["sponsor_name"]
        if ent.get("area"):
            fields["المنطقة"] = ent["area"]
        if ent.get("block"):
            fields["القطعة"] = ent["block"]
        if ent.get("street"):
            fields["الشارع"] = ent["street"]
        if ent.get("building"):
            fields["المنزل"] = ent["building"]
        dob_s = ent.get("dob") or ent.get("dob_from_paci")
        if dob_s:
            d, m, y = dob_s.split("/")
            fields["اليوم"] = str(int(d))
            fields["الشهر"] = str(int(m))
            fields["السنة"] = y
        return {"template": template, "fields": fields}

    if template == "pam_ashal":
        ar4 = split_name_4_slots(ent.get("arabic_name", ""))
        en4 = split_name_4_slots(ent.get("english_name", ""))
        fields = {
            "الاسم الأول": ar4["first"], "الاسم الثاني": ar4["second"],
            "الاسم الثالث": ar4["third"], "اسم العائلة": ar4["last"],
            "الاسم الأول (الأجنبي)": en4["first"], "الاسم الثاني (الأجنبي)": en4["second"],
            "الاسم الثالث (الأجنبي)": en4["third"], "اسم العائلة (الأجنبي)": en4["last"],
            "الجنسية": ent.get("nationality", ""),
            "الجنس": ent.get("sex", ""),
            "تاريخ الميلاد": ent.get("dob") or ent.get("dob_from_paci", ""),
            "رقم جواز السفر": ent.get("passport_number", ""),
            "تاريخ انتهاء جواز السفر": ent.get("passport_expiry", ""),
        }
        return {"template": "pam_ashal", "fields": {k: v for k, v in fields.items() if v}}

    if template == "talab_ijaza.docx":
        paras: List[Dict[str, Any]] = []
        tables: List[Dict[str, Any]] = []
        if ent.get("arabic_name"):
            paras.append({"index": 11, "replacements": [{"old": "الاسم / ", "new": f"الاسم / {ent['arabic_name']}"}]})
            tables.append({"table": 0, "row": 1, "col": 0, "paragraph": 0, "replacements": [{"set_text": ent["arabic_name"]}]})
        if ent.get("civil_id"):
            tables.append({"table": 0, "row": 1, "col": 1, "paragraph": 0, "replacements": [{"set_text": ent["civil_id"]}]})
        if ent.get("nationality"):
            tables.append({"table": 0, "row": 1, "col": 2, "paragraph": 0, "replacements": [{"set_text": ent["nationality"]}]})
        if ent.get("leave_start"):
            tables.append({"table": 0, "row": 1, "col": 3, "paragraph": 0, "replacements": [{"set_text": ent["leave_start"]}]})
        if ent.get("leave_end"):
            tables.append({"table": 0, "row": 1, "col": 4, "paragraph": 0, "replacements": [{"set_text": ent["leave_end"]}]})
        return {"template": template, "docx_spec": {"paragraphs": paras, "tables": tables}, "fields": {k: ent[k] for k in ("arabic_name", "civil_id", "nationality", "leave_start", "leave_end", "leave_days") if ent.get(k)}}

    if template == "kitab_khasm.docx":
        paras = []
        if ent.get("sponsor_name"):
            paras.append({"index": 0, "replacements": [{"set_text": ent["sponsor_name"]}]})
        if ent.get("arabic_name"):
            paras.append({"index": 2, "replacements": [{"old": "إلى السيد/ ", "new": f"إلى السيد/ {ent['arabic_name']}"}]})
            paras.append({"index": 19, "replacements": [{"old": "أقر أنا العامل/ ", "new": f"أقر أنا العامل/ {ent['arabic_name']}"}]})
        if ent.get("occupation"):
            paras.append({"index": 3, "replacements": [{"old": "المهنة: ", "new": f"المهنة: {ent['occupation']}"}]})
        if ent.get("civil_id"):
            paras.append({"index": 4, "replacements": [{"old": "الرقم المدني: ", "new": f"الرقم المدني: {ent['civil_id']}"}]})
        if ent.get("amount_kwd"):
            paras.append({"index": 11, "replacements": [{"old": "قيمة الخصم:  د.ك.", "new": f"قيمة الخصم: {ent['amount_kwd']} د.ك."}]})
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("arabic_name", "civil_id", "amount_kwd", "sponsor_name", "occupation") if ent.get(k)}}

    if template == "iqrar_ziyara.docx":
        tables = []
        if ent.get("arabic_name") or ent.get("nationality"):
            ar_n = ent.get("arabic_name", "")
            nat = ent.get("nationality", "")
            tables.append({"table": 0, "row": 0, "col": 0, "paragraph": 6, "replacements": [{"old": "السيد /      الجنسية :     ", "new": f"السيد / {ar_n}   الجنسية : {nat}"}]})
        if ent.get("passport_number"):
            tables.append({"table": 0, "row": 0, "col": 0, "paragraph": 7, "replacements": [{"old": "جواز سفر رقم                 ", "new": f"جواز سفر رقم {ent['passport_number']} "}]})
            tables.append({"table": 0, "row": 0, "col": 0, "paragraph": 12, "replacements": [{"old": "document no,              ", "new": f"document no, {ent['passport_number']} "}]})
        if ent.get("english_name"):
            tables.append({"table": 0, "row": 0, "col": 0, "paragraph": 11, "replacements": [{"old": "Mr. /", "new": f"Mr. / {ent['english_name']}"}]})
        return {"template": template, "docx_spec": {"tables": tables}, "fields": {k: ent[k] for k in ("arabic_name", "english_name", "nationality", "passport_number") if ent.get(k)}}

    if template == "istilam_user_dakhiliya.docx":
        paras = []
        if ent.get("arabic_name"):
            paras.append({"index": 6, "replacements": [{"old": "وافوض السيد/ ", "new": f"وافوض السيد/ {ent['arabic_name']}"}]})
        if ent.get("civil_id"):
            paras.append({"index": 7, "replacements": [{"old": "بطاقة مدنية / ", "new": f"بطاقة مدنية / {ent['civil_id']}"}]})
        if ent.get("uniform_number"):
            paras.append({"index": 8, "replacements": [{"old": "الرقم الموحد للشركة / ", "new": f"الرقم الموحد للشركة / {ent['uniform_number']}"}]})
        if ent.get("email"):
            paras.append({"index": 9, "replacements": [{"old": "الايميل /        ", "new": f"الايميل / {ent['email']}"}]})
        if ent.get("sponsor_name"):
            paras.append({"index": 13, "replacements": [{"old": "اسم الشركة / ", "new": f"اسم الشركة / {ent['sponsor_name']}"}]})
        if ent.get("phone"):
            paras.append({"index": 16, "replacements": [{"old": "رقم الهاتف / ", "new": f"رقم الهاتف / {ent['phone']} "}]})
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("arabic_name", "civil_id", "uniform_number", "email", "sponsor_name", "phone") if ent.get(k)}}

    if template == "iqrar_user_dakhiliya.docx":
        paras = []
        if ent.get("arabic_name"):
            paras.append({"index": 3, "replacements": [{"old": "أتعهد أنا /   – ", "new": f"أتعهد أنا / {ent['arabic_name']} – {ent.get('sponsor_name', '')}"}]})
            paras.append({"index": 19, "replacements": [{"old": "الاسم /  ", "new": f"الاسم / {ent['arabic_name']}"}]})
        if ent.get("civil_id"):
            paras.append({"index": 4, "replacements": [{"old": "بطاقة مدنية رقم ()", "new": f"بطاقة مدنية رقم ({ent['civil_id']})"}]})
        if ent.get("phone"):
            paras.append({"index": 22, "replacements": [{"old": "رقم الهاتف:", "new": f"رقم الهاتف: {ent['phone']}"}]})
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("arabic_name", "sponsor_name", "civil_id", "phone") if ent.get(k)}}

    if template == "vault_templates/tasreeh_anshita_tijariya.pdf":
        f: Dict[str, Any] = {}
        if ent.get("arabic_name"):
            f["الاسم"] = ent["arabic_name"]
        if ent.get("civil_id"):
            f["الرقم_الموحد"] = ent["civil_id"]
        if ent.get("dob") or ent.get("dob_from_paci"):
            f["تاريخ_الميلاد"] = ent.get("dob") or ent.get("dob_from_paci", "")
        if ent.get("nationality"):
            f["الجنسية"] = ent["nationality"]
        if ent.get("file_number"):
            f["رقم_الملف"] = ent["file_number"]
        if ent.get("paci_address"):
            f["عنوان_السكن"] = ent["paci_address"]
        if ent.get("company_address"):
            f["عنوان_العمل"] = ent["company_address"]
        return {"template": template, "fields": f, "radio_buttons": {}}

    if template == "vault_templates/shahadat_ratib_ar.docx":
        # Full pre-clear of all sample data in P[1], P[2], P[6], P[7], P[13]
        comp = ent.get("sponsor_name", "")
        paras = [
            {"index": 1, "replacements": [{"set_text": comp}]},
            {"index": 2, "replacements": [{"set_text": f"التاريخ: {ent['doc_date']}" if ent.get("doc_date") else "التاريخ:"}]},
            {"index": 6, "replacements": [{"set_text": f"تشهد {comp}".strip() if comp else "تشهد الشركة"}]},
            {"index": 13, "replacements": [{"set_text": ent.get("authorized_signatory", "")}]},
        ]
        title_p = "السيدة/" if ent.get("sex") == "أنثى" else "السيد/"
        name_p = ent.get("arabic_name", "")
        nat_p = f" – {ent['nationality']} الجنسية" if ent.get("nationality") else ""
        cid_p = f" - ويحمل بطاقة مدنية رقم ({ent['civil_id']})" if ent.get("civil_id") else ""
        occ_p = f"، ويعمل لدينا بوظيفة ({ent['occupation']})" if ent.get("occupation") else ""
        sal_p = f" ويتقاضى راتب شهري وقدره {ent['amount_kwd']} د.ك" if ent.get("amount_kwd") else ""
        p7_text = f"بأن {title_p} {name_p}{nat_p}{cid_p}{occ_p}{sal_p} ما يزال على رأس العمل حتى تاريخه."
        paras.append({"index": 7, "replacements": [{"set_text": _WS_RE.sub(" ", p7_text).strip()}]})
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("arabic_name", "civil_id", "nationality", "occupation", "amount_kwd", "sponsor_name", "authorized_signatory") if ent.get(k)}}

    if template == "vault_templates/shahadat_ratib_en.docx":
        paras = [
            {"index": 1, "replacements": [{"set_text": f"DATE : {ent['doc_date']}" if ent.get("doc_date") else "DATE :"}]},
            {"index": 9, "replacements": [{"set_text": f"Name:{ent.get('english_name', '')}"}]},
            {"index": 10, "replacements": [{"set_text": f"Nationality:{ent.get('nationality', '')}"}]},
            {"index": 11, "replacements": [{"set_text": f"Passport No.:{ent.get('passport_number', '')}"}]},
            {"index": 12, "replacements": [{"set_text": f"Is working with {ent.get('sponsor_name', '')} as per below details:-"}]},
            {"index": 13, "replacements": [{"set_text": "Appointment Date:"}]},
            {"index": 14, "replacements": [{"set_text": f"Job Title:{ent.get('occupation', '')}"}]},
            {"index": 15, "replacements": [{"set_text": f"Total Salary:KD {ent['amount_kwd']}/-" if ent.get("amount_kwd") else "Total Salary:"}]},
            {"index": 20, "replacements": [{"set_text": ent.get("sponsor_name", "")}]},
            {"index": 21, "replacements": [{"set_text": ent.get("authorized_signatory", "")}]},
            {"index": 22, "replacements": [{"set_text": f"Mobile:{ent.get('phone', '')}"}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("english_name", "nationality", "passport_number", "occupation", "amount_kwd", "sponsor_name", "authorized_signatory", "phone") if ent.get(k)}}

    if template == "vault_templates/talab_simat_dukhul.docx":
        comp = ent.get("sponsor_name", "")
        paras = [
            {"index": 3, "replacements": [{"set_text": f"الجنسية : {ent.get('nationality', '')}"}]},
            {"index": 4, "replacements": [{"set_text": f"المهنة / {ent.get('occupation', '')}"}]},
            {"index": 8, "replacements": [{"set_text": f"علي كفالة : {comp}"}]},
            {"index": 9, "replacements": [{"set_text": f"رقم الملف : {ent.get('file_number', '')}"}]},
            {"index": 10, "replacements": [{"set_text": f"اسم الترخيص : {comp}"}]},
            {"index": 11, "replacements": [{"set_text": f"الرقم المدني للترخيص : {ent.get('sponsor_civil_id', '')}"}]},
            {"index": 18, "replacements": [{"set_text": f"الاسم / {ent.get('authorized_signatory', '')}"}]},
        ]
        tables = [
            {"table": 0, "row": 1, "col": 0, "paragraph": 0, "replacements": [{"set_text": "1"}]},
            {"table": 0, "row": 1, "col": 1, "paragraph": 0, "replacements": [{"set_text": ent.get("arabic_name", "")}]},
            {"table": 0, "row": 1, "col": 1, "paragraph": 1, "replacements": [{"set_text": ent.get("english_name", "")}]},
            {"table": 0, "row": 1, "col": 2, "paragraph": 0, "replacements": [{"set_text": ent.get("nationality", "")}]},
            {"table": 0, "row": 1, "col": 3, "paragraph": 0, "replacements": [{"set_text": ent.get("passport_number", "")}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras, "tables": tables}, "fields": {k: ent[k] for k in ("arabic_name", "english_name", "nationality", "occupation", "passport_number", "sponsor_name", "sponsor_civil_id", "file_number", "authorized_signatory") if ent.get(k)}}

    if template == "vault_templates/itimad_tawqee_muroor.docx":
        paras = [
            {"index": 1, "replacements": [{"set_text": ent.get("sponsor_name", "")}]},
            {"index": 4, "replacements": [{"set_text": f"التاريخ : {ent['doc_date']}" if ent.get("doc_date") else "التاريخ :"}]},
            {"index": 15, "replacements": [{"set_text": f"الاسم / {ent.get('authorized_signatory', '')}"}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("sponsor_name", "authorized_signatory") if ent.get(k)}}

    if template == "vault_templates/taahud_mudeer_jadeed.docx":
        comp = ent.get("sponsor_name", "")
        dt_s = ent.get("doc_date", "")
        nat_s = f" – {ent['nationality']} الجنسية" if ent.get("nationality") else ""
        cid_s = f" - الرقم المدني ({ent['civil_id']})" if ent.get("civil_id") else ""
        paras = [
            {"index": 1, "replacements": [{"set_text": f"{comp} التاريخ: {dt_s}".strip()}]},
            {"index": 6, "replacements": [{"set_text": _WS_RE.sub(" ", f"بالإشارة إلى الموضوع أعلاه نتعهد نحن / {comp} بأن السيد / {ent.get('arabic_name', '')}{nat_s}{cid_s} هو المدير العام للشركة.").strip()}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("sponsor_name", "arabic_name", "nationality", "civil_id") if ent.get(k)}}

    if template == "vault_templates/taahud_mudeer_sabiq.docx":
        comp = ent.get("sponsor_name", "")
        nat_s = f" - {ent['nationality']} الجنسية" if ent.get("nationality") else ""
        cid_s = f" ويحمل رقم مدني ({ent['civil_id']})" if ent.get("civil_id") else ""
        paras = [
            {"index": 1, "replacements": [{"set_text": comp}]},
            {"index": 2, "replacements": [{"set_text": f"التاريخ: {ent['doc_date']}" if ent.get("doc_date") else "التاريخ:"}]},
            {"index": 6, "replacements": [{"set_text": _WS_RE.sub(" ", f"أتعهد أنا السيد/ {ent.get('arabic_name', '')}{nat_s}{cid_s} بأنه لا توجد أي التزامات مالية أو إدارية").strip()}]},
            {"index": 7, "replacements": [{"set_text": comp}]},
            {"index": 14, "replacements": [{"set_text": ent.get("arabic_name", "")}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("sponsor_name", "arabic_name", "nationality", "civil_id") if ent.get(k)}}

    if template == "vault_templates/mahdar_ijtima_mudeer.docx":
        paras = []
        if ent.get("sponsor_name"):
            for pi in (5, 8, 17):
                paras.append({"index": pi, "replacements": [{"old": "شركة التخصيص العقارية", "new": ent["sponsor_name"]}]})
        if ent.get("arabic_name"):
            for pi in (9, 11, 18):
                paras.append({"index": pi, "replacements": [{"old": "السعيد أحمد يوسف السعيد", "new": ent["arabic_name"]}]})
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("sponsor_name", "arabic_name") if ent.get(k)}}

    if template == "vault_templates/gharamat_mustafeed_feeli.docx":
        comp = ent.get("sponsor_name", "")
        amt = ent.get("amount_kwd", "1000")
        cr = ent.get("cr_no", "")
        owner = ent.get("arabic_name", "")
        cid = ent.get("civil_id", "")
        dt = ent.get("doc_date", "")
        paras = [
            {"index": 5, "replacements": [{"set_text": f"نحيط سيادتكم علما بانه تم تغريم شركة / {comp} غرامة {amt} دينار كويتي – السجل التجاري / {cr} - وهي مملوكة للسيد / {owner} رقم مدني / {cid}"}]},
            {"index": 6, "replacements": [{"set_text": f"وتم إجراء معاملة إضافة المستفيد الفعلي بتاريخ / {dt} عن طريق تطبيق سهل وتمت الموافقة عليها، فنرجو من سيادتكم التفضل والتكرم بالنظر في هذا الموضوع."}]},
            {"index": 14, "replacements": [{"set_text": f"                                                                     اسم الشركة / {comp}"}]},
            {"index": 15, "replacements": [{"set_text": f"                                                                المفوض بالتوقيع / {owner}"}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("sponsor_name", "amount_kwd", "cr_no", "arabic_name", "civil_id", "doc_date") if ent.get(k)}}

    if template == "vault_templates/mahdar_ijtima_jamiya_umumiya.docx":
        comp = ent.get("sponsor_name", "")
        dt = ent.get("doc_date", "")
        scid = ent.get("sponsor_civil_id") or ent.get("civil_id", "")
        lic = ent.get("license_no", "")
        paras = [
            {"index": 1, "replacements": [{"set_text": comp or "اسم الشركة / "}]},
            {"index": 3, "replacements": [{"set_text": f"انه في تاريخ: {dt}"}]},
            {"index": 4, "replacements": [{"set_text": f"تم اجتماع الشركاء بــشركة / {comp}"}]},
            {"index": 9, "replacements": [{"set_text": f"رقم الجهة المدني ({scid}) - رقم الترخيص ({lic})"}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("sponsor_name", "doc_date", "sponsor_civil_id", "civil_id", "license_no") if ent.get(k)}}

    if template == "vault_templates/naql_milkiyat_alama_tijariya.docx":
        paras = [
            {"index": 5, "replacements": [{"set_text": f"• رقم التسجيل: ({ent.get('reg_no', '')}) — رقم الإيداع: ({ent.get('deposit_no', '')})"}]},
            {"index": 6, "replacements": [{"set_text": f"• مـن: {ent.get('sponsor_name', '')}"}]},
            {"index": 7, "replacements": [{"set_text": f"• إلـى: {ent.get('to_company', '')}"}]},
            {"index": 8, "replacements": [{"set_text": f"  الرقم المدني للترخيص: ({ent.get('sponsor_civil_id', '')}) - رقم الملف: ({ent.get('file_number', '')}) - الرقم السجل التجاري: ({ent.get('cr_no', '')}) - رقم الترخيص ({ent.get('license_no', '')})"}]},
            {"index": 12, "replacements": [{"set_text": f"الاسم: {ent.get('arabic_name', '')}"}]},
            {"index": 13, "replacements": [{"set_text": f"الرقم المدني: {ent.get('civil_id', '')}"}]},
        ]
        return {"template": template, "docx_spec": {"paragraphs": paras}, "fields": {k: ent[k] for k in ("reg_no", "deposit_no", "sponsor_name", "to_company", "sponsor_civil_id", "file_number", "cr_no", "license_no", "arabic_name", "civil_id") if ent.get(k)}}

    if template in (
        "vault_templates/aqd_amal_ar.docx",
        "vault_templates/aqd_amal_ar_en.docx",
        "vault_templates/aqd_amal_muaddal.docx",
        "vault_templates/aqd_amal_farigh.docx",
    ):
        comp = ent.get("sponsor_name", "")
        sig = ent.get("authorized_signatory", "")
        sp_cid = ent.get("sponsor_civil_id", "")
        emp_ar = ent.get("arabic_name", "")
        emp_en = ent.get("english_name", "")
        cid = ent.get("civil_id", "")
        nat = ent.get("nationality", "")
        pass_no = ent.get("passport_number", "")
        occ = ent.get("occupation", "")
        sal = ent.get("amount_kwd", "")
        dt_s = ent.get("doc_date", "")
        dept = ent.get("labor_dept", "")
        act = ent.get("business_activity", "")
        textboxes: List[Dict[str, Any]] = []

        if template in ("vault_templates/aqd_amal_muaddal.docx", "vault_templates/aqd_amal_farigh.docx"):
            is_muaddal = template.endswith("aqd_amal_muaddal.docx")
            for tb_i in (2, 4):
                if dept:
                    textboxes.append({"textbox": tb_i, "paragraph": 2, "replacements": [{"set_text": f"الهيئة العامة للقوى العاملة / إدارة عمل {dept}"}]})
                if dt_s:
                    textboxes.append({"textbox": tb_i, "paragraph": 3, "replacements": [{"set_text": f"إنه في الموافق {dt_s}"}]})
                if comp:
                    textboxes.append({"textbox": tb_i, "paragraph": 5, "replacements": [{"set_text": f"1 – {comp}"}]})
                if sig:
                    textboxes.append({"textbox": tb_i, "paragraph": 8, "replacements": [{"set_text": f"الاسم / {sig}"}]})
                if sp_cid:
                    textboxes.append({"textbox": tb_i, "paragraph": 9, "replacements": [{"set_text": f"رقم مدني : {sp_cid}"}]})
                if emp_ar:
                    textboxes.append({"textbox": tb_i, "paragraph": 11, "replacements": [{"set_text": f"الاسم / {emp_ar}"}]})
                if cid and is_muaddal:
                    textboxes.append({"textbox": tb_i, "paragraph": 12, "replacements": [{"set_text": f"رقم مدني : {cid}"}]})
                if nat and is_muaddal:
                    textboxes.append({"textbox": tb_i, "paragraph": 13, "replacements": [{"set_text": f"الجنسية / {nat}"}]})
                if comp or act:
                    textboxes.append({"textbox": tb_i, "paragraph": 14, "replacements": [{"set_text": f"يمتلك الطرف الأول منشأة باسم {comp} تعمل في مجال ({act}) قد اتفق مع الطرف الثاني للعمل"}]})
                if occ:
                    textboxes.append({"textbox": tb_i, "paragraph": 21, "replacements": [{"set_text": f"بمهنة : ({occ}) داخل الكويت"}]})
                if sal:
                    textboxes.append({"textbox": tb_i, "paragraph": 30, "replacements": [{"set_text": f"{sal} دينار يدفع في نهاية كل شهر ولا يجوز للطرف الأول تخفيض"}]})
                if dt_s:
                    textboxes.append({"textbox": tb_i, "paragraph": 35, "replacements": [{"set_text": f"يبدأ نفاذ هذا العقد من {dt_s} ويلتزم الطرف الثاني"}]})
                    textboxes.append({"textbox": tb_i, "paragraph": 41, "replacements": [{"set_text": f"- هذا العقد محدد المدة ويبدأ اعتباراً من {dt_s}"}]})
            for tb_i in (3, 5):
                if comp:
                    textboxes.append({"textbox": tb_i, "paragraph": 3, "replacements": [{"set_text": f"Company/institution : {comp}"}]})
                if sp_cid:
                    textboxes.append({"textbox": tb_i, "paragraph": 7, "replacements": [{"set_text": f"Civil Card: {sp_cid}"}]})
                if emp_en:
                    textboxes.append({"textbox": tb_i, "paragraph": 9, "replacements": [{"set_text": f"2.Name: {emp_en}"}]})
                if nat:
                    textboxes.append({"textbox": tb_i, "paragraph": 10, "replacements": [{"set_text": f"Nationality : {nat}"}]})
                if cid:
                    textboxes.append({"textbox": tb_i, "paragraph": 11, "replacements": [{"set_text": f"Civil Card: {cid}"}]})
                if sal:
                    textboxes.append({"textbox": tb_i, "paragraph": 27, "replacements": [{"set_text": f"For executing the present contract, the second party shall receive the wage of {sal} dinars"}]})
        else:
            is_bilingual = template.endswith("aqd_amal_ar_en.docx")
            for tb_i in (0, 2):
                textboxes.extend([
                    {"textbox": tb_i, "paragraph": 2, "replacements": [{"set_text": f"الهيئة العامة للقوى العاملة / إدارة عمل {dept}".strip()}]},
                    {"textbox": tb_i, "paragraph": 3, "replacements": [{"set_text": f"إنه في {dt_s}".strip()}]},
                    {"textbox": tb_i, "paragraph": 5, "replacements": [{"set_text": f"1 – {comp}".strip()}]},
                    {"textbox": tb_i, "paragraph": 8, "replacements": [{"set_text": f"الاسم / {sig}".strip()}]},
                    {"textbox": tb_i, "paragraph": 9, "replacements": [{"set_text": f"رقم مدني: {sp_cid}".strip()}]},
                    {"textbox": tb_i, "paragraph": 11, "replacements": [{"set_text": f"الاسم / {emp_ar}".strip()}]},
                    {"textbox": tb_i, "paragraph": 13, "replacements": [{"set_text": f"رقم الجواز / {pass_no}" if is_bilingual else f"الجنسية / {nat}"}]},
                    {"textbox": tb_i, "paragraph": 14, "replacements": [{"set_text": f"الجنسية / {nat}" if is_bilingual else f"رقم الجواز / {pass_no}"}]},
                    {"textbox": tb_i, "paragraph": 15, "replacements": [{"set_text": f"يمتلك الطرف الأول منشأة باسم {comp} تعمل في مجال ({act})".strip()}]},
                    {"textbox": tb_i, "paragraph": 22, "replacements": [{"set_text": f"بمهنة: ({occ}) داخل الكويت" if occ else "بمهنة: () داخل الكويت"}]},
                    {"textbox": tb_i, "paragraph": 31, "replacements": [{"set_text": f"{sal} دينار يدفع في نهاية كل شهر ولا يجوز للطرف الأول تخفيض" if sal else "دينار يدفع في نهاية كل شهر ولا يجوز للطرف الأول تخفيض"}]},
                    {"textbox": tb_i, "paragraph": 36, "replacements": [{"set_text": f"يبدأ نفاذ هذا العقد من {dt_s} ويلتزم الطرف الثاني".strip()}]},
                    {"textbox": tb_i, "paragraph": 40, "replacements": [{"set_text": f"- هذا العقد محدد المدة ويبدأ اعتباراً من {dt_s}".strip()}]},
                ])
            if is_bilingual:
                for tb_i in (1, 3):
                    textboxes.extend([
                        {"textbox": tb_i, "paragraph": 3, "replacements": [{"set_text": comp}]},
                        {"textbox": tb_i, "paragraph": 6, "replacements": [{"set_text": f"1. Name: {sig}".strip()}]},
                        {"textbox": tb_i, "paragraph": 7, "replacements": [{"set_text": f"Civil Card: {sp_cid}".strip()}]},
                        {"textbox": tb_i, "paragraph": 9, "replacements": [{"set_text": f"2.Name: {emp_en}".strip()}]},
                        {"textbox": tb_i, "paragraph": 10, "replacements": [{"set_text": f"Civil Card: {cid}".strip()}]},
                        {"textbox": tb_i, "paragraph": 11, "replacements": [{"set_text": f"Passport No: {pass_no}".strip()}]},
                        {"textbox": tb_i, "paragraph": 12, "replacements": [{"set_text": f"Nationality: {nat}".strip()}]},
                        {"textbox": tb_i, "paragraph": 28, "replacements": [{"set_text": f"For executing the present contract, the second party shall receive the wage of {sal} dinars" if sal else ""}]},
                    ])

        return {
            "template": template,
            "docx_spec": {"textboxes": textboxes},
            "fields": {
                k: ent[k]
                for k in ("sponsor_name", "authorized_signatory", "sponsor_civil_id", "arabic_name", "english_name", "civil_id", "nationality", "passport_number", "occupation", "amount_kwd", "labor_dept", "business_activity")
                if ent.get(k)
            },
        }

    return {"template": template, "fields": ent}



def load_company_profile_by_key(profiles_path: str, company_key: str) -> Dict[str, Any]:
    """Resolve a company/signatory profile from a local JSON profiles file by key, Arabic name, or company Civil ID."""
    p = Path(profiles_path)
    if not p.is_file():
        return {"ok": False, "error": f"ملف تعريف الشركات غير موجود: {profiles_path}"}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"تعذر قراءة ملف تعريف الشركات JSON: {exc}"}

    key_norm = str(company_key or "").strip().lower()
    if not key_norm:
        return {"ok": False, "error": "مفتاح الشركة (--company-key) فارغ."}

    # Support {"companies": {...}} or flat {"key": {...}} or list of profile dicts
    registry = raw.get("companies") if isinstance(raw, dict) and isinstance(raw.get("companies"), dict) else raw
    matched_key = None
    matched_profile = None

    if isinstance(registry, dict):
        for k, v in registry.items():
            if not isinstance(v, dict):
                continue
            cands = [
                str(k).strip().lower(),
                str(v.get("sponsor_name", "")).strip().lower(),
                str(v.get("company_name_ar", "")).strip().lower(),
                str(v.get("company_name_en", "")).strip().lower(),
                str(v.get("company_civil_id", "")).strip().lower(),
            ]
            if key_norm in cands or any(key_norm in c for c in cands if c):
                matched_key = str(k)
                matched_profile = dict(v)
                break
    elif isinstance(registry, list):
        for idx, v in enumerate(registry):
            if not isinstance(v, dict):
                continue
            cands = [
                str(v.get("key", "")).strip().lower(),
                str(v.get("sponsor_name", "")).strip().lower(),
                str(v.get("company_name_ar", "")).strip().lower(),
                str(v.get("company_civil_id", "")).strip().lower(),
            ]
            if key_norm in cands or any(key_norm in c for c in cands if c):
                matched_key = str(v.get("key") or idx)
                matched_profile = dict(v)
                break

    if not matched_profile:
        return {"ok": False, "error": f"لم يُعثر على ملف تعريف شركة مطابق للمفتاح: {company_key}"}

    # Normalize sponsor_name alias
    if matched_profile.get("company_name_ar") and not matched_profile.get("sponsor_name"):
        matched_profile["sponsor_name"] = matched_profile["company_name_ar"]

    return {"ok": True, "company_key": matched_key, "profile": matched_profile}

def _apply_company_profile(ent: Dict[str, Any], company_profile: Optional[Dict[str, Any]]) -> None:
    """Inject on-demand company/sponsor profile fields without overriding explicit user-stated values."""
    if not company_profile or not isinstance(company_profile, dict):
        return
    mapping = {
        "sponsor_name": ("sponsor_name", "company_name", "اسم_الشركة", "اسم الشركة"),
        "sponsor_civil_id": ("sponsor_civil_id", "company_civil_id", "الرقم_المدني_للشركة", "الرقم المدني للكفيل"),
        "paci_address": ("paci_address", "company_paci", "الرقم_الآلي_للعنوان"),
        "company_address": ("company_address", "address", "العنوان"),
        "phone": ("phone", "company_phone", "الهاتف"),
        "authorized_signatory": ("authorized_signatory", "signatory", "المفوض_بالتوقيع"),
        "file_number": ("file_number", "رقم_الملف"),
        "uniform_number": ("uniform_number", "الرقم_الموحد"),
    }
    for target_key, aliases in mapping.items():
        if ent.get(target_key):
            continue
        for al in aliases:
            val = company_profile.get(al)
            if val is not None and str(val).strip():
                ent[target_key] = str(val).strip()
                break


TPL_ALIAS = {
    "jawazat": "namoudhaj_jawazat.pdf",
    "license_issue": "isdar_rukhsat_qiyada.pdf",
    "license_renew": "tajdeed_rukhsat_qiyada.pdf",
    "leave": "talab_ijaza.docx",
    "deduction": "kitab_khasm.docx",
    "visit_pledge": "iqrar_ziyara.docx",
    "moi_user_receive": "istilam_user_dakhiliya.docx",
    "moi_user_pledge": "iqrar_user_dakhiliya.docx",
    "pam_ashal": "pam_ashal",
    "tasreeh_anshita_tijariya": "vault_templates/tasreeh_anshita_tijariya.pdf",
    "shahadat_ratib_ar": "vault_templates/shahadat_ratib_ar.docx",
    "shahadat_ratib_en": "vault_templates/shahadat_ratib_en.docx",
    "talab_simat_dukhul": "vault_templates/talab_simat_dukhul.docx",
    "itimad_tawqee_muroor": "vault_templates/itimad_tawqee_muroor.docx",
    "taahud_mudeer_jadeed": "vault_templates/taahud_mudeer_jadeed.docx",
    "taahud_mudeer_sabiq": "vault_templates/taahud_mudeer_sabiq.docx",
    "mahdar_ijtima_mudeer": "vault_templates/mahdar_ijtima_mudeer.docx",
    "gharamat_mustafeed_feeli": "vault_templates/gharamat_mustafeed_feeli.docx",
    "mahdar_ijtima_jamiya_umumiya": "vault_templates/mahdar_ijtima_jamiya_umumiya.docx",
    "naql_milkiyat_alama_tijariya": "vault_templates/naql_milkiyat_alama_tijariya.docx",
    "aqd_amal_ar": "vault_templates/aqd_amal_ar.docx",
    "aqd_amal_ar_en": "vault_templates/aqd_amal_ar_en.docx",
    "aqd_amal_muaddal": "vault_templates/aqd_amal_muaddal.docx",
    "aqd_amal_farigh": "vault_templates/aqd_amal_farigh.docx",
}


def _norm_ar_route(s: str) -> str:
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", (s or "").strip().lower())
    return s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")


def _detect_template_deterministic(raw_text: str) -> tuple[str, str]:
    raw = raw_text or ""
    t = _norm_ar_route(raw)
    if any(k in t for k in ("نقل ملكيه", "علامه تجاريه")):
        return "vault_templates/naql_milkiyat_alama_tijariya.docx", "trademark_transfer"
    if any(k in t for k in ("تصريح انشطه", "انشطه تجاريه")):
        return "vault_templates/tasreeh_anshita_tijariya.pdf", "commercial_activities"
    if "شهاده راتب" in t or "salary certificate" in t:
        if "انجليزي" in t or "english" in t:
            return "vault_templates/shahadat_ratib_en.docx", "salary_cert_en"
        return "vault_templates/shahadat_ratib_ar.docx", "salary_cert_ar"
    if "طلب اصدار سمه" in t:
        return "vault_templates/talab_simat_dukhul.docx", "entry_visa_request"
    if "اعتماد توقيع" in t:
        return "vault_templates/itimad_tawqee_muroor.docx", "traffic_signature"
    if "مدير جديد" in t:
        return "vault_templates/taahud_mudeer_jadeed.docx", "new_manager_pledge"
    if "مدير سابق" in t or "المدير السابق" in t:
        return "vault_templates/taahud_mudeer_sabiq.docx", "prev_manager_pledge"
    if any(k in t for k in ("مستفيد فعلي", "غرامه مستفيد")):
        return "vault_templates/gharamat_mustafeed_feeli.docx", "beneficial_owner_fine"
    if any(k in t for k in ("جمعيه عموميه", "الجمعيه العموميه")):
        return "vault_templates/mahdar_ijtima_jamiya_umumiya.docx", "general_assembly_minutes"
    if "محضر اجتماع" in t:
        return "vault_templates/mahdar_ijtima_mudeer.docx", "manager_minutes"
    if "عقد العمل المعدل" in t or "عقد عمل معدل" in t:
        return "vault_templates/aqd_amal_muaddal.docx", "contract_amended"
    if "عقد عمل فارغ" in t:
        return "vault_templates/aqd_amal_farigh.docx", "contract_blank"
    if "عقد عمل" in t and ("انجليزي" in t or "ثنائي" in t or "bilingual" in t):
        return "vault_templates/aqd_amal_ar_en.docx", "contract_bilingual"
    if "عقد عمل" in t:
        return "vault_templates/aqd_amal_ar.docx", "contract_ar"
    if "اجازه" in t:
        return "talab_ijaza.docx", "leave_request"
    if "خصم" in t:
        return "kitab_khasm.docx", "deduction_letter"
    if "اقرار زياره" in t:
        return "iqrar_ziyara.docx", "visit_pledge"
    if "استلام" in t and "يوزر" in t:
        return "istilam_user_dakhiliya.docx", "moi_user_receive"
    if "اقرار" in t and "يوزر" in t:
        return "iqrar_user_dakhiliya.docx", "moi_user_pledge"
    if any(k in t for k in ("رخصه", "ليسن", "قياده")):
        if "اصدار" in t or "جديده" in t:
            return "isdar_rukhsat_qiyada.pdf", "license_issue"
        return "tajdeed_rukhsat_qiyada.pdf", "license_renew"
    if "اسهل" in t or "اسهل" in t or "pam_ashal" in t.lower():
        return "pam_ashal", "pam_ashal"
    if "سمه دخول" in t or "زياره" in t or "تاشيره" in t:
        return "namoudhaj_jawazat.pdf", "visit_visa"
    if "اذن غياب" in t or "اذن غياب" in t:
        return "namoudhaj_jawazat.pdf", "absence_permit"
    if "نقل كفاله" in t or "تحويل" in t:
        return "namoudhaj_jawazat.pdf", "jawazat_transfer"
    if "الغاء" in t or "الغاء" in t:
        return "namoudhaj_jawazat.pdf", "jawazat_cancel"
    if "اصدار" in t or "اصدار" in t:
        return "namoudhaj_jawazat.pdf", "jawazat_issue"
    try:
        import template_vault as _tv
        tv_hit = _tv.resolve_template(t)
        if tv_hit.get("matched") and tv_hit.get("source") == "local_bundled" and tv_hit.get("confidence", 0) >= 75.0:
            lp = str(tv_hit.get("local_path", "")).replace("\\", "/")
            if "/vault_templates/" in lp:
                return "vault_templates/" + Path(lp).name, "vault_match"
            if "/references/" in lp:
                return Path(lp).name, "vault_match"
    except Exception:
        pass
    return "namoudhaj_jawazat.pdf", "jawazat_renew"


def parse_free_text(raw_text: str, forced_template: str = "auto", company_profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    det_tpl, det_pattern = _detect_template_deterministic(raw_text)
    target_tpl = det_tpl if forced_template == "auto" else TPL_ALIAS.get(forced_template, forced_template)
    if forced_template != "auto":
        det_pattern = forced_template
    extracted = _extract_entities(raw_text)
    ent = extracted["entities"]
    _apply_company_profile(ent, company_profile)
    mapped = _map_to_template_payload(target_tpl, ent, det_pattern)

    return {
        "ok": len(extracted["errors"]) == 0,
        "schema": "smartforms-text-to-fields-v8.7",
        "target_template": target_tpl,
        "detected_intent": det_pattern,
        "extracted_entities": ent,
        "fill_payload": mapped,
        "errors": extracted["errors"],
        "warnings": extracted["warnings"],
        "l1_leave_blank_enforced": True,
    }


BUNDLED_PDF_TEMPLATES = {
    "namoudhaj_jawazat.pdf",
    "isdar_rukhsat_qiyada.pdf",
    "tajdeed_rukhsat_qiyada.pdf",
    "vault_templates/tasreeh_anshita_tijariya.pdf",
}

BUNDLED_DOCX_TEMPLATES = {
    "talab_ijaza.docx",
    "kitab_khasm.docx",
    "iqrar_ziyara.docx",
    "istilam_user_dakhiliya.docx",
    "iqrar_user_dakhiliya.docx",
    "vault_templates/shahadat_ratib_ar.docx",
    "vault_templates/shahadat_ratib_en.docx",
    "vault_templates/talab_simat_dukhul.docx",
    "vault_templates/itimad_tawqee_muroor.docx",
    "vault_templates/taahud_mudeer_jadeed.docx",
    "vault_templates/taahud_mudeer_sabiq.docx",
    "vault_templates/mahdar_ijtima_mudeer.docx",
    "vault_templates/gharamat_mustafeed_feeli.docx",
    "vault_templates/mahdar_ijtima_jamiya_umumiya.docx",
    "vault_templates/naql_milkiyat_alama_tijariya.docx",
    "vault_templates/aqd_amal_ar.docx",
    "vault_templates/aqd_amal_ar_en.docx",
    "vault_templates/aqd_amal_muaddal.docx",
    "vault_templates/aqd_amal_farigh.docx",
}

BUNDLED_TEMPLATES = BUNDLED_PDF_TEMPLATES | BUNDLED_DOCX_TEMPLATES




_MULTI_SPLIT_RE = re.compile(r"(?:\n\s*---\s*\n|\n\s*\n+|(?=^\s*\d+[\)\-\.]\s+))", re.MULTILINE)


def parse_multi_records(
    raw_text: str,
    forced_template: str = "auto",
    company_profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Split a multi-employee WhatsApp/text message into batch-ready validated records."""
    chunks = [c.strip() for c in _MULTI_SPLIT_RE.split((raw_text or "").strip()) if c and c.strip()]
    if not chunks:
        return {"ok": False, "target_template": None, "records": [], "errors": ["النص الجماعي فارغ."]}

    det_tpl, _ = _detect_template_deterministic(raw_text)
    target_tpl = det_tpl if forced_template == "auto" else TPL_ALIAS.get(forced_template, forced_template)

    records: List[Dict[str, Any]] = []
    valid_count = 0
    invalid_count = 0
    for idx, ch in enumerate(chunks, start=1):
        parsed = parse_free_text(ch, forced_template=target_tpl, company_profile=company_profile)
        ent = parsed.get("extracted_entities", {})
        if not ent and len(chunks) > 1:
            continue
        payload = parsed.get("fill_payload", {})
        rec: Dict[str, Any] = {
            "filename": ent.get("arabic_name") or ent.get("english_name") or f"سجل {idx}",
            "validation": {
                "civil_id": ent.get("civil_id"),
                "sponsor_civil_id": ent.get("sponsor_civil_id"),
                "passport_expiry": ent.get("passport_expiry"),
                "phone": ent.get("phone"),
            },
            "fields": payload.get("fields", {}),
            "radio_buttons": payload.get("radio_buttons", {}),
        }
        if payload.get("docx_spec"):
            rec["docx_spec"] = payload["docx_spec"]
        records.append(rec)
        if parsed.get("ok"):
            valid_count += 1
        else:
            invalid_count += 1

    return {
        "ok": len(records) > 0,
        "schema": "smartforms-multi-records-v8.7",
        "target_template": target_tpl,
        "total": len(records),
        "valid_estimate": valid_count,
        "invalid_estimate": invalid_count,
        "records": records,
    }


def one_shot_fill(
    raw_text: str,
    out_dir: str = "",
    output_path: str = "",
    forced_template: str = "auto",
    dry_run: bool = False,
    company_profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One-shot pipeline: Free Arabic text -> 21-template Neural+Vault route -> L0 PACI/Kuwait validate -> Verified PDF/DOCX fill."""
    parsed = parse_free_text(raw_text, forced_template=forced_template, company_profile=company_profile)
    if not parsed["ok"]:
        return {
            "ok": False,
            "stage": "l0_validation_blocked",
            "target_template": parsed["target_template"],
            "errors": parsed["errors"],
            "warnings": parsed["warnings"],
            "output_file": None,
        }

    tpl_name = parsed["target_template"]
    if tpl_name not in BUNDLED_TEMPLATES:
        return {
            "ok": False,
            "stage": "template_not_bundled",
            "target_template": tpl_name,
            "errors": [f"القالب '{tpl_name}' غير مدمج في وضع one-shot-fill المباشر؛ استخدم fill_engine أو qayd_xbrl_patcher مع إرفاق القالب."],
            "warnings": parsed["warnings"],
            "output_file": None,
        }

    tpl_path = SKILL_ROOT / "references" / tpl_name
    if not tpl_path.is_file():
        return {"ok": False, "stage": "missing_template", "errors": [f"القالب المرجعي مفقود: {tpl_name}"], "output_file": None}

    is_docx = tpl_name in BUNDLED_DOCX_TEMPLATES
    ext = ".docx" if is_docx else ".pdf"
    ent = parsed["extracted_entities"]
    base_name = vk.clean_name(ent.get("arabic_name") or ent.get("english_name") or "نموذج معبأ")
    base_name = _BAD_PATH_RE.sub(" ", base_name).strip() or "نموذج معبأ"
    if output_path:
        final_out = Path(output_path)
    else:
        dest_dir = Path(out_dir) if out_dir else Path.cwd()
        final_out = dest_dir / f"{base_name}{ext}"

    payload = parsed["fill_payload"]
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "schema": "smartforms-one-shot-fill-v7.0",
            "target_template": tpl_name,
            "format": "docx" if is_docx else "pdf",
            "planned_output_file": str(final_out),
            "fields_count": len(payload.get("fields", {})),
            "fill_payload": payload,
            "warnings": parsed["warnings"],
        }

    import fill_engine as fe
    if is_docx:
        fill_res = fe.fill_docx_bidi(
            str(tpl_path),
            str(final_out),
            spec=payload.get("docx_spec", {}),
        )
    else:
        fill_res = fe.fill_acroform_pdf(
            str(tpl_path),
            str(final_out),
            fields=payload.get("fields", {}),
            radio_buttons=payload.get("radio_buttons", {}),
        )
    if not fill_res.get("ok"):
        return {
            "ok": False,
            "stage": "fill_verification_failed",
            "rolled_back": fill_res.get("rolled_back", False),
            "errors": fill_res.get("errors", [fill_res.get("error", "فشل التعبئة")]),
            "warnings": parsed["warnings"],
            "output_file": None,
        }

    return {
        "ok": True,
        "verified": True,
        "schema": "smartforms-one-shot-fill-v7.0",
        "target_template": tpl_name,
        "format": "docx" if is_docx else "pdf",
        "output_file": str(final_out),
        "bytes": fill_res.get("bytes", 0),
        "fields_filled": len(payload.get("fields", {})),
        "detected_intent": parsed.get("detected_intent", ""),
        "warnings": parsed["warnings"],
        "l1_leave_blank_enforced": True,
    }


def emit(obj: Dict[str, Any], compact: bool) -> None:
    if compact:
        print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def main() -> int:
    all_tpl_choices = ["auto"] + list(TPL_ALIAS.keys())
    parser = argparse.ArgumentParser(description="SmartForms v7.0 Smart Arabic Text-to-Fields Parser & Name Arabizer")
    parser.add_argument("--compact", action="store_true")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_parse = sub.add_parser("parse", help="Parse free Arabic/Kuwaiti text into validated fill_engine JSON")
    p_parse.add_argument("input", help="Free text string or path to UTF-8 text file")
    p_parse.add_argument("--template", default="auto", choices=all_tpl_choices)
    p_parse.add_argument("--company-profile", default="", help="Optional JSON file with on-demand company/sponsor profile")
    p_parse.add_argument("--out", default="", help="Optional path to save fill_payload JSON for fill_engine.py")

    p_ar = sub.add_parser("arabize", help="Phonetic arabization + 4-slot name splitting")
    p_ar.add_argument("name", help="English full name from passport")
    p_ar.add_argument("--bangladesh", action="store_true", help="Map MD/MD. to ام دي")

    p_os = sub.add_parser("one-shot-fill", help="Parse free Arabic text, validate PACI/Kuwait rules, and fill verified PDF/DOCX in one shot")
    p_os.add_argument("input", help="Free Arabic text or UTF-8 text file")
    p_os.add_argument("--template", default="auto", choices=[c for c in all_tpl_choices if c != "pam_ashal"])
    p_os.add_argument("--out-dir", default="", help="Output directory (L5 Arabic filename auto-generated)")
    p_os.add_argument("--output", default="", help="Optional explicit output PDF/DOCX path")
    p_os.add_argument("--company-profile", default="", help="Optional JSON file with on-demand company/sponsor profile")
    p_os.add_argument("--dry-run", action="store_true", help="Validate and preview payload without writing output")

    p_pb = sub.add_parser("parse-batch", help="Split multi-employee free Arabic text into batch_runner JSON records")
    p_pb.add_argument("input", help="Multi-employee Arabic text or UTF-8 text file")
    p_pb.add_argument("--template", default="auto", choices=all_tpl_choices)
    p_pb.add_argument("--company-profile", default="")
    p_pb.add_argument("--out", default="", help="Optional path to save JSON records array")

    args = parser.parse_args()
    if args.cmd == "arabize":
        emit(arabize_english_name(args.name, is_bangladesh=args.bangladesh), args.compact)
        return 0

    inp = args.input
    inp_p = Path(inp)
    raw = inp_p.read_text(encoding="utf-8") if (len(inp.encode("utf-8")) < 240 and inp_p.is_file()) else inp
    cp = json.loads(Path(args.company_profile).read_text(encoding="utf-8")) if getattr(args, "company_profile", "") else None
    if args.cmd == "one-shot-fill":
        res = one_shot_fill(raw, out_dir=args.out_dir, output_path=args.output, forced_template=args.template, dry_run=args.dry_run, company_profile=cp)
        emit(res, args.compact)
        return 0 if res["ok"] else 2
    def _safe_write_json(target: str, obj: Any) -> Optional[str]:
        _root_str = str(Path(__file__).resolve().parent.parent)
        if _root_str not in sys.path:
            sys.path.insert(0, _root_str)
        import portable_guard as _pg
        import safe_publish as _sp
        try:
            tp = _pg.reject_symlink_path(target)
            if tp.exists() or tp.is_symlink():
                return f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {target}"
            tp.parent.mkdir(parents=True, exist_ok=True)
            _sp.publish(tp, lambda tmp: tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8"))
            return None
        except (FileExistsError, ValueError, OSError) as exc:
            return f"تعذر حفظ ملف الإخراج بأمان: {exc}"

    if args.cmd == "parse-batch":
        res = parse_multi_records(raw, forced_template=args.template, company_profile=cp)
        if args.out and res.get("ok"):
            werr = _safe_write_json(args.out, res["records"])
            if werr:
                emit({"ok": False, "error": werr}, args.compact)
                return 2
            res["saved_records_path"] = str(Path(args.out))
        emit(res, args.compact)
        return 0 if res.get("ok") else 2
    res = parse_free_text(raw, forced_template=args.template, company_profile=cp)
    if args.out and res["ok"]:
        werr = _safe_write_json(args.out, res["fill_payload"])
        if werr:
            emit({"ok": False, "error": werr}, args.compact)
            return 2
        res["saved_payload_path"] = str(Path(args.out))
    emit(res, args.compact)
    return 0 if res["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
