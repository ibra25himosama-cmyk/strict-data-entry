#!/usr/bin/env python3
"""
SmartForms v7.0 — Unified PDF (AcroForm + Flat/Scanned) & DOCX BiDi-Safe Fill Engine
Supports DOCX paragraphs, tables, headers, footers, and textboxes (w:txbxContent).
Includes built-in Output Verification Gate and automatic Rollback on failure.
"""


import argparse
from functools import lru_cache
import io
import json
import os
import re
import sys
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from defusedxml import ElementTree as ET

_INSPECT_CACHE: Dict[Tuple[str, int, int], Dict[str, Any]] = {}
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

try:
    from validate_kuwait import normalize_jawazat_governorate, strip_dropdown_code
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from validate_kuwait import normalize_jawazat_governorate, strip_dropdown_code

_PG_ROOT = str(Path(__file__).resolve().parents[1])
if _PG_ROOT not in sys.path:
    sys.path.insert(0, _PG_ROOT)
import portable_guard

JAWAZAT_PAGE1_FIELDS = {
    "Group1", "Dropdown1", "restype", "EntrType", "Absance",
    "Arabic name", "Full Name", "CID", "Ref", "Nationality", "DOB", "Place",
    "Sex1", "Pass No", "Pass Type", "Issue date", "Exp date", "Occupation1",
    "salary", "Email", "Comp Name", "CID-2", "Ref-2", "Nationality 1",
    "Relation", "Occupation2", "cid-old", "Text1124456",
    "--- اختار اسم المحافظه ---", "Dropdown2", "Dropdown3", "Block",
    "Street", "Building", "CID-building", "Tel",
}

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_RGBA_RE = re.compile(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*[\d.]+)?\s*\)", re.I)
_HEX6_RE = re.compile(r"[0-9a-fA-F]{6}")
_ALIGN_MAP = {"left": 0, "center": 1, "right": 2}

_JAWAZAT_COUNTRY_ALIASES = {
    "المملكة العربية السعودية": "السعودية",
    "السعوديه": "السعودية",
    "سعودي": "السعودية",
    "الإمارات العربية المتحدة": "الإمارات",
    "الامارات العربية المتحدة": "الإمارات",
    "الامارات": "الإمارات",
    "سلطنة عمان": "عمان",
    "دولة الكويت": "الكويت",
    "كويتي": "الكويت",
    "دولة قطر": "قطر",
    "مملكة البحرين": "البحرين",
    "المملكة الأردنية الهاشمية": "الأردن",
    "جمهورية مصر العربية": "مصر",
    "مصري": "مصر",
    "الجمهورية العربية السورية": "سوريا",
    "دولة ليبيا": "ليبيا",
    "جواز السلطة الفلسطينية": "فلسطين",
    "الصين الشعبية": "الصين",
    "المملكة المتحدة": "بريطانيا",
    "الولايات المتحدة الأمريكية": "أمريكا",
    "الولايات المتحدة": "أمريكا",
    "سيلان - سيريلانكا": "سريلانكا",
    "سيريلانكا": "سريلانكا",
    "سلطنة بروناي دار السلام": "بروناي",
    "جمهورية القمر المتحدة": "جزر القمر",
    "جمهورية الكونغو": "الكونغو",
    "جمهورية هنغاريا": "هنغاريا",
    "جمهورية ناورو": "ناورو",
    "جمهورية بالو": "بالو",
    "جمهورية كيريباتي": "كيريباتي",
    "الفليبين": "الفلبين",
    "فلبين": "الفلبين",
    "فلبيني": "الفلبين",
    "النيبال": "نيبال",
    "نيبالي": "نيبال",
    "بنغلاديش": "بنجلاديش",
    "بنغلادش": "بنجلاديش",
    "بنجلادش": "بنجلاديش",
    "هندي": "الهند",
}

_PROTOCOL_PREFIX_RE = re.compile(r"^(?:جمهورية|دولة|سلطنة|مملكة)\s+")


def _normalize_jawazat_country(val: str, opt_index: Dict[str, str]) -> str:
    s = strip_dropdown_code(val)
    if not s:
        return ""
    s = _JAWAZAT_COUNTRY_ALIASES.get(s, s)
    if s not in _JAWAZAT_COUNTRY_ALIASES.values():
        short = _PROTOCOL_PREFIX_RE.sub("", s).strip()
        s = _JAWAZAT_COUNTRY_ALIASES.get(short, short)
    return s


def _safe_rollback(output_path: str) -> None:
    try:
        if output_path and os.path.exists(output_path):
            os.remove(output_path)
    except OSError:
        pass


@lru_cache(maxsize=32)
def _find_arabic_font(style: str = "naskh", bold: bool = False) -> str:
    style_key = (style or "naskh").lower().strip()
    weight = "Bold" if bold else "Regular"
    style_map = {
        "naskh": f"/usr/share/fonts/truetype/noto/NotoNaskhArabic-{weight}.ttf",
        "sans": f"/usr/share/fonts/truetype/noto/NotoSansArabic-{weight}.ttf",
        "kufi": f"/usr/share/fonts/truetype/noto/NotoKufiArabic-{weight}.ttf",
        "nastaliq": f"/usr/share/fonts/truetype/noto/NotoNastaliqUrdu-{weight}.ttf",
    }
    candidates = [
        style_map.get(style_key, style_map["naskh"]),
        f"/usr/share/fonts/truetype/noto/NotoNaskhArabic-{weight}.ttf",
        f"/usr/share/fonts/truetype/noto/NotoSansArabic-{weight}.ttf",
        f"/usr/share/fonts/truetype/noto/NotoKufiArabic-{weight}.ttf",
        "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


_SF_COLOR_NAMES = {
    "أسود": (0.0, 0.0, 0.0), "اسود": (0.0, 0.0, 0.0), "black": (0.0, 0.0, 0.0),
    "أبيض": (1.0, 1.0, 1.0), "ابيض": (1.0, 1.0, 1.0), "white": (1.0, 1.0, 1.0),
    "كحلي": (0.12, 0.23, 0.37), "navy": (0.0, 0.0, 0.5),
    "أزرق": (0.15, 0.39, 0.92), "ازرق": (0.15, 0.39, 0.92), "blue": (0.15, 0.39, 0.92),
    "أحمر": (0.86, 0.15, 0.15), "احمر": (0.86, 0.15, 0.15), "red": (0.86, 0.15, 0.15),
    "أخضر": (0.09, 0.64, 0.29), "اخضر": (0.09, 0.64, 0.29), "green": (0.09, 0.64, 0.29),
    "ذهبي": (0.83, 0.69, 0.22), "gold": (0.83, 0.69, 0.22),
    "رمادي": (0.42, 0.45, 0.50), "gray": (0.42, 0.45, 0.50),
}


def _parse_overlay_color(val: Any) -> Tuple[float, float, float]:
    """Parse PDF overlay color from [r,g,b] (0-1 or 0-255), #RRGGBB, rgb(...), or Arabic/English color name."""
    if isinstance(val, (list, tuple)) and len(val) == 3:
        nums = [float(x) for x in val]
        if any(x > 1.0 for x in nums):
            nums = [max(0.0, min(1.0, x / 255.0)) for x in nums]
        return (nums[0], nums[1], nums[2])
    if isinstance(val, str):
        s = val.strip()
        if s.lower() in _SF_COLOR_NAMES:
            return _SF_COLOR_NAMES[s.lower()]
        if s in _SF_COLOR_NAMES:
            return _SF_COLOR_NAMES[s]
        m_rgb = _RGBA_RE.fullmatch(s)
        if m_rgb:
            return tuple(max(0.0, min(1.0, float(m_rgb.group(i)) / 255.0)) for i in (1, 2, 3))
        h = s.lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 6 and _HEX6_RE.fullmatch(h):
            return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
    return (0.0, 0.0, 0.0)


@lru_cache(maxsize=2048)
def _shape_arabic(text: str) -> str:
    if not text:
        return ""
    if not _ARABIC_CHAR_RE.search(text):
        return text
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(text))


_DA_SIZE_RE = re.compile(r"(/\S+\s+)(\d+(?:\.\d+)?)(\s+Tf)")


def _fit_acroform_tx_da(
    field_obj: Any,
    kids: List[Any],
    text_val: str,
    auto_shrink: bool = True,
    min_size: float = 6.5,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Check /Rect width vs text width for /Tx fields; auto-shrink /DA font size if needed."""
    if not text_val or not text_val.strip():
        return None, None
    rect = field_obj.get("/Rect")
    if rect is None and kids:
        ko0 = kids[0].get_object()
        rect = ko0.get("/Rect")
    if rect is None or len(rect) != 4:
        return None, None
    try:
        box_w = abs(float(rect[2]) - float(rect[0])) - 4.0
    except Exception:
        return None, None
    if box_w <= 10.0:
        return None, None

    da = str(field_obj.get("/DA", "") or "")
    if not da and kids:
        da = str(kids[0].get_object().get("/DA", "") or "")
    m = _DA_SIZE_RE.search(da)
    orig_size = float(m.group(2)) if m else 11.0
    if orig_size <= 0:
        orig_size = 11.0

    # Conservative width factor: Arabic/Latin average glyph width ~0.55 * font_size
    factor = 0.52 if _ARABIC_CHAR_RE.search(text_val) else 0.56
    est_w = len(text_val) * orig_size * factor
    if est_w <= box_w:
        return None, None

    name = str(field_obj.get("/T", ""))
    if not auto_shrink:
        return None, {"field": name, "box_width": round(box_w, 1), "est_width": round(est_w, 1), "size": orig_size}

    target_size = max(min_size, round((box_w / max(1, len(text_val) * factor)) * 2.0) / 2.0)
    if target_size < orig_size and m:
        from pypdf.generic import NameObject, TextStringObject
        new_da = _DA_SIZE_RE.sub(lambda mm: f"{mm.group(1)}{target_size:g}{mm.group(3)}", da, count=1)
        field_obj[NameObject("/DA")] = TextStringObject(new_da)
        for kref in kids:
            ko = kref.get_object()
            if "/DA" in ko:
                ko[NameObject("/DA")] = TextStringObject(new_da)

    final_w = len(text_val) * target_size * factor
    shrunk_info = {"field": name, "from_size": orig_size, "to_size": target_size} if target_size < orig_size else None
    overflow_info = (
        {"field": name, "box_width": round(box_w, 1), "est_width": round(final_w, 1), "min_size": min_size}
        if final_w > box_w * 1.05
        else None
    )
    return shrunk_info, overflow_info


_ACROFORM_BIDI_CTRL_RE = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_ACROFORM_ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")


def _sanitize_acroform_bidi(text: str) -> str:
    """Strip invisible BiDi isolate/control chars while preserving ZWJ/ZWNJ."""
    return _ACROFORM_BIDI_CTRL_RE.sub("", text)


def fill_acroform_pdf(
    template_path: str,
    output_path: str,
    fields: Dict[str, Any],
    radio_buttons: Optional[Dict[str, str]] = None,
    page1_only_clear: bool = False,
    template_bytes: Optional[bytes] = None,
    auto_shrink: bool = True,
    strict_overflow: bool = False,
) -> Dict[str, Any]:
    """
    Fill AcroForm PDF with Adobe Acrobat Reader compliance:
    - Pre-clear /Tx and /Ch (page 1 only for namoudhaj_jawazat.pdf)
    - Strip numeric codes from /Ch dropdown values; normalize Jawazat governorates
    - Set NeedAppearances=True; strip /AP on modified /Tx & /Ch; keep /AP on /Btn & keep /Opt intact
    - Built-in Output Verification Gate + automatic Rollback on failure
    """
    if portable_guard.has_symlink_in_path(output_path) or portable_guard.has_symlink_in_path(template_path):
        return {"ok": False, "errors": ["Symlink path or symlink parent refused for safety."]}
    if os.path.lexists(output_path) or os.path.realpath(template_path) == os.path.realpath(output_path):
        return {"ok": False, "errors": ["Output already exists or aliases template; choose a new path."]}
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import BooleanObject, NameObject, NumberObject, TextStringObject

    radio_buttons = radio_buttons or {}
    is_jawazat = page1_only_clear or ("namoudhaj_jawazat" in os.path.basename(template_path).lower())

    reader = PdfReader(io.BytesIO(template_bytes)) if template_bytes is not None else PdfReader(template_path)
    writer = PdfWriter()
    writer.append(reader)

    orig_opts: Dict[str, int] = {}
    nat_opt_index: Dict[str, str] = {}
    if "/AcroForm" in reader.trailer["/Root"]:
        af = reader.trailer["/Root"]["/AcroForm"].get_object()
        for fref in af.get("/Fields", []):
            fo = fref.get_object()
            t = str(fo.get("/T", ""))
            if "/Opt" in fo:
                orig_opts[t] = len(fo["/Opt"])
                if is_jawazat and t in ("Nationality", "Nationality 1"):
                    for opt_item in fo["/Opt"]:
                        stripped = strip_dropdown_code(str(opt_item))
                        if stripped:
                            nat_opt_index[stripped] = stripped

    clean_fields: Dict[str, str] = {}
    for k, v in fields.items():
        if v is None:
            clean_fields[k] = ""
            continue
        sv = _sanitize_acroform_bidi(str(v))
        if is_jawazat and k == "Dropdown2":
            sv = normalize_jawazat_governorate(sv)
        elif is_jawazat and k == "--- اختار اسم المحافظه ---":
            sv = ""
        elif is_jawazat and k in ("Nationality", "Nationality 1", "Place"):
            sv = _normalize_jawazat_country(sv, nat_opt_index)
        elif sv.strip().startswith("---"):
            sv = ""
        clean_fields[k] = sv

    if is_jawazat:
        clean_fields["--- اختار اسم المحافظه ---"] = ""

    if "/AcroForm" not in writer._root_object:
        return {"ok": False, "error": "القالب لا يحتوي على نموذج AcroForm تفاعلي؛ استخدم fill-flat-pdf."}

    acro = writer._root_object["/AcroForm"].get_object()
    acro[NameObject("/NeedAppearances")] = BooleanObject(True)

    page1_annot_ids = set()
    if is_jawazat and len(writer.pages) > 0:
        for annot in writer.pages[0].get("/Annots", []) or []:
            ao = annot.get_object()
            page1_annot_ids.add(id(ao))
            if "/Parent" in ao:
                page1_annot_ids.add(id(ao["/Parent"].get_object()))

    def _clear_and_set(field_obj: Any) -> None:
        ft = str(field_obj.get("/FT", ""))
        name = str(field_obj.get("/T", ""))
        kids = field_obj.get("/Kids", [])

        if is_jawazat:
            in_p1 = (name in JAWAZAT_PAGE1_FIELDS) or (id(field_obj) in page1_annot_ids)
            if not in_p1:
                return

        if ft == "/Btn" and name in radio_buttons:
            target = str(radio_buttons[name])
            if not target.startswith("/"):
                target = "/" + target
            selected_idx: Optional[int] = None
            selected_as = target
            kid_objs = [kref.get_object() for kref in kids]
            for idx, ko in enumerate(kid_objs):
                ap = ko.get("/AP", {})
                normal = ap.get("/N", {}) if isinstance(ap, dict) else {}
                if hasattr(normal, "get_object"):
                    normal = normal.get_object()
                on_states = [str(s) for s in normal.keys() if str(s) != "/Off"] if hasattr(normal, "keys") else []
                if target != "/Off" and target in on_states:
                    selected_idx = idx
                    selected_as = target
            opt = field_obj.get("/Opt")
            if hasattr(opt, "get_object"):
                opt = opt.get_object()
            if target != "/Off" and opt is not None and selected_idx is not None and selected_idx < len(opt):
                v_name = "/" + str(opt[selected_idx]).lstrip("/")
            else:
                v_name = target
            field_obj[NameObject("/V")] = NameObject(v_name)
            for idx, ko in enumerate(kid_objs):
                if target != "/Off" and idx == selected_idx:
                    ko[NameObject("/AS")] = NameObject(selected_as)
                else:
                    ko[NameObject("/AS")] = NameObject("/Off")
            expected_radio_values[name] = (v_name, selected_as)
            return

        if ft in ("/Tx", "/Ch"):
            new_val = clean_fields.get(name, "")
            if ft == "/Ch" and new_val.strip().startswith("---"):
                new_val = ""
            if ft == "/Tx" and new_val:
                if _ACROFORM_ARABIC_RE.search(new_val):
                    if "/Q" not in field_obj:
                        field_obj[NameObject("/Q")] = NumberObject(2)
                    for kref in kids:
                        ko = kref.get_object()
                        if "/Q" not in ko:
                            ko[NameObject("/Q")] = NumberObject(2)
                sh_info, ov_info = _fit_acroform_tx_da(field_obj, kids, new_val, auto_shrink=auto_shrink)
                if sh_info:
                    shrunk_fields.append(sh_info)
                if ov_info:
                    overflow_fields.append(ov_info)
            field_obj[NameObject("/V")] = TextStringObject(new_val)
            if ft == "/Ch" and "/I" in field_obj:
                del field_obj[NameObject("/I")]
            if "/AP" in field_obj:
                del field_obj[NameObject("/AP")]
            for kref in kids:
                ko = kref.get_object()
                if ft == "/Ch" and "/I" in ko:
                    del ko[NameObject("/I")]
                if "/AP" in ko:
                    del ko[NameObject("/AP")]

    def _walk_and_set(field_obj: Any) -> None:
        kids = field_obj.get("/Kids", []) or []
        if "/T" in field_obj or "/FT" in field_obj:
            _clear_and_set(field_obj)
        for kref in kids:
            ko = kref.get_object()
            if "/T" in ko or "/Kids" in ko:
                _walk_and_set(ko)

    shrunk_fields: List[Dict[str, Any]] = []
    overflow_fields: List[Dict[str, Any]] = []
    expected_radio_values: Dict[str, Tuple[str, str]] = {}
    for fref in acro.get("/Fields", []):
        _walk_and_set(fref.get_object())

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    import safe_publish as _sp
    _pdf_buf = io.BytesIO()
    writer.write(_pdf_buf)
    _sp.publish(output_path, lambda tmp: tmp.write_bytes(_pdf_buf.getvalue()))

    verify_errors: List[str] = []
    if not os.path.exists(output_path) or os.path.getsize(output_path) <= 0:
        verify_errors.append("الملف الناتج غير موجود أو حجمه صفر.")
    else:
        vr = PdfReader(output_path)
        v_af = vr.trailer["/Root"].get("/AcroForm")
        if not v_af or not bool(v_af.get_object().get("/NeedAppearances")):
            verify_errors.append("خاصية NeedAppearances غير مفعلة في الملف الناتج.")
        v_fields = vr.get_fields() or {}
        for k, expected in clean_fields.items():
            if k in fields and k not in v_fields:
                verify_errors.append(f"حقل PDF المطلوب غير موجود: {k}")
            if k in v_fields:
                actual = str(v_fields[k].get("/V", "") or "")
                if actual != expected:
                    verify_errors.append(f"عدم تطابق الحقل {k}: المتوقع '{expected}'، الفعلي '{actual}'.")
        for name, selected in radio_buttons.items():
            field = v_fields.get(name)
            target = "/" + str(selected).lstrip("/")
            exp_v, exp_as = expected_radio_values.get(name, (target, target))
            if field is None or field.get("/FT") != "/Btn" or field.get("/V") != exp_v:
                verify_errors.append(f"تعذر تأكيد حقل الاختيار: {name}")
                continue
            widgets = [ref.get_object() for ref in field.get("/Kids", [])]
            if widgets and target != "/Off" and not any(w.get("/AS") == exp_as for w in widgets):
                verify_errors.append(f"خيار غير مؤكد في الحقل: {name}")
        for k, fdata in v_fields.items():
            if is_jawazat and k not in JAWAZAT_PAGE1_FIELDS:
                continue
            val = str(fdata.get("/V", "") or "")
            if val.strip().startswith("---"):
                verify_errors.append(f"تبقّت قيمة افتراضية '{val}' في الحقل {k}.")
        if v_af:
            for fref in v_af.get_object().get("/Fields", []):
                fo = fref.get_object()
                t = str(fo.get("/T", ""))
                if t in orig_opts:
                    if "/Opt" not in fo or len(fo["/Opt"]) != orig_opts[t]:
                        verify_errors.append(f"تغيرت قائمة /Opt في الحقل {t}.")
                if is_jawazat and t not in JAWAZAT_PAGE1_FIELDS:
                    continue
                if str(fo.get("/FT", "")) == "/Ch" and not str(fo.get("/V", "") or "") and "/I" in fo:
                    verify_errors.append(f"تبقّى فهرس /I قديم في القائمة الفارغة: {t}.")

    if strict_overflow and overflow_fields:
        verify_errors.append(f"تجاوز نص حدود الحقل في AcroForm: {[o['field'] for o in overflow_fields]}")

    if verify_errors:
        _safe_rollback(output_path)
        return {"ok": False, "rolled_back": True, "errors": verify_errors, "overflow_fields": overflow_fields}

    return {
        "ok": True,
        "output": output_path,
        "bytes": os.path.getsize(output_path),
        "verified": True,
        "verified_operations": len(fields) + len(radio_buttons),
        "shrunk_fields": shrunk_fields,
        "overflow_fields": overflow_fields,
    }


def _draw_vector_checkbox(page: Any, x: float, y: float, size: float, symbol: str, color: Tuple[float, float, float]) -> None:
    """Draw a crisp vector checkmark, cross, or dot on a flat/scanned PDF page."""
    import pymupdf
    s = max(6.0, float(size))
    sym = (symbol or "check").strip().lower()
    stroke_w = max(1.0, s * 0.14)
    if sym in ("cross", "x", "✗", "×"):
        page.draw_line(pymupdf.Point(x, y), pymupdf.Point(x + s, y + s), color=color, width=stroke_w)
        page.draw_line(pymupdf.Point(x + s, y), pymupdf.Point(x, y + s), color=color, width=stroke_w)
    elif sym in ("dot", "bullet", "●", "radio"):
        page.draw_circle(pymupdf.Point(x + s * 0.5, y + s * 0.5), s * 0.34, color=color, fill=color)
    else:
        p1 = pymupdf.Point(x + s * 0.12, y + s * 0.55)
        p2 = pymupdf.Point(x + s * 0.42, y + s * 0.85)
        p3 = pymupdf.Point(x + s * 0.90, y + s * 0.15)
        page.draw_line(p1, p2, color=color, width=stroke_w)
        page.draw_line(p2, p3, color=color, width=stroke_w)


def fill_flat_pdf(
    template_path: str,
    output_path: str,
    overlays: List[Dict[str, Any]],
    render_qa_dir: Optional[str] = None,
    auto_shrink: bool = True,
    strict_overflow: bool = False,
    tables: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stamp RTL-shaped Arabic & LTR text, vector checkboxes (✓/✗/●), and multi-row tables onto flat/scanned PDFs."""
    if portable_guard.has_symlink_in_path(output_path) or portable_guard.has_symlink_in_path(template_path):
        return {"ok": False, "errors": ["Symlink path or symlink parent refused for safety."]}
    if os.path.lexists(output_path) or os.path.realpath(template_path) == os.path.realpath(output_path):
        return {"ok": False, "errors": ["Output already exists or aliases template; choose a new path."]}
    import pymupdf
    doc = pymupdf.open(template_path)
    scratch_doc = pymupdf.open()
    scratch_fonts: set = set()
    inserted_fonts: set = set()
    modified_pages: set = set()
    shrunk_fields: List[Dict[str, Any]] = []
    overflow_fields: List[Dict[str, Any]] = []
    expanded_overlays: List[Dict[str, Any]] = list(overlays or [])
    table_overflows: List[Dict[str, Any]] = []
    checkboxes_drawn = 0
    for t_idx, tbl in enumerate(tables or []):
        t_page = int(tbl.get("page", 0))
        start_y = float(tbl.get("start_y", 0.0))
        row_h = float(tbl.get("row_height", 20.0))
        max_rows = int(tbl.get("max_rows", 50))
        cols = tbl.get("columns", [])
        rows = tbl.get("rows", [])
        if len(rows) > max_rows:
            table_overflows.append({"table_index": t_idx, "rows_provided": len(rows), "max_rows": max_rows})
        for r_idx, row_data in enumerate(rows[:max_rows]):
            ry = start_y + r_idx * row_h
            for col in cols:
                ckey = col.get("key", "")
                val = row_data.get(ckey, "") if isinstance(row_data, dict) else ""
                if val is None or str(val).strip() == "":
                    continue
                expanded_overlays.append({
                    "page": t_page,
                    "x": float(col["x"]),
                    "y": ry,
                    "width": float(col.get("width", 100.0)),
                    "height": float(col.get("height", row_h)),
                    "text": str(val),
                    "size": float(col.get("size", tbl.get("size", 10.0))),
                    "align": col.get("align", tbl.get("align", "right")),
                    "color": col.get("color", tbl.get("color", [0, 0, 0])),
                    "font_style": col.get("font_style", tbl.get("font_style", "naskh")),
                    "bold": bool(col.get("bold", False)),
                })

    try:
        for idx_ov, item in enumerate(expanded_overlays):
            pno = int(item.get("page", 0))
            if pno < 0 or pno >= len(doc):
                raise ValueError("Overlay page out of range")
            page = doc[pno]
            if item.get("kind") == "checkbox" or item.get("checkbox"):
                if item.get("checked", True):
                    cb_color = _parse_overlay_color(item.get("color", [0, 0, 0]))
                    _draw_vector_checkbox(
                        page,
                        float(item["x"]),
                        float(item["y"]),
                        float(item.get("size", 12.0)),
                        str(item.get("symbol", "check")),
                        cb_color,
                    )
                    modified_pages.add(pno)
                    checkboxes_drawn += 1
                continue
            raw_text = str(item.get("text", ""))
            import importlib.util
            native = bool(_ARABIC_CHAR_RE.search(raw_text)) and not (importlib.util.find_spec("arabic_reshaper") and importlib.util.find_spec("bidi"))
            text = raw_text if native else _shape_arabic(raw_text)
            if not text:
                continue
            modified_pages.add(pno)
            x = float(item["x"])
            y = float(item["y"])
            orig_size = float(item.get("size", 11))
            size = orig_size
            min_size = float(item.get("min_size", 6.0))
            do_shrink = bool(item.get("auto_shrink", auto_shrink))
            align = str(item.get("align", "right")).lower()
            color = _parse_overlay_color(item.get("color", [0, 0, 0]))
            f_style = str(item.get("font_style", "naskh")).lower()
            f_bold = bool(item.get("bold", False))
            fname = f"ar_{f_style}_{'b' if f_bold else 'r'}"
            font_path = _find_arabic_font(style=f_style, bold=f_bold)
            if native:
                import html
                if not hasattr(page, "insert_htmlbox"):
                    raise RuntimeError("Arabic requires PyMuPDF with HarfBuzz or arabic-reshaper + python-bidi")
                w = float(item.get("width") or (page.rect.width - x))
                h = float(item.get("height") or orig_size * 2.0)
                top = y if item.get("width") else y - orig_size
                rect = pymupdf.Rect(x, top, x+w, top+h)
                safe_align = align if align in ("left", "center", "right") else "right"
                from pathlib import Path
                font_file = Path(font_path)
                archive = pymupdf.Archive(str(font_file.parent))
                def render_native(pg, sz):
                    css = f'@font-face {{font-family:LocalArabic;src:url("{font_file.name}")}} div {{font-family:LocalArabic,sans-serif;font-size:{sz}pt;text-align:{safe_align};color:rgb({int(color[0]*255)},{int(color[1]*255)},{int(color[2]*255)});margin:0;padding:0;line-height:1.05;}}'
                    safe_html = re.sub(r"([A-Za-z0-9@._/:+-]+)", r'<span style="font-family:sans-serif">\1</span>', html.escape(raw_text)).replace("\n","<br>")
                    return pg.insert_htmlbox(rect, '<div dir="rtl">'+safe_html+'</div>', css=css, archive=archive, scale_low=1)[0]
                # Failed fits do not insert content. Repeatedly try smaller sizes.
                rc = render_native(page, size)
                while rc < 0 and do_shrink and size > min_size:
                    size = round(max(min_size,size-0.5),2); rc = render_native(page,size)
                if size < orig_size: shrunk_fields.append({"index":idx_ov,"text":raw_text[:40],"from_size":orig_size,"to_size":size})
                if rc < 0: overflow_fields.append({"index":idx_ov,"text":raw_text[:40],"min_size":size,"rc":round(rc,2)})
                continue
            _is_ascii = all(ord(c) < 128 for c in text)
            if not _is_ascii and "-" in text:
                text = text.replace(" - ", " ، ").replace("-", "ـ")
            if _is_ascii:
                fname = "hebo" if f_bold else "helv"
            elif (pno, fname) not in inserted_fonts:
                page.insert_font(fontname=fname, fontfile=font_path)
                inserted_fonts.add((pno, fname))
            if "width" in item and item["width"]:
                w = float(item["width"])
                h = float(item.get("height", orig_size * 2.0))
                rect = pymupdf.Rect(x, y, x + w, y + h)
                if len(scratch_doc) == 0:
                    scratch_doc.new_page(width=max(page.rect.width, x + w + 20), height=max(page.rect.height, y + h + 20))
                sp = scratch_doc[0]
                if (not _is_ascii) and fname not in scratch_fonts:
                    sp.insert_font(fontname=fname, fontfile=font_path)
                    scratch_fonts.add(fname)
                align_code = _ALIGN_MAP.get(align, 2)
                rc = sp.insert_textbox(rect, text, fontsize=size, fontname=fname, align=align_code)
                if rc < 0 and do_shrink:
                    while rc < 0 and size > min_size:
                        size = round(max(min_size, size - 0.5), 2)
                        rc = sp.insert_textbox(rect, text, fontsize=size, fontname=fname, align=align_code)
                if size < orig_size:
                    shrunk_fields.append({"index": idx_ov, "text": raw_text[:40], "from_size": orig_size, "to_size": size})
                if rc < 0:
                    overflow_fields.append({"index": idx_ov, "text": raw_text[:40], "min_size": size, "rc": round(rc, 2)})
                page.insert_textbox(
                    rect, text, fontsize=size, fontname=fname,
                    color=color, align=align_code,
                )
            else:
                page.insert_text(
                    pymupdf.Point(x, y), text, fontsize=size, fontname=fname, color=color
                )
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        doc.save(output_path, deflate=True, garbage=3)
        qa_images: List[str] = []
        if render_qa_dir:
            os.makedirs(render_qa_dir, exist_ok=True)
            vdoc = pymupdf.open(output_path)
            target_qa_pages = sorted(modified_pages) if modified_pages else list(range(len(vdoc)))
            for idx in target_qa_pages:
                pg = vdoc[idx]
                img_path = os.path.join(render_qa_dir, f"qa_page_{idx + 1}.png")
                pg.get_pixmap(dpi=150).save(img_path)
                qa_images.append(img_path)
            vdoc.close()
    except Exception as exc:
        scratch_doc.close()
        doc.close()
        _safe_rollback(output_path)
        return {"ok": False, "rolled_back": True, "errors": [str(exc)]}
    scratch_doc.close()
    doc.close()

    if strict_overflow and overflow_fields:
        _safe_rollback(output_path)
        return {
            "ok": False,
            "rolled_back": True,
            "errors": [f"نص يتجاوز حدود الحقل في PDF المسطّح: {[o['text'] for o in overflow_fields]}"],
            "overflow_fields": overflow_fields,
        }

    if not os.path.exists(output_path) or os.path.getsize(output_path) <= 0:
        _safe_rollback(output_path)
        return {"ok": False, "rolled_back": True, "errors": ["فشل حفظ ملف PDF المسطّح."]}
    return {
        "ok": True,
        "output": output_path,
        "bytes": os.path.getsize(output_path),
        "qa_images": qa_images,
        "shrunk_fields": shrunk_fields,
        "overflow_fields": overflow_fields,
        "checkboxes_drawn": checkboxes_drawn,
        "table_overflows": table_overflows,
    }


def _replace_in_paragraph_runs(paragraph: Any, replacements: List[Dict[str, str]]) -> int:
    """Replace substrings inside individual <w:r> runs without merging runs (BiDi-safe)."""
    count = 0
    for rep in replacements:
        old = rep.get("old", "")
        new = rep.get("new", "")
        if "set_text" in rep:
            val = str(rep["set_text"])
            if paragraph.runs:
                paragraph.runs[0].text = val
                for extra_r in paragraph.runs[1:]:
                    extra_r.text = ""
            else:
                paragraph.add_run(val)
            count += 1
            continue
        run_idx = rep.get("run_index")
        if run_idx is not None:
            if 0 <= int(run_idx) < len(paragraph.runs):
                paragraph.runs[int(run_idx)].text = new
                count += 1
            continue
        if not old:
            continue
        matched = False
        for r in paragraph.runs:
            if old in r.text:
                r.text = r.text.replace(old, new)
                count += 1
                matched = True
        if not matched and old in paragraph.text:
            full = paragraph.text
            if old in full:
                idx = full.index(old)
                end_idx = idx + len(old)
                pos = 0
                for r in paragraph.runs:
                    rlen = len(r.text)
                    r_start, r_end = pos, pos + rlen
                    pos = r_end
                    if r_end <= idx or r_start >= end_idx:
                        continue
                    prefix = r.text[:max(0, idx - r_start)]
                    suffix = r.text[max(0, end_idx - r_start):] if r_end > end_idx else ""
                    if r_start <= idx < r_end:
                        r.text = prefix + new + suffix
                    else:
                        r.text = suffix
                count += 1
    return count


def _replace_in_xml_paragraph(p_el: Any, replacements: List[Dict[str, Any]]) -> int:
    """BiDi-safe replacement inside raw lxml/ET <w:p> element (used for w:txbxContent textboxes)."""
    w_r = _W_NS + "r"
    w_t = _W_NS + "t"
    t_nodes = []
    for r_el in p_el.findall(w_r):
        for t_el in r_el.findall(w_t):
            t_nodes.append(t_el)
    if not t_nodes:
        return 0
    count = 0
    for rep in replacements:
        if "set_text" in rep:
            t_nodes[0].text = str(rep["set_text"])
            for extra_t in t_nodes[1:]:
                extra_t.text = ""
            count += 1
            continue
        old = rep.get("old", "")
        new = rep.get("new", "")
        if not old:
            continue
        matched = False
        for t_el in t_nodes:
            txt = t_el.text or ""
            if old in txt:
                t_el.text = txt.replace(old, new)
                count += 1
                matched = True
        if not matched:
            full = "".join(t.text or "" for t in t_nodes)
            if old in full:
                idx = full.index(old)
                end_idx = idx + len(old)
                pos = 0
                for t_el in t_nodes:
                    txt = t_el.text or ""
                    rlen = len(txt)
                    r_start, r_end = pos, pos + rlen
                    pos = r_end
                    if r_end <= idx or r_start >= end_idx:
                        continue
                    prefix = txt[:max(0, idx - r_start)]
                    suffix = txt[max(0, end_idx - r_start):] if r_end > end_idx else ""
                    t_el.text = (prefix + new + suffix) if (r_start <= idx < r_end) else suffix
                count += 1
    return count


def _get_section_hf(section: Any, kind: str, is_header: bool) -> Any:
    k = (kind or "primary").lower()
    if is_header:
        if k == "first_page":
            return section.first_page_header
        if k == "even_page":
            return section.even_page_header
        return section.header
    if k == "first_page":
        return section.first_page_footer
    if k == "even_page":
        return section.even_page_footer
    return section.footer


def fill_docx_bidi(
    template_path: str,
    output_path: str,
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Fill DOCX strictly preserving <w:r> runs and RTL/BiDi properties.
    spec supports:
      - "paragraphs": [{"index": 6, "replacements": [{"old": "...", "new": "..."}]}]
      - "tables": [{"table": 0, "row": 1, "col": 0, "paragraph": 0, "replacements": [...]}]
      - "headers": [{"section": 0, "kind": "primary|first_page|even_page", "paragraph": 0, "replacements": [...]}]
      - "footers": [{"section": 0, "kind": "primary|first_page|even_page", "paragraph": 0, "replacements": [...]}]
      - "textboxes": [{"textbox": 0, "paragraph": 0, "replacements": [...]}]
      - "global_replacements": [{"old": "...", "new": "..."}] (applies to body, tables, headers, footers, and textboxes)
    """
    if portable_guard.has_symlink_in_path(output_path) or portable_guard.has_symlink_in_path(template_path):
        return {"ok": False, "errors": ["Symlink path or symlink parent refused for safety."]}
    if os.path.lexists(output_path) or os.path.realpath(template_path) == os.path.realpath(output_path):
        return {"ok": False, "errors": ["Output already exists or aliases template; choose a new path."]}
    from docx import Document
    from pathlib import Path as _GuardPath
    import sys as _guard_sys
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in _guard_sys.path: _guard_sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout
    archive_layout(template_path)
    doc = Document(template_path)
    total_changes = 0
    w_txbx = _W_NS + "txbxContent"
    w_p = _W_NS + "p"

    # Each operation has its own identity even when Python callers reuse a dict.
    spec = dict(spec)
    requested = {}
    matched = set()
    for section in ("paragraphs", "tables", "headers", "footers", "textboxes"):
        spec[section] = [
            {**item, "replacements": [dict(rep) for rep in item.get("replacements", [])]}
            for item in spec.get(section, [])
        ]
        for index, item in enumerate(spec[section]):
            for position, replacement in enumerate(item.get("replacements", [])):
                requested[id(replacement)] = f"{section}[{index}].replacements[{position}]"
    spec["global_replacements"] = [dict(rep) for rep in spec.get("global_replacements", [])]
    for index, replacement in enumerate(spec["global_replacements"]):
        requested[id(replacement)] = f"global_replacements[{index}]"

    def apply_to(replacer, paragraph, replacements):
        changes = 0
        for replacement in replacements:
            count = replacer(paragraph, [replacement])
            if count:
                matched.add(id(replacement))
                changes += count
        return changes

    for item in spec.get("paragraphs", []):
        idx = int(item["index"])
        if 0 <= idx < len(doc.paragraphs):
            total_changes += apply_to(_replace_in_paragraph_runs, doc.paragraphs[idx], item.get("replacements", []))

    for item in spec.get("tables", []):
        ti, ri, ci = int(item["table"]), int(item["row"]), int(item["col"])
        if 0 <= ti < len(doc.tables):
            tbl = doc.tables[ti]
            if 0 <= ri < len(tbl.rows) and 0 <= ci < len(tbl.rows[ri].cells):
                cell = tbl.rows[ri].cells[ci]
                pi = item.get("paragraph")
                if pi is not None:
                    if 0 <= int(pi) < len(cell.paragraphs):
                        total_changes += apply_to(_replace_in_paragraph_runs, cell.paragraphs[int(pi)], item.get("replacements", []))
                else:
                    for p in cell.paragraphs:
                        total_changes += apply_to(_replace_in_paragraph_runs, p, item.get("replacements", []))

    for hf_key, is_hdr in (("headers", True), ("footers", False)):
        for item in spec.get(hf_key, []):
            si = int(item.get("section", 0))
            if 0 <= si < len(doc.sections):
                hf = _get_section_hf(doc.sections[si], item.get("kind", "primary"), is_hdr)
                pi = item.get("paragraph")
                if pi is not None:
                    if 0 <= int(pi) < len(hf.paragraphs):
                        total_changes += apply_to(_replace_in_paragraph_runs, hf.paragraphs[int(pi)], item.get("replacements", []))
                else:
                    for p in hf.paragraphs:
                        total_changes += apply_to(_replace_in_paragraph_runs, p, item.get("replacements", []))

    txbx_nodes = list(doc.element.body.iter(w_txbx))
    for item in spec.get("textboxes", []):
        tbi = int(item.get("textbox", 0))
        if 0 <= tbi < len(txbx_nodes):
            tb_paras = txbx_nodes[tbi].findall(w_p)
            pi = item.get("paragraph")
            if pi is not None:
                if 0 <= int(pi) < len(tb_paras):
                    total_changes += apply_to(_replace_in_xml_paragraph, tb_paras[int(pi)], item.get("replacements", []))
            else:
                for tp in tb_paras:
                    total_changes += apply_to(_replace_in_xml_paragraph, tp, item.get("replacements", []))

    g_reps = spec.get("global_replacements")
    if g_reps:
        for p in doc.paragraphs:
            total_changes += apply_to(_replace_in_paragraph_runs, p, g_reps)
        for tbl in doc.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        total_changes += apply_to(_replace_in_paragraph_runs, p, g_reps)
        if not spec.get("skip_headers_footers"):
            for sec in doc.sections:
                for hf in (sec.header, sec.first_page_header, sec.even_page_header, sec.footer, sec.first_page_footer, sec.even_page_footer):
                    if hf and not hf.is_linked_to_previous:
                        for p in hf.paragraphs:
                            total_changes += apply_to(_replace_in_paragraph_runs, p, g_reps)
                        for tbl in hf.tables:
                            for row in tbl.rows:
                                for cell in row.cells:
                                    for p in cell.paragraphs:
                                        total_changes += apply_to(_replace_in_paragraph_runs, p, g_reps)
        for tb in txbx_nodes:
            for tp in tb.findall(w_p):
                total_changes += apply_to(_replace_in_xml_paragraph, tp, g_reps)

    missing = [name for key, name in requested.items() if key not in matched]
    if missing:
        return {"ok": False, "errors": [f"تعذر تطبيق الاستبدال: {name}" for name in missing]}

    # Snapshot the edited XML parts before saving, then verify the serialized result.
    expected_parts = {
        str(part.partname).lstrip("/"): part.blob
        for part in doc.part.package.parts
        if part is doc.part or part.content_type.endswith(("header+xml", "footer+xml"))
    }
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    doc.save(output_path)

    verify_errors: List[str] = []
    if not os.path.exists(output_path) or os.path.getsize(output_path) <= 0:
        verify_errors.append("ملف DOCX الناتج غير موجود أو حجمه صفر.")
    else:
        try:
            with zipfile.ZipFile(output_path, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
                ET.fromstring(xml_bytes)
                for part_name, expected in expected_parts.items():
                    if zf.read(part_name) != expected:
                        verify_errors.append(f"تعذر تأكيد المحتوى المحفوظ في {part_name}")
        except Exception as exc:
            verify_errors.append(f"تلف في بنية OOXML لملف DOCX: {exc}")

    if verify_errors:
        _safe_rollback(output_path)
        return {"ok": False, "rolled_back": True, "errors": verify_errors}

    return {"ok": True, "output": output_path, "bytes": os.path.getsize(output_path), "changes": total_changes, "verified_operations": len(matched), "verified": True}


def _fast_read_docx_xml(docx_path: str) -> Tuple[List[Tuple[str, int]], List[List[List[str]]], List[str], List[str], List[List[str]]]:
    """Streaming stdlib OOXML reader (body paragraphs, tables, headers, footers, textboxes)."""
    w_p = _W_NS + "p"
    w_r = _W_NS + "r"
    w_t = _W_NS + "t"
    w_tbl = _W_NS + "tbl"
    w_tr = _W_NS + "tr"
    w_tc = _W_NS + "tc"
    w_body = _W_NS + "body"
    w_txbx = _W_NS + "txbxContent"

    paras: List[Tuple[str, int]] = []
    tables: List[List[List[str]]] = []
    headers: List[str] = []
    footers: List[str] = []
    textboxes: List[List[str]] = []
    in_body = False
    depth = 0

    from pathlib import Path as _GuardPath
    import sys as _guard_sys
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in _guard_sys.path: _guard_sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout
    archive_layout(docx_path)
    with zipfile.ZipFile(docx_path, "r") as zf:
        with zf.open("word/document.xml") as xml_stream:
            for event, elem in ET.iterparse(xml_stream, events=("start", "end")):
                tag = elem.tag
                if event == "start":
                    if tag == w_body:
                        in_body = True
                        depth = 0
                    elif in_body:
                        depth += 1
                else:
                    if tag == w_body:
                        in_body = False
                        elem.clear()
                    elif in_body:
                        if tag == w_txbx:
                            tb_lines = [
                                "".join(t.text for t in cp.iter(w_t) if t.text).strip()
                                for cp in elem.findall(w_p)
                            ]
                            tb_lines = [x for x in tb_lines if x]
                            if tb_lines:
                                textboxes.append(tb_lines)
                        if depth == 1 and tag == w_p:
                            runs = 0
                            parts: List[str] = []
                            for sub in elem.iter():
                                if sub.tag == w_r:
                                    runs += 1
                                elif sub.tag == w_t and sub.text:
                                    parts.append(sub.text)
                            paras.append(("".join(parts), runs))
                            elem.clear()
                        elif depth == 1 and tag == w_tbl:
                            tbl_rows: List[List[str]] = []
                            for tr in elem.findall(w_tr):
                                row_cells: List[str] = []
                                for tc in tr.findall(w_tc):
                                    cell_paras = [
                                        "".join(t.text for t in cp.iter(w_t) if t.text)
                                        for cp in tc.findall(w_p)
                                    ]
                                    row_cells.append("\n".join(cell_paras).strip())
                                tbl_rows.append(row_cells)
                            tables.append(tbl_rows)
                            elem.clear()
                        depth -= 1

        for name in sorted(zf.namelist()):
            if name.startswith("word/header") and name.endswith(".xml"):
                root = ET.fromstring(zf.read(name))
                txt = " ".join("".join(t.text for t in p.iter(w_t) if t.text).strip() for p in root.iter(w_p)).strip()
                if txt:
                    headers.append(txt)
            elif name.startswith("word/footer") and name.endswith(".xml"):
                root = ET.fromstring(zf.read(name))
                txt = " ".join("".join(t.text for t in p.iter(w_t) if t.text).strip() for p in root.iter(w_p)).strip()
                if txt:
                    footers.append(txt)

    return paras, tables, headers, footers, textboxes


def _iter_acroform_fields_fast(reader: Any) -> List[Dict[str, Any]]:
    """Direct lightweight AcroForm field walker avoiding full pypdf get_fields() deep copies."""
    root = reader.trailer.get("/Root")
    if root is None:
        return []
    root_obj = root.get_object()
    af_ref = root_obj.get("/AcroForm")
    if af_ref is None:
        return []
    af = af_ref.get_object()
    fields = af.get("/Fields") or []
    out: List[Dict[str, Any]] = []

    def _walk(f_ref: Any, parent_ft: str = "") -> None:
        fo = f_ref.get_object() if hasattr(f_ref, "get_object") else f_ref
        ft = str(fo.get("/FT", "") or parent_ft)
        t = fo.get("/T")
        kids = fo.get("/Kids")
        if t is not None:
            opts = fo.get("/Opt")
            if hasattr(opts, "get_object"):
                opts = opts.get_object()
            out.append({
                "name": str(t),
                "type": ft,
                "value": str(fo.get("/V", "") or ""),
                "options_count": len(opts) if opts else 0,
            })
        if kids and (t is None or ft == ""):
            for k in kids:
                _walk(k, ft)

    for fref in fields:
        _walk(fref)
    return out


def slim_inspect_result(res: Dict[str, Any], limit: int = 40) -> Dict[str, Any]:
    """Compress inspect_form output by ~60-75% tokens while preserving all actionable schema info."""
    if not res.get("ok"):
        return res
    fmt = res.get("format")
    if fmt == "pdf":
        if res.get("is_flat_pdf"):
            return {"ok": True, "fmt": "pdf", "flat": True, "pages": res.get("pages", 0)}
        compact_fields = []
        for f in res.get("fields", []):
            item: List[Any] = [f["name"], f["type"].lstrip("/")]
            if f.get("options_count", 0) > 0:
                item.append(f["options_count"])
            compact_fields.append(item)
        return {
            "ok": True,
            "fmt": "pdf",
            "pages": res.get("pages", 0),
            "n": len(compact_fields),
            "f": compact_fields,
        }
    if fmt == "docx":
        paras = [[p["index"], p["text"][:75]] for p in res.get("non_empty_paragraphs", [])[:limit]]
        tbls = [
            [t["table"], t["rows"], t["cols"], [c[:30] for c in t.get("sample_first_row", [])[:4]]]
            for t in res.get("tables", [])
        ]
        out = {
            "ok": True,
            "fmt": "docx",
            "pn": res.get("paragraphs_count", 0),
            "p": paras,
            "t": tbls,
        }
        if res.get("textboxes_count"):
            out["tb"] = res["textboxes_count"]
        if res.get("headers_count") or res.get("footers_count"):
            out["hf"] = [res.get("headers_count", 0), res.get("footers_count", 0)]
        return out
    return res


def inspect_form(template_path: str) -> Dict[str, Any]:
    """Fast inspection of PDF (AcroForm/Flat) or DOCX templates with mtime/size caching."""
    try:
        st = os.stat(template_path)
        cache_key = (os.path.abspath(template_path), st.st_mtime_ns, st.st_size)
        cached = _INSPECT_CACHE.get(cache_key)
        if cached is not None:
            return cached
    except OSError:
        cache_key = None

    ext = Path(template_path).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError, PdfStreamError
        try:
            reader = PdfReader(template_path, strict=False)
        except (PdfReadError, PdfStreamError) as exc:
            return {"ok": False, "error_code": "CORRUPT_TEMPLATE", "error": str(exc)}
        fields_info = _iter_acroform_fields_fast(reader)
        if not fields_info:
            res: Dict[str, Any] = {
                "ok": True,
                "format": "pdf",
                "is_flat_pdf": True,
                "pages": len(reader.pages),
                "fields_count": 0,
                "fields": [],
                "hint_ar": "النموذج مسطّح/ممسوح ضوئياً (بدون حقول AcroForm) — استخدم fill-flat-pdf.",
            }
        else:
            res = {
                "ok": True,
                "format": "pdf",
                "is_flat_pdf": False,
                "pages": len(reader.pages),
                "fields_count": len(fields_info),
                "fields": fields_info,
            }
    elif ext == ".docx":
        import zipfile
        try:
            from docx.opc.exceptions import PackageNotFoundError
        except Exception:
            PackageNotFoundError = OSError
        try:
            raw_paras, raw_tables, raw_headers, raw_footers, raw_txbx = _fast_read_docx_xml(template_path)
        except (zipfile.BadZipFile, PackageNotFoundError, KeyError) as exc:
            return {"ok": False, "error_code": "CORRUPT_TEMPLATE", "error": str(exc)}
        paras = [
            {"index": i, "text": txt.strip()[:120], "runs": rcnt}
            for i, (txt, rcnt) in enumerate(raw_paras)
            if txt and txt.strip()
        ]
        tables = [
            {
                "table": ti,
                "rows": len(rows),
                "cols": max((len(r) for r in rows), default=0),
                "sample_first_row": [c[:40] for c in rows[0]] if rows else [],
            }
            for ti, rows in enumerate(raw_tables)
        ]
        res = {
            "ok": True,
            "format": "docx",
            "paragraphs_count": len(raw_paras),
            "non_empty_paragraphs": paras,
            "tables": tables,
            "headers_count": len(raw_headers),
            "footers_count": len(raw_footers),
            "textboxes_count": len(raw_txbx),
        }
    else:
        return {"ok": False, "error": f"صيغة غير مدعومة للاستكشاف في fill_engine: {ext}"}

    if cache_key is not None:
        if len(_INSPECT_CACHE) >= 64:
            _INSPECT_CACHE.clear()
        _INSPECT_CACHE[cache_key] = res
    return res


def _refuse_existing_or_symlink(path: str, input_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if not path:
        return None
    for _cand in (path, input_path):
        if not _cand:
            continue
        if portable_guard.has_symlink_in_path(_cand):
            return {"ok": False, "error": f"Symlink path or symlink parent refused for safety: {_cand}"}
    if os.path.lexists(path) or (input_path and os.path.realpath(input_path) == os.path.realpath(path)):
        return {"ok": False, "error": f"Output path already exists or aliases input; refusing overwrite: {path}"}
    return None


def flatten_pdf_readonly(input_pdf: str, output_pdf: str, dpi: int = 200) -> Dict[str, Any]:
    """Rasterize filled PDF into read-only PDF to lock Arabic glyphs and prevent edits."""
    refusal = _refuse_existing_or_symlink(output_pdf, input_pdf)
    if refusal:
        return refusal
    import pymupdf
    src = pymupdf.open(input_pdf)
    dst = pymupdf.open()
    try:
        zoom = dpi / 72.0
        mat = pymupdf.Matrix(zoom, zoom)
        for page in src:
            pix = page.get_pixmap(matrix=mat, alpha=False)
            new_p = dst.new_page(width=page.rect.width, height=page.rect.height)
            new_p.insert_image(new_p.rect, pixmap=pix)
        os.makedirs(os.path.dirname(os.path.abspath(output_pdf)), exist_ok=True)
        dst.save(output_pdf, deflate=True, garbage=3)
        return {
            "ok": True,
            "flattened_readonly": True,
            "pages": len(dst),
            "dpi": dpi,
            "size_kb": round(os.path.getsize(output_pdf) / 1024.0, 1),
            "output_pdf": output_pdf,
        }
    finally:
        src.close()
        dst.close()




def universalize_pdf(
    input_pdf: str,
    output_pdf: str,
    flatten_forms: bool = True,
    pdf_level: str = "1.4",
    linearize: bool = True,
    dpi: int = 300,
) -> Dict[str, Any]:
    """Normalize PDF for universal viewer compatibility (PDF 1.4/1.7, embedded fonts, sRGB, Fast Web View, locked Arabic forms)."""
    refusal = _refuse_existing_or_symlink(output_pdf, input_pdf)
    if refusal:
        return refusal
    import shutil
    import subprocess
    import tempfile
    import pymupdf
    from pypdf import PdfReader

    if pdf_level not in ("1.4", "1.7"):
        return {"ok": False, "error": "pdf_level must be '1.4' or '1.7'."}
    if not os.path.isfile(input_pdf):
        return {"ok": False, "error": f"Input PDF not found: {input_pdf}"}

    gs_bin = shutil.which("gs")
    qpdf_bin = shutil.which("qpdf")
    engine = "pymupdf"
    linearized = False

    with tempfile.TemporaryDirectory(prefix="kf_compat_") as td:
        work_in = input_pdf
        if flatten_forms:
            has_need_ap = False
            try:
                rdr = PdfReader(input_pdf)
                root = rdr.trailer.get("/Root")
                if root is not None:
                    af = root.get_object().get("/AcroForm")
                    if af is not None and bool(af.get_object().get("/NeedAppearances")):
                        has_need_ap = True
            except Exception:
                has_need_ap = False

            flat_stage = os.path.join(td, "flattened.pdf")
            if has_need_ap:
                fl = flatten_pdf_readonly(input_pdf, flat_stage, dpi=dpi)
                if fl.get("ok"):
                    work_in = flat_stage
            else:
                doc = pymupdf.open(input_pdf)
                try:
                    if hasattr(doc, "bake"):
                        doc.bake(annots=True, widgets=True)
                    doc.save(flat_stage, deflate=True, garbage=3)
                    work_in = flat_stage
                finally:
                    doc.close()

        gs_out = os.path.join(td, "gs_compat.pdf")
        if gs_bin:
            cmd = [
                gs_bin,
                "-sDEVICE=pdfwrite",
                f"-dCompatibilityLevel={pdf_level}",
                "-dPDFSETTINGS=/prepress",
                "-dEmbedAllFonts=true",
                "-dSubsetFonts=true",
                "-dCompressFonts=true",
                "-sColorConversionStrategy=sRGB",
                "-dProcessColorModel=/DeviceRGB",
                "-dPreserveOverprintSettings=false",
                "-dDownsampleColorImages=false",
                "-dDownsampleGrayImages=false",
                "-dDownsampleMonoImages=false",
                "-dColorImageResolution=300",
                "-dGrayImageResolution=300",
                "-dMonoImageResolution=600",
                "-dAutoRotatePages=/None",
                "-dNOPAUSE",
                "-dBATCH",
                "-dSAFER",
                "-dQUIET",
                f"-sOutputFile={gs_out}",
                work_in,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
            if proc.returncode == 0 and os.path.isfile(gs_out) and os.path.getsize(gs_out) > 0:
                engine = "ghostscript"
            else:
                gs_out = ""
        else:
            gs_out = ""

        if not gs_out:
            gs_out = os.path.join(td, "pymupdf_compat.pdf")
            doc = pymupdf.open(work_in)
            try:
                doc.save(gs_out, deflate=True, garbage=3, clean=True)
                engine = "pymupdf"
            finally:
                doc.close()

        final_stage = os.path.join(td, "final.pdf")
        if linearize and qpdf_bin:
            q_cmd = [qpdf_bin, "--linearize", gs_out, final_stage]
            q_proc = subprocess.run(q_cmd, capture_output=True, text=True, check=False, timeout=60)
            if q_proc.returncode in (0, 3) and os.path.isfile(final_stage) and os.path.getsize(final_stage) > 0:
                linearized = True
            else:
                shutil.copyfile(gs_out, final_stage)
        else:
            shutil.copyfile(gs_out, final_stage)

        os.makedirs(os.path.dirname(os.path.abspath(output_pdf)), exist_ok=True)
        shutil.copyfile(final_stage, output_pdf)

    doc_chk = pymupdf.open(output_pdf)
    try:
        pages_n = len(doc_chk)
    finally:
        doc_chk.close()

    return {
        "ok": True,
        "universal_compat": True,
        "engine": engine,
        "pdf_level": pdf_level,
        "flattened_forms": bool(flatten_forms),
        "linearized": linearized,
        "pages": pages_n,
        "size_kb": round(os.path.getsize(output_pdf) / 1024.0, 1),
        "output_pdf": output_pdf,
    }


KUWAIT_PORTAL_PRESETS: Dict[str, Dict[str, Any]] = {
    "sahel": {"label_ar": "تطبيق سهل الحكومي", "max_mb": 1.0, "flatten": True},
    "ashal": {"label_ar": "بوابة أسهل — القوى العاملة (PAM)", "max_mb": 2.0, "flatten": True},
    "moi": {"label_ar": "بوابة وزارة الداخلية / الجوازات", "max_mb": 1.0, "flatten": True},
    "moci": {"label_ar": "النافذة الواحدة — وزارة التجارة (MOCI)", "max_mb": 2.0, "flatten": True},
    "pifss": {"label_ar": "المؤسسة العامة للتأمينات الاجتماعية (PIFSS)", "max_mb": 1.0, "flatten": True},
    "municipality": {"label_ar": "بوابة بلدية الكويت", "max_mb": 2.0, "flatten": True},
}


def bundle_portal_submission(
    form_pdf: str,
    output_pdf: str,
    attachments: Optional[List[str]] = None,
    civil_id_front: Optional[str] = None,
    civil_id_back: Optional[str] = None,
    max_mb: float = 1.0,
    flatten_form: bool = True,
    portal: Optional[str] = None,
    grayscale: bool = False,
) -> Dict[str, Any]:
    """Bundle filled form + Civil ID front/back A4 + attachments into a single <max_mb portal PDF."""
    refusal = _refuse_existing_or_symlink(output_pdf, form_pdf)
    if refusal:
        return refusal
    import pymupdf
    from PIL import Image, ImageOps

    def _pil_to_jpeg_bytes(im: Image.Image, jpg_q: int) -> bytes:
        buf = io.BytesIO()
        out_im = im.convert("L") if grayscale else im
        out_im.save(buf, "JPEG", quality=jpg_q, optimize=True)
        return buf.getvalue()

    def _build_at_quality(dpi: int, jpg_q: int) -> Tuple[bytes, int]:
        dst = pymupdf.open()
        a4_w, a4_h = 595.0, 842.0
        src_form = pymupdf.open(form_pdf)
        try:
            if flatten_form:
                mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
                for p in src_form:
                    pix = p.get_pixmap(matrix=mat, alpha=False)
                    im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    np_p = dst.new_page(width=p.rect.width, height=p.rect.height)
                    np_p.insert_image(np_p.rect, stream=_pil_to_jpeg_bytes(im, jpg_q))
            else:
                dst.insert_pdf(src_form)
        finally:
            src_form.close()

        if civil_id_front or civil_id_back:
            id_page = dst.new_page(width=a4_w, height=a4_h)
            slots = [
                (civil_id_front, pymupdf.Rect(55, 65, a4_w - 55, a4_h / 2 - 25)),
                (civil_id_back, pymupdf.Rect(55, a4_h / 2 + 25, a4_w - 55, a4_h - 65)),
            ]
            for img_p, rect in slots:
                if img_p and os.path.isfile(img_p):
                    im = ImageOps.exif_transpose(Image.open(img_p)).convert("RGB")
                    im.thumbnail((int(dpi * 6.5), int(dpi * 4.5)))
                    id_page.insert_image(rect, stream=_pil_to_jpeg_bytes(im, jpg_q), keep_proportion=True)

        for att in (attachments or []):
            if not att or not os.path.isfile(att):
                continue
            ext = os.path.splitext(att)[1].lower()
            if ext == ".pdf":
                ap = pymupdf.open(att)
                try:
                    dst.insert_pdf(ap)
                finally:
                    ap.close()
            else:
                im = ImageOps.exif_transpose(Image.open(att)).convert("RGB")
                im.thumbnail((int(dpi * 8.0), int(dpi * 11.2)))
                ap_p = dst.new_page(width=a4_w, height=a4_h)
                ap_p.insert_image(pymupdf.Rect(28, 28, a4_w - 28, a4_h - 28), stream=_pil_to_jpeg_bytes(im, jpg_q), keep_proportion=True)

        data = dst.tobytes(deflate=True, garbage=3)
        pages_cnt = len(dst)
        dst.close()
        return data, pages_cnt

    preset = KUWAIT_PORTAL_PRESETS.get((portal or "").strip().lower())
    eff_max_mb = float(preset["max_mb"]) if (preset and max_mb == 1.0) else float(max_mb)
    limit_bytes = int(eff_max_mb * 1024 * 1024)
    chosen_bytes, chosen_pages, used_dpi, used_q = b"", 0, 150, 82
    for dpi, q in ((150, 82), (130, 72), (110, 62), (96, 52), (84, 44), (72, 38)):
        chosen_bytes, chosen_pages = _build_at_quality(dpi, q)
        used_dpi, used_q = dpi, q
        if len(chosen_bytes) <= limit_bytes:
            break

    os.makedirs(os.path.dirname(os.path.abspath(output_pdf)), exist_ok=True)
    import safe_publish as _sp
    _sp.publish(output_pdf, lambda tmp: tmp.write_bytes(chosen_bytes))
    size_kb = round(len(chosen_bytes) / 1024.0, 1)
    return {
        "ok": True,
        "output_pdf": output_pdf,
        "pages": chosen_pages,
        "size_kb": size_kb,
        "within_limit": len(chosen_bytes) <= limit_bytes,
        "max_mb": eff_max_mb,
        "portal": (portal or "").strip().lower() or None,
        "grayscale": bool(grayscale),
        "dpi_used": used_dpi,
        "jpeg_quality_used": used_q,
    }


def prepare_transparent_stamp(
    stamp_image: str,
    output_png: Optional[str] = None,
    white_threshold: int = 235,
    soft_edge: bool = True,
) -> Dict[str, Any]:
    """Strip near-white paper background from scanned signature/stamp with optional soft-edge alpha feathering."""
    if stamp_image and portable_guard.has_symlink_in_path(stamp_image):
        return {"ok": False, "error": f"Symlink path or symlink parent refused for safety: {stamp_image}"}
    if output_png:
        refusal = _refuse_existing_or_symlink(output_png, stamp_image)
        if refusal:
            return refusal
    import numpy as np
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(stamp_image)).convert("RGBA")
    arr = np.array(im, dtype=np.int16)
    rgb_min = np.minimum(np.minimum(arr[:, :, 0], arr[:, :, 1]), arr[:, :, 2])
    alpha = arr[:, :, 3].copy()

    thr = max(120, min(255, int(white_threshold)))
    if soft_edge:
        low_thr = max(0, thr - 28)
        # Fully transparent above thr, smooth linear ramp between low_thr and thr
        full_white = rgb_min >= thr
        alpha[full_white] = 0
        mid = (rgb_min >= low_thr) & (~full_white)
        if np.any(mid):
            scale = (thr - rgb_min[mid]) / float(max(1, thr - low_thr))
            alpha[mid] = np.clip((alpha[mid] * scale).astype(np.int16), 0, 255)
    else:
        is_white = (arr[:, :, 0] >= thr) & (arr[:, :, 1] >= thr) & (arr[:, :, 2] >= thr)
        alpha[is_white] = 0

    arr[:, :, 3] = alpha
    clean_im = Image.fromarray(arr.astype(np.uint8), mode="RGBA")
    bbox = clean_im.getbbox()
    if bbox:
        clean_im = clean_im.crop(bbox)

    buf = io.BytesIO()
    clean_im.save(buf, "PNG")
    png_bytes = buf.getvalue()
    if output_png:
        os.makedirs(os.path.dirname(os.path.abspath(output_png)), exist_ok=True)
        import safe_publish as _sp
        _sp.publish(Path(output_png), lambda tmp: tmp.write_bytes(png_bytes))

    return {
        "ok": True,
        "width_px": clean_im.width,
        "height_px": clean_im.height,
        "output_png": output_png,
        "png_bytes": png_bytes,
    }


def stamp_pdf_transparent(
    input_pdf: str,
    output_pdf: str,
    stamp_image: str,
    page: int = 0,
    x: float = 380.0,
    y: float = 680.0,
    width: float = 130.0,
    white_threshold: int = 235,
    placements: Optional[List[Dict[str, Any]]] = None,
    all_pages: bool = False,
    soft_edge: bool = True,
) -> Dict[str, Any]:
    """Strip near-white background from stamp/signature image and overlay cleanly onto one or multiple PDF pages/boxes."""
    refusal = _refuse_existing_or_symlink(output_pdf, input_pdf)
    if refusal:
        return refusal
    import pymupdf

    prep_cache: Dict[str, Dict[str, Any]] = {}

    def _get_prep(img_path: str, thr: int) -> Dict[str, Any]:
        key = f"{img_path}|{thr}|{soft_edge}"
        if key not in prep_cache:
            prep_cache[key] = prepare_transparent_stamp(img_path, white_threshold=thr, soft_edge=soft_edge)
        return prep_cache[key]

    doc = pymupdf.open(input_pdf)
    applied: List[Dict[str, Any]] = []
    try:
        items = list(placements) if placements else []
        if not items:
            if all_pages:
                items = [{"page": p, "x": x, "y": y, "width": width, "stamp_image": stamp_image} for p in range(len(doc))]
            else:
                items = [{"page": page, "x": x, "y": y, "width": width, "stamp_image": stamp_image}]

        for it in items:
            img_p = str(it.get("stamp_image") or stamp_image)
            thr = int(it.get("white_threshold", white_threshold))
            prep = _get_prep(img_p, thr)
            pno = max(0, min(int(it.get("page", page)), len(doc) - 1))
            pg = doc[pno]
            px = float(it.get("x", x))
            py = float(it.get("y", y))
            pw = float(it.get("width", width))
            aspect = prep["height_px"] / float(max(1, prep["width_px"]))
            ph = pw * aspect
            rect = pymupdf.Rect(px, py, px + pw, py + ph)
            pg.insert_image(rect, stream=prep["png_bytes"], keep_proportion=True, overlay=True)
            applied.append({"page": pno, "stamp_box": [round(px, 1), round(py, 1), round(pw, 1), round(ph, 1)]})

        os.makedirs(os.path.dirname(os.path.abspath(output_pdf)), exist_ok=True)
        doc.save(output_pdf, deflate=True, garbage=3)
        first = applied[0] if applied else {"page": 0, "stamp_box": [0, 0, 0, 0]}
        return {
            "ok": True,
            "output_pdf": output_pdf,
            "page": first["page"],
            "stamp_box": first["stamp_box"],
            "placements_applied": len(applied),
            "placements": applied,
        }
    finally:
        doc.close()


def stamp_docx_image(
    input_docx: str,
    output_docx: str,
    stamp_image: str,
    anchor_text: str = "التوقيع",
    width_cm: float = 3.2,
    white_threshold: int = 235,
    soft_edge: bool = True,
) -> Dict[str, Any]:
    """Clean white background from a signature/stamp image and insert it into a DOCX at anchor_text without breaking RTL."""
    from docx import Document
    from docx.shared import Cm

    if portable_guard.has_symlink_in_path(output_docx) or portable_guard.has_symlink_in_path(input_docx):
        raise ValueError("مسار الإخراج أو أحد مجلداته رابط رمزي (symlink) مرفوض أمنياً.")
    if os.path.lexists(output_docx) or os.path.realpath(input_docx) == os.path.realpath(output_docx):
        raise ValueError("مسار الإخراج موجود مسبقاً؛ اختر اسماً جديداً.")
    _guard_root = str(Path(__file__).resolve().parents[1])
    if _guard_root not in sys.path:
        sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout as _archive_layout
    _archive_layout(input_docx)

    prep = prepare_transparent_stamp(stamp_image, white_threshold=white_threshold, soft_edge=soft_edge)
    doc = Document(input_docx)
    placed_in = "end_paragraph"
    anchor_norm = (anchor_text or "").strip()

    inserted = False
    if anchor_norm:
        for p in doc.paragraphs:
            if anchor_norm in (p.text or ""):
                run = p.add_run("  ")
                run.add_picture(io.BytesIO(prep["png_bytes"]), width=Cm(float(width_cm)))
                placed_in = f"paragraph:{anchor_norm}"
                inserted = True
                break
    if not inserted and anchor_norm:
        for t in doc.tables:
            for row in t.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        if anchor_norm in (p.text or ""):
                            run = p.add_run("  ")
                            run.add_picture(io.BytesIO(prep["png_bytes"]), width=Cm(float(width_cm)))
                            placed_in = f"table:{anchor_norm}"
                            inserted = True
                            break
                    if inserted:
                        break
                if inserted:
                    break
            if inserted:
                break
    if not inserted:
        p = doc.paragraphs[-1] if doc.paragraphs else doc.add_paragraph()
        run = p.add_run(" ")
        run.add_picture(io.BytesIO(prep["png_bytes"]), width=Cm(float(width_cm)))

    os.makedirs(os.path.dirname(os.path.abspath(output_docx)), exist_ok=True)
    doc.save(output_docx)
    return {
        "ok": True,
        "output_docx": output_docx,
        "placed_in": placed_in,
        "width_cm": float(width_cm),
        "stamp_px": [prep["width_px"], prep["height_px"]],
    }




def detect_flat_boxes(
    template_path: str,
    grid_dir: Optional[str] = None,
    grid_step: int = 50,
    max_boxes_per_page: int = 60,
) -> Dict[str, Any]:
    """Detect fillable vector rectangles/underlines and nearby labels on flat/scanned PDFs + optional coordinate grid PNGs."""
    import pymupdf

    doc = pymupdf.open(template_path)
    pages_out: List[Dict[str, Any]] = []
    grid_images: List[str] = []
    try:
        for pno, page in enumerate(doc):
            pw, ph = float(page.rect.width), float(page.rect.height)
            boxes: List[Dict[str, Any]] = []
            seen: set = set()
            for drw in page.get_drawings():
                r = drw.get("rect")
                if not r:
                    continue
                bw, bh = float(r.width), float(r.height)
                is_rect = 24.0 <= bw <= pw * 0.92 and 10.0 <= bh <= 90.0
                is_underline = 35.0 <= bw <= pw * 0.92 and bh <= 3.5 and r.y0 >= 16.0
                if is_rect or is_underline:
                    bx = float(r.x0)
                    by = float(r.y0) if is_rect else max(0.0, float(r.y0) - 16.0)
                    bh_eff = bh if is_rect else 16.0
                    key = (round(bx, 0), round(by, 0), round(bw, 0), round(bh_eff, 0))
                    if key in seen:
                        continue
                    seen.add(key)
                    # Check nearby label to the right (RTL) or above
                    lbl_rect = pymupdf.Rect(min(pw, r.x1), max(0.0, by - 4), min(pw, r.x1 + 140), min(ph, by + bh_eff + 4))
                    lbl = page.get_text("text", clip=lbl_rect).strip().replace("\n", " ")
                    if not lbl:
                        top_rect = pymupdf.Rect(max(0.0, bx), max(0.0, by - 18), min(pw, r.x1), by)
                        lbl = page.get_text("text", clip=top_rect).strip().replace("\n", " ")
                    boxes.append({
                        "x": round(bx, 1),
                        "y": round(by, 1),
                        "width": round(bw, 1),
                        "height": round(bh_eff, 1),
                        "kind": "box" if is_rect else "underline",
                        "nearby_label": lbl[:60],
                    })
            boxes.sort(key=lambda b: (b["y"], -b["x"]))
            pages_out.append({
                "page": pno,
                "width": round(pw, 1),
                "height": round(ph, 1),
                "boxes_count": len(boxes),
                "boxes": boxes[:max_boxes_per_page],
            })

            if grid_dir:
                os.makedirs(grid_dir, exist_ok=True)
                gdoc = pymupdf.open()
                gp = gdoc.new_page(width=pw, height=ph)
                gp.show_pdf_page(gp.rect, doc, pno)
                step = max(25, int(grid_step))
                for gx in range(0, int(pw), step):
                    gp.draw_line(pymupdf.Point(gx, 0), pymupdf.Point(gx, ph), color=(0.85, 0.2, 0.2), width=0.35)
                    gp.insert_text(pymupdf.Point(gx + 2, 10), str(gx), fontsize=6, color=(0.8, 0.1, 0.1))
                for gy in range(0, int(ph), step):
                    gp.draw_line(pymupdf.Point(0, gy), pymupdf.Point(pw, gy), color=(0.2, 0.4, 0.85), width=0.35)
                    gp.insert_text(pymupdf.Point(2, gy + 8), str(gy), fontsize=6, color=(0.1, 0.25, 0.8))
                out_png = os.path.join(grid_dir, f"grid_page_{pno + 1}.png")
                gp.get_pixmap(dpi=130).save(out_png)
                gdoc.close()
                grid_images.append(out_png)
    finally:
        doc.close()

    return {
        "ok": True,
        "pages": len(pages_out),
        "pages_info": pages_out,
        "grid_images": grid_images,
    }




_KUWAIT_LABEL_FIELD_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("civil_id", ("الرقم المدني", "رقم مدني", "المدني", "civil id", "cid")),
    ("sponsor_civil_id", ("مدني الكفيل", "الرقم المدني للكفيل", "الرقم المدني لصاحب العمل")),
    ("uniform_number", ("الرقم الموحد", "رقم موحد", "uniform")),
    ("paci_address", ("الرقم الآلي", "الرقم الالي", "paci")),
    ("arabic_name", ("الاسم الكامل", "الاسم العربي", "اسم العامل", "اسم الموظف", "الاسم")),
    ("english_name", ("الاسم الإنجليزي", "الاسم الانجليزي", "full name", "english name")),
    ("passport_number", ("رقم الجواز", "رقم جواز السفر", "passport")),
    ("passport_expiry", ("تاريخ انتهاء الجواز", "انتهاء الجواز", "expiry")),
    ("nationality", ("الجنسية", "nationality")),
    ("occupation", ("المهنة", "الوظيفة", "occupation")),
    ("amount_kwd", ("الراتب", "المبلغ", "الأجر", "salary")),
    ("phone", ("الهاتف", "النقال", "الموبايل", "الجوال", "tel", "phone")),
    ("iban", ("الآيبان", "الايبان", "iban")),
    ("governorate", ("المحافظة", "governorate")),
    ("area", ("المنطقة", "area")),
    ("block", ("القطعة", "block")),
    ("street", ("الشارع", "street")),
    ("building", ("المبنى", "القسيمة", "المنزل", "building")),
    ("sponsor_name", ("اسم الشركة", "الكفيل", "صاحب العمل", "الشركة", "الجهة")),
    ("file_number", ("رقم الملف", "ملف القوى العاملة")),
    ("cr_no", ("السجل التجاري", "رقم السجل")),
    ("license_no", ("رقم الترخيص", "الترخيص التجاري")),
    ("pifss_number", ("رقم التأمينات", "رقم المؤمن عليه", "رقم المنشأة")),
    ("residency_article", ("مادة الإقامة", "مادة الاقامة", "المادة")),
    ("doc_date", ("التاريخ", "تاريخ الطلب", "date")),
]


def _match_kuwait_semantic_field(label_text: str) -> Optional[str]:
    norm = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", (label_text or "").strip().lower())
    norm = norm.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    if not norm:
        return None
    for field_key, cues in _KUWAIT_LABEL_FIELD_RULES:
        for cue in cues:
            c_norm = cue.lower().replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
            if c_norm in norm:
                return field_key
    return None


def calibrate_flat_template(
    template_path: str,
    grid_dir: Optional[str] = None,
    grid_step: int = 50,
) -> Dict[str, Any]:
    """Auto-calibrate flat/scanned Kuwaiti PDF coordinates by matching detected boxes/underlines to Kuwaiti field labels."""
    det = detect_flat_boxes(template_path, grid_dir=grid_dir, grid_step=grid_step)
    if not det.get("ok"):
        return det
    calibrated: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    for pinfo in det.get("pages_info", []):
        pno = pinfo["page"]
        for box in pinfo.get("boxes", []):
            lbl = box.get("nearby_label", "")
            matched_key = _match_kuwait_semantic_field(lbl)
            entry = {
                "page": pno,
                "x": box["x"],
                "y": box["y"],
                "width": box["width"],
                "height": box["height"],
                "kind": box.get("kind", "box"),
                "nearby_label": lbl,
                "align": "right",
                "size": 10.5,
            }
            if matched_key:
                entry["field"] = matched_key
                calibrated.append(entry)
            else:
                unmatched.append(entry)
    return {
        "ok": True,
        "template": os.path.basename(template_path),
        "pages": det["pages"],
        "calibrated_count": len(calibrated),
        "unmatched_count": len(unmatched),
        "calibrated_overlays": calibrated,
        "unmatched_regions": unmatched,
        "grid_images": det.get("grid_images", []),
    }


def generate_field_map(template_path: str) -> Dict[str, Any]:
    """Inspect any PDF (AcroForm/Flat) or DOCX government template and auto-generate a structured field map & fill skeleton."""
    ins = inspect_form(template_path)
    if not ins.get("ok"):
        return ins
    fmt = ins.get("format", "")
    mapped_fields: List[Dict[str, Any]] = []
    skeleton: Dict[str, Any] = {}

    if fmt == "pdf":
        raw_fields = ins.get("fields", [])
        if raw_fields:
            for f in raw_fields:
                fname = f.get("name", "")
                sem = _match_kuwait_semantic_field(fname)
                mapped_fields.append({
                    "template_field": fname,
                    "type": f.get("type", "/Tx"),
                    "semantic_key": sem,
                    "options_count": len(f.get("options", []) or []),
                })
                skeleton[fname] = f"<{sem}>" if sem else ""
            mode = "pdf_acroform"
        else:
            cal = calibrate_flat_template(template_path)
            for item in cal.get("calibrated_overlays", []):
                mapped_fields.append({
                    "template_field": item["nearby_label"] or f"p{item['page']}_{item['x']}_{item['y']}",
                    "type": item["kind"],
                    "semantic_key": item["field"],
                    "coords": [item["x"], item["y"], item["width"], item["height"]],
                })
            skeleton = {"overlays": cal.get("calibrated_overlays", [])}
            mode = "pdf_flat"
    elif fmt == "docx":
        mode = "docx"
        tokens_seen: set = set()
        for p in ins.get("paragraphs", []):
            txt = p.get("text", "")
            sem = _match_kuwait_semantic_field(txt)
            if sem and txt not in tokens_seen:
                tokens_seen.add(txt)
                mapped_fields.append({"location": f"paragraph[{p.get('index')}]", "sample_text": txt[:80], "semantic_key": sem})
        for tbl in ins.get("tables", []):
            ti = tbl.get("table_index", tbl.get("index", 0))
            raw_rows = tbl.get("sample_rows") if isinstance(tbl.get("sample_rows"), list) else (tbl.get("rows") if isinstance(tbl.get("rows"), list) else [])
            for ri, row in enumerate(raw_rows):
                if not isinstance(row, (list, tuple)):
                    continue
                for ci, cell_txt in enumerate(row):
                    sem = _match_kuwait_semantic_field(str(cell_txt))
                    if sem:
                        mapped_fields.append({"location": f"table[{ti}][{ri}][{ci}]", "sample_text": str(cell_txt)[:80], "semantic_key": sem})
        skeleton = {"global_replacements": [{"old": m["sample_text"], "new": f"<{m['semantic_key']}>"} for m in mapped_fields[:25]]}
    else:
        return {"ok": False, "error": f"صيغة غير مدعومة لتوليد خريطة الحقول: {fmt}"}

    md_lines = [
        f"### خريطة حقول تلقائية — `{os.path.basename(template_path)}` ({mode})",
        "",
        "| الحقل / الموضع | النوع / النص | المفتاح الدلالي الكويتي |",
        "|---|---|---|",
    ]
    for m in mapped_fields[:50]:
        col1 = m.get("template_field") or m.get("location", "")
        col2 = m.get("type") or m.get("sample_text", "")
        col3 = m.get("semantic_key") or "—"
        md_lines.append(f"| `{col1}` | {col2} | `{col3}` |")

    return {
        "ok": True,
        "template": os.path.basename(template_path),
        "mode": mode,
        "mapped_count": len(mapped_fields),
        "mapped_fields": mapped_fields,
        "fill_skeleton": skeleton,
        "markdown": "\n".join(md_lines),
    }


def extract_filled(form_path: str) -> Dict[str, Any]:
    """Extract filled field values from a PDF (AcroForm) or DOCX form (body, tables, headers, footers, textboxes)."""
    ext = Path(form_path).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(form_path, strict=False)
        raw_fields = reader.get_fields() or {}
        filled = {}
        for k, v in raw_fields.items():
            val = v.get("/V")
            if val is not None:
                s = str(val).strip()
                if s and s not in ("/Off", "---", "None"):
                    filled[k] = s
        return {
            "ok": True,
            "format": "pdf",
            "pages": len(reader.pages),
            "total_fields": len(raw_fields),
            "filled_count": len(filled),
            "filled_fields": filled,
        }
    if ext == ".docx":
        raw_paras, raw_tables, raw_headers, raw_footers, raw_txbx = _fast_read_docx_xml(form_path)
        non_empty_paras = [txt.strip() for txt, _ in raw_paras if txt and txt.strip()]
        table_rows = []
        for ti, rows in enumerate(raw_tables):
            rows_data = [r for r in rows if any(r)]
            table_rows.append({"table_index": ti, "rows": rows_data})
        return {
            "ok": True,
            "format": "docx",
            "paragraphs_count": len(non_empty_paras),
            "paragraphs": non_empty_paras[:80],
            "tables_count": len(raw_tables),
            "tables": table_rows,
            "headers": raw_headers,
            "footers": raw_footers,
            "textboxes": raw_txbx,
        }
    if ext == ".xlsx":
        _guard_root = str(Path(__file__).resolve().parents[1])
        if _guard_root not in sys.path:
            sys.path.insert(0, _guard_root)
        from portable_guard import archive_layout as _archive_layout
        _archive_layout(form_path)
        import openpyxl
        wb = openpyxl.load_workbook(form_path, data_only=False)
        sheets_data: Dict[str, Dict[str, str]] = {}
        total_cells = 0
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                cell_map: Dict[str, str] = {}
                for row in ws.iter_rows():
                    for cell in row:
                        if cell.value is not None and str(cell.value).strip() != "":
                            cell_map[cell.coordinate] = str(cell.value).strip()
                            total_cells += 1
                sheets_data[name] = cell_map
        finally:
            wb.close()
        return {
            "ok": True,
            "format": "xlsx",
            "sheets_count": len(sheets_data),
            "filled_count": total_cells,
            "sheets": sheets_data,
        }
    return {"ok": False, "error": f"صيغة غير مدعومة للاستخراج: {ext}"}


_XLSX_FORMULA_PREFIXES = ("=", "+", "-", "\u2212", "\u2795", "\u2796", "@", "|", "\t", "\r")
_XLSX_LINE_TRIGGERS = ("=", "+", "-", "\u2212", "\u2795", "\u2796", "@", "|")
_XLSX_LINE_BREAKS = ("\n", "\r", "\u2028", "\u2029", "\x85")


def _strip_leading_invisible_ws(text: str) -> str:
    i, n = 0, len(text)
    while i < n and (text[i].isspace() or unicodedata.category(text[i]) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs")):
        i += 1
    return text[i:]


def _is_xlsx_formula_lead(ch: str, triggers: Tuple[str, ...]) -> bool:
    return ch in triggers or unicodedata.normalize("NFKC", ch) in triggers


def _sanitize_xlsx_value(val: Any, allow_formula: bool = False) -> Any:
    """Hardened L0 Excel formula injection guard (parity with data-entry-master::safe_cell)."""
    if isinstance(val, str) and val and not allow_formula:
        stripped = _strip_leading_invisible_ws(val)
        if val[0] in ("\t", "\r", "\n", "\u2028", "\u2029", "\x85") or (
            stripped and _is_xlsx_formula_lead(stripped[0], _XLSX_FORMULA_PREFIXES)
        ):
            return "'" + val
        if any(ch in val for ch in _XLSX_LINE_BREAKS):
            for line in re.split(r"[\r\n\u2028\u2029\x85]+", val)[1:]:
                line_stripped = _strip_leading_invisible_ws(line)
                if line_stripped and _is_xlsx_formula_lead(line_stripped[0], _XLSX_LINE_TRIGGERS):
                    return "'" + val
    return val


def _resolve_merged_anchor(ws: Any, coord: str) -> str:
    """If coord lies inside a merged cell range, return the top-left anchor coordinate."""
    from openpyxl.utils import coordinate_to_tuple, get_column_letter
    row_i, col_i = coordinate_to_tuple(coord)
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row_i <= rng.max_row and rng.min_col <= col_i <= rng.max_col:
            return f"{get_column_letter(rng.min_col)}{rng.min_row}"
    return coord


def fill_xlsx_template(
    template_path: str,
    output_path: str,
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    """Fill an existing standard .xlsx Kuwaiti form in place (merged-cell safe, RTL & style preserving, L0 safe).
    Refuses .xlsm Qayd XBRL workbooks (must use qayd_xbrl_patcher.py)."""
    ext = os.path.splitext(template_path)[1].lower()
    if ext == ".xlsm":
        return {
            "ok": False,
            "error": "ملفات قيد XBRL (.xlsm) تُعبّأ حصراً عبر scripts/qayd_xbrl_patcher.py لحماية VBA وx14.",
        }
    if ext != ".xlsx":
        return {"ok": False, "error": f"صيغة غير مدعومة في fill_xlsx_template: {ext}"}

    if portable_guard.has_symlink_in_path(output_path) or portable_guard.has_symlink_in_path(template_path):
        return {"ok": False, "error": "مسار الإخراج أو أحد مجلداته رابط رمزي (symlink) مرفوض أمنياً."}
    if os.path.lexists(output_path) or os.path.realpath(template_path) == os.path.realpath(output_path):
        return {"ok": False, "error": "مسار الإخراج موجود مسبقاً؛ اختر اسماً جديداً."}
    _guard_root = str(Path(__file__).resolve().parents[1])
    if _guard_root not in sys.path:
        sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout as _archive_layout
    _archive_layout(template_path)

    import openpyxl

    wb = openpyxl.load_workbook(template_path)
    changes = 0
    merged_remapped: List[Dict[str, str]] = []
    warnings: List[str] = []

    try:
        cells_spec = spec.get("cells") or {}
        if isinstance(cells_spec, dict):
            items_iter = []
            for k, v in cells_spec.items():
                if "!" in str(k):
                    sh_name, coord = str(k).split("!", 1)
                else:
                    sh_name, coord = wb.sheetnames[0], str(k)
                if isinstance(v, dict) and "value" in v:
                    items_iter.append({"sheet": sh_name, "cell": coord, **v})
                else:
                    items_iter.append({"sheet": sh_name, "cell": coord, "value": v})
        elif isinstance(cells_spec, list):
            items_iter = cells_spec
        else:
            items_iter = []

        for item in items_iter:
            sh_name = str(item.get("sheet") or wb.sheetnames[0])
            if sh_name not in wb.sheetnames:
                warnings.append(f"ورقة غير موجودة: {sh_name}")
                continue
            ws = wb[sh_name]
            raw_coord = str(item.get("cell", "")).upper().strip()
            if not raw_coord:
                continue
            anchor_coord = _resolve_merged_anchor(ws, raw_coord)
            if anchor_coord != raw_coord:
                merged_remapped.append({"requested": f"{sh_name}!{raw_coord}", "anchor": f"{sh_name}!{anchor_coord}"})
            val = _sanitize_xlsx_value(item.get("value"), allow_formula=bool(item.get("allow_formula", False)))
            cell = ws[anchor_coord]
            cell.value = val
            if item.get("kwd_format"):
                cell.number_format = "#,##0.000"
            elif item.get("number_format"):
                cell.number_format = str(item["number_format"])
            changes += 1

        for tbl in spec.get("table_rows") or []:
            sh_name = str(tbl.get("sheet") or wb.sheetnames[0])
            if sh_name not in wb.sheetnames:
                warnings.append(f"ورقة جدول غير موجودة: {sh_name}")
                continue
            ws = wb[sh_name]
            start_row = int(tbl.get("start_row", 2))
            cols = [str(c).upper().strip() for c in (tbl.get("columns") or [])]
            rows_data = tbl.get("rows") or []
            kwd_cols = {str(c).upper().strip() for c in (tbl.get("kwd_columns") or [])}
            for r_offset, row_vals in enumerate(rows_data):
                r_num = start_row + r_offset
                for c_idx, col_letter in enumerate(cols):
                    if c_idx >= len(row_vals):
                        break
                    coord = _resolve_merged_anchor(ws, f"{col_letter}{r_num}")
                    cell = ws[coord]
                    cell.value = _sanitize_xlsx_value(row_vals[c_idx])
                    if col_letter in kwd_cols:
                        cell.number_format = "#,##0.000"
                    changes += 1

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        wb.save(output_path)
    finally:
        wb.close()

    return {
        "ok": True,
        "format": "xlsx",
        "output_path": output_path,
        "cells_updated": changes,
        "merged_remapped": merged_remapped,
        "warnings": warnings,
    }


def diff_filled_forms(old_path: str, new_path: str) -> Dict[str, Any]:
    """Compare two filled PDF, DOCX, or XLSX forms field-by-field and emit an Arabic change audit."""
    old_ex = extract_filled(old_path)
    new_ex = extract_filled(new_path)
    if not old_ex.get("ok"):
        return {"ok": False, "error": f"تعذر قراءة النموذج القديم: {old_ex.get('error')}"}
    if not new_ex.get("ok"):
        return {"ok": False, "error": f"تعذر قراءة النموذج الجديد: {new_ex.get('error')}"}

    def _flatten(ex: Dict[str, Any]) -> Dict[str, str]:
        fmt = ex.get("format")
        if fmt == "pdf":
            return {str(k): str(v).strip() for k, v in (ex.get("filled_fields") or {}).items()}
        if fmt == "xlsx":
            flat: Dict[str, str] = {}
            for sh, cmap in (ex.get("sheets") or {}).items():
                for coord, val in cmap.items():
                    flat[f"{sh}!{coord}"] = str(val).strip()
            return flat
        if fmt == "docx":
            flat = {}
            for idx, p in enumerate(ex.get("paragraphs") or [], 1):
                flat[f"P{idx}"] = str(p).strip()
            for t in ex.get("tables") or []:
                ti = t.get("table_index", 0)
                for ri, row in enumerate(t.get("rows") or [], 1):
                    for ci, cell_txt in enumerate(row, 1):
                        if str(cell_txt).strip():
                            flat[f"T{ti}R{ri}C{ci}"] = str(cell_txt).strip()
            return flat
        return {}

    old_map = _flatten(old_ex)
    new_map = _flatten(new_ex)
    all_keys = sorted(set(old_map.keys()) | set(new_map.keys()))

    added: Dict[str, str] = {}
    removed: Dict[str, str] = {}
    changed: List[Dict[str, str]] = []
    unchanged = 0

    for k in all_keys:
        ov = old_map.get(k)
        nv = new_map.get(k)
        if ov is None and nv is not None:
            added[k] = nv
        elif nv is None and ov is not None:
            removed[k] = ov
        elif ov != nv:
            changed.append({"field": k, "old": ov or "", "new": nv or ""})
        else:
            unchanged += 1

    summary_ar = (
        f"مقارنة النموذجين ({old_ex.get('format')} ← {new_ex.get('format')}): "
        f"متغيّر: {len(changed)} | مضاف: {len(added)} | محذوف: {len(removed)} | متطابق: {unchanged}"
    )
    return {
        "ok": True,
        "old_format": old_ex.get("format"),
        "new_format": new_ex.get("format"),
        "changed_count": len(changed),
        "added_count": len(added),
        "removed_count": len(removed),
        "unchanged_count": unchanged,
        "changed": changed,
        "added": added,
        "removed": removed,
        "summary_ar": summary_ar,
    }



def check_portal_readiness(pdf_path: str, portal: str = "sahel") -> Dict[str, Any]:
    """Validate a final PDF against Kuwaiti government portal upload constraints (size, encryption, flattening, pages)."""
    import pymupdf

    if not os.path.isfile(pdf_path):
        return {"ok": False, "error": f"الملف غير موجود: {pdf_path}"}
    ext = os.path.splitext(pdf_path)[1].lower()
    if ext != ".pdf":
        return {"ok": False, "error": f"بوابات الكويت تقبل PDF فقط (المُقدّم: {ext})."}

    preset = KUWAIT_PORTAL_PRESETS.get(portal, KUWAIT_PORTAL_PRESETS.get("sahel", {"max_mb": 1.0}))
    max_mb = float(preset.get("max_mb", 1.0))
    max_pages = int(preset.get("max_pages", 20))
    size_bytes = os.path.getsize(pdf_path)
    size_mb = round(size_bytes / (1024.0 * 1024.0), 3)

    issues: List[Dict[str, str]] = []
    if size_bytes == 0:
        issues.append({"severity": "critical", "code": "EMPTY_FILE", "message_ar": "الملف فارغ (0 بايت)."})
    if size_mb > max_mb:
        issues.append({
            "severity": "critical",
            "code": "EXCEEDS_MAX_MB",
            "message_ar": f"حجم الملف ({size_mb} MB) يتجاوز سقف بوابة {portal} ({max_mb} MB)؛ استخدم bundle-portal --grayscale.",
        })

    doc = pymupdf.open(pdf_path)
    try:
        is_encrypted = bool(doc.is_encrypted)
        pages = len(doc)
        if is_encrypted:
            issues.append({"severity": "critical", "code": "ENCRYPTED_PDF", "message_ar": "الملف مشفّر أو محمي بكلمة مرور؛ سترفضه البوابة الحكومية."})
        if pages == 0:
            issues.append({"severity": "critical", "code": "ZERO_PAGES", "message_ar": "الملف لا يحتوي على أي صفحات."})
        elif pages > max_pages:
            issues.append({"severity": "warning", "code": "TOO_MANY_PAGES", "message_ar": f"عدد الصفحات ({pages}) يتجاوز المعتاد ({max_pages})."})

        unflattened_widgets = 0
        for pg in doc:
            try:
                unflattened_widgets += sum(1 for _ in (pg.widgets() or []))
            except Exception:
                pass
        if unflattened_widgets > 0:
            issues.append({
                "severity": "warning",
                "code": "UNFLATTENED_FIELDS",
                "message_ar": f"يحتوي الملف على {unflattened_widgets} حقل تفاعلي غير مسطّح؛ يُنصح باستخدام --flatten-readonly لضمان ظهور النص العربي في عارض البوابة.",
            })
    finally:
        doc.close()

    critical_count = sum(1 for i in issues if i["severity"] == "critical")
    ready = critical_count == 0
    summary_ar = (
        f"فحص جاهزية بوابة {portal}: {'جاهز للرفع' if ready else 'غير جاهز'} | "
        f"الحجم: {size_mb}/{max_mb} MB | الصفحات: {pages} | حقول غير مسطّحة: {unflattened_widgets}"
    )
    return {
        "ok": True,
        "portal": portal,
        "ready": ready,
        "size_mb": size_mb,
        "max_mb": max_mb,
        "pages": pages,
        "is_encrypted": is_encrypted,
        "unflattened_widgets": unflattened_widgets,
        "critical_count": critical_count,
        "issues": issues,
        "summary_ar": summary_ar,
    }


def create_redacted_preview_pdf(input_pdf: str, output_pdf: str) -> Dict[str, Any]:
    """Generate a privacy-safe review preview PDF with Kuwaiti PII (Civil IDs, IBANs, 8-digit phones) redacted & watermarked."""
    import pymupdf

    if not os.path.isfile(input_pdf):
        return {"ok": False, "error": f"الملف غير موجود: {input_pdf}"}
    if os.path.splitext(input_pdf)[1].lower() != ".pdf":
        return {"ok": False, "error": "معاينة التمويه تدعم ملفات PDF فقط."}
    if portable_guard.has_symlink_in_path(output_pdf) or portable_guard.has_symlink_in_path(input_pdf):
        return {"ok": False, "error": "مسار الإخراج أو أحد مجلداته رابط رمزي (symlink) مرفوض أمنياً."}
    if os.path.lexists(output_pdf) or os.path.realpath(input_pdf) == os.path.realpath(output_pdf):
        return {"ok": False, "error": "مسار الإخراج موجود مسبقاً؛ اختر اسماً جديداً."}

    pii_re = re.compile(r"\b(?:KW\d{2}[A-Z]{4}[A-Z0-9]{22}|[23]\d{11}|[5692]\d{7})\b", re.IGNORECASE)
    doc = pymupdf.open(input_pdf)
    redacted_spans = 0
    try:
        for pg in doc:
            # Flatten widget values onto page text first by searching both page text and widget values
            txt = pg.get_text("text") or ""
            hits = set(pii_re.findall(txt))
            for h in hits:
                for rect in pg.search_for(h):
                    pg.add_redact_annot(rect, text="****", fill=(0.92, 0.92, 0.92), text_color=(0.25, 0.25, 0.25))
                    redacted_spans += 1
            for w in (pg.widgets() or []):
                val = str(w.field_value or "")
                if pii_re.search(val):
                    pg.add_redact_annot(w.rect, text="****", fill=(0.92, 0.92, 0.92), text_color=(0.25, 0.25, 0.25))
                    redacted_spans += 1
            if redacted_spans > 0:
                pg.apply_redactions()
            # Subtle review banner at top of page
            banner_rect = pymupdf.Rect(16, 8, pg.rect.width - 16, 26)
            pg.draw_rect(banner_rect, color=(0.8, 0.2, 0.2), fill=(1.0, 0.95, 0.95), width=0.6)
            pg.insert_text((24, 20), "PREVIEW ONLY - PII REDACTED", fontsize=9, color=(0.75, 0.15, 0.15))

        os.makedirs(os.path.dirname(os.path.abspath(output_pdf)), exist_ok=True)
        doc.save(output_pdf, deflate=True, garbage=3)
    finally:
        doc.close()

    return {
        "ok": True,
        "output_pdf": output_pdf,
        "redacted_spans": redacted_spans,
        "bytes": os.path.getsize(output_pdf),
    }


def check_visual_overlap_and_rtl(overlays: List[Dict[str, Any]], overlap_threshold: float = 0.15) -> Dict[str, Any]:
    """Deterministically detect overlapping flat-PDF overlay boxes and Arabic RTL alignment/shaping issues before approval."""
    overlaps: List[Dict[str, Any]] = []
    rtl_warnings: List[Dict[str, Any]] = []

    ar_re = re.compile(r"[\u0600-\u06FF]")
    # Arabic Presentation Forms-B isolated/broken characters check (already-mangled text)
    pres_re = re.compile(r"[\uFE70-\uFEFF]")

    boxes_by_page: Dict[int, List[Tuple[int, float, float, float, float, str]]] = {}
    for idx, ov in enumerate(overlays or []):
        pno = int(ov.get("page", 0))
        x = float(ov.get("x", 0.0))
        y = float(ov.get("y", 0.0))
        w = float(ov.get("width", ov.get("max_width", 120.0)))
        sz = float(ov.get("size", 11.0))
        h = float(ov.get("height", max(sz * 1.35, 14.0)))
        txt = str(ov.get("text", "") or "")
        align = str(ov.get("align", "")).lower().strip()

        if ar_re.search(txt):
            if align == "left":
                rtl_warnings.append({
                    "index": idx,
                    "code": "ARABIC_ALIGN_LEFT",
                    "text": txt[:40],
                    "message_ar": f"الحقل رقم {idx} يحتوي نصاً عربياً لكنه مضبوط على محاذاة لليسار (left) بدلاً من اليمين (right).",
                })
        if pres_re.search(txt):
            rtl_warnings.append({
                "index": idx,
                "code": "PRE_SHAPED_ARABIC_INPUT",
                "text": txt[:40],
                "message_ar": f"الحقل رقم {idx} يحتوي محارف عرض عربية مُشكّلة مسبقاً قد تنعكس عند إعادة الربط.",
            })

        # Compute bounding box depending on alignment
        if align == "right":
            x0, x1 = x - w, x
        elif align == "center":
            x0, x1 = x - (w / 2.0), x + (w / 2.0)
        else:
            x0, x1 = x, x + w
        y0, y1 = y, y + h
        boxes_by_page.setdefault(pno, []).append((idx, x0, y0, x1, y1, txt[:30]))

    for pno, blist in boxes_by_page.items():
        n = len(blist)
        for i in range(n):
            idx1, ax0, ay0, ax1, ay1, t1 = blist[i]
            area1 = max(1.0, (ax1 - ax0) * (ay1 - ay0))
            for j in range(i + 1, n):
                idx2, bx0, by0, bx1, by1, t2 = blist[j]
                ix0, iy0 = max(ax0, bx0), max(ay0, by0)
                ix1, iy1 = min(ax1, bx1), min(ay1, by1)
                if ix1 > ix0 and iy1 > iy0:
                    inter = (ix1 - ix0) * (iy1 - iy0)
                    area2 = max(1.0, (bx1 - bx0) * (by1 - by0))
                    ratio = inter / min(area1, area2)
                    if ratio >= overlap_threshold:
                        overlaps.append({
                            "page": pno,
                            "indices": [idx1, idx2],
                            "texts": [t1, t2],
                            "overlap_ratio": round(ratio, 3),
                            "message_ar": f"تداخل بصري في الصفحة {pno + 1} بين الحقلين ({idx1} و {idx2}) بنسبة {int(ratio * 100)}%.",
                        })

    clean = len(overlaps) == 0 and len(rtl_warnings) == 0
    summary_ar = (
        f"فحص التداخل والاتجاه البصري: {'سليم' if clean else 'يحتاج مراجعة'} | "
        f"تداخلات: {len(overlaps)} | تنبيهات RTL: {len(rtl_warnings)}"
    )
    return {
        "ok": True,
        "clean": clean,
        "overlap_count": len(overlaps),
        "rtl_warning_count": len(rtl_warnings),
        "overlaps": overlaps,
        "rtl_warnings": rtl_warnings,
        "summary_ar": summary_ar,
    }


def verify_docx_legal_immutability(template_docx: str, filled_docx: str) -> Dict[str, Any]:
    """Compare original DOCX template vs filled DOCX to verify fixed legal clauses & structure remained intact."""
    t_ex = extract_filled(template_docx)
    f_ex = extract_filled(filled_docx)
    if not t_ex.get("ok") or t_ex.get("format") != "docx":
        return {"ok": False, "error": f"قالب Word غير صالح: {t_ex.get('error', '')}"}
    if not f_ex.get("ok") or f_ex.get("format") != "docx":
        return {"ok": False, "error": f"ملف Word المعبّأ غير صالح: {f_ex.get('error', '')}"}

    t_paras = t_ex.get("paragraphs") or []
    f_paras = f_ex.get("paragraphs") or []
    t_tables = t_ex.get("tables") or []
    f_tables = f_ex.get("tables") or []

    structure_preserved = (len(t_paras) == len(f_paras)) and (len(t_tables) == len(f_tables))
    changed_paragraphs: List[Dict[str, Any]] = []
    for idx in range(min(len(t_paras), len(f_paras))):
        if t_paras[idx] != f_paras[idx]:
            changed_paragraphs.append({"paragraph": idx + 1, "before": t_paras[idx][:120], "after": f_paras[idx][:120]})

    changed_cells: List[Dict[str, Any]] = []
    for ti in range(min(len(t_tables), len(f_tables))):
        tr = t_tables[ti].get("rows") or []
        fr = f_tables[ti].get("rows") or []
        for ri in range(min(len(tr), len(fr))):
            for ci in range(min(len(tr[ri]), len(fr[ri]))):
                if tr[ri][ci] != fr[ri][ci]:
                    changed_cells.append({
                        "table": ti + 1, "row": ri + 1, "col": ci + 1,
                        "before": str(tr[ri][ci])[:80], "after": str(fr[ri][ci])[:80],
                    })

    summary_ar = (
        f"تدقيق ثبات بنود Word: {'البنية سليمة' if structure_preserved else 'تغيّر عدد الفقرات/الجداول'} | "
        f"فقرات معدّلة: {len(changed_paragraphs)} | خلايا جداول معدّلة: {len(changed_cells)}"
    )
    return {
        "ok": True,
        "structure_preserved": structure_preserved,
        "template_paragraphs": len(t_paras),
        "filled_paragraphs": len(f_paras),
        "changed_paragraphs_count": len(changed_paragraphs),
        "changed_cells_count": len(changed_cells),
        "changed_paragraphs": changed_paragraphs[:25],
        "changed_cells": changed_cells[:25],
        "summary_ar": summary_ar,
    }


def verify_filled_against_source(
    filled_path: str,
    expected_values: Dict[str, Any],
) -> Dict[str, Any]:
    """Deterministically verify that all critical expected values actually appear in the final filled PDF, DOCX, or XLSX."""
    if not os.path.isfile(filled_path):
        return {"ok": False, "error": f"الملف النهائي غير موجود: {filled_path}"}

    ex = extract_filled(filled_path)
    if not ex.get("ok"):
        return {"ok": False, "error": f"تعذر قراءة الملف النهائي: {ex.get('error', '')}"}

    # Build unified searchable text corpus from all extracted values + raw PDF text if PDF
    parts: List[str] = []
    fmt = ex.get("format")
    if fmt == "pdf":
        parts.extend(str(v) for v in (ex.get("filled_fields") or {}).values())
        try:
            import pymupdf
            doc = pymupdf.open(filled_path)
            try:
                for pg in doc:
                    parts.append(pg.get_text("text") or "")
            finally:
                doc.close()
        except Exception:
            pass
    elif fmt == "docx":
        parts.extend(str(p) for p in (ex.get("paragraphs") or []))
        for t in ex.get("tables") or []:
            for row in t.get("rows") or []:
                parts.extend(str(c) for c in row)
        parts.extend(str(h) for h in (ex.get("headers") or []))
        parts.extend(str(f) for f in (ex.get("footers") or []))
        parts.extend(str(tb) for tb in (ex.get("textboxes") or []))
    elif fmt == "xlsx":
        for cmap in (ex.get("sheets") or {}).values():
            parts.extend(str(v) for v in cmap.values())

    def _norm(s: str) -> str:
        t = str(s or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
        return re.sub(r"\s+", " ", t).strip().lower()

    corpus = _norm(" \n ".join(parts))
    matched: List[str] = []
    missing: List[Dict[str, str]] = []

    for k, v in (expected_values or {}).items():
        if v is None or str(v).strip() == "":
            continue
        nv = _norm(str(v))
        if not nv:
            continue
        # Also allow numeric match without trailing .000 for KWD amounts
        alt_nv = re.sub(r"\.000$", "", nv)
        if nv in corpus or (alt_nv and alt_nv in corpus):
            matched.append(str(k))
        else:
            missing.append({"key": str(k), "expected": str(v)})

    total = len(matched) + len(missing)
    ratio = round(len(matched) / float(total), 3) if total > 0 else 1.0
    all_matched = len(missing) == 0
    summary_ar = (
        f"تدقيق مطابقة الملف النهائي ({fmt}): {'مطابق 100%' if all_matched else 'توجد قيم مفقودة'} | "
        f"متطابق: {len(matched)}/{total} ({int(ratio * 100)}%)"
    )
    return {
        "ok": True,
        "format": fmt,
        "all_matched": all_matched,
        "matched_count": len(matched),
        "missing_count": len(missing),
        "match_ratio": ratio,
        "matched": matched,
        "missing": missing,
        "summary_ar": summary_ar,
    }


def audit_field_maps(field_maps_path: Optional[str] = None) -> Dict[str, Any]:
    """Audit references/field-maps.md against all 21 local templates to detect undocumented templates or stale PDF field names."""
    skill_root = Path(__file__).resolve().parent.parent
    fm_path = Path(field_maps_path) if field_maps_path else (skill_root / "references" / "field-maps.md")
    if not fm_path.is_file():
        return {"ok": False, "error": f"ملف خرائط الحقول غير موجود: {fm_path}"}

    md_text = fm_path.read_text(encoding="utf-8")
    refs_dir = skill_root / "references"
    local_templates: List[Path] = sorted(
        list(refs_dir.glob("*.pdf")) + list(refs_dir.glob("*.docx"))
        + list((refs_dir / "vault_templates").glob("*.pdf"))
        + list((refs_dir / "vault_templates").glob("*.docx"))
    )

    undocumented: List[str] = []
    documented_count = 0
    for tp in local_templates:
        if tp.name in md_text:
            documented_count += 1
        else:
            undocumented.append(tp.name)

    # Check AcroForm PDF sections for stale backticked field names
    pdf_mismatches: List[Dict[str, Any]] = []
    pdf_sections = re.split(r"(?=^### )", md_text, flags=re.MULTILINE)
    for sec in pdf_sections:
        m_pdf = re.search(r"`([A-Za-z0-9_./\-]+\.pdf)`", sec.splitlines()[0] if sec.splitlines() else "")
        if not m_pdf:
            continue
        rel_pdf = m_pdf.group(1)
        cand_path = refs_dir / rel_pdf
        if not cand_path.is_file():
            cand_path = refs_dir / "vault_templates" / Path(rel_pdf).name
        if not cand_path.is_file():
            continue
        ins = inspect_form(str(cand_path))
        if not ins.get("ok") or ins.get("is_flat_pdf"):
            continue
        actual_fields = {f.get("name", "") for f in (ins.get("fields") or [])}
        # Extract AcroForm field keys mentioned in backticks (Text..., Dropdown..., Group...)
        doc_fields = set(re.findall(r"`((?:Text|Dropdown|Group|Check ?Box)[A-Za-z0-9_ ]*)`", sec))
        stale = sorted(f for f in doc_fields if f not in actual_fields)
        if stale:
            pdf_mismatches.append({"template": cand_path.name, "stale_fields": stale})

    clean = len(undocumented) == 0 and len(pdf_mismatches) == 0
    summary_ar = (
        f"تدقيق خرائط الحقول: {'متطابقة 100%' if clean else 'توجد ملاحظات'} | "
        f"القوالب الموثّقة: {documented_count}/{len(local_templates)} | اختلافات PDF: {len(pdf_mismatches)}"
    )
    return {
        "ok": True,
        "clean": clean,
        "local_templates_total": len(local_templates),
        "templates_documented": documented_count,
        "undocumented_templates": undocumented,
        "pdf_field_mismatches": pdf_mismatches,
        "summary_ar": summary_ar,
    }

def render_before_after_proof(
    template_pdf: str,
    filled_pdf: str,
    output_path: str,
    page_index: int = 0,
    dpi: int = 150,
) -> Dict[str, Any]:
    """Render a side-by-side visual Before/After proof (PNG or PDF) comparing blank template vs filled PDF,
    highlighting changed/filled regions with crisp bounding boxes for fast visual QA before printing/submission."""
    if not os.path.exists(template_pdf):
        return {"ok": False, "error": f"Blank template PDF not found: {template_pdf}"}
    if not os.path.exists(filled_pdf):
        return {"ok": False, "error": f"Filled PDF not found: {filled_pdf}"}
    refusal = _refuse_existing_or_symlink(output_path)
    if refusal:
        return refusal
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        from PIL import Image, ImageChops, ImageDraw
    except Exception as exc:
        return {"ok": False, "error": f"Required imaging libraries unavailable: {exc}"}

    with fitz.open(template_pdf) as d_before, fitz.open(filled_pdf) as d_after:
        if page_index < 0 or page_index >= len(d_before) or page_index >= len(d_after):
            return {"ok": False, "error": f"Invalid page_index {page_index} for PDFs"}
        pix_b = d_before[page_index].get_pixmap(dpi=dpi, alpha=False)
        pix_a = d_after[page_index].get_pixmap(dpi=dpi, alpha=False)
        img_b = Image.frombytes("RGB", [pix_b.width, pix_b.height], pix_b.samples)
        img_a = Image.frombytes("RGB", [pix_a.width, pix_a.height], pix_a.samples)

    if img_b.size != img_a.size:
        img_a = img_a.resize(img_b.size, Image.Resampling.LANCZOS)

    w, h = img_b.size
    diff = ImageChops.difference(img_b, img_a).convert("L")
    # Threshold diff pixels (>18 intensity difference) and cluster into coarse grid cells
    bin_diff = diff.point(lambda px: 255 if px > 18 else 0)
    hist = bin_diff.histogram()
    changed_pixels = hist[255] if len(hist) > 255 else 0
    changed_ratio = round(changed_pixels / max(1, w * h), 6)

    cell = max(16, int(dpi * 0.2))
    active_cells: List[Tuple[int, int]] = []
    cols = (w + cell - 1) // cell
    rows = (h + cell - 1) // cell
    for r in range(rows):
        y0 = r * cell
        y1 = min(h, y0 + cell)
        for c in range(cols):
            x0 = c * cell
            x1 = min(w, x0 + cell)
            crop = bin_diff.crop((x0, y0, x1, y1))
            if crop.getbbox() is not None:
                active_cells.append((c, r))

    # Merge adjacent active cells into connected bounding boxes (BFS)
    cell_set = set(active_cells)
    visited = set()
    regions: List[Tuple[int, int, int, int]] = []
    for start in active_cells:
        if start in visited:
            continue
        queue = [start]
        visited.add(start)
        min_c = max_c = start[0]
        min_r = max_r = start[1]
        while queue:
            cc, rr = queue.pop(0)
            min_c, max_c = min(min_c, cc), max(max_c, cc)
            min_r, max_r = min(min_r, rr), max(max_r, rr)
            for dc in (-1, 0, 1):
                for dr in (-1, 0, 1):
                    nb = (cc + dc, rr + dr)
                    if nb in cell_set and nb not in visited:
                        visited.add(nb)
                        queue.append(nb)
        pad = 4
        regions.append((
            max(0, min_c * cell - pad),
            max(0, min_r * cell - pad),
            min(w - 1, (max_c + 1) * cell + pad),
            min(h - 1, (max_r + 1) * cell + pad),
        ))

    # Highlight changed regions on After image
    after_annot = img_a.copy()
    draw_a = ImageDraw.Draw(after_annot)
    for (x0, y0, x1, y1) in regions:
        draw_a.rectangle([x0, y0, x1, y1], outline=(16, 128, 220), width=2)

    # Compose side-by-side proof canvas
    header_h = 42
    gap = 16
    margin = 16
    canvas_w = margin * 2 + w * 2 + gap
    canvas_h = margin * 2 + header_h + h
    canvas = Image.new("RGB", (canvas_w, canvas_h), (246, 248, 250))
    draw_c = ImageDraw.Draw(canvas)

    # Header banners
    draw_c.rectangle([margin, margin, margin + w, margin + header_h - 6], fill=(55, 65, 81))
    draw_c.rectangle([margin + w + gap, margin, margin + w * 2 + gap, margin + header_h - 6], fill=(15, 118, 110))
    draw_c.text((margin + 12, margin + 10), f"BEFORE (Blank Template) - Page {page_index + 1}", fill=(255, 255, 255))
    draw_c.text(
        (margin + w + gap + 12, margin + 10),
        f"AFTER (Filled Proof | {len(regions)} highlighted regions)",
        fill=(255, 255, 255),
    )

    canvas.paste(img_b, (margin, margin + header_h))
    canvas.paste(after_annot, (margin + w + gap, margin + header_h))
    draw_c.rectangle([margin, margin + header_h, margin + w, margin + header_h + h], outline=(203, 213, 225), width=2)
    draw_c.rectangle(
        [margin + w + gap, margin + header_h, margin + w * 2 + gap, margin + header_h + h],
        outline=(15, 118, 110),
        width=2,
    )

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    if output_path.lower().endswith(".pdf"):
        canvas.save(output_path, "PDF", resolution=float(dpi))
    else:
        canvas.save(output_path, "PNG")

    summary_ar = (
        f"ورقة المراجعة البصرية (قبل/بعد) — الصفحة {page_index + 1}: "
        f"تم رصد وتمييز {len(regions)} منطقة معبّأة (نسبة التغيير {changed_ratio * 100:.2f}%)"
    )
    return {
        "ok": True,
        "output": output_path,
        "page": page_index,
        "changed_regions": len(regions),
        "changed_pixel_ratio": changed_ratio,
        "dimensions": [canvas_w, canvas_h],
        "summary_ar": summary_ar,
    }


def _emit_json(obj: Any, compact: bool = False) -> None:
    if compact:
        print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="SmartForms v7.0 Unified Fill Engine")
    parser.add_argument("--compact", action="store_true", help="Emit minified single-line JSON")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pdf = sub.add_parser("fill-pdf", help="Fill AcroForm PDF")
    p_pdf.add_argument("--template", required=True)
    p_pdf.add_argument("--output", required=True)
    p_pdf.add_argument("--data", required=True, help="JSON file with 'fields' and optional 'radio_buttons'")
    p_pdf.add_argument("--page1-only-clear", action="store_true")

    p_flat = sub.add_parser("fill-flat-pdf", help="Overlay Arabic/LTR text onto flat/scanned PDF")
    p_flat.add_argument("--template", required=True)
    p_flat.add_argument("--output", required=True)
    p_flat.add_argument("--data", required=True, help="JSON file with 'overlays' list")
    p_flat.add_argument("--qa-dir", help="Optional directory to save rendered PNG QA pages")

    p_docx = sub.add_parser("fill-docx", help="BiDi-safe DOCX filler (body, tables, headers, footers, textboxes)")
    p_docx.add_argument("--template", required=True)
    p_docx.add_argument("--output", required=True)
    p_docx.add_argument("--data", required=True, help="JSON file with paragraph/table/header/footer/textbox/global replacements")

    p_ins = sub.add_parser("inspect-form", help="Inspect external PDF/DOCX template fields & structure")
    p_ins.add_argument("--template", required=True)
    p_ins.add_argument("--slim", action="store_true", help="Ultra-low-token schema output (~70% fewer tokens)")
    p_ins.add_argument("--limit", type=int, default=40, help="Max DOCX paragraphs in --slim mode")

    p_det = sub.add_parser("detect-flat-boxes", help="Detect vector boxes & nearby labels on flat PDFs + optional coordinate grid PNGs")
    p_det.add_argument("--template", required=True)
    p_det.add_argument("--grid-dir", default=None, help="Optional directory to save coordinate grid PNGs")
    p_det.add_argument("--grid-step", type=int, default=50, help="Grid line spacing in PDF points (default: 50)")

    p_cal = sub.add_parser("calibrate-flat", help="Auto-calibrate flat/scanned Kuwaiti PDF coordinates and map nearby labels to semantic fields")
    p_cal.add_argument("--template", required=True)
    p_cal.add_argument("--grid-dir", default=None, help="Optional directory to save coordinate grid PNGs")
    p_cal.add_argument("--grid-step", type=int, default=50)

    p_gfm = sub.add_parser("generate-field-map", help="Auto-generate structured field map & fill skeleton for any external PDF/DOCX government template")
    p_gfm.add_argument("--template", required=True)
    p_gfm.add_argument("--out-md", default=None, help="Optional path to save Markdown field map")
    p_gfm.add_argument("--out-json", default=None, help="Optional path to save JSON fill skeleton")

    p_ext = sub.add_parser("extract-filled", help="Extract filled field values and text from an existing PDF or DOCX form")
    p_ext.add_argument("--file", "--template", dest="form_file", required=True, help="Path to filled PDF or DOCX form")
    p_ext.add_argument("--slim", action="store_true", help="Ultra-low-token extracted values output")

    p_bun = sub.add_parser("bundle-portal", help="Bundle filled form + Civil ID (front/back) + attachments into a single <1MB portal-ready PDF")
    p_bun.add_argument("--form", required=True, help="Filled form PDF path")
    p_bun.add_argument("--output", required=True, help="Output bundled PDF path")
    p_bun.add_argument("--civil-id-front", default=None)
    p_bun.add_argument("--civil-id-back", default=None)
    p_bun.add_argument("--attach", nargs="*", default=[], help="Additional attachment images or PDFs")
    p_bun.add_argument("--max-mb", type=float, default=1.0)
    p_bun.add_argument("--portal", choices=sorted(KUWAIT_PORTAL_PRESETS.keys()), default=None, help="Kuwait government portal preset (sahel, ashal, moi, moci, pifss, municipality)")
    p_bun.add_argument("--grayscale", action="store_true", help="Convert scanned attachments to grayscale for smaller portal PDFs")
    p_bun.add_argument("--no-flatten", action="store_true")

    p_cpt = sub.add_parser("compat-pdf", help="Normalize PDF for universal viewer compatibility (PDF 1.4/1.7, embedded fonts, sRGB, Fast Web View)")
    p_cpt.add_argument("--input", required=True, help="Input PDF path")
    p_cpt.add_argument("--output", required=True, help="Output compatible PDF path")
    p_cpt.add_argument("--level", choices=["1.4", "1.7"], default="1.4")
    p_cpt.add_argument("--keep-forms", action="store_true", help="Keep interactive form fields instead of flattening")
    p_cpt.add_argument("--no-linearize", action="store_true", help="Skip Fast Web View linearization")
    p_cpt.add_argument("--dpi", type=int, default=300, help="Print-grade DPI if NeedAppearances flattening is required (default: 300)")

    p_flt = sub.add_parser("flatten-pdf", help="Flatten filled PDF to read-only rasterized PDF")
    p_flt.add_argument("--input", required=True, help="Input PDF path")
    p_flt.add_argument("--output", required=True, help="Output flattened PDF path")
    p_flt.add_argument("--dpi", type=int, default=200, help="Rasterization DPI (default: 200)")

    p_stm = sub.add_parser("stamp-pdf", help="Overlay transparent stamp/signature PNG onto PDF page")
    p_stm.add_argument("--input", required=True, help="Input PDF path")
    p_stm.add_argument("--output", required=True, help="Output stamped PDF path")
    p_stm.add_argument("--stamp", required=True, help="Path to stamp/signature image")
    p_stm.add_argument("--page", type=int, default=0, help="0-based page index (default: 0)")
    p_stm.add_argument("--x", type=float, default=380.0, help="X coordinate in PDF points")
    p_stm.add_argument("--y", type=float, default=680.0, help="Y coordinate in PDF points")
    p_stm.add_argument("--width", type=float, default=130.0, help="Stamp width in PDF points")
    p_stm.add_argument("--white-threshold", type=int, default=235, help="White background transparency threshold (0-255)")
    p_stm.add_argument("--placements-json", default=None, help="Optional JSON file with list of {page,x,y,width,stamp_image} placements")
    p_stm.add_argument("--all-pages", action="store_true", help="Apply stamp to all pages of the PDF")
    p_stm.add_argument("--no-soft-edge", action="store_true", help="Disable soft-edge alpha feathering")

    p_cst = sub.add_parser("clean-stamp", help="Remove white background from scanned signature/stamp into transparent PNG")
    p_cst.add_argument("--stamp", required=True, help="Input signature/stamp image")
    p_cst.add_argument("--output", required=True, help="Output transparent PNG path")
    p_cst.add_argument("--white-threshold", type=int, default=235)
    p_cst.add_argument("--no-soft-edge", action="store_true")

    p_sdx = sub.add_parser("stamp-docx", help="Insert cleaned transparent signature/stamp into DOCX at anchor text")
    p_sdx.add_argument("--input", required=True)
    p_sdx.add_argument("--output", required=True)
    p_sdx.add_argument("--stamp", required=True)
    p_sdx.add_argument("--anchor", default="التوقيع", help="Arabic/English text cue where stamp is inserted")
    p_sdx.add_argument("--width-cm", type=float, default=3.2)
    p_sdx.add_argument("--white-threshold", type=int, default=235)

    p_xls = sub.add_parser("fill-xlsx", help="Fill standard .xlsx Kuwaiti form in place (merged-cell & RTL safe)")
    p_xls.add_argument("--template", required=True)
    p_xls.add_argument("--output", required=True)
    p_xls.add_argument("--data", required=True, help="JSON file with cells and/or table_rows")

    p_dif = sub.add_parser("diff-forms", help="Compare two filled PDF, DOCX, or XLSX forms field-by-field")
    p_dif.add_argument("--old", required=True, help="Older filled form path")
    p_dif.add_argument("--new", required=True, help="Newer filled form path")

    p_pr = sub.add_parser("check-portal-ready", help="Validate final PDF against Kuwaiti government portal upload constraints")
    p_pr.add_argument("--file", required=True, help="Final PDF path to check")
    p_pr.add_argument("--portal", choices=sorted(KUWAIT_PORTAL_PRESETS.keys()), default="sahel")

    p_rp = sub.add_parser("redact-preview", help="Generate privacy-safe review PDF with Kuwaiti PII masked")
    p_rp.add_argument("--input", required=True, help="Filled PDF path")
    p_rp.add_argument("--output", required=True, help="Redacted preview PDF path")

    p_vqa = sub.add_parser("check-visual-qa", help="Detect overlapping overlay boxes and Arabic RTL issues before approval")
    p_vqa.add_argument("--data", required=True, help="JSON file containing overlays list")

    p_vdl = sub.add_parser("verify-docx-legal", help="Verify fixed legal boilerplate & structure in filled DOCX vs template")
    p_vdl.add_argument("--template", required=True)
    p_vdl.add_argument("--filled", required=True)

    p_vf = sub.add_parser("verify-filled", help="Verify all critical source values appear in final filled PDF/DOCX/XLSX")
    p_vf.add_argument("--file", required=True, help="Final filled form path")
    p_vf.add_argument("--expected-json", required=True, help="JSON file of expected critical key-value pairs")

    p_afm = sub.add_parser("audit-field-maps", help="Audit references/field-maps.md against all 21 local templates")
    p_afm.add_argument("--field-maps", default=None, help="Optional custom field-maps.md path")

    p_bap = sub.add_parser("before-after-proof", help="Render side-by-side Before/After visual QA proof (PNG/PDF) with filled regions highlighted")
    p_bap.add_argument("--template", required=True, help="Blank template PDF path")
    p_bap.add_argument("--filled", required=True, help="Filled PDF path")
    p_bap.add_argument("--output", required=True, help="Output PNG or PDF proof path")
    p_bap.add_argument("--page", type=int, default=0, help="0-based page index (default: 0)")
    p_bap.add_argument("--dpi", type=int, default=150, help="Render DPI (default: 150)")

    args = parser.parse_args()
    if args.cmd == "inspect-form":
        res = inspect_form(args.template)
        out_res = slim_inspect_result(res, limit=args.limit) if args.slim else res
        _emit_json(out_res, compact=args.compact or args.slim)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "detect-flat-boxes":
        res = detect_flat_boxes(args.template, grid_dir=args.grid_dir, grid_step=args.grid_step)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "calibrate-flat":
        res = calibrate_flat_template(args.template, grid_dir=args.grid_dir, grid_step=args.grid_step)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "generate-field-map":
        res = generate_field_map(args.template)
        if res.get("ok"):
            import safe_publish as _sp
            for _out_p, _payload_str in (
                (args.out_md, res["markdown"]),
                (args.out_json, json.dumps(res["fill_skeleton"], ensure_ascii=False, indent=2)),
            ):
                if _out_p:
                    _err = _refuse_existing_or_symlink(_out_p)
                    if _err:
                        _emit_json({"ok": False, "error": _err}, compact=args.compact)
                        sys.exit(2)
                    _sp.publish(Path(_out_p), lambda tmp, _s=_payload_str: tmp.write_text(_s, encoding="utf-8"))
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "extract-filled":
        res = extract_filled(args.form_file)
        if args.slim and res.get("ok"):
            if res.get("format") == "pdf":
                out_res = {"ok": True, "fmt": "pdf", "n": res["filled_count"], "v": res["filled_fields"]}
            else:
                out_res = {"ok": True, "fmt": "docx", "p": [x[:100] for x in res["paragraphs"][:40]], "t": res["tables"]}
        else:
            out_res = res
        _emit_json(out_res, compact=args.compact or args.slim)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "bundle-portal":
        res = bundle_portal_submission(
            args.form, args.output,
            attachments=args.attach,
            civil_id_front=args.civil_id_front,
            civil_id_back=args.civil_id_back,
            max_mb=args.max_mb,
            flatten_form=not args.no_flatten,
            portal=args.portal,
            grayscale=args.grayscale,
        )
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "compat-pdf":
        res = universalize_pdf(
            args.input, args.output,
            flatten_forms=not args.keep_forms,
            pdf_level=args.level,
            linearize=not args.no_linearize,
            dpi=args.dpi,
        )
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "flatten-pdf":
        res = flatten_pdf_readonly(args.input, args.output, dpi=args.dpi)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "stamp-pdf":
        placements_data = None
        if args.placements_json:
            with open(args.placements_json, "r", encoding="utf-8") as pf:
                placements_data = json.load(pf)
        res = stamp_pdf_transparent(
            args.input, args.output, args.stamp,
            page=args.page, x=args.x, y=args.y, width=args.width,
            white_threshold=args.white_threshold,
            placements=placements_data,
            all_pages=args.all_pages,
            soft_edge=not args.no_soft_edge,
        )
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "clean-stamp":
        res = prepare_transparent_stamp(
            args.stamp, output_png=args.output,
            white_threshold=args.white_threshold,
            soft_edge=not args.no_soft_edge,
        )
        res_out = {k: v for k, v in res.items() if k != "png_bytes"}
        _emit_json(res_out, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "stamp-docx":
        res = stamp_docx_image(
            args.input, args.output, args.stamp,
            anchor_text=args.anchor, width_cm=args.width_cm,
            white_threshold=args.white_threshold,
        )
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "diff-forms":
        res = diff_filled_forms(args.old, args.new)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "check-portal-ready":
        res = check_portal_readiness(args.file, portal=args.portal)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ready") else 2)

    if args.cmd == "redact-preview":
        res = create_redacted_preview_pdf(args.input, args.output)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    if args.cmd == "check-visual-qa":
        with open(args.data, "r", encoding="utf-8") as vf:
            vdata = json.load(vf)
        res = check_visual_overlap_and_rtl(vdata.get("overlays", vdata) if isinstance(vdata, dict) else vdata)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("clean") else 2)

    if args.cmd == "verify-docx-legal":
        res = verify_docx_legal_immutability(args.template, args.filled)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") and res.get("structure_preserved") else 2)

    if args.cmd == "verify-filled":
        with open(args.expected_json, "r", encoding="utf-8") as ef:
            exp = json.load(ef)
        res = verify_filled_against_source(args.file, exp)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("all_matched") else 2)

    if args.cmd == "audit-field-maps":
        res = audit_field_maps(args.field_maps)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("clean") else 2)

    if args.cmd == "before-after-proof":
        res = render_before_after_proof(args.template, args.filled, args.output, page_index=args.page, dpi=args.dpi)
        _emit_json(res, compact=args.compact)
        sys.exit(0 if res.get("ok") else 2)

    with open(args.data, "r", encoding="utf-8") as f:
        data = json.load(f)

    if args.cmd == "fill-pdf":
        res = fill_acroform_pdf(
            args.template, args.output,
            fields=data.get("fields", {}),
            radio_buttons=data.get("radio_buttons", {}),
            page1_only_clear=args.page1_only_clear,
        )
    elif args.cmd == "fill-flat-pdf":
        res = fill_flat_pdf(args.template, args.output, overlays=data.get("overlays", []), render_qa_dir=args.qa_dir, tables=data.get("tables"))
    elif args.cmd == "fill-xlsx":
        res = fill_xlsx_template(args.template, args.output, spec=data)
    else:
        res = fill_docx_bidi(args.template, args.output, spec=data)

    _emit_json(res, compact=args.compact)
    sys.exit(0 if res.get("ok") else 2)


if __name__ == "__main__":
    main()
