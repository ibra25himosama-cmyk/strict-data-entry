#!/usr/bin/env python3
"""
SmartForms v8.7 — Batch Form Processor & ZIP Packager
Processes multiple applicants/employees from JSON, CSV, or XLSX into individual
verified forms plus an Arabic audit report bundled into a single ZIP archive.
"""
import argparse
import csv
import json
import os
import re
import unicodedata
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fill_engine import fill_acroform_pdf, fill_docx_bidi, fill_flat_pdf
from validate_kuwait import clean_name, validate_record


MAX_BATCH_ROWS = 5000
MAX_BATCH_BYTES = 16 * 1024 * 1024
MAX_BATCH_COLUMNS = 256


def _check_workbook_grid(path, row_limit, col_limit):
    import re
    import zipfile
    import defusedxml.ElementTree as ET
    from openpyxl.utils.cell import column_index_from_string
    from pathlib import Path as _GuardPath
    import sys as _guard_sys
    _guard_root = str(_GuardPath(__file__).resolve().parents[1])
    if _guard_root not in _guard_sys.path: _guard_sys.path.insert(0, _guard_root)
    from portable_guard import archive_layout
    archive_layout(path, max_entries=2000, max_total=100*1024**2, max_member=100*1024**2)
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 2000 or sum(e.file_size for e in entries) > 100 * 1024 * 1024:
            raise ValueError("Workbook archive exceeds limits")
        for entry in entries:
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", entry.filename): continue
            with archive.open(entry) as stream:
                for _, element in ET.iterparse(stream, events=("end",)):
                    tag = element.tag.rsplit("}", 1)[-1]
                    if tag == "row" and int(element.get("r", "0")) > row_limit:
                        raise ValueError("Workbook row exceeds limit")
                    if tag == "c":
                        m = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,7})", element.get("r", ""))
                        if not m or int(m[2]) > row_limit or column_index_from_string(m[1]) > col_limit:
                            raise ValueError("Workbook cell exceeds limits or has invalid coordinate")
                    element.clear()


def _load_records(path: str) -> List[Dict[str, Any]]:
    from itertools import islice
    import unicodedata
    p = Path(path)
    if p.stat().st_size > MAX_BATCH_BYTES:
        raise ValueError("Batch input too large")
    ext = p.suffix.lower()
    def headers_checked(headers):
        normalized = [unicodedata.normalize("NFC", str(h)).strip().casefold() for h in (headers or [])]
        if not normalized or any(not h for h in normalized) or len(normalized) > MAX_BATCH_COLUMNS or len(set(normalized)) != len(normalized):
            raise ValueError("Invalid or duplicate batch headers")
    if ext == ".json":
        with p.open(encoding="utf-8") as f:
            def unique_pairs(pairs):
                result = {}
                seen = set()
                for k,v in pairs:
                    normalized = unicodedata.normalize("NFC", k).strip().casefold()
                    if not normalized or normalized in seen: raise ValueError("Empty or ambiguous JSON key")
                    seen.add(normalized)
                    result[k] = v
                return result
            def reject_constant(value): raise ValueError("Non-finite JSON value: " + value)
            def finite_float(value):
                import math
                number = float(value)
                if not math.isfinite(number): raise ValueError("Non-finite JSON number: " + value)
                return number
            data = json.load(f, object_pairs_hook=unique_pairs, parse_constant=reject_constant, parse_float=finite_float)
        rows = data if isinstance(data, list) else data.get("records") if isinstance(data, dict) else None
    elif ext == ".csv":
        with p.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            headers_checked(reader.fieldnames)
            rows = list(islice(reader, MAX_BATCH_ROWS + 1))
            if any(None in row or any(v is None for v in row.values()) for row in rows):
                raise ValueError("Ragged CSV row; expected one value per header")
    elif ext in (".xlsx", ".xlsm"):
        import openpyxl
        _check_workbook_grid(p, MAX_BATCH_ROWS + 1, MAX_BATCH_COLUMNS)
        wb = openpyxl.load_workbook(p, read_only=True, data_only=False, keep_links=False)
        try:
            ws = wb.active
            ws.reset_dimensions()  # XML preflight checks actual coordinates, not declared dimensions
            def values():
                for cells in ws.iter_rows():
                    if any(cell.data_type in ("f", "e") for cell in cells):
                        raise ValueError("Formula or error cell in batch input; provide verified literal values")
                    yield tuple(cell.value for cell in cells)
            iterator = values()
            first = next(iterator, None)
            if not first: return []
            headers = [str(h).strip() if h is not None else "" for i,h in enumerate(first)]
            headers_checked(headers)
            rows = []
            for r in islice(iterator, MAX_BATCH_ROWS + 1):
                if len(r) > len(headers) and any(v is not None for v in r[len(headers):]): raise ValueError("Data in column without header")
                rows.append({h: "" if i >= len(r) or r[i] is None else str(r[i]).strip() for i,h in enumerate(headers)})
        finally:
            wb.close()
    else:
        raise ValueError(f"صيغة ملف الدفعة غير مدعومة: {ext}")
    if not isinstance(rows, list) or len(rows) > MAX_BATCH_ROWS or any(not isinstance(r, dict) or len(r) > MAX_BATCH_COLUMNS or None in r for r in rows):
        raise ValueError("Invalid or oversized batch records")
    import math
    def check_numbers(obj, depth=0):
        if depth > 32: raise ValueError("Batch record nesting exceeds limit")
        if isinstance(obj, float) and not math.isfinite(obj): raise ValueError("Non-finite batch value")
        if isinstance(obj, dict):
            for val in obj.values(): check_numbers(val, depth+1)
        elif isinstance(obj, list):
            for val in obj: check_numbers(val, depth+1)
    for r in rows:
        check_numbers(r)
        for key in ('fields','validation','radio_buttons','docx_spec'):
            if key in r and r[key] is not None and not isinstance(r[key], dict):
                raise ValueError(f"Invalid structured batch field: {key}")
        if 'fields' in r:
            if not isinstance(r['fields'], dict) or any(r.get(key) is None for key in ('validation','radio_buttons') if key in r):
                raise ValueError("Invalid structured batch record")
        if r.get('overlays') is not None and (not isinstance(r['overlays'], list) or any(not isinstance(x,dict) for x in r['overlays'])):
            raise ValueError("Invalid overlay list")
    return [r for r in rows if any(v is not None and str(v).strip() for v in r.values())]


_BAD_FN_RE = re.compile(r'[\\/:*?"<>|]+')
_WS_FN_RE = re.compile(r"\s+")
_NON_DIGIT_RE = re.compile(r"\D+")


def _safe_filename(name: str, ext: str, used: set) -> str:
    import unicodedata
    base = unicodedata.normalize("NFC", clean_name(name) or "نموذج")
    base = _BAD_FN_RE.sub(" ", base).strip()
    base = _WS_FN_RE.sub(" ", base)
    base = "".join(c for c in base if unicodedata.category(c) not in ('Cc','Cf','Cs')).strip(" .")[:100].rstrip(" .") or "نموذج"
    # Reserve room for the collision suffix and extension; UTF-8 is often the limiting filesystem encoding.
    while len(base.encode('utf-8'))>220 or len(base.encode('utf-16-le'))>440:
        base=base[:-1]
    base=base.rstrip(' .') or 'نموذج' 
    if base.split(".")[0].rstrip(" ").upper() in {"CON","PRN","AUX","NUL","CONIN$","CONOUT$",*(f"COM{i}" for i in "123456789¹²³"),*(f"LPT{i}" for i in "123456789¹²³")}:
        base = "_" + base
    candidate = f"{base}{ext}"
    idx = 2
    while unicodedata.normalize("NFC",candidate).casefold() in used:
        candidate = f"{base} {idx}{ext}"
        idx += 1
    used.add(unicodedata.normalize("NFC",candidate).casefold())
    return candidate


def _render_batch_html(report_rows: List[Dict[str, Any]], total: int, succeeded: int, failed: int, duplicates_count: int, dry_run: bool) -> str:
    import html as _html
    rows_html = []
    for r in report_rows:
        st = str(r.get("status", ""))
        cls = "ok" if ("بنجاح" in st or "جاهز" in st) else "bad"
        rows_html.append(
            f"<tr><td>{_html.escape(str(r.get('row', '')))}</td><td><b>{_html.escape(str(r.get('name', '')))}</b></td>"
            f"<td><span class='b {cls}'>{_html.escape(st)}</span></td>"
            f"<td>{_html.escape(str(r.get('file', '') or '-'))}</td>"
            f"<td style='color:#991b1b'>{_html.escape(str(r.get('errors', '') or '-'))}</td>"
            f"<td style='color:#92400e'>{_html.escape(str(r.get('warnings', '') or '-'))}</td></tr>"
        )
    mode_lbl = "معاينة مسبقة (Dry-Run)" if dry_run else "تنفيذ فعلي"
    return (
        "<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'>"
        "<title>تقرير التعبئة الجماعية — SmartForms v22.0</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:24px;background:#f8fafc;color:#0f172a;}"
        ".kpi{display:flex;gap:12px;margin:14px 0;flex-wrap:wrap;}"
        ".c{background:#fff;padding:12px 18px;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,.08);}"
        "table{width:100%;border-collapse:collapse;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.08);}"
        "th,td{padding:9px 12px;border-bottom:1px solid #e2e8f0;text-align:right;font-size:13px;}"
        "th{background:#0f172a;color:#fff;} .b{padding:3px 10px;border-radius:999px;font-weight:700;font-size:12px;}"
        ".ok{background:#dcfce7;color:#166534;} .bad{background:#fee2e2;color:#991b1b;}</style></head><body>"
        f"<h2>تقرير التعبئة الجماعية — SmartForms v22.0 ({mode_lbl})</h2>"
        f"<div class='kpi'><div class='c'>الإجمالي: <b>{total}</b></div>"
        f"<div class='c'>ناجح/جاهز: <b style='color:#166534'>{succeeded}</b></div>"
        f"<div class='c'>مرفوض: <b style='color:#991b1b'>{failed}</b></div>"
        f"<div class='c'>تكرارات: <b style='color:#92400e'>{duplicates_count}</b></div></div>"
        "<table><thead><tr><th>#</th><th>الاسم</th><th>الحالة</th><th>الملف</th><th>الأخطاء</th><th>التنبيهات</th></tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody></table></body></html>"
    )


def generate_template_csv(out_csv: str, form_type: str = "jawazat") -> Dict[str, Any]:
    """Generate a UTF-8-BOM Excel-ready Arabic/English batch CSV template with exact expected columns."""
    presets = {
        "jawazat": ["Arabic name", "Full Name", "CID", "Passport No", "Exp date", "Tel", "Governorate", "CID-2"],
        "leave": ["Arabic name", "CID", "Job Title", "Leave Start", "Leave End", "Leave Days", "Tel"],
        "generic": ["Arabic name", "Full Name", "CID", "Passport No", "Exp date", "Tel"],
        "pam_ashal": [
            "الاسم الأول", "الاسم الثاني", "الاسم الثالث", "اسم العائلة",
            "الاسم الأول (الأجنبي)", "الاسم الثاني (الأجنبي)", "الاسم الثالث (الأجنبي)", "اسم العائلة (الأجنبي)",
            "الجنسية", "الجنس", "مكان الميلاد", "الرقم المدني (بلد العامل)",
            "الحالة الاجتماعية", "الديانة", "تاريخ الميلاد",
            "نوع الراتب", "الراتب دينار كويتي",
            "رقم جواز السفر", "مكان إصدار جواز السفر", "جنسية جواز السفر",
            "تاريخ إصدار جواز السفر", "تاريخ انتهاء جواز السفر",
            "المستوى التعليمي", "مكان التخرج", "التقدير",
        ],
        "pam_work_permit": [
            "الاسم العربي", "الاسم الإنجليزي", "الرقم المدني", "الرقم الموحد",
            "رقم الجواز", "تاريخ انتهاء الجواز", "الجنسية", "المهنة",
            "الراتب", "رقم الملف", "اسم الشركة", "الرقم المدني للكفيل",
            "إدارة العمل", "نوع الإجراء", "تاريخ بداية العقد", "الهاتف",
        ],
        "moci_license": [
            "اسم الشركة", "الكيان القانوني", "رقم السجل التجاري", "رقم الترخيص",
            "الرقم المركزي", "النشاط التجاري", "اسم المدير", "الرقم المدني",
            "الرقم الآلي", "المحافظة", "المنطقة", "القطعة", "الشارع", "المبنى", "الدور", "الوحدة", "الهاتف", "الإيميل",
        ],
        "municipality_permit": [
            "اسم الجهة", "رقم الترخيص", "النشاط", "نوع التصريح",
            "اسم المفوض", "الرقم المدني", "الرقم الآلي", "المحافظة",
            "المنطقة", "القطعة", "الشارع", "المبنى", "المساحة", "الهاتف",
        ],
        "pifss_insured": [
            "الاسم العربي", "الرقم المدني", "رقم التأمينات", "رقم المنشأة",
            "اسم الشركة", "تاريخ الالتحاق", "الراتب الأساسي", "العلاوة الاجتماعية",
            "الآيبان", "المهنة", "الهاتف",
        ],
    }
    cols = presets.get(form_type, presets["generic"])
    os.makedirs(os.path.dirname(os.path.abspath(out_csv)), exist_ok=True)
    from safe_publish import publish
    def write_template(staged):
        with staged.open("w", encoding="utf-8-sig", newline="") as cf:
            csv.writer(cf).writerow(cols)
    publish(out_csv, write_template)
    return {"ok": True, "form_type": form_type, "output_csv": out_csv, "columns": cols}



_AR_COL_ALIASES: Dict[str, str] = {
    "الاسم": "Arabic name",
    "الاسم العربي": "Arabic name",
    "الاسم بالكامل": "Arabic name",
    "اسم الموظف": "Arabic name",
    "اسم العامل": "Arabic name",
    "الاسم الانجليزي": "Full Name",
    "الاسم الإنجليزي": "Full Name",
    "المدني": "CID",
    "الرقم المدني": "CID",
    "رقم مدني": "CID",
    "الرقم المدني للكفيل": "CID-2",
    "مدني الكفيل": "CID-2",
    "الجواز": "Pass No",
    "رقم الجواز": "Pass No",
    "رقم جواز السفر": "Pass No",
    "انتهاء الجواز": "Exp date",
    "تاريخ انتهاء الجواز": "Exp date",
    "تاريخ الميلاد": "DOB",
    "الجنسية": "Nationality",
    "المهنة": "Occupation1",
    "الوظيفة": "Occupation1",
    "الراتب": "salary",
    "الهاتف": "Tel",
    "رقم الهاتف": "Tel",
    "النقال": "Tel",
    "المحافظة": "Dropdown2",
    "المنطقة": "Dropdown3",
    "القطعة": "Block",
    "الشارع": "Street",
    "المبنى": "Building",
    "الكفيل": "Comp Name",
    "الشركة": "Comp Name",
    "اسم الشركة": "Comp Name",
    "الرقم الموحد": "Ref",
    "رقم الملف": "file_number",
    "رقم السجل التجاري": "cr_no",
    "السجل التجاري": "cr_no",
    "رقم الترخيص": "license_no",
    "الرقم المركزي": "central_no",
    "رقم التأمينات": "pifss_number",
    "رقم المنشأة": "pifss_employer_no",
    "الرقم الآلي": "CID-building",
    "مادة الإقامة": "residency_article",
    "الآيبان": "iban",
    "إدارة العمل": "labor_dept",
    "النشاط التجاري": "business_activity",
    "الدور": "floor",
    "الوحدة": "unit",
    "الإيميل": "Email",
    "civil_id": "CID",
    "sponsor_civil_id": "CID-2",
    "full_name": "Arabic name",
    "full_name_ar": "Arabic name",
    "full_name_en": "Full Name",
    "passport_no": "Pass No",
    "passport_number": "Pass No",
    "passport_expiry": "Exp date",
    "nationality": "Nationality",
    "phone": "Tel",
    "email": "Email",
}


def _auto_map_arabic_columns(rec: Dict[str, Any], template_path: str) -> Dict[str, Any]:
    """Automatically map free Arabic Excel/CSV column headers to template field names."""
    is_license = "rukhsat_qiyada" in os.path.basename(template_path).lower()
    mapped: Dict[str, Any] = {}
    for k, v in rec.items():
        if v is None or str(v).strip() == "":
            continue
        ks = str(k).strip()
        if is_license and ks in ("المدني", "الرقم المدني", "CID", "civil_id"):
            mapped["الرقم المدني"] = v
        elif is_license and ks in ("الهاتف", "رقم الهاتف", "النقال", "Tel"):
            mapped["رقم الهاتف النقال"] = v
        elif is_license and ks in ("الجنسية", "المهنة"):
            mapped[ks] = v
        else:
            dst = _AR_COL_ALIASES.get(ks, ks)
            mapped[dst] = v
    return mapped




def _build_bundled_docx_spec(template_path: str, f_values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Auto-build BiDi docx_spec for any of the 17 bundled Word templates from flat CSV/Excel row dicts."""
    import smart_text_parser as stp

    norm_p = str(template_path).replace("\\", "/")
    tpl_key = None
    for bt in stp.BUNDLED_DOCX_TEMPLATES:
        if norm_p.endswith(bt) or os.path.basename(norm_p) == os.path.basename(bt):
            tpl_key = bt
            break
    if not tpl_key:
        return None

    ent: Dict[str, Any] = {}
    key_map = {
        "arabic_name": ("Arabic name", "arabic_name", "الاسم", "الاسم العربي", "اسم الموظف", "اسم العامل"),
        "english_name": ("Full Name", "english_name", "الاسم الإنجليزي", "الاسم الانجليزي"),
        "civil_id": ("CID", "civil_id", "الرقم المدني", "المدني"),
        "sponsor_civil_id": ("CID-2", "sponsor_civil_id", "الرقم المدني للكفيل", "مدني الكفيل"),
        "nationality": ("Nationality", "nationality", "الجنسية"),
        "occupation": ("Occupation1", "occupation", "المهنة", "الوظيفة", "Job Title"),
        "amount_kwd": ("salary", "amount_kwd", "الراتب", "قيمة الخصم"),
        "sponsor_name": ("Comp Name", "sponsor_name", "الشركة", "اسم الشركة", "الكفيل"),
        "authorized_signatory": ("authorized_signatory", "المفوض بالتوقيع", "المفوض"),
        "phone": ("Tel", "phone", "الهاتف", "النقال", "رقم الهاتف"),
        "email": ("Email", "email", "الإيميل", "الايميل"),
        "passport_number": ("Pass No", "Passport No", "passport_number", "رقم الجواز", "الجواز"),
        "uniform_number": ("Ref", "uniform_number", "الرقم الموحد"),
        "file_number": ("file_number", "رقم الملف"),
        "doc_date": ("doc_date", "التاريخ", "تاريخ الشهادة"),
        "leave_start": ("leave_start", "Leave Start", "تاريخ البداية", "من تاريخ"),
        "leave_end": ("leave_end", "Leave End", "تاريخ النهاية", "إلى تاريخ"),
        "labor_dept": ("labor_dept", "إدارة العمل", "ادارة العمل"),
        "business_activity": ("business_activity", "النشاط", "مجال العمل"),
    }
    for dst_k, aliases in key_map.items():
        for al in aliases:
            val = f_values.get(al)
            if val is not None and str(val).strip():
                ent[dst_k] = str(val).strip()
                break
    if not ent:
        return None
    mapped = stp._map_to_template_payload(tpl_key, ent, tpl_key)
    return mapped.get("docx_spec")


def _execute_fill_task(task: Tuple[Any, ...]) -> Dict[str, Any]:
    mode, template_path, out_file, f_values, r_buttons, docx_spec = task[:6]
    template_bytes = task[6] if len(task) > 6 else None
    overlays = task[7] if len(task) > 7 else None
    if mode == "pdf":
        return fill_acroform_pdf(template_path, out_file, fields=f_values, radio_buttons=r_buttons, template_bytes=template_bytes)
    if mode == "flat":
        return fill_flat_pdf(template_path, out_file, overlays=overlays or [])
    spec = docx_spec or _build_bundled_docx_spec(template_path, f_values) or {"global_replacements": [{"old": k, "new": str(v)} for k, v in f_values.items()]}
    return fill_docx_bidi(template_path, out_file, spec=spec)


def run_batch(
    template_path: str,
    records_path: str,
    output_zip: str,
    mode: str = "pdf",
    field_map: Dict[str, str] = None,
    static_fields: Dict[str, Any] = None,
    radio_buttons: Dict[str, str] = None,
    name_column: str = "Arabic name",
    dry_run: bool = False,
    html_report: str = None,
    workers: int = 1,
    include_reports: bool = False,
) -> Dict[str, Any]:
    from safe_publish import check_destination, publish
    if not dry_run: check_destination(output_zip)
    if html_report: check_destination(html_report)
    if not dry_run and html_report and Path(output_zip).absolute() == Path(html_report).absolute(): raise ValueError('Conflicting outputs')
    ext = Path(template_path).suffix.lower()
    if mode not in ('pdf','flat','docx') or ext != ('.docx' if mode == 'docx' else '.pdf'):
        raise ValueError("Batch mode and template extension mismatch")
    records = _load_records(records_path)
    field_map = field_map or {}
    static_fields = static_fields or {}
    radio_buttons = radio_buttons or {}

    tmp_ctx = None if dry_run else tempfile.TemporaryDirectory(prefix="smartforms_batch_")
    tmp_dir = None if tmp_ctx is None else tmp_ctx.name
    template_bytes = Path(template_path).read_bytes() if (not dry_run and mode == "pdf" and os.path.isfile(template_path)) else None
    used_names = set()
    seen_civil_ids: Dict[str, int] = {}
    seen_passports: Dict[str, int] = {}
    duplicates: List[Dict[str, Any]] = []
    report_rows_by_idx: Dict[int, Dict[str, Any]] = {}
    pending_tasks: List[Tuple[int, str, str, str, Tuple[Any, ...]]] = []
    succeeded = 0
    failed = 0
    max_workers = max(1, min(int(workers or 1), 8))
    html_content = None

    try:
        for i, rec in enumerate(records, start=1):
            # Support both direct dict records and structured {"validation": {...}, "fields": {...}, "filename": "..."}
            if "fields" in rec and isinstance(rec["fields"], dict):
                v_payload = rec.get("validation", {})
                f_values = {**static_fields, **rec["fields"]}
                r_buttons = {**radio_buttons, **rec.get("radio_buttons", {})}
                raw_name = rec.get("filename") or f_values.get(name_column) or f_values.get("Full Name") or f"سجل {i}"
            else:
                auto_rec = _auto_map_arabic_columns(rec, template_path) if not field_map else rec
                v_payload = {
                    "civil_id": auto_rec.get("civil_id") or auto_rec.get("CID") or auto_rec.get("الرقم المدني") or rec.get("المدني"),
                    "sponsor_civil_id": auto_rec.get("sponsor_civil_id") or auto_rec.get("CID-2"),
                    "passport_expiry": auto_rec.get("passport_expiry") or auto_rec.get("Exp date"),
                    "phone": auto_rec.get("phone") or auto_rec.get("Tel") or auto_rec.get("رقم الهاتف النقال"),
                }
                f_values = dict(static_fields)
                for src_k, dst_k in field_map.items():
                    if src_k in rec and rec[src_k] != "":
                        f_values[dst_k] = rec[src_k]
                if not field_map:
                    f_values.update({k: v for k, v in auto_rec.items() if v != ""})
                r_buttons = dict(radio_buttons)
                raw_name = rec.get(name_column) or f_values.get(name_column) or f_values.get("Arabic name") or f_values.get("Full Name") or f"سجل {i}"

            # Duplicate detection across batch (Civil ID / Passport No)
            cid_key = _NON_DIGIT_RE.sub("", str(v_payload.get("civil_id") or ""))
            pass_key = str(f_values.get("Passport No") or f_values.get("passport_number") or rec.get("passport_number") or "").strip().upper()
            dup_warns: List[str] = []
            if cid_key and len(cid_key) == 12:
                if cid_key in seen_civil_ids:
                    msg = f"تكرار الرقم المدني {cid_key} (ظهر سابقاً في الصف {seen_civil_ids[cid_key]})."
                    dup_warns.append(msg)
                    duplicates.append({"row": i, "first_row": seen_civil_ids[cid_key], "field": "civil_id", "value": cid_key})
                else:
                    seen_civil_ids[cid_key] = i
            if pass_key:
                if pass_key in seen_passports:
                    msg = f"تكرار رقم الجواز {pass_key} (ظهر سابقاً في الصف {seen_passports[pass_key]})."
                    dup_warns.append(msg)
                    duplicates.append({"row": i, "first_row": seen_passports[pass_key], "field": "passport_number", "value": pass_key})
                else:
                    seen_passports[pass_key] = i

            v_res = validate_record(v_payload)
            v_res["warnings"].extend(dup_warns)
            if not v_res["ok"]:
                failed += 1
                report_rows_by_idx[i] = {
                    "row": i,
                    "name": raw_name,
                    "status": "مرفوض (فشل التحقق)",
                    "file": "",
                    "errors": " | ".join(v_res["errors"]),
                    "warnings": " | ".join(v_res["warnings"]),
                }
                continue

            fname = _safe_filename(str(raw_name), ext, used_names)
            if dry_run:
                succeeded += 1
                report_rows_by_idx[i] = {
                    "row": i,
                    "name": raw_name,
                    "status": "جاهز للتعبئة (معاينة)",
                    "file": fname,
                    "errors": "",
                    "warnings": " | ".join(v_res["warnings"]),
                }
                continue
            out_file = os.path.join(tmp_dir, fname)
            rec_overlays = rec.get("overlays")
            if mode == "flat" and not rec_overlays and isinstance(static_fields.get("overlay_map"), list):
                rec_overlays = []
                for om in static_fields["overlay_map"]:
                    col_k = om.get("field", "")
                    txt_v = str(f_values.get(col_k, om.get("text", "")) or "").strip()
                    if txt_v:
                        ov = dict(om)
                        ov["text"] = txt_v
                        rec_overlays.append(ov)
            task_args = (mode, template_path, out_file, f_values, r_buttons, rec.get("docx_spec"), template_bytes, rec_overlays)
            pending_tasks.append((i, str(raw_name), fname, " | ".join(v_res["warnings"]), task_args))

        if pending_tasks:
            if max_workers > 1 and len(pending_tasks) > 1:
                try:
                    with ProcessPoolExecutor(max_workers=min(max_workers, len(pending_tasks))) as ex:
                        task_results = list(ex.map(_execute_fill_task, [t[4] for t in pending_tasks]))
                except (PermissionError, OSError):
                    with ThreadPoolExecutor(max_workers=min(max_workers, len(pending_tasks))) as ex:
                        task_results = list(ex.map(_execute_fill_task, [t[4] for t in pending_tasks]))
            else:
                task_results = [_execute_fill_task(t[4]) for t in pending_tasks]

            for (i, raw_name, fname, warn_str, _), f_res in zip(pending_tasks, task_results):
                candidate = Path(tmp_dir) / fname
                if f_res.get('ok'):
                    try:
                        if not candidate.is_file() or candidate.stat().st_size == 0 or f_res.get('overflow_fields'): raise ValueError('Invalid or overflowing output')
                        if mode in ('pdf','flat'):
                            import pymupdf
                            with pymupdf.open(candidate) as doc:
                                if len(doc) < 1: raise ValueError('Empty PDF')
                        elif mode == 'docx':
                            from docx import Document
                            Document(candidate)
                    except Exception as exc:
                        f_res = {'ok':False,'errors':[str(exc)]}
                if f_res.get("ok"):
                    succeeded += 1
                    report_rows_by_idx[i] = {
                        "row": i,
                        "name": raw_name,
                        "status": "تم بنجاح",
                        "file": fname,
                        "errors": "",
                        "warnings": warn_str,
                    }
                else:
                    failed += 1
                    report_rows_by_idx[i] = {
                        "row": i,
                        "name": raw_name,
                        "status": "فشل التوليد (تراجع آلي)",
                        "file": "",
                        "errors": " | ".join(f_res.get("errors", [f_res.get("error", "")])),
                        "warnings": warn_str,
                    }

        report_rows = [report_rows_by_idx[idx] for idx in sorted(report_rows_by_idx)]

        if not dry_run and tmp_dir:
            if include_reports:
                # Write Arabic CSV & HTML audit reports only when explicitly requested
                csv_path = os.path.join(tmp_dir, "تقرير التعبئة الجماعية.csv")
                def _safe_csv_cell(v: Any) -> Any:
                    return _safe_export_cell("" if v is None else str(v))

                safe_rows = [{k: _safe_csv_cell(v) for k, v in r.items()} for r in report_rows]
                with open(csv_path, "w", encoding="utf-8-sig", newline="") as cf:
                    writer = csv.DictWriter(cf, fieldnames=["row", "name", "status", "file", "errors", "warnings"])
                    writer.writeheader()
                    writer.writerows(safe_rows)

                html_content = _render_batch_html(report_rows, len(records), succeeded, failed, len(duplicates), dry_run)
                with open(os.path.join(tmp_dir, "تقرير التعبئة الجماعية.html"), "w", encoding="utf-8") as hf:
                    hf.write(html_content)

            os.makedirs(os.path.dirname(os.path.abspath(output_zip)), exist_ok=True)
            def build_zip(staged):
                accepted = {r['file'] for r in report_rows if r['status'] == 'تم بنجاح'}
                if include_reports: accepted.update({'تقرير التعبئة الجماعية.csv','تقرير التعبئة الجماعية.html'})
                with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for item in sorted(accepted):
                        zf.write(os.path.join(tmp_dir, item), arcname=item)
                with zipfile.ZipFile(staged) as zf:
                    if zf.testzip() is not None: raise ValueError('Invalid batch archive')
            if succeeded: publish(output_zip, build_zip)
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    if html_report:
        os.makedirs(os.path.dirname(os.path.abspath(html_report)), exist_ok=True)
        if html_content is None:
            html_content = _render_batch_html(report_rows, len(records), succeeded, failed, len(duplicates), dry_run)
        publish(html_report, lambda staged: staged.write_text(html_content, encoding="utf-8"))

    return {
        "ok": succeeded > 0,
        "html_report": html_report,
        "dry_run": dry_run,
        "output_zip": None if dry_run or not succeeded else output_zip,
        "total": len(records),
        "duplicates_count": len(duplicates),
        "duplicates": duplicates,
        "succeeded": succeeded,
        "failed": failed,
        "report": report_rows,
    }




_FORMULA_PREFIXES = ("=", "+", "-", "\u2212", "\u2795", "\u2796", "@", "|", "\t", "\r")
_LINE_FORMULA_TRIGGERS = ("=", "+", "-", "\u2212", "\u2795", "\u2796", "@", "|")
_UNICODE_LINE_BREAKS = ("\n", "\r", "\u2028", "\u2029", "\x85")


def _strip_leading_invisible_and_ws(text: str) -> str:
    i, n = 0, len(text)
    while i < n and (text[i].isspace() or unicodedata.category(text[i]) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs")):
        i += 1
    return text[i:]


def _is_formula_lead(ch: str, triggers: Tuple[str, ...]) -> bool:
    return ch in triggers or unicodedata.normalize("NFKC", ch) in triggers


def _safe_export_cell(val: Any) -> Any:
    """Hardened L0 Formula-Injection Guard for CSV/XLSX portal exports (parity with data-entry-master::safe_cell)."""
    if val is None:
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val
    s = str(val)
    if not s:
        return s
    stripped = _strip_leading_invisible_and_ws(s)
    if s[0] in ("\t", "\r", "\n", "\u2028", "\u2029", "\x85") or (stripped and _is_formula_lead(stripped[0], _FORMULA_PREFIXES)):
        return "'" + s
    if any(ch in s for ch in _UNICODE_LINE_BREAKS):
        for line in re.split(r"[\r\n\u2028\u2029\x85]+", s)[1:]:
            line_stripped = _strip_leading_invisible_and_ws(line)
            if line_stripped and _is_formula_lead(line_stripped[0], _LINE_FORMULA_TRIGGERS):
                return "'" + s
    return s


def _write_portal_table(output_path: str, headers: List[str], rows: List[List[Any]]) -> None:
    """Write portal-ready UTF-8-BOM CSV or RTL-styled XLSX via safe_publish."""
    from safe_publish import publish

    ext = Path(output_path).suffix.lower()
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    safe_rows = [[_safe_export_cell(c) for c in r] for r in rows]

    if ext == ".xlsx":
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill

        def _write_xlsx(staged: Path) -> None:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "البيانات"
            ws.views.sheetView[0].rightToLeft = True
            hdr_fill = PatternFill("solid", fgColor="0F172A")
            hdr_font = Font(bold=True, color="FFFFFF")
            ws.append(headers)
            for cell in ws[1]:
                cell.fill = hdr_fill
                cell.font = hdr_font
                cell.alignment = Alignment(horizontal="right", vertical="center")
            for r in safe_rows:
                ws.append(r)
            wb.save(staged)

        publish(output_path, _write_xlsx)
    else:
        def _write_csv(staged: Path) -> None:
            with staged.open("w", encoding="utf-8-sig", newline="") as cf:
                w = csv.writer(cf)
                w.writerow(headers)
                w.writerows(safe_rows)

        publish(output_path, _write_csv)


def export_ashal_batch(records_path: str, output_path: str) -> Dict[str, Any]:
    """Export validated employee records into an Ashal (PAM) portal-ready CSV or XLSX file with 4-slot names."""
    import smart_text_parser as stp
    import validate_kuwait as vk

    records = _load_records(records_path)
    headers = [
        "الاسم الأول", "الاسم الثاني", "الاسم الثالث", "اسم العائلة",
        "الاسم الأول (الأجنبي)", "الاسم الثاني (الأجنبي)", "الاسم الثالث (الأجنبي)", "اسم العائلة (الأجنبي)",
        "الرقم المدني", "الرقم الموحد", "الجنسية", "المهنة",
        "الراتب دينار كويتي", "رقم جواز السفر", "تاريخ انتهاء جواز السفر", "رقم الهاتف",
    ]
    out_rows: List[List[Any]] = []
    report: List[Dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for idx, rec in enumerate(records, start=1):
        m = _auto_map_arabic_columns(rec, "ashal")
        ar_name = str(m.get("Arabic name") or rec.get("الاسم العربي") or rec.get("الاسم") or "").strip()
        en_name = str(m.get("Full Name") or rec.get("الاسم الإنجليزي") or "").strip()
        cid = str(m.get("CID") or rec.get("الرقم المدني") or "").strip()
        uno = str(m.get("Ref") or rec.get("الرقم الموحد") or "").strip()
        pass_no = str(m.get("Pass No") or rec.get("رقم الجواز") or rec.get("رقم جواز السفر") or "").strip()
        pass_exp = str(m.get("Exp date") or rec.get("تاريخ انتهاء الجواز") or "").strip()
        nat = str(m.get("Nationality") or rec.get("الجنسية") or "").strip()
        occ = str(m.get("Occupation1") or rec.get("المهنة") or "").strip()
        sal_raw = m.get("salary") or rec.get("الراتب") or rec.get("الراتب دينار كويتي") or ""
        phone = str(m.get("Tel") or rec.get("الهاتف") or "").strip()

        v = validate_record({
            "civil_id": cid or None,
            "passport_number": pass_no or None,
            "passport_expiry": pass_exp or None,
            "phone": phone or None,
            "uniform_number": uno or None,
        })
        if not v["ok"]:
            failed += 1
            report.append({"row": idx, "name": ar_name or en_name or f"سجل {idx}", "status": "مرفوض", "errors": v["errors"], "warnings": v["warnings"]})
            continue

        ar4 = stp.split_name_4_slots(ar_name)
        en4 = stp.split_name_4_slots(en_name)
        sal_fmt = vk.format_kwd_amount(sal_raw)
        sal_str = sal_fmt["formatted"] if sal_fmt.get("valid") else str(sal_raw).strip()
        exp_norm = vk.normalize_kuwait_date(pass_exp)
        exp_str = exp_norm["dmy"] if exp_norm.get("valid") else pass_exp

        out_rows.append([
            ar4["first"], ar4["second"], ar4["third"], ar4["last"],
            en4["first"], en4["second"], en4["third"], en4["last"],
            cid, uno, nat, occ, sal_str, pass_no.upper(), exp_str, phone,
        ])
        succeeded += 1
        report.append({"row": idx, "name": ar_name or en_name, "status": "جاهز لبوابة أسهل", "errors": [], "warnings": v["warnings"]})

    if out_rows:
        _write_portal_table(output_path, headers, out_rows)
    return {
        "ok": succeeded > 0,
        "portal": "ashal",
        "output": output_path if out_rows else None,
        "total": len(records),
        "succeeded": succeeded,
        "failed": failed,
        "report": report,
    }


def export_pifss_batch(records_path: str, output_path: str) -> Dict[str, Any]:
    """Export validated insured employee records into a PIFSS (التأمينات الاجتماعية) portal-ready CSV or XLSX file."""
    import validate_kuwait as vk

    records = _load_records(records_path)
    headers = [
        "الاسم العربي", "الرقم المدني", "رقم التأمينات", "رقم المنشأة",
        "اسم الشركة", "تاريخ الالتحاق", "الراتب الأساسي (د.ك)", "العلاوة الاجتماعية (د.ك)",
        "إجمالي الأجر الخاضع (د.ك)", "الآيبان (IBAN)", "البنك", "الهاتف",
    ]
    out_rows: List[List[Any]] = []
    report: List[Dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for idx, rec in enumerate(records, start=1):
        m = _auto_map_arabic_columns(rec, "pifss")
        ar_name = str(m.get("Arabic name") or rec.get("الاسم العربي") or rec.get("الاسم") or "").strip()
        cid = str(m.get("CID") or rec.get("الرقم المدني") or "").strip()
        pifss_no = str(m.get("pifss_number") or rec.get("رقم التأمينات") or "").strip()
        emp_no = str(m.get("pifss_employer_no") or rec.get("رقم المنشأة") or "").strip()
        comp = str(m.get("Comp Name") or rec.get("اسم الشركة") or "").strip()
        join_dt = str(rec.get("تاريخ الالتحاق") or rec.get("join_date") or "").strip()
        basic_raw = rec.get("الراتب الأساسي") or m.get("salary") or rec.get("الراتب") or "0"
        allow_raw = rec.get("العلاوة الاجتماعية") or rec.get("allowance") or "0"
        iban_raw = str(m.get("iban") or rec.get("الآيبان") or "").strip()
        phone = str(m.get("Tel") or rec.get("الهاتف") or "").strip()

        v = validate_record({
            "civil_id": cid or None,
            "pifss_number": pifss_no or None,
            "iban": iban_raw or None,
            "phone": phone or None,
        })
        if not v["ok"]:
            failed += 1
            report.append({"row": idx, "name": ar_name or f"سجل {idx}", "status": "مرفوض", "errors": v["errors"], "warnings": v["warnings"]})
            continue

        b_fmt = vk.format_kwd_amount(basic_raw)
        a_fmt = vk.format_kwd_amount(allow_raw)
        b_val = b_fmt["amount"] if b_fmt.get("valid") else 0.0
        a_val = a_fmt["amount"] if a_fmt.get("valid") else 0.0
        tot_fmt = vk.format_kwd_amount(round(b_val + a_val, 3))
        jd_norm = vk.normalize_kuwait_date(join_dt)
        jd_str = jd_norm["dmy"] if jd_norm.get("valid") else join_dt
        bank_name = (v.get("normalized", {}).get("iban") or {}).get("bank_name_ar", "")
        iban_clean = (v.get("normalized", {}).get("iban") or {}).get("iban", iban_raw)

        out_rows.append([
            ar_name, cid, pifss_no, emp_no, comp, jd_str,
            f"{b_val:,.3f}", f"{a_val:,.3f}", tot_fmt.get("formatted", f"{b_val + a_val:,.3f}"),
            iban_clean, bank_name, phone,
        ])
        succeeded += 1
        report.append({"row": idx, "name": ar_name, "status": "جاهز للتأمينات", "errors": [], "warnings": v["warnings"]})

    if out_rows:
        _write_portal_table(output_path, headers, out_rows)
    return {
        "ok": succeeded > 0,
        "portal": "pifss",
        "output": output_path if out_rows else None,
        "total": len(records),
        "succeeded": succeeded,
        "failed": failed,
        "report": report,
    }


def reconcile_payroll_batch(payroll_path: str, forms_records_path: str, salary_tolerance_kwd: float = 0.001) -> Dict[str, Any]:
    """Cross-check a payroll sheet against employee form records by 12-digit PACI Civil ID."""
    import validate_kuwait as vk

    payroll_rows = _load_records(payroll_path)
    form_rows = _load_records(forms_records_path)

    def _extract_key_fields(rec: Dict[str, Any]) -> Dict[str, Any]:
        m = _auto_map_arabic_columns(rec, "reconcile")
        cid = _NON_DIGIT_RE.sub("", str(m.get("CID") or rec.get("civil_id") or rec.get("الرقم المدني") or ""))
        name = str(m.get("Arabic name") or m.get("Full Name") or rec.get("الاسم") or "").strip()
        sal_raw = m.get("salary") or rec.get("الراتب") or rec.get("الراتب الأساسي") or rec.get("إجمالي الراتب")
        sal_res = vk.format_kwd_amount(sal_raw) if sal_raw not in (None, "") else {"valid": False}
        iban_raw = str(m.get("iban") or rec.get("الآيبان") or "").strip()
        return {
            "civil_id": cid,
            "name": name,
            "salary": sal_res["amount"] if sal_res.get("valid") else None,
            "iban": iban_raw,
        }

    pay_by_cid: Dict[str, Dict[str, Any]] = {}
    form_by_cid: Dict[str, Dict[str, Any]] = {}
    invalid_ids: List[Dict[str, Any]] = []

    for idx, r in enumerate(payroll_rows, start=1):
        f = _extract_key_fields(r)
        if not f["civil_id"] or not vk.validate_paci(f["civil_id"]).get("valid"):
            invalid_ids.append({"source": "payroll", "row": idx, "civil_id": f["civil_id"], "name": f["name"]})
            continue
        pay_by_cid[f["civil_id"]] = f

    for idx, r in enumerate(form_rows, start=1):
        f = _extract_key_fields(r)
        if not f["civil_id"] or not vk.validate_paci(f["civil_id"]).get("valid"):
            invalid_ids.append({"source": "forms", "row": idx, "civil_id": f["civil_id"], "name": f["name"]})
            continue
        form_by_cid[f["civil_id"]] = f

    matched = 0
    salary_mismatches: List[Dict[str, Any]] = []
    iban_errors: List[Dict[str, Any]] = []
    missing_in_payroll = [form_by_cid[c] for c in sorted(set(form_by_cid) - set(pay_by_cid))]
    missing_in_forms = [pay_by_cid[c] for c in sorted(set(pay_by_cid) - set(form_by_cid))]

    for cid in sorted(set(pay_by_cid) & set(form_by_cid)):
        p_rec = pay_by_cid[cid]
        f_rec = form_by_cid[cid]
        matched += 1
        if p_rec["salary"] is not None and f_rec["salary"] is not None:
            diff = round(abs(p_rec["salary"] - f_rec["salary"]), 3)
            if diff > salary_tolerance_kwd:
                salary_mismatches.append({
                    "civil_id": cid,
                    "name": f_rec["name"] or p_rec["name"],
                    "payroll_salary_kwd": round(p_rec["salary"], 3),
                    "form_salary_kwd": round(f_rec["salary"], 3),
                    "diff_kwd": diff,
                })
        for src_lbl, rec_obj in (("payroll", p_rec), ("forms", f_rec)):
            if rec_obj["iban"]:
                ib = vk.validate_kuwait_iban(rec_obj["iban"])
                if not ib["valid"]:
                    iban_errors.append({"source": src_lbl, "civil_id": cid, "iban": rec_obj["iban"], "error": ib["error"]})

    clean_ok = not (salary_mismatches or missing_in_payroll or missing_in_forms or invalid_ids or iban_errors)
    return {
        "ok": clean_ok,
        "matched_count": matched,
        "salary_mismatches": salary_mismatches,
        "missing_in_payroll": missing_in_payroll,
        "missing_in_forms": missing_in_forms,
        "invalid_ids": invalid_ids,
        "iban_errors": iban_errors,
    }



def build_batch_exception_report(
    results: List[Dict[str, Any]],
    output_xlsx: Optional[str] = None,
) -> Dict[str, Any]:
    """Categorize batch results into Ready, Ready-with-Warnings, and HOLD/Failed, with optional Arabic RTL Excel report."""
    ready: List[Dict[str, Any]] = []
    warned: List[Dict[str, Any]] = []
    held: List[Dict[str, Any]] = []

    for idx, r in enumerate(results or [], start=1):
        rec_name = str(r.get("name") or r.get("output_file") or f"سجل #{idx}")
        cid = str(r.get("civil_id") or "")
        warns = r.get("warnings") or []
        is_ok = bool(r.get("ok")) and str(r.get("status", "OK")).upper() != "HOLD"
        entry = {
            "row": idx,
            "name": rec_name,
            "civil_id": cid,
            "status_ar": "جاهز للتقديم",
            "stage": str(r.get("return_to_stage") or ""),
            "details": "؛ ".join(str(w) for w in warns) if warns else str(r.get("error") or r.get("reason") or ""),
        }
        if not is_ok:
            entry["status_ar"] = "موقوف (HOLD)"
            held.append(entry)
        elif warns:
            entry["status_ar"] = "معبّأ مع تنبيهات"
            warned.append(entry)
        else:
            ready.append(entry)

    if output_xlsx:
        import openpyxl
        import safe_publish

        def _excel_safe(v: Any) -> Any:
            return _safe_export_cell(v) if isinstance(v, str) else v

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "فرز الدفعة"
        ws.views.sheetView[0].rightToLeft = True
        ws.append(["#", "الاسم / الملف", "الرقم المدني", "الحالة", "المرحلة", "التفاصيل / التنبيهات"])
        for bucket in (held, warned, ready):
            for row in bucket:
                ws.append([
                    row["row"],
                    _excel_safe(row["name"]),
                    _excel_safe(row["civil_id"]),
                    _excel_safe(row["status_ar"]),
                    _excel_safe(row["stage"]),
                    _excel_safe(row["details"]),
                ])
        try:
            safe_publish.publish(output_xlsx, lambda tmp_p: wb.save(str(tmp_p)))
        finally:
            wb.close()

    summary_ar = (
        f"تقرير فرز الدفعة ({len(results or [])} سجل): "
        f"جاهز للتقديم: {len(ready)} | معبّأ مع تنبيهات: {len(warned)} | موقوف HOLD: {len(held)}"
    )
    return {
        "ok": True,
        "total": len(results or []),
        "ready_count": len(ready),
        "warned_count": len(warned),
        "hold_count": len(held),
        "ready": ready,
        "warned": warned,
        "hold": held,
        "output_xlsx": output_xlsx,
        "summary_ar": summary_ar,
    }

def main() -> None:
    parser = argparse.ArgumentParser(description="SmartForms v8.7 Batch Runner")
    parser.add_argument("--template", default="", help="Path to PDF/DOCX template")
    parser.add_argument("--records", default="", help="JSON, CSV, or XLSX records file")
    parser.add_argument("--generate-template-csv", default=None, help="Generate a blank UTF-8-BOM CSV batch template and exit")
    parser.add_argument("--form-type", choices=["jawazat", "leave", "generic", "pam_ashal", "pam_work_permit", "moci_license", "municipality_permit", "pifss_insured"], default="jawazat")
    parser.add_argument("--export-portal", choices=["ashal", "pifss"], default=None, help="Export validated records into an Ashal or PIFSS portal-ready CSV/XLSX")
    parser.add_argument("--output-portal", default="", help="Output CSV/XLSX path for --export-portal")
    parser.add_argument("--reconcile-payroll", default=None, help="Path to payroll CSV/XLSX/JSON to reconcile against --records by PACI Civil ID")
    parser.add_argument("--output-zip", default="", help="Output ZIP path (optional with --dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Validate records & detect duplicates without generating files")
    parser.add_argument("--html-report", default=None, help="Optional standalone Arabic HTML batch summary report path")
    parser.add_argument("--exception-report", default=None, help="Optional .xlsx path to save Arabic batch exception triage report")
    parser.add_argument("--include-reports", action="store_true", help="Include CSV/HTML audit reports inside output ZIP (disabled by default)")
    parser.add_argument("--mode", choices=["pdf", "docx", "flat"], default="pdf")
    parser.add_argument("--workers", type=int, default=1, help="Parallel worker processes for batch generation (1-8, default: 1)")
    parser.add_argument("--compact", action="store_true", help="Emit minified single-line JSON")
    parser.add_argument("--config", help="Optional JSON config with field_map, static_fields, radio_buttons, name_column")
    args = parser.parse_args()

    def _emit(obj: Any) -> None:
        if args.compact:
            print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(obj, ensure_ascii=False, indent=2))

    if args.generate_template_csv:
        res = generate_template_csv(args.generate_template_csv, form_type=args.form_type)
        _emit(res)
        sys.exit(0)
    if args.export_portal:
        if not args.records or not args.output_portal:
            parser.error("--records و --output-portal مطلوبان مع --export-portal.")
        res = export_ashal_batch(args.records, args.output_portal) if args.export_portal == "ashal" else export_pifss_batch(args.records, args.output_portal)
        _emit(res)
        sys.exit(0 if res["ok"] else 2)
    if args.reconcile_payroll:
        if not args.records:
            parser.error("--records مطلوب مع --reconcile-payroll.")
        res = reconcile_payroll_batch(args.reconcile_payroll, args.records)
        _emit(res)
        sys.exit(0 if res["ok"] else 2)
    if not args.template or not args.records:
        parser.error("--template و --records مطلوبان لتشغيل الدفعة.")

    cfg: Dict[str, Any] = {}
    if args.config:
        with open(args.config, "r", encoding="utf-8") as f:
            cfg = json.load(f)

    res = run_batch(
        template_path=args.template,
        records_path=args.records,
        output_zip=args.output_zip,
        mode=args.mode,
        field_map=cfg.get("field_map"),
        static_fields=cfg.get("static_fields"),
        radio_buttons=cfg.get("radio_buttons"),
        name_column=cfg.get("name_column", "Arabic name"),
        dry_run=args.dry_run,
        html_report=args.html_report,
        workers=args.workers,
        include_reports=args.include_reports,
    )
    if args.exception_report:
        res["exception_report"] = build_batch_exception_report(res.get("results") or [], output_xlsx=args.exception_report)
    _emit(res)
    sys.exit(0 if res["ok"] else 2)


if __name__ == "__main__":
    main()
