#!/usr/bin/env python3
"""
Advisory Latin-to-Arabic name transliterator for passport MRZ & GCC/Arabic names.

STRICT SAFETY PRINCIPLE (Zero Fabrication):
  - Transliteration is ALWAYS advisory (`review_required: true`).
  - Never replaces the verbatim Latin MRZ name.
  - Always verify official Arabic spelling against the Civil ID or passport Arabic page
    (priority: user explicit instruction > Kuwait Civil ID > passport Arabic page).

Usage:
    python3 transliterate_ar.py "<LATIN NAME>" [--json-report]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Common Arabic / GCC / Kuwait given names & surnames (uppercase normalized keys)
COMMON_NAMES: dict[str, str] = {
    # Male given names
    "MOHAMMED": "محمد", "MUHAMMAD": "محمد", "MOHAMMAD": "محمد", "MOHAMED": "محمد", "MOHD": "محمد",
    "AHMED": "أحمد", "AHMAD": "أحمد",
    "ALI": "علي", "ALY": "علي",
    "OMAR": "عمر", "UMAR": "عمر",
    "KHALID": "خالد", "KHALED": "خالد",
    "FAHAD": "فهد", "FAHD": "فهد",
    "SAAD": "سعد", "SAID": "سعيد", "SAEED": "سعيد",
    "SALEM": "سالم", "SALIM": "سالم", "SALMAN": "سلمان",
    "NASSER": "ناصر", "NASER": "ناصر", "NASIR": "ناصر",
    "YOUSEF": "يوسف", "YOUSSEF": "يوسف", "YUSUF": "يوسف", "YUSIF": "يوسف",
    "IBRAHIM": "إبراهيم", "EBRAHIM": "إبراهيم",
    "HASSAN": "حسن", "HASAN": "حسن",
    "HUSSAIN": "حسين", "HUSSEIN": "حسين",
    "ABDULLAH": "عبدالله", "ABDALLAH": "عبدالله",
    "ABDULRAHMAN": "عبدالرحمن", "ABDURRAHMAN": "عبدالرحمن",
    "ABDULAZIZ": "عبدالعزيز",
    "ABDULLATIF": "عبداللطيف",
    "ABDULKAREEM": "عبدالكريم", "ABDULKARIM": "عبدالكريم",
    "ABDULMAJEED": "عبدالمجيد",
    "ABDULMOHSEN": "عبدالمحسن",
    "ABDULWAHAB": "عبدالوهاب",
    "ABDUL": "عبد", "ABDEL": "عبد", "ABDU": "عبد",
    "RAHMAN": "الرحمن", "AZIZ": "العزيز", "KARIM": "الكريم", "KAREEM": "الكريم",
    "LATIF": "اللطيف", "MAJEED": "المجيد", "WAHAB": "الوهاب", "MOHSEN": "المحسن",
    "TARIQ": "طارق", "TAREK": "طارق",
    "WALEED": "وليد", "WALID": "وليد",
    "ZAYED": "زايد", "ZAID": "زيد", "ZEYAD": "زياد", "ZIAD": "زياد",
    "HAMAD": "حمد", "HAMED": "حامد", "HAMID": "حامد", "HAMEED": "حميد",
    "RASHED": "راشد", "RASHID": "رشيد",
    "MANSOUR": "منصور", "MANSOR": "منصور",
    "MISHARI": "مشاري", "MESHARI": "مشاري", "MESHAAL": "مشعل", "MISHAAL": "مشعل",
    "BADER": "بدر", "BADR": "بدر",
    "JASSIM": "جاسم", "JASIM": "جاسم", "JASSEM": "جاسم",
    "FAISAL": "فيصل", "FAYSAL": "فيصل",
    "NAWAF": "نواف", "NAIF": "نايف", "NAYEF": "نايف",
    "TURKI": "تركي", "BANDAR": "بندر",
    "ADEL": "عادل", "ADIL": "عادل",
    "AMMAR": "عمار", "AMER": "عامر", "AMIR": "أمير", "AMEER": "أمير",
    "ANAS": "أنس", "AYMAN": "أيمن", "AZAM": "عزام", "AZZAM": "عزام",
    "MAJED": "ماجد", "MAJID": "ماجد",
    "MUBARAK": "مبارك", "MUSAB": "مصعب", "MUSTAFA": "مصطفى", "MOSTAFA": "مصطفى",
    "OSAMA": "أسامة", "USAMA": "أسامة",
    "OTHMAN": "عثمان", "UTHMAN": "عثمان",
    "QASIM": "قاسم", "QASSEM": "قاسم",
    "SAMI": "سامي", "SAMIR": "سمير", "SAMEER": "سمير",
    "SULTAN": "سلطان", "SULEIMAN": "سليمان", "SULAIMAN": "سليمان",
    "TALAL": "طلال", "THAMER": "ثامر",
    "YASSER": "ياسر", "YASER": "ياسر",
    "EISA": "عيسى", "ISSA": "عيسى", "MUSA": "موسى", "MOUSA": "موسى",
    "ESMAEIL": "إسماعيل", "ISMAIL": "إسماعيل",
    "JAFAR": "جعفر", "JAAFAR": "جعفر",
    "JAMAL": "جمال", "JAWAD": "جواد",
    "KARAM": "كرم", "KAMAL": "كمال", "KAREEM": "كريم",
    "MARWAN": "مروان", "MAZIN": "مازن", "MAZEN": "مازن",
    "MOSTAFA": "مصطفى", "MURAD": "مراد",
    "NABEEL": "نبيل", "NABIL": "نبيل",
    "NADER": "نادر", "NADIR": "نادر",
    "RAMI": "رامي", "RAMZI": "رمزي", "REDA": "رضا", "RIDA": "رضا",
    "SAIF": "سيف", "SAYF": "سيف",
    "SAQER": "صقر", "SAQR": "صقر",
    "SHARIF": "شريف", "SHERIF": "شريف",
    "TAHA": "طه", "TAHER": "طاهر", "TAHIR": "طاهر",
    "WAEL": "وائل", "WAIL": "وائل",
    "YAHYA": "يحيى", "YOUNIS": "يونس", "YOUNES": "يونس",
    "ZAKARIA": "زكريا", "ZUHAYR": "زهير", "ZUHAIR": "زهير",
    "JABER": "جابر", "JABIR": "جابر",
    "MESFER": "مسفر", "MUTLAQ": "مطلق", "NAJD": "نجد", "OBAID": "عبيد",
    # Female given names
    "FATIMA": "فاطمة", "FATMA": "فاطمة", "FATEMA": "فاطمة",
    "AISHA": "عائشة", "AYSHA": "عائشة", "AISHAA": "عائشة",
    "MARIAM": "مريم", "MARYAM": "مريم", "MARIA": "ماريا",
    "NOORA": "نورة", "NOURA": "نورة", "NORA": "نورة", "NOOR": "نور", "NOUR": "نور",
    "SARA": "سارة", "SARAH": "سارة",
    "HESSA": "حصة", "HISSA": "حصة",
    "LATIFA": "لطيفة", "LULWA": "لولوة", "LOULWA": "لولوة",
    "SHAIKHA": "شيخة", "SHEIKHA": "شيخة",
    "MONA": "منى", "MUNA": "منى", "MOUNA": "منى",
    "AMNA": "آمنة", "AMINA": "أمينة", "AMEENA": "أمينة",
    "DANA": "دانة", "DALAL": "دلال", "DEEMA": "ديمة", "DIMA": "ديمة",
    "FAJER": "فجر", "FAJR": "فجر",
    "GHADA": "غادة", "HAYA": "هيا", "HEND": "هند", "HIND": "هند",
    "HUDA": "هدى", "IMAN": "إيمان", "EMAN": "إيمان",
    "JANA": "جنى", "LAILA": "ليلى", "LAYLA": "ليلى", "LAMA": "لمى",
    "MAHA": "مها", "MALAK": "ملاك", "MANAL": "منال", "MARWA": "مروة",
    "NAJLA": "نجلاء", "NAWAL": "نوال", "NOUF": "نوف",
    "RANA": "رنا", "RANIA": "رانيا", "REEM": "ريم", "RAWAN": "روان",
    "SALMA": "سلمى", "SAMIRA": "سميرة", "SHAHAD": "شهد", "SHOUQ": "شوق",
    "SUAD": "سعاد", "WAFA": "وفاء", "YASMIN": "ياسمين", "YASMINE": "ياسمين",
    "ZAINAB": "زينب", "ZAYNAB": "زينب", "ZAHRA": "زهراء", "ZAHRAA": "زهراء",
    "ANWAR": "أنوار", "ASMA": "أسماء", "BASMA": "بسمة", "BUSHRA": "بشرى",
    # Common prefixes & particles
    "AL": "آل", "BIN": "بن", "IBN": "بن", "BINT": "بنت", "ABU": "أبو", "ABO": "أبو", "UMM": "أم",
    # Common GCC / Kuwait surnames (without AL prefix)
    "SABAH": "صباح", "MUTAIRI": "مطيري", "OTAIBI": "عتيبي", "ATIBI": "عتيبي",
    "AJMI": "عجمي", "RASHIDI": "رشيدي", "RASHEEDI": "رشيدي", "SHAMMARI": "شمري",
    "ENEZI": "عنزي", "ANZI": "عنزي", "ANAZI": "عنزي", "HARBI": "حربي",
    "DOSARI": "دوسري", "DOSSARI": "دوسري", "KANDARI": "كندري",
    "FADHLI": "فاضلي", "FADLI": "فاضلي", "QALLAF": "قلاف",
    "AWADHI": "عوضي", "GHANIM": "غانم", "GHANEM": "غانم",
    "KHARFI": "خرافي", "KHORAFI": "خرافي", "BAHAR": "بحر",
    "SAGER": "صقر", "SAQER": "صقر", "SHATTI": "شطي",
    "AZMI": "عازمي", "AZEMI": "عازمي", "DHAFI": "ظفيري", "DHAFEERI": "ظفيري",
    "KHALDI": "خالدي", "KHALIDI": "خالدي", "QAHTANI": "قحطاني",
    "GHAMDI": "غامدي", "ZAHRANI": "زهراني", "SUBAIE": "سبيعي",
    "SEHAIL": "سهيل", "SHARHAN": "شرهان", "MANEA": "مانع",
    "MUZAINI": "مزيني", "HASHIMI": "هاشمي", "ANSARI": "أنصاري",
    "TAMIMI": "تميمي", "SAADOON": "سعدون", "SHAHIN": "شاهين",
    "BUKHAMSEEN": "بوخمسين", "MARAFI": "معرفي", "BEHBEHANI": "بهبهاني",
    "BABTAIN": "بابطين", "MUHAILAN": "محيلان", "SULAIMAN": "سليمان",
    "FARIS": "فارس", "FARES": "فارس", "NASSR": "نصر",
}

DIGRAPHS = [
    ("SH", "ش"),
    ("KH", "خ"),
    ("GH", "غ"),
    ("TH", "ث"),
    ("DH", "ذ"),
    ("CH", "تش"),
    ("PH", "ف"),
    ("EE", "ي"),
    ("OO", "و"),
    ("OU", "و"),
    ("AA", "ا"),
    ("AI", "ي"),
    ("AY", "ي"),
]

SINGLE_CHAR = {
    "A": "ا", "B": "ب", "C": "ك", "D": "د", "E": "ي", "F": "ف", "G": "ج",
    "H": "ه", "I": "ي", "J": "ج", "K": "ك", "L": "ل", "M": "م", "N": "ن",
    "O": "و", "P": "ب", "Q": "ق", "R": "ر", "S": "س", "T": "ت", "U": "و",
    "V": "ف", "W": "و", "X": "كس", "Y": "ي", "Z": "ز",
}


def phonetic_transliterate(word: str) -> str:
    w = word.upper()
    out: list[str] = []
    i = 0
    while i < len(w):
        if i + 1 < len(w):
            pair = w[i : i + 2]
            matched = False
            for lat, ar in DIGRAPHS:
                if pair == lat:
                    out.append(ar)
                    i += 2
                    matched = True
                    break
            if matched:
                continue
        ch = w[i]
        # Skip duplicate consecutive identical consonants for cleaner Arabic rendering
        if i > 0 and ch == w[i - 1]:
            i += 1
            continue
        # Omit short medial 'A'/'E'/'I'/'O'/'U' sparingly only when very short? Keep conservative phonetic map:
        if ch in ("E", "I") and i == len(w) - 1:
            out.append("ي")
        elif ch == "A" and i == len(w) - 1:
            out.append("ا")
        elif ch in SINGLE_CHAR:
            if ch == "A" and 0 < i < len(w) - 1:
                out.append("ا")
            elif ch in ("E", "O", "U") and 0 < i < len(w) - 1:
                # Keep O/U as و, skip weak medial E
                if ch != "E":
                    out.append(SINGLE_CHAR[ch])
            else:
                out.append(SINGLE_CHAR[ch])
        else:
            out.append(ch)
        i += 1
    return "".join(out)


DEFAULT_DICT_PATH = Path(__file__).resolve().parent.parent / "references" / "arabic_names_dict.json"


def _load_names_dict(extra_path: Path | None = None) -> dict[str, str]:
    merged = dict(COMMON_NAMES)
    for cand in (DEFAULT_DICT_PATH, extra_path):
        if cand is not None and cand.is_file():
            try:
                raw = json.loads(cand.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if not str(k).startswith("_") and isinstance(v, str) and v.strip():
                            merged[str(k).upper().strip()] = v.strip()
            except Exception:
                pass
    return merged


def transliterate_token(token: str, names_dict: dict[str, str] | None = None) -> dict[str, str]:
    lut = names_dict if names_dict is not None else _load_names_dict()
    up = token.upper().strip()
    if not up:
        return {"latin": token, "arabic": "", "source": "empty"}

    # Exact dictionary hit
    if up in lut:
        return {"latin": up, "arabic": lut[up], "source": "dictionary"}

    # Handle attached AL-/EL- prefix (e.g., ALALI, ALMUTAIRI, AL-SABAH)
    m = re.match(r"^(?:AL|EL)-?([A-Z]{2,})$", up)
    if m:
        rest = m.group(1)
        if rest in lut:
            return {"latin": up, "arabic": f"ال{lut[rest]}", "source": "dictionary_prefix"}
        return {"latin": up, "arabic": f"ال{phonetic_transliterate(rest)}", "source": "phonetic_prefix"}

    # Handle ABDUL / ABDEL prefix attached to unknown suffix
    m_abd = re.match(r"^(?:ABDUL|ABDEL|ABDUR)-?([A-Z]{2,})$", up)
    if m_abd:
        rest = m_abd.group(1)
        if rest in lut:
            return {"latin": up, "arabic": f"عبد{lut[rest]}", "source": "dictionary_prefix"}
        return {"latin": up, "arabic": f"عبدال{phonetic_transliterate(rest)}", "source": "phonetic_prefix"}

    return {"latin": up, "arabic": phonetic_transliterate(up), "source": "phonetic_fallback"}


def transliterate_name(full_name: str, dict_path: Path | None = None) -> dict[str, Any]:
    lut = _load_names_dict(dict_path)
    cleaned = re.sub(r"[<]+", " ", full_name).strip()
    raw_tokens = [t for t in re.split(r"[\s,]+", cleaned) if t]

    results: list[dict[str, str]] = []
    i = 0
    while i < len(raw_tokens):
        t = raw_tokens[i].upper()
        # Combine standalone "AL" + next token -> "ال..."
        if t in ("AL", "EL") and i + 1 < len(raw_tokens):
            nxt = transliterate_token(raw_tokens[i + 1], lut)
            src = "dictionary_prefix" if nxt["source"] == "dictionary" else "phonetic_prefix"
            ar = nxt["arabic"] if nxt["arabic"].startswith("ال") else f"ال{nxt['arabic']}"
            results.append({"latin": f"{t} {raw_tokens[i + 1].upper()}", "arabic": ar, "source": src})
            i += 2
            continue
        results.append(transliterate_token(t, lut))
        i += 1

    arabic_full = " ".join(r["arabic"] for r in results if r["arabic"])
    has_fallback = any("phonetic" in r["source"] for r in results)

    return {
        "original": full_name,
        "arabic_suggested": arabic_full,
        "review_required": True,
        "has_phonetic_fallback": has_fallback,
        "tokens": results,
        "warning": (
            "ADVISORY_ONLY: Arabic transliteration is suggested only and MUST be verified "
            "against the official Civil ID or passport Arabic page before final submission."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Advisory Latin-to-Arabic name transliterator.")
    parser.add_argument("name", help="Latin name (e.g. from passport MRZ).")
    parser.add_argument("--dict", dest="dict_path", type=Path, default=None, help="Optional extra JSON dictionary.")
    parser.add_argument("--json-report", action="store_true", help="Output structured JSON report.")
    args = parser.parse_args()

    res = transliterate_name(args.name, dict_path=args.dict_path)
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"Original: {res['original']}")
        print(f"Suggested Arabic: {res['arabic_suggested']}")
        print("Review required: YES (verify against Civil ID / passport Arabic page)")
        if res["has_phonetic_fallback"]:
            fb = [t["latin"] for t in res["tokens"] if "phonetic" in t["source"]]
            print(f"Phonetic fallback tokens: {fb}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
