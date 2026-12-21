#!/usr/bin/env python3
"""
SmartForms v8.8 (Fill-Only) — Unified 5-Stage Strict Execution Pipeline,
Error-Routing Protocol & Final Approval Gate across ALL Filling Modes:
  - AcroForm PDF  (fill_acroform_pdf)
  - Flat/Scanned PDF (fill_flat_pdf + QA PNGs)
  - BiDi DOCX     (fill_docx_bidi: paragraphs, tables, headers, footers, textboxes)
  - Qayd XBRL XLSM (qayd_xbrl_patcher: pure ZIP/XML preserving VBA & signatures)
  - Batch ZIP     (batch_runner: parallel JSON/CSV/XLSX -> verified .zip)

No stage (01 -> 02 -> 03 -> 04 -> 05) may be skipped before the preceding stage passes.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
import sys as _pg_sys
_pg_root = str(Path(__file__).resolve().parents[1])
if _pg_root not in _pg_sys.path:
    _pg_sys.path.insert(0, _pg_root)
import portable_guard
from typing import Any, Dict, List, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import batch_runner as br
import fill_engine as fe
import qayd_xbrl_patcher as qxp
import smart_text_parser as stp
import template_vault as tv
import validate_kuwait as vk


MANDATORY_FIELDS_BY_TEMPLATE: Dict[str, List[str]] = {
    "namoudhaj_jawazat.pdf": ["Arabic name"],
    "isdar_rukhsat_qiyada.pdf": ["الرقم المدني"],
    "tajdeed_rukhsat_qiyada.pdf": ["الرقم المدني"],
    "vault_templates/tasreeh_anshita_tijariya.pdf": ["الاسم"],
    "vault_templates/pifss_form_102_bayanat_furu.pdf": ["01"],
}

PIFSS_102_SEMANTIC_MAP: Dict[str, str] = {
    "employer_name": "01",
    "sponsor_name": "01",
    "company_name": "01",
    "registration_no": "02",
    "pifss_reg_no": "02",
    "entity_civil_id": "03",
    "sponsor_civil_id": "03",
    "branch_1_no": "04",
    "branch_1_name": "05",
    "branch_1_license": "06",
    "branch_1_civil_id": "07",
    "branch_1_address": "08",
    "branch_2_no": "09",
    "branch_2_name": "10",
    "branch_2_license": "11",
    "branch_2_civil_id": "12",
    "branch_2_address": "13",
    "branch_3_no": "14",
    "branch_3_name": "15",
    "branch_3_license": "16",
    "branch_3_civil_id": "17",
    "branch_3_address": "18",
    "branch_4_no": "19",
    "branch_4_name": "20",
    "branch_4_license": "21",
    "branch_4_civil_id": "22",
    "branch_4_address": "23",
    "branch_5_no": "24",
    "branch_5_name": "25",
    "branch_5_license": "26",
    "branch_5_civil_id": "27",
    "branch_5_address": "28",
    "responsible_name": "29",
    "arabic_name": "29",
    "responsible_title": "30",
    "job_title": "30",
    "doc_day": "32",
    "doc_month": "33",
    "doc_year": "34",
}


def map_pifss_102_fields(data: Dict[str, Any]) -> Dict[str, str]:
    """Map semantic employer/branch keys (or direct 01..39 keys) to PIFSS Form 102 AcroForm fields."""
    mapped: Dict[str, str] = {}
    for k, v in (data or {}).items():
        if v is None or str(v).strip() == "":
            continue
        ks = str(k).strip()
        if ks.isdigit() and 1 <= int(ks) <= 39:
            mapped[ks.zfill(2)] = str(v).strip()
        elif ks in PIFSS_102_SEMANTIC_MAP:
            target = PIFSS_102_SEMANTIC_MAP[ks]
            if target not in mapped:
                mapped[target] = str(v).strip()
    return mapped


def _digit_cells(value: str, x0: float, y: float, cell_w: float, count: int, size: float = 10.0) -> List[Dict[str, Any]]:
    digits = [c for c in str(value or "").strip() if c.isdigit()][:count]
    return [
        {"page": 0, "x": round(x0 + i * cell_w, 2), "y": y, "width": round(cell_w, 2), "height": 20, "text": ch, "size": size, "align": "center"}
        for i, ch in enumerate(digits)
    ]


def build_paci_iqrar_sakan_overlays(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build calibrated RTL overlay specs for references/vault_templates/paci_iqrar_sakan.pdf (595x842pt)."""
    d = data or {}
    ovs: List[Dict[str, Any]] = []
    def _add(key: str, x: float, y: float, w: float, h: float = 22.0, size: float = 11.0, align: str = "right") -> None:
        v = str(d.get(key, "") or "").strip()
        if v:
            ovs.append({"page": 0, "x": x, "y": y, "width": w, "height": h, "text": v, "size": size, "align": align})
    _add("area", 370, 106, 175, 22, 11, "right")
    _add("block", 265, 106, 52, 22, 11, "center")
    _add("street", 72, 106, 148, 22, 11, "right")
    _add("building", 468, 140, 48, 22, 11, "center")
    _add("floor", 320, 140, 56, 22, 11, "center")
    _add("unit_no", 200, 140, 42, 22, 11, "center")
    _add("unit_type", 80, 140, 76, 22, 11, "right")
    if d.get("paci_building_no"):
        ovs.extend(_digit_cells(str(d["paci_building_no"]), 340.0, 172.0, 14.5, 8, 10.0))
    if d.get("paci_unit_no"):
        ovs.extend(_digit_cells(str(d["paci_unit_no"]), 141.0, 172.0, 14.5, 8, 10.0))
    for i in range(1, 9):
        ry = round(237.0 + (i - 1) * 26.5, 1)
        _add(f"person_{i}_name", 342, ry, 215, 22, 10, "right")
        if d.get(f"person_{i}_civil_id"):
            ovs.extend(_digit_cells(str(d[f"person_{i}_civil_id"]), 140.5, ry + 1.0, 16.4, 12, 10.0))
        _add(f"person_{i}_phone", 28, ry, 106, 22, 10, "center")
    for prefix, sy in (("concerned", 590.0), ("declarant", 642.0), ("owner", 694.0)):
        _add(f"{prefix}_name", 402, sy, 170, 22, 10, "right")
        if d.get(f"{prefix}_civil_id"):
            ovs.extend(_digit_cells(str(d[f"{prefix}_civil_id"]), 222.5, sy + 1.0, 14.3, 12, 9.5))
        _add(f"{prefix}_phone", 122, sy, 94, 22, 10, "center")
    _add("doc_date", 25, 718, 72, 18, 9.5, "center")
    return ovs


def build_baladia_form_1_overlays(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build calibrated RTL overlay specs for references/vault_templates/baladia_form_1_ittila.pdf (612x792pt)."""
    d = data or {}
    ovs: List[Dict[str, Any]] = []
    def _add(key: str, x: float, y: float, w: float, h: float = 18.0, size: float = 11.0, align: str = "right") -> None:
        v = str(d.get(key, "") or "").strip()
        if v:
            ovs.append({"page": 0, "x": x, "y": y, "width": w, "height": h, "text": v, "size": size, "align": align})
    _add("applicant_name", 74, 126, 376, 18, 11, "right")
    _add("civil_id", 74, 147, 376, 18, 11, "right")
    _add("job_title", 74, 168, 376, 18, 11, "right")
    _add("phone", 74, 189, 376, 18, 11, "right")
    _add("email", 74, 210, 376, 18, 10, "right")
    for i in range(1, 6):
        ry = round(263.0 + (i - 1) * 22.0, 1)
        _add(f"info_{i}", 312, ry, 208, 19, 10, "right")
        _add(f"doc_{i}", 72, ry, 230, 19, 10, "right")
    _add("reason", 318, 402, 230, 74, 10, "right")
    _add("relation", 74, 402, 228, 74, 10, "right")
    _add("doc_date", 355, 626, 140, 20, 11, "right")
    return ovs


def build_moj_grievance_overlays(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build calibrated RTL overlay specs for references/vault_templates/moj_grievance.pdf (595x842pt)."""
    d = data or {}
    ovs: List[Dict[str, Any]] = []
    def _add(key: str, x: float, y: float, w: float, h: float = 20.0, size: float = 11.0, align: str = "right") -> None:
        v = str(d.get(key, "") or "").strip()
        if v:
            ovs.append({"page": 0, "x": x, "y": y, "width": w, "height": h, "text": v, "size": size, "align": align})
    _add("request_no", 104, 32, 72, 20, 11, "center")
    def _add_slash_date(key: str, y: float, x_year: float, x_month: float, x_day: float) -> None:
        v = str(d.get(key, "") or "").strip()
        if not v:
            return
        parts = [p.strip() for p in v.replace("-", "/").split("/") if p.strip()]
        if len(parts) == 3:
            p0, p1, p2 = parts
            if len(p0) == 4:
                yr, mo, dy = p0, p1, p2
            else:
                dy, mo, yr = p0, p1, p2
            ovs.append({"page": 0, "x": x_day, "y": y, "width": 26, "height": 18, "text": dy, "size": 10, "align": "center"})
            ovs.append({"page": 0, "x": x_month, "y": y, "width": 24, "height": 18, "text": mo, "size": 10, "align": "center"})
            ovs.append({"page": 0, "x": x_year, "y": y, "width": 38, "height": 18, "text": yr, "size": 10, "align": "center"})
        else:
            ovs.append({"page": 0, "x": x_year, "y": y, "width": 110, "height": 18, "text": v, "size": 10, "align": "center"})
    _add_slash_date("grievance_date", 68, 392, 437, 466)
    _add_slash_date("decision_date", 68, 82, 131, 167)
    _add("authority_name", 60, 136, 438, 20, 11, "right")
    _add("applicant_name", 308, 236, 204, 20, 11, "right")
    _add("civil_id", 55, 213, 168, 20, 11, "right")
    _add("phone", 308, 285, 174, 20, 11, "right")
    _add("email", 55, 285, 148, 20, 10, "right")
    _add("subject", 97, 348, 400, 64, 10.5, "right")
    _add("reasons", 97, 464, 400, 64, 10.5, "right")
    _add("supporting_docs", 60, 571, 480, 20, 10, "right")
    _add("signer_name", 250, 595, 228, 18, 11, "right")
    _add("receipt_authority", 308, 683, 196, 18, 10, "right")
    _add("receipt_subject", 55, 683, 156, 18, 10, "right")
    _add("receipt_date", 308, 722, 140, 18, 10, "right")
    return ovs


def _detect_osd_rotation(image_path: str) -> int:
    tess = shutil.which("tesseract")
    if not tess:
        return 0
    try:
        proc = subprocess.run(
            [tess, image_path, "stdout", "--psm", "0"],
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
        )
        m = re.search(r"Rotate:\s*(\d+)", (proc.stdout or "") + "\n" + (proc.stderr or ""))
        if m:
            deg = int(m.group(1)) % 360
            if deg in (90, 180, 270):
                return deg
    except Exception:
        pass
    return 0


def enhance_document_image(
    image_path: str,
    output_path: str,
    autocontrast: bool = True,
    sharpen: bool = True,
    deskew: bool = True,
) -> Dict[str, Any]:
    """Stage 02 helper: EXIF auto-orient, OSD rotation/deskew, quality check, and contrast/sharpness enhancement."""
    from PIL import Image, ImageEnhance, ImageOps

    if portable_guard.has_symlink_in_path(image_path) or portable_guard.has_symlink_in_path(output_path):
        return {"ok": False, "return_to_stage": "02", "error": "مسار الصورة أو الإخراج أو أحد مجلداته رابط رمزي (symlink) مرفوض أمنياً."}
    if os.path.lexists(output_path) or os.path.realpath(image_path) == os.path.realpath(output_path):
        return {"ok": False, "return_to_stage": "02", "error": f"مسار الإخراج موجود مسبقاً؛ اختر اسماً جديداً: {output_path}"}
    if not os.path.isfile(image_path):
        return {"ok": False, "return_to_stage": "02", "error": f"ملف الصورة غير موجود: {image_path}"}
    try:
        im = ImageOps.exif_transpose(Image.open(image_path)).convert("RGB")
        w, h = im.size
        if w < 200 or h < 200:
            return {"ok": False, "return_to_stage": "02", "error": f"دقة الصورة منخفضة جداً ({w}x{h})؛ يرجى رفع صورة أوضح."}
        rotated_deg = 0
        if deskew:
            deg = _detect_osd_rotation(image_path)
            if deg:
                im = im.rotate(-deg, expand=True)
                w, h = im.size
                rotated_deg = deg
        if autocontrast:
            im = ImageOps.autocontrast(im, cutoff=1)
        if sharpen:
            im = ImageEnhance.Sharpness(im).enhance(1.25)
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        im.save(output_path, "PNG", optimize=True)
        return {"ok": True, "output": output_path, "width": w, "height": h, "rotated_deg": rotated_deg}
    except Exception as exc:
        return {"ok": False, "return_to_stage": "02", "error": f"تعذر قراءة أو تحسين الصورة: {exc}"}

_MRZ_LINE_RE = re.compile(r"^[A-Z0-9<]{42,46}$")
_MRZ_TD1_LINE_RE = re.compile(r"^[A-Z0-9<]{28,32}$")


def _ocr_image_bytes_or_path(image_path: str) -> str:
    tess = shutil.which("tesseract")
    if not tess:
        return ""
    try:
        proc = subprocess.run(
            [tess, image_path, "stdout", "-l", "eng", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=20,
            shell=False,
        )
        return proc.stdout or ""
    except Exception:
        return ""


def _find_td3_mrz_pair(text: str) -> Optional[tuple[str, str]]:
    lines = [re.sub(r"\s+", "", ln.upper()).replace("«", "<") for ln in (text or "").splitlines()]
    cand = [ln[:44] for ln in lines if _MRZ_LINE_RE.match(ln) and len(ln) >= 44]
    for i in range(len(cand) - 1):
        if cand[i].startswith("P"):
            return cand[i], cand[i + 1]
    if len(cand) >= 2:
        return cand[0], cand[1]
    return None


def _find_td1_mrz_triple(text: str) -> Optional[tuple[str, str, str]]:
    lines = [re.sub(r"\s+", "", ln.upper()).replace("«", "<") for ln in (text or "").splitlines()]
    cand = [ln[:30] for ln in lines if _MRZ_TD1_LINE_RE.match(ln) and len(ln) >= 30]
    for i in range(len(cand) - 2):
        if cand[i].startswith(("I", "A", "C")):
            return cand[i], cand[i + 1], cand[i + 2]
    if len(cand) >= 3:
        return cand[0], cand[1], cand[2]
    return None

def _decode_qr_from_image(image_path: str) -> List[str]:
    """Decode QR payloads from Kuwait Mobile ID / Sahel / Civil ID images via OpenCV (graceful fallback)."""
    try:
        import cv2
        img = cv2.imread(image_path)
        if img is None:
            return []
        det = cv2.QRCodeDetector()
        ok, decoded_info, _, _ = det.detectAndDecodeMulti(img)
        if ok and decoded_info:
            return [s.strip() for s in decoded_info if s and s.strip()]
        single, _, _ = det.detectAndDecode(img)
        return [single.strip()] if single and single.strip() else []
    except Exception:
        return []

def _parse_kuwait_qr_payload(qr_text: str) -> Dict[str, Any]:
    """Parse structured Kuwait Mobile ID (هويتي) / Sahel (سهل) / Civil ID QR payload via validate_kuwait."""
    return vk.parse_kuwait_qr_payload(qr_text)



def _find_mrv_pair(text: str) -> Optional[tuple[str, str]]:
    lines = [re.sub(r"\s+", "", ln.upper()).replace("«", "<") for ln in (text or "").splitlines()]
    for i in range(len(lines) - 1):
        a, b = lines[i], lines[i + 1]
        if a.startswith("V") and ((len(a) == 44 and len(b) == 44) or (len(a) == 36 and len(b) == 36)):
            return a, b
    return None


def _cross_check_td3_td1(mrz_td3: Optional[Dict[str, Any]], mrz_td1: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    """L4 Cross-Document Reconciliation: Passport (TD3) vs Civil ID/Residency (TD1)."""
    errors: List[str] = []
    warnings: List[str] = []
    if not (mrz_td3 and mrz_td3.get("valid") and mrz_td1 and mrz_td1.get("valid")):
        return {"errors": errors, "warnings": warnings}
    f3 = mrz_td3.get("fields", {})
    f1 = mrz_td1.get("fields", {})
    if f3.get("dob") and f1.get("dob") and f3["dob"] != f1["dob"]:
        errors.append(
            f"تعارض جوهري في تاريخ الميلاد بين جواز السفر ({f3['dob']}) والبطاقة المدنية ({f1['dob']}) — الجواز هو المرجع الأول والأخير."
        )
    if f3.get("sex") and f1.get("sex") and f3["sex"] != f1["sex"]:
        warnings.append(
            f"اختلاف الجنس بين الجواز ({f3['sex']}) والبطاقة المدنية ({f1['sex']})؛ تم اعتماد بيانات الجواز."
        )
    return {"errors": errors, "warnings": warnings}



def extract_text_from_attachments(attachments: Optional[List[str]]) -> Dict[str, Any]:
    """Stage 02/03 helper: Extract embedded PDF text, OCR (tesseract), and ICAO TD3 MRZ from attachments."""
    if not attachments:
        return {"ok": True, "ocr_text": "", "mrz": None, "extracted_fields": {}, "warnings": []}

    raw_chunks: List[str] = []
    qr_payloads: List[str] = []
    warnings: List[str] = []
    for fpath in attachments:
        fp = Path(fpath)
        if not fp.is_file():
            continue
        ext = fp.suffix.lower()
        if ext in {".png", ".jpg", ".jpeg", ".webp", ".tiff"}:
            qrs = _decode_qr_from_image(str(fp))
            if qrs:
                qr_payloads.extend(qrs)
                raw_chunks.extend(qrs)
            txt = _ocr_image_bytes_or_path(str(fp))
            if txt.strip():
                raw_chunks.append(txt)
        elif ext == ".pdf":
            try:
                import pymupdf
                doc = pymupdf.open(str(fp))
                pdf_txt = "\n".join(pg.get_text() for pg in doc)
                if not pdf_txt.strip() and len(doc) > 0 and shutil.which("tesseract"):
                    with tempfile.TemporaryDirectory(prefix="sf_pdf_ocr_") as td:
                        for idx, pg in enumerate(doc[:3]):
                            img_p = str(Path(td) / f"p_{idx}.png")
                            pg.get_pixmap(dpi=200).save(img_p)
                            t_pg = _ocr_image_bytes_or_path(img_p)
                            if t_pg.strip():
                                raw_chunks.append(t_pg)
                elif pdf_txt.strip():
                    raw_chunks.append(pdf_txt)
                doc.close()
            except Exception as exc:
                warnings.append(f"تعذر استخراج النص من PDF ({fp.name}): {exc}")

    combined = "\n".join(raw_chunks).strip()
    mrz_res = None
    mrz_td1_res = None
    extracted_fields: Dict[str, Any] = {}
    pair = _find_td3_mrz_pair(combined)
    if pair:
        mrz_res = vk.parse_mrz_td3(pair[0], pair[1])
        if mrz_res.get("valid"):
            extracted_fields.update({k: v for k, v in mrz_res.get("fields", {}).items() if v})
        warnings.extend(mrz_res.get("warnings", []))

    triple = _find_td1_mrz_triple(combined)
    if triple:
        mrz_td1_res = vk.parse_mrz_td1(triple[0], triple[1], triple[2])
        if mrz_td1_res.get("valid"):
            for k, v in mrz_td1_res.get("fields", {}).items():
                if v:
                    extracted_fields.setdefault(k, v)
        warnings.extend(mrz_td1_res.get("warnings", []))

    for q_txt in qr_payloads:
        for qk, qv in _parse_kuwait_qr_payload(q_txt).items():
            if qv:
                extracted_fields.setdefault(qk, qv)

    cids = re.findall(r"(?<!\d)(\d{12})(?!\d)", combined)
    for c in cids:
        if vk.validate_paci(c).get("valid"):
            extracted_fields.setdefault("civil_id", c)
            break

    mrz_mrv_res = None
    mrv_pair = _find_mrv_pair(combined)
    if mrv_pair:
        mrz_mrv_res = vk.parse_mrz_mrv(mrv_pair[0], mrv_pair[1])
        if mrz_mrv_res.get("valid"):
            for k, v in mrz_mrv_res.get("fields", {}).items():
                if v:
                    extracted_fields.setdefault(k, v)
        warnings.extend(mrz_mrv_res.get("warnings", []))

    cross_chk = _cross_check_td3_td1(mrz_res, mrz_td1_res)
    warnings.extend(cross_chk["warnings"])

    return {
        "ok": True,
        "ocr_text": combined,
        "qr_payloads": qr_payloads,
        "mrz": mrz_res,
        "mrz_td1": mrz_td1_res,
        "mrz_mrv": mrz_mrv_res,
        "cross_doc_errors": cross_chk["errors"],
        "extracted_fields": extracted_fields,
        "warnings": warnings,
    }


def render_docx_qa_previews(docx_path: str, qa_dir: str) -> List[str]:
    """Stage 05 helper: Convert filled DOCX to PDF via LibreOffice and render PNG QA previews."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice or not os.path.isfile(docx_path):
        return []
    os.makedirs(qa_dir, exist_ok=True)
    qa_images: List[str] = []
    with tempfile.TemporaryDirectory(prefix="sf_docx_qa_") as td:
        try:
            subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", td, docx_path],
                capture_output=True,
                text=True,
                timeout=30,
                shell=False,
                check=True,
            )
            pdf_cands = list(Path(td).glob("*.pdf"))
            if not pdf_cands:
                return []
            import pymupdf
            doc = pymupdf.open(str(pdf_cands[0]))
            for idx, pg in enumerate(doc):
                out_png = os.path.join(qa_dir, f"qa_page_{idx + 1}.png")
                pg.get_pixmap(dpi=150).save(out_png)
                qa_images.append(out_png)
            doc.close()
        except Exception:
            return []
    return qa_images


_DOCX_PAGE_COUNT_CACHE: Dict[str, int] = {}


def get_docx_page_count(docx_path: str) -> Optional[int]:
    """Return rendered page count of a DOCX via LibreOffice + PyMuPDF with SHA-256 caching."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice or not os.path.isfile(docx_path):
        return None
    try:
        file_sha = hashlib.sha256(Path(docx_path).read_bytes()).hexdigest()
    except OSError:
        file_sha = ""
    if file_sha and file_sha in _DOCX_PAGE_COUNT_CACHE:
        return _DOCX_PAGE_COUNT_CACHE[file_sha]
    with tempfile.TemporaryDirectory(prefix="sf_docx_pg_") as td:
        try:
            subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", td, docx_path],
                capture_output=True,
                text=True,
                timeout=30,
                shell=False,
                check=True,
            )
            pdf_cands = list(Path(td).glob("*.pdf"))
            if not pdf_cands:
                return None
            import pymupdf
            doc = pymupdf.open(str(pdf_cands[0]))
            cnt = len(doc)
            doc.close()
            if file_sha:
                _DOCX_PAGE_COUNT_CACHE[file_sha] = cnt
            return cnt
        except Exception:
            return None


def _hold(stage_failed: str, return_to_stage: str, reason: str, details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "ok": False,
        "status": "HOLD",
        "status_ar": "معلّق (يتم الإرجاع للمرحلة المعنية)",
        "stage_failed": stage_failed,
        "return_to_stage": return_to_stage,
        "reason": reason,
        "details": details or {},
        "output_file": None,
    }


def stage_01_select_form(template_query: str = "auto", template_path: str = "", raw_text: str = "") -> Dict[str, Any]:
    """Stage 01: Validate template existence, format (PDF/DOCX/XLSM), and structure."""
    if template_path:
        p = Path(template_path)
        if not p.is_file() or p.stat().st_size <= 0:
            return _hold("01", "01", f"القالب المرفق غير موجود أو تالف: {template_path}")
        ext = p.suffix.lower()
        if ext == ".xlsx":
            ins = fe.extract_filled(str(p))
            if not ins.get("ok"):
                return _hold("01", "01", ins.get("error", "تعذر فحص قالب Excel (.xlsx)."))
            return {
                "ok": True,
                "stage": "01",
                "template_name": p.name,
                "template_path": str(p),
                "format": "xlsx",
                "is_flat_pdf": False,
                "inspect": {"ok": True, "sheets_count": ins.get("sheets_count", 0)},
            }
        if ext == ".xlsm":
            try:
                ins = qxp.inspect_template(str(p))
            except Exception as exc:
                return _hold("01", "01", f"تعذر فحص قالب قيد XLSM: {exc}")
            return {
                "ok": True,
                "stage": "01",
                "template_name": p.name,
                "template_path": str(p),
                "format": "xlsm",
                "is_flat_pdf": False,
                "inspect": {"ok": True, "sheets_count": len(ins.get("sheets", {})), "has_vba": ins.get("has_vba", False)},
            }
        ins = fe.inspect_form(str(p))
        if not ins.get("ok"):
            return _hold("01", "01", ins.get("error", "تعذر فحص القالب."))
        return {
            "ok": True,
            "stage": "01",
            "template_name": p.name,
            "template_path": str(p),
            "format": ins.get("format"),
            "is_flat_pdf": bool(ins.get("is_flat_pdf", False)),
            "inspect": fe.slim_inspect_result(ins),
        }

    forced = template_query or "auto"
    if forced == "auto" and raw_text:
        _rt_low = raw_text.lower()
        if any(k in _rt_low for k in ("إقرار سكن", "اقرار سكن", "إقرار السكن", "عنوان السكن للوافدين", "paci address")):
            tpl_rel = "vault_templates/paci_iqrar_sakan.pdf"
        elif any(k in _rt_low for k in ("استمارة 102", "استمارة رقم 102", "بيانات الفروع", "فروع التأمينات", "pifss 102")):
            tpl_rel = "vault_templates/pifss_form_102_bayanat_furu.pdf"
        elif any(k in _rt_low for k in ("طلب الاطلاع", "حق الاطلاع", "نموذج 1 بلدية", "اطلاع بلدية")):
            tpl_rel = "vault_templates/baladia_form_1_ittila.pdf"
        elif any(k in _rt_low for k in ("تظلم وزارة العدل", "تظلم من قرار", "تظلم العدل", "نموذج تظلم", "moj grievance")):
            tpl_rel = "vault_templates/moj_grievance.pdf"
        else:
            parsed_route = stp.parse_free_text(raw_text, forced_template="auto")
            tpl_rel = parsed_route["target_template"]
    elif forced in stp.TPL_ALIAS:
        tpl_rel = stp.TPL_ALIAS[forced]
    else:
        tv_res = tv.resolve_template(forced)
        if tv_res.get("matched") and tv_res.get("local_path"):
            tpl_rel = str(Path(tv_res["local_path"]).relative_to(SKILL_ROOT / "references")).replace("\\", "/")
        else:
            return _hold("01", "01", f"لم يتم العثور على القالب المطلوب محلياً: {forced}", {"vault": tv_res})

    tpl_abs = SKILL_ROOT / "references" / tpl_rel
    if not tpl_abs.is_file():
        return _hold("01", "01", f"القالب '{tpl_rel}' غير مدمج في المخزن المحلي؛ يرجى إرفاقه.")

    ins = fe.inspect_form(str(tpl_abs))
    if not ins.get("ok"):
        return _hold("01", "01", f"القالب '{tpl_rel}' تالف أو غير مدعوم.")

    return {
        "ok": True,
        "stage": "01",
        "template_name": tpl_rel,
        "template_path": str(tpl_abs),
        "format": ins.get("format"),
        "is_flat_pdf": bool(ins.get("is_flat_pdf", False)),
        "inspect": fe.slim_inspect_result(ins),
    }


def stage_02_ingest_documents(
    attachments: Optional[List[str]] = None,
    raw_text: str = "",
    data_json: str = "",
    records_path: str = "",
) -> Dict[str, Any]:
    """Stage 02: Validate uploaded documents, JSON payloads, or batch spreadsheets."""
    files = list(attachments or [])
    if data_json:
        files.append(data_json)
    if records_path:
        files.append(records_path)

    classified: List[Dict[str, Any]] = []
    if not files and not (raw_text and raw_text.strip()):
        return _hold("02", "02", "لا توجد مستندات مرفقة أو نص بيانات للاستخراج.")

    supported = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tiff", ".docx", ".xlsx", ".xlsm", ".csv", ".json", ".txt"}
    for fpath in files:
        p = Path(fpath)
        if not p.is_file() or p.stat().st_size <= 0:
            return _hold("02", "02", f"المستند المرفق مفقود أو فارغ: {fpath}")
        ext = p.suffix.lower()
        if ext not in supported:
            return _hold("02", "02", f"صيغة مستند غير مدعومة ({ext}): {p.name}")
        info: Dict[str, Any] = {"file": str(p), "ext": ext, "bytes": p.stat().st_size}
        if ext in {".png", ".jpg", ".jpeg", ".webp", ".tiff"}:
            try:
                from PIL import Image, ImageOps
                im = ImageOps.exif_transpose(Image.open(p))
                w, h = im.size
                if w < 150 or h < 150:
                    return _hold("02", "02", f"الصورة غير واضحة ({w}x{h}): {p.name}")
                info["dimensions"] = [w, h]
            except Exception as exc:
                return _hold("02", "02", f"صورة تالفة ({p.name}): {exc}")
        classified.append(info)

    ocr_info = extract_text_from_attachments(attachments)
    return {
        "ok": True,
        "stage": "02",
        "documents": classified,
        "has_text": bool(raw_text and raw_text.strip()),
        "ocr_info": ocr_info,
    }


def stage_03_extract_and_validate(
    mode: str,
    template_name: str,
    template_path: str,
    raw_text: str = "",
    data_json: str = "",
    records_path: str = "",
    batch_config: Optional[Dict[str, Any]] = None,
    company_profile: Optional[Dict[str, Any]] = None,
    strict_mandatory: bool = False,
    attachment_ocr: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Stage 03: Extract & deterministically validate data for the selected mode."""
    if mode == "qayd":
        if not data_json:
            return _hold("03", "02", "ملف بيانات قيد JSON (--data-json) مطلوب.")
        try:
            spec = json.loads(Path(data_json).read_text(encoding="utf-8"))
        except Exception as exc:
            return _hold("03", "02", f"تعذر قراءة ملف بيانات قيد JSON: {exc}")
        aud = qxp.audit_financials(spec.get("audit", {}), spec.get("sheets", {}))
        has_errors = bool(aud.get("errors"))
        if not aud["ok"] and (has_errors or not spec.get("allow_audit_warnings_only", False)):
            return _hold("03", "03", "فشل التدقيق المحاسبي المتقاطع لقيد XBRL.", {"errors": aud["errors"], "warnings": aud["warnings"]})
        return {"ok": True, "stage": "03", "extracted_entities": {}, "fill_payload": spec, "warnings": aud["warnings"]}

    if mode == "flat":
        tpl_id_flat = f"{template_name} {template_path}".lower()
        ent_flat: Dict[str, Any] = {}
        warns_flat: List[str] = []
        if not data_json:
            if raw_text and raw_text.strip() and any(k in tpl_id_flat for k in ("paci_iqrar_sakan", "baladia_form_1_ittila", "moj_grievance")):
                ex = stp._extract_entities(raw_text)
                if ex.get("errors"):
                    return _hold("03", "03", "أخطاء تحقق حتمي في البيانات المستخرجة من النص الحر.", {"errors": ex["errors"]})
                warns_flat = list(ex.get("warnings") or [])
                raw_e = {k: (str(v).strip("،.,؛: ") if isinstance(v, str) else v) for k, v in (ex.get("entities") or {}).items()}
                ent_flat = raw_e
                if "paci_iqrar_sakan" in tpl_id_flat:
                    spec = {
                        "area": raw_e.get("area", ""),
                        "block": raw_e.get("block", ""),
                        "street": raw_e.get("street", ""),
                        "building": raw_e.get("building", ""),
                        "floor": raw_e.get("floor", ""),
                        "unit_no": raw_e.get("unit", ""),
                        "person_1_name": raw_e.get("arabic_name", ""),
                        "person_1_civil_id": raw_e.get("civil_id", ""),
                        "person_1_phone": raw_e.get("phone", ""),
                        "concerned_name": raw_e.get("arabic_name", ""),
                        "concerned_civil_id": raw_e.get("civil_id", ""),
                        "concerned_phone": raw_e.get("phone", ""),
                    }
                elif "baladia_form_1_ittila" in tpl_id_flat:
                    spec = {
                        "applicant_name": raw_e.get("arabic_name", ""),
                        "civil_id": raw_e.get("civil_id", ""),
                        "job_title": raw_e.get("occupation", ""),
                        "phone": raw_e.get("phone", ""),
                        "email": raw_e.get("email", ""),
                    }
                else:
                    spec = {
                        "applicant_name": raw_e.get("arabic_name", ""),
                        "signer_name": raw_e.get("arabic_name", ""),
                        "civil_id": raw_e.get("civil_id", ""),
                        "phone": raw_e.get("phone", ""),
                        "email": raw_e.get("email", ""),
                    }
            else:
                return _hold("03", "02", "ملف إحداثيات النص (--data-json) مطلوب للـ PDF المسطّح.")
        else:
            try:
                spec = json.loads(Path(data_json).read_text(encoding="utf-8"))
            except Exception as exc:
                return _hold("03", "02", f"تعذر قراءة ملف الإحداثيات JSON: {exc}")
        overlays = spec.get("overlays", [])
        if (not isinstance(overlays, list) or not overlays) and isinstance(spec, dict):
            tpl_id = f"{template_name} {template_path}".lower()
            src_fields = spec.get("fields", spec) if isinstance(spec.get("fields", spec), dict) else spec
            if "paci_iqrar_sakan" in tpl_id:
                overlays = build_paci_iqrar_sakan_overlays(src_fields)
                spec = {"overlays": overlays}
            elif "baladia_form_1_ittila" in tpl_id:
                overlays = build_baladia_form_1_overlays(src_fields)
                spec = {"overlays": overlays}
            elif "moj_grievance" in tpl_id:
                overlays = build_moj_grievance_overlays(src_fields)
                spec = {"overlays": overlays}
        if not isinstance(overlays, list) or not overlays:
            return _hold("03", "03", "قائمة overlays فارغة أو غير صالحة في ملف البيانات.")
        return {"ok": True, "stage": "03", "extracted_entities": ent_flat, "fill_payload": spec, "warnings": warns_flat}

    if mode == "xlsx":
        if not data_json:
            return _hold("03", "02", "ملف بيانات الخلايا (--data-json) مطلوب لقالب Excel (.xlsx).")
        try:
            spec = json.loads(Path(data_json).read_text(encoding="utf-8"))
        except Exception as exc:
            return _hold("03", "02", f"تعذر قراءة ملف بيانات Excel JSON: {exc}")
        if not (spec.get("cells") or spec.get("table_rows")):
            return _hold("03", "03", "يجب تحديد cells أو table_rows داخل ملف بيانات Excel.")
        return {"ok": True, "stage": "03", "extracted_entities": {}, "fill_payload": spec, "warnings": []}

    if mode == "batch":
        effective_records = records_path
        generated_tmp_records = None
        if not effective_records and raw_text and raw_text.strip():
            forced_key = next((k for k, v in stp.TPL_ALIAS.items() if v == template_name), template_name)
            multi = stp.parse_multi_records(raw_text, forced_template=forced_key, company_profile=company_profile)
            if not multi.get("ok") or not multi.get("records"):
                return _hold("03", "02", "تعذر استخراج سجلات متعددة من النص الحر للوضع الجماعي.")
            tf = tempfile.NamedTemporaryFile(mode="w", suffix=".json", prefix="sf_text_batch_", encoding="utf-8", delete=False)
            json.dump(multi["records"], tf, ensure_ascii=False)
            tf.close()
            effective_records = tf.name
            generated_tmp_records = tf.name
        if not effective_records:
            return _hold("03", "02", "ملف سجلات الدفعة (--records) أو نص متعدد الموظفين (--text) مطلوب للوضع الجماعي.")
        cfg = batch_config or {}
        sub_mode = cfg.get("mode") or ("docx" if template_path.lower().endswith(".docx") else ("flat" if cfg.get("is_flat_pdf") else "pdf"))
        dr = br.run_batch(
            template_path=template_path,
            records_path=effective_records,
            output_zip="",
            mode=sub_mode,
            field_map=cfg.get("field_map"),
            static_fields=cfg.get("static_fields"),
            radio_buttons=cfg.get("radio_buttons"),
            name_column=cfg.get("name_column", "Arabic name"),
            dry_run=True,
        )
        if not dr.get("ok"):
            return _hold("03", "03", "جميع السجلات في الدفعة فشلت في التحقق الحتمي.", {"report": dr.get("report", [])})
        warns = [f"تم عزل {dr['failed']} سجل غير صالح من أصل {dr['total']}."] if dr.get("failed", 0) > 0 else []
        if dr.get("duplicates_count", 0) > 0:
            warns.append(f"تنبيه: يوجد {dr['duplicates_count']} تكرار في الرقم المدني أو الجواز.")
        return {"ok": True, "stage": "03", "extracted_entities": {}, "fill_payload": {"batch_config": cfg, "sub_mode": sub_mode, "effective_records": effective_records, "tmp_records_file": generated_tmp_records}, "warnings": warns}

    # Standard AcroForm PDF / DOCX via free-text or data_json
    if data_json:
        try:
            spec = json.loads(Path(data_json).read_text(encoding="utf-8"))
        except Exception as exc:
            return _hold("03", "02", f"تعذر قراءة ملف البيانات JSON: {exc}")
        tpl_id = f"{template_name} {template_path}".lower()
        if "pifss_form_102_bayanat_furu" in tpl_id and isinstance(spec, dict):
            src_fields = spec.get("fields", spec) if isinstance(spec.get("fields", spec), dict) else spec
            spec = {"fields": map_pifss_102_fields(src_fields)}
        return {"ok": True, "stage": "03", "extracted_entities": {}, "fill_payload": spec, "warnings": []}

    tpl_id_acro = f"{template_name} {template_path}".lower()
    if "pifss_form_102_bayanat_furu" in tpl_id_acro and raw_text and raw_text.strip():
        ex102 = stp._extract_entities(raw_text)
        raw_e = {k: (str(v).strip("،.,؛: ") if isinstance(v, str) else v) for k, v in (ex102.get("entities") or {}).items()}
        def _rx(pat: str) -> str:
            m = re.search(pat, raw_text)
            return m.group(1).strip("،.,؛: ") if m else ""
        sem = {
            "employer_name": _rx(r"(?:صاحب العمل|الشركة|المؤسسة|المنشأة)\s*[:：]?\s*([^\n،,]+)"),
            "registration_no": _rx(r"(?:رقم التسجيل|التسجيل)\s*[:：]?\s*([0-9٠-٩]+)"),
            "entity_civil_id": _rx(r"(?:الرقم المدني للمنشأة|مدني المنشأة)\s*[:：]?\s*([0-9٠-٩]{12})") or raw_e.get("civil_id", ""),
            "responsible_name": _rx(r"(?:اسم المسؤول|المسؤول)\s*[:：]?\s*([^\n،,]+)") or raw_e.get("arabic_name", ""),
            "responsible_title": _rx(r"(?:الصفة الإدارية|الصفة|الوظيفة)\s*[:：]?\s*([^\n،,]+)") or raw_e.get("occupation", ""),
            "branch_1_name": _rx(r"(?:اسم الفرع|الفرع)\s*[:：]?\s*([^\n،,]+)"),
            "branch_1_license": _rx(r"(?:رقم الترخيص|الترخيص)\s*[:：]?\s*([0-9٠-٩]+)"),
            "branch_1_address": _rx(r"(?:عنوان الفرع|العنوان)\s*[:：]?\s*([^\n،,]+)"),
        }
        mapped102 = map_pifss_102_fields(sem)
        if not mapped102:
            return _hold("03", "02", "تعذر استخراج حقول استمارة التأمينات 102 من النص الحر.")
        return {"ok": True, "stage": "03", "extracted_entities": raw_e, "fill_payload": {"fields": mapped102}, "warnings": list(ex102.get("warnings") or [])}

    merged_text = raw_text or ""
    ocr_warns: List[str] = []
    if attachment_ocr:
        if attachment_ocr.get("cross_doc_errors"):
            return _hold(
                "03", "03",
                "تعارض وثائق جوهري بين جواز السفر والبطاقة المدنية.",
                {"errors": attachment_ocr["cross_doc_errors"], "warnings": attachment_ocr.get("warnings", [])},
            )
        ocr_warns.extend(attachment_ocr.get("warnings", []))
        ef = attachment_ocr.get("extracted_fields", {})
        supp_parts: List[str] = []
        if ef.get("full_name_en") and ef["full_name_en"] not in merged_text:
            supp_parts.append(ef["full_name_en"])
        if ef.get("passport_no") and ef["passport_no"] not in merged_text:
            supp_parts.append(f"رقم الجواز {ef['passport_no']}")
        if ef.get("expiry_date") and ef["expiry_date"] not in merged_text:
            supp_parts.append(f"انتهاء الجواز {ef['expiry_date']}")
        if ef.get("dob") and "ميلاد" not in merged_text and ef["dob"] not in merged_text:
            supp_parts.append(f"تاريخ الميلاد {ef['dob']}")
        if ef.get("civil_id") and ef["civil_id"] not in merged_text:
            supp_parts.append(f"المدني {ef['civil_id']}")
        if ef.get("uniform_number") and ef["uniform_number"] not in merged_text:
            supp_parts.append(f"الرقم الموحد {ef['uniform_number']}")
        if ef.get("paci_number") and ef["paci_number"] not in merged_text:
            supp_parts.append(f"الرقم الآلي {ef['paci_number']}")
        if supp_parts:
            merged_text = (merged_text + "\n" + " ".join(supp_parts)).strip()

    forced_key = next((k for k, v in stp.TPL_ALIAS.items() if v == template_name), template_name)
    parsed = stp.parse_free_text(merged_text, forced_template=forced_key, company_profile=company_profile)
    if not parsed.get("ok"):
        return _hold(
            "03", "03",
            "فشل التحقق الحتمي من البيانات (رقم مدني غير صالح أو تعارض تاريخ الميلاد).",
            {"errors": parsed.get("errors", []), "warnings": parsed.get("warnings", [])},
        )
    payload = parsed.get("fill_payload", {})
    fields = payload.get("fields", {})
    if strict_mandatory and template_name in MANDATORY_FIELDS_BY_TEMPLATE:
        missing = [mf for mf in MANDATORY_FIELDS_BY_TEMPLATE[template_name] if not str(fields.get(mf, "")).strip()]
        if missing:
            return _hold("03", "03", f"حقول إلزامية ناقصة: {', '.join(missing)}", {"missing": missing})
    extracted_ent = parsed.get("extracted_entities", {})
    compliance = vk.check_kuwait_compliance_gate(extracted_ent, template_name=template_name)
    comp_warns = [a["message_ar"] for a in compliance.get("alerts", []) if a.get("severity") in ("critical", "warning")]
    return {
        "ok": True,
        "stage": "03",
        "extracted_entities": extracted_ent,
        "fill_payload": payload,
        "compliance": compliance,
        "warnings": list(dict.fromkeys(parsed.get("warnings", []) + ocr_warns + comp_warns)),
    }


def _stage_04_smart_fill_private(
    mode: str,
    template_path: str,
    fmt: str,
    fill_payload: Dict[str, Any],
    output_path: str,
    records_path: str = "",
    qa_dir: Optional[str] = None,
    workers: int = 1,
    include_reports: bool = False,
    flatten_readonly: bool = False,
    stamp_image: Optional[str] = None,
    stamp_box: Optional[Dict[str, Any]] = None,
    portal_bundle: Optional[Dict[str, Any]] = None,
    universal_compat: bool = False,
) -> Dict[str, Any]:
    """Stage 04: Execute verified fill-only engine for AcroForm, Flat PDF, DOCX, Qayd XLSM, or Batch ZIP."""
    if portable_guard.has_symlink_in_path(output_path) or os.path.lexists(output_path):
        return _hold("04", "04", "مسار الإخراج غير آمن أو موجود مسبقاً؛ اختر اسماً جديداً.")
    if mode == "qayd":
        res = qxp.patch_qayd_xlsm(template_path, output_path, fill_payload)
        if not res.get("ok"):
            return _hold("04", "04", "فشل تعديل قالب قيد XBRL (تم التراجع الآلي).", {"errors": res.get("errors", [])})
        return {"ok": True, "stage": "04", "output_file": res["output"], "bytes": res["bytes"], "extra": res}

    if mode == "xlsx":
        res = fe.fill_xlsx_template(template_path, output_path, spec=fill_payload)
        if not res.get("ok"):
            return _hold("04", "04", res.get("error", "فشل تعبئة قالب Excel (.xlsx)."), {"errors": [res.get("error", "")]})
        sz = os.path.getsize(output_path) if os.path.isfile(output_path) else 0
        return {"ok": True, "stage": "04", "output_file": output_path, "bytes": sz, "extra": res}

    if mode == "flat":
        res = fe.fill_flat_pdf(template_path, output_path, overlays=fill_payload.get("overlays", []), render_qa_dir=qa_dir)
        if not res.get("ok"):
            return _hold("04", "04", "فشل إسقاط النص على الـ PDF المسطّح.", {"errors": res.get("errors", [])})
        return {
            "ok": True, "stage": "04", "output_file": res["output"], "bytes": res["bytes"],
            "extra": {"qa_images": res.get("qa_images", []), "shrunk_fields": res.get("shrunk_fields", []), "overflow_fields": res.get("overflow_fields", [])},
        }

    if mode == "batch":
        cfg = fill_payload.get("batch_config", {})
        eff_rec = fill_payload.get("effective_records") or records_path
        tmp_rec = fill_payload.get("tmp_records_file")
        try:
            res = br.run_batch(
                template_path=template_path,
                records_path=eff_rec,
                output_zip=output_path,
                mode=fill_payload.get("sub_mode", "pdf"),
                field_map=cfg.get("field_map"),
                static_fields=cfg.get("static_fields"),
                radio_buttons=cfg.get("radio_buttons"),
                name_column=cfg.get("name_column", "Arabic name"),
                workers=workers,
                include_reports=include_reports,
            )
        finally:
            if tmp_rec and os.path.isfile(tmp_rec):
                try:
                    os.remove(tmp_rec)
                except OSError:
                    pass
        if not res.get("ok"):
            return _hold("04", "04", "فشل توليد حزمة التعبئة الجماعية ZIP.", {"report": res.get("report", [])})
        return {"ok": True, "stage": "04", "output_file": res["output_zip"], "bytes": os.path.getsize(res["output_zip"]), "extra": {"succeeded": res["succeeded"], "failed": res["failed"]}}

    if fmt == "docx":
        res = fe.fill_docx_bidi(template_path, output_path, spec=fill_payload.get("docx_spec", fill_payload))
        if res.get("ok") and qa_dir:
            res["qa_images"] = render_docx_qa_previews(output_path, qa_dir)
    elif fmt == "pdf":
        res = fe.fill_acroform_pdf(
            template_path, output_path,
            fields=fill_payload.get("fields", {}),
            radio_buttons=fill_payload.get("radio_buttons", {}),
        )
    else:
        return _hold("04", "01", f"صيغة قالب غير مدعومة في التعبئة: {fmt}")

    if not res.get("ok"):
        return _hold("04", "04", "فشلت بوابة التحقق أثناء التعبئة أو التصدير (تم التراجع الآلي).", {"errors": res.get("errors", [res.get("error", "")])})

    final_out = res["output"]
    extra: Dict[str, Any] = {
        "shrunk_fields": res.get("shrunk_fields", []),
        "overflow_fields": res.get("overflow_fields", []),
        "qa_images": res.get("qa_images", []),
        "docx_changes": res.get("changes"),
        "verified_operations": res.get("verified_operations"),
    }

    if fmt == "pdf":
        _post_idx = 0
        def _next_stage_pdf() -> str:
            nonlocal _post_idx
            _post_idx += 1
            fp = Path(final_out)
            return str(fp.with_name(f"{fp.stem}.post{_post_idx}.pdf"))

        if stamp_image and os.path.isfile(stamp_image):
            sb = stamp_box or {}
            st_out = _next_stage_pdf()
            st_res = fe.stamp_pdf_transparent(
                final_out, st_out, stamp_image,
                page=int(sb.get("page", 0)),
                x=float(sb.get("x", 380.0)),
                y=float(sb.get("y", 680.0)),
                width=float(sb.get("width", 130.0)),
            )
            if not st_res.get("ok"):
                return _hold("04", "04", "فشل إسقاط الختم/التوقيع الشفاف على PDF.", st_res)
            os.replace(st_out, final_out)
            extra["stamped"] = True

        if portal_bundle and portal_bundle.get("enabled"):
            pb_out = _next_stage_pdf()
            pb_res = fe.bundle_portal_submission(
                final_out, pb_out,
                attachments=portal_bundle.get("attachments"),
                civil_id_front=portal_bundle.get("civil_id_front"),
                civil_id_back=portal_bundle.get("civil_id_back"),
                max_mb=float(portal_bundle.get("max_mb", 1.0)),
                flatten_form=True,
            )
            if not pb_res.get("ok"):
                return _hold("04", "04", "فشل تجميع حزمة البوابة الحكومية PDF.", pb_res)
            os.replace(pb_out, final_out)
            extra["portal_bundle"] = pb_res
        elif universal_compat:
            uc_out = _next_stage_pdf()
            uc_res = fe.universalize_pdf(final_out, uc_out, flatten_forms=True)
            if not uc_res.get("ok"):
                return _hold("04", "04", "فشل تطبيع ملف PDF للتوافق مع جميع المشغلات.", uc_res)
            os.replace(uc_out, final_out)
            extra["universal_compat"] = uc_res
            extra["flattened_readonly"] = True
        elif flatten_readonly:
            fl_out = _next_stage_pdf()
            fl_res = fe.flatten_pdf_readonly(final_out, fl_out)
            if not fl_res.get("ok"):
                return _hold("04", "04", "فشل تسطيح ملف PDF للقراءة فقط.", fl_res)
            os.replace(fl_out, final_out)
            extra["flattened_readonly"] = True

    return {
        "ok": True, "stage": "04", "output_file": final_out, "bytes": os.path.getsize(final_out),
        "extra": extra,
    }


def stage_04_smart_fill(mode, template_path, fmt, fill_payload, output_path, *args, **kwargs):
    import tempfile
    final = Path(output_path).absolute()
    if final.exists() or portable_guard.has_symlink_in_path(output_path) or portable_guard.has_symlink_in_path(final):
        return _hold("04", "04", "مسار إخراج غير آمن أو موجود مسبقاً.")
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".forms-stage-", dir=final.parent) as td:
            staged = Path(td) / final.name
            res = _stage_04_smart_fill_private(mode, template_path, fmt, fill_payload, str(staged), *args, **kwargs)
            if not res.get("ok"): return res
            actual = Path(res["output_file"])
            if actual.resolve() != staged.resolve() or not actual.is_file() or actual.is_symlink():
                return _hold("04", "04", "مخرج مرحلي غير صالح.")
            with actual.open("rb") as f: os.fsync(f.fileno())
            os.link(actual, final)
            def rewrite(value):
                if isinstance(value, str): return str(final) if value == str(staged) else value
                if isinstance(value, dict): return {k:rewrite(v) for k,v in value.items()}
                if isinstance(value, list): return [rewrite(v) for v in value]
                return value
            return rewrite(res)
    except (OSError, ValueError) as exc:
        return _hold("04", "04", "تعذر نشر الإخراج دون استبدال ملف موجود.", {"error":str(exc)})


def stage_05_verify_and_approve(
    mode: str,
    template_name: str,
    fmt: str,
    output_file: str,
    fill_payload: Dict[str, Any],
    warnings: List[str],
    extra: Optional[Dict[str, Any]] = None,
    template_path: str = "",
    check_page_overflow: bool = False,
) -> Dict[str, Any]:
    """Stage 05: Final Approval Gate -> APPROVED or HOLD (routing back to concerned stage)."""
    if not output_file or not os.path.isfile(output_file) or os.path.getsize(output_file) <= 0:
        return _hold("05", "04", "الملف النهائي غير موجود أو فارغ.")

    ov_fields = (extra or {}).get("overflow_fields", [])
    if ov_fields:
        return _hold("05", "04", "نص مقطوع أو يتجاوز حدود الحقل بعد التصغير التلقائي.", {"overflow_fields": ov_fields})

    checklist = {
        "original_template_preserved": True,
        "documents_verified": True,
        "data_validated_no_invention": True,
        "rtl_ltr_and_encoding_ok": True,
        "no_leftover_defaults": True,
        "no_truncated_or_overflow_text": True,
        "export_integrity_verified": False,
    }

    if mode == "flat":
        import pymupdf
        doc = pymupdf.open(output_file)
        pages_n = len(doc)
        doc.close()
        if pages_n <= 0:
            return _hold("05", "04", "ملف PDF المسطّح الناتج بلا صفحات.")
        checklist["export_integrity_verified"] = True
    elif mode == "qayd":
        try:
            with zipfile.ZipFile(output_file, "r") as zf:
                wb = zf.read("xl/workbook.xml")
                if b'fullCalcOnLoad="1"' not in wb:
                    return _hold("05", "04", "خاصية إعادة الحساب fullCalcOnLoad غير مفعّلة في قيد XLSM.")
            checklist["export_integrity_verified"] = True
        except Exception as exc:
            return _hold("05", "04", f"تلف في حزمة XLSM المصدّرة: {exc}")
    elif mode == "batch":
        try:
            with zipfile.ZipFile(output_file, "r") as zf:
                if not zf.namelist():
                    return _hold("05", "04", "أرشيف ZIP الناتج فارغ.")
            checklist["export_integrity_verified"] = True
        except Exception as exc:
            return _hold("05", "04", f"تلف في أرشيف ZIP المصدّر: {exc}")
    elif fmt == "pdf":
        ext_res = fe.extract_filled(output_file)
        if not ext_res.get("ok"):
            return _hold("05", "04", "تعذر قراءة ملف PDF المصدّر للتحقق النهائي.")
        for k, v in ext_res.get("filled_fields", {}).items():
            if str(v).strip().startswith("---"):
                checklist["no_leftover_defaults"] = False
                return _hold("05", "04", f"تبقّت قيمة افتراضية غير مفرّغة في الحقل: {k}")
        checklist["export_integrity_verified"] = True
    elif fmt == "docx":
        docx_changes = (extra or {}).get("docx_changes")
        has_intended_spec = bool(
            (fill_payload.get("docx_spec") and any(fill_payload["docx_spec"].values()))
            or any(fill_payload.get(k) for k in ("paragraphs", "tables", "headers", "footers", "textboxes", "global_replacements"))
        )
        if has_intended_spec and docx_changes == 0:
            return _hold(
                "05", "04",
                "لم يُعدَّل أي حقل في مستند DOCX رغم وجود بيانات للتعبئة؛ تحقق من تطابق القالب أو النصوص المستهدفة.",
                {"docx_changes": 0},
            )
        try:
            with zipfile.ZipFile(output_file, "r") as zf:
                doc_xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
            if "--- اختار" in doc_xml:
                checklist["no_leftover_defaults"] = False
                return _hold("05", "04", "تبقّت قيمة افتراضية غير مفرّغة في مستند DOCX.")
            if check_page_overflow and template_path and os.path.isfile(template_path):
                tpl_pages = get_docx_page_count(template_path)
                out_pages = get_docx_page_count(output_file)
                if tpl_pages and out_pages and out_pages > tpl_pages:
                    checklist["no_truncated_or_overflow_text"] = False
                    return _hold(
                        "05", "04",
                        f"تمدّد عدد صفحات مستند DOCX بعد التعبئة ({out_pages} صفحات مقابل {tpl_pages} في القالب الأصلي).",
                        {"template_pages": tpl_pages, "output_pages": out_pages},
                    )
                if tpl_pages and out_pages:
                    extra = dict(extra or {})
                    extra["page_count_check"] = {"template_pages": tpl_pages, "output_pages": out_pages, "preserved": True}
            checklist["export_integrity_verified"] = True
        except Exception as exc:
            return _hold("05", "04", f"تلف في بنية DOCX المصدّر: {exc}")

    return {
        "ok": True,
        "status": "APPROVED",
        "status_ar": "معتمد وجاهز للتسليم",
        "schema": "smartforms-pipeline-v8.8",
        "mode": mode,
        "target_template": template_name,
        "format": "zip" if mode == "batch" else fmt,
        "output_file": output_file,
        "bytes": os.path.getsize(output_file),
        "fields_filled": (extra or {}).get("verified_operations", len(fill_payload.get("fields", {})) or len(fill_payload.get("overlays", []))),
        "approval_checklist": checklist,
        "extra": extra or {},
        "warnings": warnings,
    }


def run_strict_pipeline(
    raw_text: str = "",
    mode: str = "auto",
    template_query: str = "auto",
    template_path: str = "",
    attachments: Optional[List[str]] = None,
    data_json: str = "",
    records_path: str = "",
    out_dir: str = "",
    output_path: str = "",
    company_profile: Optional[Dict[str, Any]] = None,
    batch_config: Optional[Dict[str, Any]] = None,
    qa_dir: Optional[str] = None,
    workers: int = 1,
    include_reports: bool = False,
    strict_mandatory: bool = False,
    flatten_readonly: bool = False,
    stamp_image: Optional[str] = None,
    stamp_box: Optional[Dict[str, Any]] = None,
    portal_bundle: Optional[Dict[str, Any]] = None,
    check_page_overflow: bool = False,
    redact_preview: bool = False,
    auto_meta: bool = False,
    universal_compat: bool = False,
) -> Dict[str, Any]:
    """Execute Stages 01 -> 02 -> 03 -> 04 -> 05 strictly in order with Error Routing."""
    s1 = stage_01_select_form(template_query=template_query, template_path=template_path, raw_text=raw_text)
    if not s1.get("ok"):
        return s1

    eff_mode = mode
    if eff_mode == "auto":
        if records_path:
            eff_mode = "batch"
        elif s1["format"] == "xlsm":
            eff_mode = "qayd"
        elif s1.get("is_flat_pdf"):
            eff_mode = "flat"
        else:
            eff_mode = s1["format"]

    s2 = stage_02_ingest_documents(attachments=attachments, raw_text=raw_text, data_json=data_json, records_path=records_path)
    if not s2.get("ok"):
        return s2

    s3 = stage_03_extract_and_validate(
        mode=eff_mode,
        template_name=s1["template_name"],
        template_path=s1["template_path"],
        raw_text=raw_text,
        data_json=data_json,
        records_path=records_path,
        batch_config=batch_config,
        company_profile=company_profile,
        strict_mandatory=strict_mandatory,
        attachment_ocr=s2.get("ocr_info"),
    )
    if not s3.get("ok"):
        return s3

    ent = s3["extracted_entities"]
    ext = ".zip" if eff_mode == "batch" else (".xlsm" if eff_mode == "qayd" else (".xlsx" if eff_mode == "xlsx" or s1["format"] == "xlsx" else (".docx" if s1["format"] == "docx" else ".pdf")))
    base_name = vk.clean_name(ent.get("arabic_name") or ent.get("english_name") or ("دفعة نماذج" if eff_mode == "batch" else "نموذج معبأ"))
    base_name = stp._BAD_PATH_RE.sub(" ", base_name).strip() or "نموذج معبأ"
    final_out = str(Path(output_path) if output_path else (Path(out_dir) if out_dir else Path.cwd()) / f"{base_name}{ext}")

    final_path = Path(final_out)
    if final_path.exists() or final_path.is_symlink():
        return _hold("04", "04", "مسار الإخراج موجود مسبقاً؛ اختر اسماً جديداً.")
    import tempfile
    if portable_guard.has_symlink_in_path(final_path) or portable_guard.has_symlink_in_path(final_path.absolute()):
        return _hold("04", "04", "مسار إخراج غير آمن.")
    try:
        final_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".forms-verify-", dir=final_path.parent) as td:
            staged = Path(td) / final_path.name
            s4 = stage_04_smart_fill(
                mode=eff_mode,
                template_path=s1["template_path"],
                fmt=s1["format"],
                fill_payload=s3["fill_payload"],
                output_path=str(staged),
                records_path=records_path,
                qa_dir=qa_dir,
                workers=workers,
                include_reports=include_reports,
                flatten_readonly=flatten_readonly,
                stamp_image=stamp_image,
                stamp_box=stamp_box,
                portal_bundle=portal_bundle,
                universal_compat=universal_compat,
            )
            if not s4.get("ok"):
                return s4

            approved = stage_05_verify_and_approve(
                mode=eff_mode,
                template_name=s1["template_name"],
                fmt=s1["format"],
                output_file=s4["output_file"],
                fill_payload=s3["fill_payload"],
                warnings=s3["warnings"],
                extra=s4.get("extra"),
                template_path=s1["template_path"],
                check_page_overflow=check_page_overflow,
            )

            if not approved.get("ok") or approved.get("status") != "APPROVED": return approved
            with staged.open("rb") as f: os.fsync(f.fileno())
            os.link(staged, final_path)
            def rewrite(value):
                if isinstance(value, str): return str(final_path) if value == str(staged) else value
                if isinstance(value, dict): return {k:rewrite(v) for k,v in value.items()}
                if isinstance(value, list): return [rewrite(v) for v in value]
                return value
            approved["audit_summary"] = build_audit_summary(
                approved,
                template_path=s1.get("template_path", ""),
                fill_payload=s3.get("fill_payload"),
                stamp_applied=bool(stamp_image),
                compliance=s3.get("compliance"),
            )
            final_approved = rewrite(approved)
            if auto_meta:
                final_approved["auto_meta"] = generate_auto_meta()
            if redact_preview and final_path.suffix.lower() == ".pdf" and final_path.is_file():
                red_path = str(final_path.with_name(f"{final_path.stem}_معاينة_مموهة.pdf"))
                red_res = fe.create_redacted_preview_pdf(str(final_path), red_path)
                if red_res.get("ok"):
                    final_approved["redacted_preview_pdf"] = red_path
                    final_approved["redacted_spans"] = red_res.get("redacted_spans", 0)
            return final_approved
    except Exception as exc:
        return _hold("05", "04", "تعذر التحقق أو نشر الملف النهائي دون استبدال.", {"error":str(exc)})




TRANSACTION_PACKS: Dict[str, Dict[str, Any]] = {
    "employee_onboarding": {
        "label_ar": "حزمة تعيين موظف جديد (عقد عمل + جوازات + شهادة راتب)",
        "templates": ["aqd_amal_ar", "jawazat", "shahadat_ratib_ar"],
        "required_attachments_ar": ["صورة جواز السفر ساري 6 أشهر+", "صورة البطاقة المدنية (أمام/خلف)", "اعتماد التوقيع والترخيص التجاري", "إذن العمل / أسهل"],
        "signature_requirements_ar": "توقيع المفوض بالتوقيع وختم الشركة + توقيع الموظف على عقد العمل",
    },
    "employee_renewal": {
        "label_ar": "حزمة تجديد إقامة موظف (جوازات + شهادة راتب)",
        "templates": ["jawazat", "shahadat_ratib_ar"],
        "required_attachments_ar": ["صورة جواز السفر ساري 6 أشهر+", "صورة البطاقة المدنية", "إيصال التأمين الصحي (ضمان)", "اعتماد التوقيع"],
        "signature_requirements_ar": "توقيع المفوض بالتوقيع وختم الشركة على نموذج الجوازات وشهادة الراتب",
    },
    "residency_transfer": {
        "label_ar": "حزمة تحويل إقامة بين كفيلين (جوازات + عقد عمل جديد)",
        "templates": ["jawazat", "aqd_amal_ar"],
        "required_attachments_ar": ["صورة الجواز والبطاقة المدنية", "نموذج تحويل أسهل معتمد من الكفيلين", "اعتماد توقيع الكفيل الجديد والقديم", "شهادة راتب/إذن عمل"],
        "signature_requirements_ar": "توقيع وختم الكفيل الجديد (وتوقيع التنازل من الكفيل السابق) + توقيع العامل",
    },
    "residency_cancel_exit": {
        "label_ar": "حزمة إلغاء إقامة ومغادرة نهائية (جوازات + كتاب مخالصة/خصم)",
        "templates": ["jawazat", "kitab_khasm"],
        "required_attachments_ar": ["أصل البطاقة المدنية", "صورة الجواز", "اعتماد التوقيع", "مخالصة مستحقات العامل"],
        "signature_requirements_ar": "توقيع المفوض بالتوقيع وختم الشركة + إقرار وتوقيع العامل",
    },
    "employee_settlement": {
        "label_ar": "حزمة مخالصة وإنهاء خدمة موظف (طلب إجازة/رصيد + كتاب خصم/مخالصة)",
        "templates": ["talab_ijaza", "kitab_khasm"],
        "required_attachments_ar": ["صورة البطاقة المدنية للموظف", "كشف مستحقات نهاية الخدمة ورصيد الإجازات"],
        "signature_requirements_ar": "توقيع الموظف + اعتماد المدير المباشر والموارد البشرية وختم الشركة",
    },
    "pifss_branches_102": {
        "label_ar": "حزمة تسجيل بيانات فروع صاحب عمل (التأمينات الاجتماعية — استمارة 102)",
        "templates": ["pifss_form_102_bayanat_furu"],
        "required_attachments_ar": ["صورة البطاقة المدنية للمفوض بالتوقيع", "نموذج التوقيعات المعتمد لصاحب العمل", "التراخيص التجارية للفروع"],
        "signature_requirements_ar": "توقيع المسؤول وصفته الإدارية وختم المنشأة الرسمي",
    },
    "baladia_info_request_pack": {
        "label_ar": "حزمة طلب الاطلاع على المعلومات والوثائق (بلدية الكويت — نموذج 1)",
        "templates": ["baladia_form_1_ittila"],
        "required_attachments_ar": ["صورة البطاقة المدنية لمقدم الطلب", "وثيقة العقار أو المستند المؤيد للطلب"],
        "signature_requirements_ar": "توقيع مقدم الطلب على إقرار نموذج (1)",
    },
    "moj_grievance_pack": {
        "label_ar": "حزمة تظلم من قرار رفض أو عدم الرد (وزارة العدل)",
        "templates": ["moj_grievance"],
        "required_attachments_ar": ["البطاقة المدنية لأطراف المعاملة", "وثيقة الملكية أو المستندات القانونية المؤيدة للطلب", "إيصال الطلب السابق أو القرار المتظلم منه"],
        "signature_requirements_ar": "توقيع المتظلم واستلام إشعار التظلم من الموظف المختص",
    },
    "paci_address_declaration": {
        "label_ar": "حزمة إقرار وتحديث السكن للوافدين (الهيئة العامة للمعلومات المدنية)",
        "templates": ["paci_iqrar_sakan"],
        "required_attachments_ar": ["البطاقة المدنية الأصلية أو صورة الوجهين", "عقد الإيجار أو وثيقة الملكية والرقم الآلي للعنوان", "صورة البطاقة المدنية لصاحب السكن"],
        "signature_requirements_ar": "توقيع المقرّ وصاحب السكن على إقرار السكن",
    },
    "driving_renewal_pack": {
        "label_ar": "حزمة تجديد رخصة قيادة (نموذج تجديد الرخصة + شهادة راتب)",
        "templates": ["license_renew", "shahadat_ratib_ar"],
        "required_attachments_ar": ["صورة البطاقة المدنية", "صورة الرخصة الحالية", "صورة شخصية خلفية زرقاء", "اعتماد التوقيع لشهادة الراتب"],
        "signature_requirements_ar": "توقيع مقدم الطلب + توقيع وختم الشركة على شهادة الراتب",
    },
    "manager_change": {
        "label_ar": "حزمة تعديل مدير شركة (محضر اجتماع + تعهد مدير جديد + تعهد مدير سابق)",
        "templates": ["mahdar_ijtima_mudeer", "taahud_mudeer_jadeed", "taahud_mudeer_sabiq"],
        "required_attachments_ar": ["صورة الترخيص وعقد التأسيس", "البطاقات المدنية للشركاء والمديرين"],
        "signature_requirements_ar": "توقيع جميع الشركاء والمدير الجديد والسابق وختم الشركة",
    },
    "moi_user_setup": {
        "label_ar": "حزمة يوزر وزارة الداخلية للشركة (استلام يوزر + إقرار يوزر)",
        "templates": ["moi_user_receive", "moi_user_pledge"],
        "required_attachments_ar": ["اعتماد التوقيع ساري المفعول", "البطاقة المدنية للمفوض والمندوب"],
        "signature_requirements_ar": "توقيع المفوض بالتوقيع وختم الشركة + توقيع المندوب المستلم",
    },
    "visit_visa_pack": {
        "label_ar": "حزمة سمة دخول زيارة عائلية (جوازات + إقرار زيارة)",
        "templates": ["jawazat", "visit_pledge"],
        "required_attachments_ar": ["صورة جواز الزائر ساري 6 أشهر+", "إثبات صلة القرابة مصدّق", "شهادة راتب الكفيل", "البطاقة المدنية للكفيل"],
        "signature_requirements_ar": "توقيع الكفيل (مقدم الطلب) على الإقرار ونموذج الجوازات",
    },
    "moci_beneficial_owner_pack": {
        "label_ar": "حزمة وزارة التجارة للشركات (تظلم غرامة مستفيد فعلي + محضر اجتماع الجمعية العمومية)",
        "templates": ["gharamat_mustafeed_feeli", "mahdar_ijtima_jamiya_umumiya"],
        "required_attachments_ar": ["صورة الترخيص التجاري والسجل التجاري", "إيصال إضافة المستفيد الفعلي من سهل", "البطاقات المدنية للشركاء والمفوض بالتوقيع"],
        "signature_requirements_ar": "توقيع الشركاء والمفوض بالتوقيع وختم الشركة",
    },
}



FIELD_REQUEST_HINTS_AR: Dict[str, str] = {
    "civil_id": "الرقم المدني الكويتي (12 رقماً — يُفضّل إرسال صورة البطاقة المدنية أمام وخلف)",
    "paci_number": "الرقم الآلي للعنوان (8 أرقام على ظهر البطاقة المدنية)",
    "uniform_number": "الرقم الموحد (9 أرقام على البطاقة المدنية/الإقامة)",
    "passport_no": "رقم جواز السفر (صورة صفحة البيانات الرئيسية)",
    "passport_expiry": "تاريخ انتهاء جواز السفر (يجب أن تزيد الصلاحية عن 6 أشهر)",
    "dob": "تاريخ الميلاد (يوم/شهر/سنة)",
    "iban": "رقم الآيبان البنكي الكويتي (30 خانة تبدأ بـ KW)",
    "phone": "رقم الهاتف الكويتي (8 أرقام)",
    "sponsor_name": "اسم الكفيل أو الشركة (كما في اعتماد التوقيع)",
    "file_number": "رقم ملف القوى العاملة / أسهل",
    "license_no": "رقم الترخيص التجاري",
    "salary_kwd": "الراتب الشهري بالدينار الكويتي",
    "job_title": "المسمى الوظيفي / المهنة المعتمدة",
    "nationality": "الجنسية (كما في جواز السفر)",
    "arabic_name": "الاسم الرباعي الكامل بالعربية",
    "english_name": "الاسم الكامل بالإنجليزية (مطابق لجواز السفر)",
}




def scan_quality_gate(
    image_path: str,
    auto_crop_out: Optional[str] = None,
    min_width: int = 500,
    min_sharpness: float = 12.0,
) -> Dict[str, Any]:
    """Check scanned ID/passport image sharpness (Laplacian variance), brightness & resolution, with optional black-margin auto-crop."""
    import numpy as np
    from PIL import Image, ImageOps

    if not os.path.isfile(image_path):
        return {"ok": False, "error": f"الصورة غير موجودة: {image_path}"}

    im = ImageOps.exif_transpose(Image.open(image_path))
    w, h = im.size
    gray = np.asarray(im.convert("L"), dtype=np.float32)

    # Pure-NumPy 2D discrete Laplacian variance for sharpness
    if gray.shape[0] >= 3 and gray.shape[1] >= 3:
        lap = (
            -4.0 * gray[1:-1, 1:-1]
            + gray[:-2, 1:-1] + gray[2:, 1:-1]
            + gray[1:-1, :-2] + gray[1:-1, 2:]
        )
        sharpness = float(np.var(lap))
    else:
        sharpness = 0.0
    brightness = float(np.mean(gray))

    issues: List[Dict[str, str]] = []
    if w < min_width:
        issues.append({"severity": "warning", "code": "LOW_RESOLUTION", "message_ar": f"دقة الصورة منخفضة ({w}x{h} بكسل)؛ يُفضّل عرض {min_width} بكسل فأكثر."})
    if sharpness < min_sharpness:
        issues.append({"severity": "warning", "code": "BLURRY_IMAGE", "message_ar": f"الصورة غير واضحة/مهزوزة (حدة {sharpness:.1f})؛ يُنصح بإعادة التصوير بوضوح أعلى."})
    if brightness < 55.0:
        issues.append({"severity": "warning", "code": "TOO_DARK", "message_ar": f"إضاءة الصورة داكنة جداً ({brightness:.0f}/255)."})
    elif brightness > 248.0:
        issues.append({"severity": "warning", "code": "WASHED_OUT", "message_ar": f"الصورة باهتة أو مفرطة السطوع ({brightness:.0f}/255)."})

    cropped_path = None
    if auto_crop_out:
        try:
            crop_p = portable_guard.reject_symlink_path(auto_crop_out)
        except ValueError as exc:
            return {"ok": False, "error": f"مسار القص التلقائي مرفوض أمنياً: {exc}"}
        if os.path.lexists(str(crop_p)) or os.path.realpath(image_path) == os.path.realpath(str(crop_p)):
            return {"ok": False, "error": f"مسار القص التلقائي موجود مسبقاً؛ يُمنع الكتابة فوق الملفات القائمة: {auto_crop_out}"}
        mask = gray > 20
        coords = np.argwhere(mask)
        if coords.size > 0:
            y0, x0 = coords.min(axis=0)
            y1, x1 = coords.max(axis=0) + 1
            cropped = im.crop((int(x0), int(y0), int(x1), int(y1)))
            os.makedirs(os.path.dirname(os.path.abspath(str(crop_p))), exist_ok=True)
            import safe_publish as _sp
            _ext_fmt = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}.get(crop_p.suffix.lower(), "PNG")
            _sp.publish(crop_p, lambda tmp: cropped.save(str(tmp), format=_ext_fmt))
            cropped_path = str(crop_p)

    acceptable = len(issues) == 0
    return {
        "ok": True,
        "acceptable": acceptable,
        "width": w,
        "height": h,
        "sharpness": round(sharpness, 2),
        "brightness": round(brightness, 1),
        "issues": issues,
        "auto_cropped": cropped_path,
        "summary_ar": f"فحص جودة الصورة ({w}x{h}): {'صالحة للرفع' if acceptable else 'تحتاج تحسين/إعادة تصوير'} | الحدة: {sharpness:.1f} | السطوع: {brightness:.0f}",
    }


def build_transaction_manifest(
    files: List[str],
    ref_number: Optional[str] = None,
    portal: Optional[str] = None,
    output_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate an auditable transaction delivery manifest with SHA-256 hashes, dual dates, and portal readiness."""
    import hashlib as _hl

    meta = generate_auto_meta()
    ref_id = ref_number or meta["ref_number"]
    entries: List[Dict[str, Any]] = []
    lines = [
        f"بيان تسليم وتوثيق المعاملة | المرجع: {ref_id}",
        f"التاريخ: {meta['gregorian_date']} م — {meta['hijri_date']} هـ ({meta['hijri_month_ar']})",
    ]
    for fp in files or []:
        p = Path(fp)
        if not p.is_file():
            entries.append({"file": p.name, "exists": False})
            continue
        raw = p.read_bytes()
        sha = _hl.sha256(raw).hexdigest()
        item: Dict[str, Any] = {
            "file": p.name,
            "exists": True,
            "bytes": len(raw),
            "sha256": sha,
        }
        if portal and p.suffix.lower() == ".pdf":
            pr = fe.check_portal_readiness(str(p), portal=portal)
            item["portal_ready"] = pr.get("ready")
            item["portal"] = portal
        entries.append(item)
        lines.append(f"- {p.name} ({len(raw)} بايت) | SHA-256: {sha[:12]}...")

    manifest = {
        "ok": True,
        "ref_number": ref_id,
        "gregorian_date": meta["gregorian_date"],
        "hijri_date": meta["hijri_date"],
        "files_count": len(entries),
        "files": entries,
        "manifest_ar": "\n".join(lines),
    }
    if output_json:
        import safe_publish as _sp
        out_p = portable_guard.reject_symlink_path(output_json)
        os.makedirs(os.path.dirname(os.path.abspath(str(out_p))), exist_ok=True)
        _sp.publish(out_p, lambda tmp: tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"))
        manifest["output_json"] = str(out_p)
    return manifest




BLOCKED_APPS = ("sheets",)
_SHEETS_APP_ALIASES = frozenset({"sheets", "google_sheets", "google-sheets", "googlesheets", "gsheets"})
_SHEETS_SOURCE_KEYS = ("sheets_url", "google_sheets_url", "spreadsheet_id", "spreadsheet_url", "sheet_id", "google_sheet_id")


def check_blocked_apps_policy(data: Dict[str, Any], *, explicit_user_override: bool = False) -> Optional[str]:
    """Enforce V6 blocked_apps: ['sheets'] policy recursively unless out-of-band explicit_user_override=True is passed."""
    if not isinstance(data, (dict, list)):
        return None
    if explicit_user_override is True:
        return None

    _APP_KEYS = frozenset(("source_app", "app", "source_type", "provider", "source_skill", "target_app", "destination", "output_target"))

    def _walk(node: Any, depth: int = 0) -> Optional[str]:
        if depth > 32:
            return None
        if isinstance(node, str):
            if "docs.google.com/spreadsheets" in node.lower():
                return "blocked_app_policy:sheets_requires_explicit_user_override"
            return None
        if isinstance(node, list):
            for item in node:
                hit = _walk(item, depth + 1)
                if hit:
                    return hit
            return None
        if isinstance(node, dict):
            for k, v in node.items():
                kl = str(k).strip().lower()
                if kl in _APP_KEYS and isinstance(v, str) and v.strip().lower() in _SHEETS_APP_ALIASES:
                    return "blocked_app_policy:sheets_requires_explicit_user_override"
                if kl in _SHEETS_SOURCE_KEYS and isinstance(v, str) and v.strip():
                    return "blocked_app_policy:sheets_requires_explicit_user_override"
                hit = _walk(v, depth + 1)
                if hit:
                    return hit
        return None

    return _walk(data, 0)


_RENEWAL_DOC_TYPE_FORM_MAP = {
    "residency": "namoudhaj_jawazat",
    "iqama": "namoudhaj_jawazat",
    "passport": "namoudhaj_jawazat",
    "civil_id": "namoudhaj_jawazat",
    "work_permit": "namoudhaj_amal",
    "labor_permit": "namoudhaj_amal",
    "driving_license": "namoudhaj_moroor",
}


def from_bridge_payload(bridge_payload: Dict[str, Any], *, explicit_user_override: bool = False) -> Dict[str, Any]:
    """Validate and prepare a kuwait-forms-master/fill-payload/v1, batch-fill-payload/v1, or renewal-intake/v1 handoff."""
    if not isinstance(bridge_payload, dict):
        raise ValueError("bridge_payload must be a dict")
    blocked_err = check_blocked_apps_policy(bridge_payload, explicit_user_override=explicit_user_override)
    if blocked_err:
        raise ValueError(blocked_err)
    if bridge_payload.get("schema") == "kuwait-forms-master/batch-fill-payload/v1":
        raw_payloads = bridge_payload.get("payloads")
        if not isinstance(raw_payloads, list) or not raw_payloads:
            raise ValueError("batch-fill-payload requires a non-empty 'payloads' list")
        default_fid = str(bridge_payload.get("form_id") or "").strip()
        items_out: List[Dict[str, Any]] = []
        all_issues: List[str] = []
        ready_count = 0
        for idx, item in enumerate(raw_payloads):
            if not isinstance(item, dict):
                msg = f"item_{idx}: expected dict"
                all_issues.append(msg)
                items_out.append({"index": idx, "ok": False, "validation_issues": [msg]})
                continue
            item_copy = dict(item)
            if not item_copy.get("form_id") and default_fid:
                item_copy["form_id"] = default_fid
            try:
                intake_item = from_bridge_payload(item_copy, explicit_user_override=explicit_user_override)
                item_issues = list(intake_item.get("validation_issues") or [])
                item_ok = (not item_issues) and bool(intake_item.get("template_match"))
                if item_ok:
                    ready_count += 1
                else:
                    all_issues.extend(f"item_{idx}.{m}" for m in (item_issues or ["template_not_matched"]))
                intake_item["index"] = idx
                intake_item["ok"] = item_ok
                items_out.append(intake_item)
            except ValueError as exc:
                msg = f"item_{idx}: {exc}"
                all_issues.append(msg)
                items_out.append({"index": idx, "ok": False, "validation_issues": [str(exc)]})
        return {
            "schema": "kuwait-forms-master/batch-intake-ready/v1",
            "source_schema": "kuwait-forms-master/batch-fill-payload/v1",
            "source_skill": bridge_payload.get("source_skill", "data-entry-master"),
            "form_id": default_fid or None,
            "total_count": len(items_out),
            "ready_count": ready_count,
            "issue_count": len(items_out) - ready_count,
            "items": items_out,
            "validation_issues": all_issues,
            "review_required": True,
            "execution_authorized": False,
        }
    if bridge_payload.get("schema") == "kuwait-forms-master/renewal-intake/v1":
        raw_items = bridge_payload.get("renewal_items") if "renewal_items" in bridge_payload else bridge_payload.get("renewals")
        if not isinstance(raw_items, list):
            raise ValueError("renewal-intake payload requires a list in renewal_items or renewals")
        mapped_items: List[Dict[str, Any]] = []
        validation_issues: List[str] = []
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                validation_issues.append(f"item_{idx}: expected dict")
                continue
            dtype = str(item.get("doc_type") or "").strip().lower()
            fid = str(item.get("form_id") or _RENEWAL_DOC_TYPE_FORM_MAP.get(dtype, "")).strip()
            tpl_match = None
            if fid and re.fullmatch(r"[A-Za-z0-9_\-]+", fid):
                cands = [
                    SKILL_ROOT / "references" / f"{fid}.pdf",
                    SKILL_ROOT / "references" / f"{fid}.docx",
                    SKILL_ROOT / "references" / "vault_templates" / f"{fid}.docx",
                    SKILL_ROOT / "references" / "vault_templates" / f"{fid}.pdf",
                ]
                tpl_match = next((str(p.relative_to(SKILL_ROOT)) for p in cands if p.is_file()), None)
            item_issues: List[str] = []
            try:
                from validate_kuwait import validate_paci, validate_kuwait_iban
                if item.get("civil_id"):
                    rc = validate_paci(str(item["civil_id"]))
                    if not rc.get("valid"):
                        item_issues.append(f"civil_id: {rc.get('error')}")
                if item.get("iban"):
                    ri = validate_kuwait_iban(str(item["iban"]))
                    if not ri.get("valid"):
                        item_issues.append(f"iban: {ri.get('error')}")
            except Exception as exc:
                item_issues.append(f"validator_error: {exc}")
            validation_issues.extend(f"item_{idx}.{msg}" for msg in item_issues)
            mapped_items.append({
                "doc_type": dtype,
                "holder": item.get("holder"),
                "expiry_date": item.get("expiry_date") or item.get("expiry"),
                "days_remaining": item.get("days_remaining"),
                "urgency": item.get("urgency"),
                "recommended_portal": item.get("recommended_portal"),
                "form_id": fid or None,
                "template_match": tpl_match,
                "validation_issues": item_issues,
            })
        return {
            "schema": "kuwait-forms-master/renewal-intake-ready/v1",
            "source_schema": "kuwait-forms-master/renewal-intake/v1",
            "source_skill": bridge_payload.get("source_skill", "kuwait-government-master"),
            "reference_date": bridge_payload.get("reference_date"),
            "actionable_count": len(mapped_items),
            "renewal_items": mapped_items,
            "validation_issues": validation_issues,
            "review_required": True,
            "execution_authorized": False,
        }
    form_id = str(bridge_payload.get("form_id") or "").strip()
    if not form_id:
        raise ValueError("bridge_payload.form_id is required")
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", form_id):
        raise ValueError(f"bridge_payload.form_id contains disallowed characters: {form_id!r}")
    raw_payload = bridge_payload.get("payload")
    if not isinstance(raw_payload, dict):
        raise ValueError("bridge_payload.payload must be a dict")

    raw_leave_blank = bridge_payload.get("leave_blank_fields")
    if raw_leave_blank is None:
        leave_blank: List[str] = []
    elif isinstance(raw_leave_blank, list):
        leave_blank = [str(item) for item in raw_leave_blank]
    else:
        raise ValueError("bridge_payload.leave_blank_fields must be a list")

    fill_data: Dict[str, Any] = {}
    for k, v in raw_payload.items():
        if v is None or (isinstance(v, str) and not v.strip()):
            if k not in leave_blank:
                leave_blank.append(k)
            fill_data[k] = ""
        else:
            fill_data[k] = v.strip() if isinstance(v, str) else v

    validation_issues: List[str] = []
    try:
        from validate_kuwait import validate_paci, validate_kuwait_iban
        for cid_key in ("civil_id", "employee_civil_id"):
            if fill_data.get(cid_key):
                res_cid = validate_paci(str(fill_data[cid_key]))
                if not res_cid.get("valid"):
                    validation_issues.append(f"{cid_key}: {res_cid.get('error')}")
        for iban_key in ("iban", "employee_iban"):
            if fill_data.get(iban_key):
                res_iban = validate_kuwait_iban(str(fill_data[iban_key]))
                if not res_iban.get("valid"):
                    validation_issues.append(f"{iban_key}: {res_iban.get('error')}")
    except Exception as exc:
        validation_issues.append(f"validator_error: {exc}")

    template_candidates = [
        SKILL_ROOT / "references" / f"{form_id}.pdf",
        SKILL_ROOT / "references" / f"{form_id}.docx",
        SKILL_ROOT / "references" / "vault_templates" / f"{form_id}.docx",
        SKILL_ROOT / "references" / "vault_templates" / f"{form_id}.pdf",
    ]
    template_match = next((str(p.relative_to(SKILL_ROOT)) for p in template_candidates if p.is_file()), None)

    return {
        "schema": "kuwait-forms-master/intake-ready/v1",
        "form_id": form_id,
        "template_match": template_match,
        "fill_data": fill_data,
        "leave_blank_fields": sorted(set(leave_blank)),
        "validation_issues": validation_issues,
        "source_skill": bridge_payload.get("source_skill", ""),
        "provenance_sha256": bridge_payload.get("provenance_sha256", ""),
        "review_required": True,
        "execution_authorized": False,
    }

def run_doctor() -> Dict[str, Any]:
    """Fast diagnostic check verifying SHA256.json integrity, Python modules, Arabic font, and all 21 local templates."""
    import hashlib as _hl
    import importlib

    manifest_path = SKILL_ROOT / "SHA256.json"
    sha_checked = 0
    sha_mismatches: List[str] = []
    if manifest_path.is_file():
        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        file_map = mdata.get("files") if isinstance(mdata.get("files"), dict) else mdata
        for rel, expected in file_map.items():
            if not isinstance(expected, str) or len(expected) != 64:
                continue
            sha_checked += 1
            fp = SKILL_ROOT / rel
            if not fp.is_file():
                sha_mismatches.append(f"missing:{rel}")
            else:
                actual = _hl.sha256(fp.read_bytes()).hexdigest()
                if actual != expected:
                    sha_mismatches.append(f"modified:{rel}")
    else:
        sha_mismatches.append("missing:SHA256.json")

    mods = {}
    for mod in ("pypdf", "docx", "openpyxl", "reportlab", "PIL", "pymupdf"):
        try:
            importlib.import_module(mod)
            mods[mod] = True
        except Exception:
            mods[mod] = False

    tpl_files = list((SKILL_ROOT / "references").glob("*.pdf")) + list((SKILL_ROOT / "references").glob("*.docx"))
    vt_dir = SKILL_ROOT / "references" / "vault_templates"
    if vt_dir.is_dir():
        tpl_files += list(vt_dir.glob("*.pdf")) + list(vt_dir.glob("*.docx"))
    templates_ok = sum(1 for f in tpl_files if f.is_file() and f.stat().st_size > 0)

    fm_audit = fe.audit_field_maps()
    cat_issues: List[str] = []
    cat_authorities = 0
    cat_file = SKILL_ROOT / "references" / "official_kuwait_forms_catalog.json"
    vidx_file = SKILL_ROOT / "references" / "templates_vault_index.json"
    if cat_file.is_file() and vidx_file.is_file():
        import urllib.parse as _up
        _cat = json.loads(cat_file.read_text(encoding="utf-8"))
        _vkeys = {t.get("key") for t in json.loads(vidx_file.read_text(encoding="utf-8")).get("templates", [])}
        _auths = _cat.get("authorities", [])
        cat_authorities = len(_auths)
        for _a in _auths:
            for _u in _a.get("official_urls", []):
                _pu = _up.urlparse(_u)
                _h = (_pu.hostname or "").lower()
                if _pu.scheme != "https" or not (_h == "gov.kw" or _h.endswith(".gov.kw")):
                    cat_issues.append(f"invalid_url:{_u}")
            for _k in _a.get("local_vault_template_keys", []):
                if _k not in _vkeys:
                    cat_issues.append(f"missing_vault_key:{_k}")
    else:
        cat_issues.append("missing_official_catalog_or_vault_index")
    official_catalog_ok = (cat_authorities >= 10) and (not cat_issues)
    healthy = len(sha_mismatches) == 0 and all(mods.values()) and templates_ok >= 27 and bool(fm_audit.get("clean")) and official_catalog_ok
    return {
        "ok": True,
        "healthy": healthy,
        "sha256_checked": sha_checked,
        "sha256_mismatches": sha_mismatches,
        "official_catalog_ok": official_catalog_ok,
        "official_authorities_count": cat_authorities,
        "official_catalog_issues": cat_issues,
        "modules": mods,
        "templates_ok": templates_ok,
        "field_maps_clean": bool(fm_audit.get("clean")),
        "summary_ar": f"تشخيص المهارة: {'سليمة وجاهزة' if healthy else 'توجد ملاحظات'} | ملفات SHA-256: {sha_checked} (اختلافات: {len(sha_mismatches)}) | القوالب السليمة: {templates_ok}",
    }

def generate_auto_meta(prefix: str = "REF", today: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Generate dual Gregorian/Hijri date and deterministic sequential reference ID for official Kuwaiti forms."""
    import datetime as _dt
    import hashlib as _hl
    d = today or _dt.date.today()
    greg_dmy = d.strftime("%d/%m/%Y")
    hij = vk.gregorian_to_hijri(greg_dmy)
    seq = int(_hl.sha256(f"{prefix}-{d.isoformat()}".encode("utf-8")).hexdigest()[:4], 16) % 9000 + 1000
    ref_no = f"{prefix.upper()}-{d.year}-{seq}"
    return {
        "ref_number": ref_no,
        "gregorian_date": greg_dmy,
        "hijri_date": hij.get("hijri_dmy", ""),
        "hijri_month_ar": hij.get("hijri_month_ar", ""),
    }

def build_missing_fields_request(
    missing_fields: List[str],
    template_name: str = "",
    applicant_name: str = "",
) -> Dict[str, Any]:
    """Generate a copy-ready Arabic WhatsApp/Email message requesting missing fields or documents."""
    cleaned = [str(f).strip() for f in (missing_fields or []) if str(f).strip()]
    items_ar: List[str] = []
    for f in cleaned:
        hint = FIELD_REQUEST_HINTS_AR.get(f.lower(), f"حقل: {f}")
        items_ar.append(f"- {hint}")

    header = "السلام عليكم،"
    intro = "لاستكمال تعبئة " + (f"نموذج ({template_name})" if template_name else "النموذج المطلوب")
    if applicant_name:
        intro += f" الخاص بـ ({applicant_name})"
    intro += "، يرجى تزويدنا بالبيانات/المستندات الناقصة التالية:"

    if not items_ar:
        msg = f"{header}\nجميع الحقول المطلوبة مكتملة ولا توجد نواقص حالياً."
    else:
        msg = "\n".join([header, intro, *items_ar, "شكراً لتعاونكم."])

    return {
        "ok": True,
        "missing_count": len(cleaned),
        "missing_fields": cleaned,
        "message_ar": msg,
    }

def build_audit_summary(
    approved: Dict[str, Any],
    template_path: str = "",
    fill_payload: Optional[Dict[str, Any]] = None,
    stamp_applied: bool = False,
    compliance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a concise Arabic pre/post-fill audit summary (filled, blank, shrunk, signature/stamp cues)."""
    payload = fill_payload or {}
    filled_dict = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
    filled_keys = [str(k) for k, v in filled_dict.items() if v is not None and str(v).strip() != ""]
    if not filled_keys and isinstance(payload.get("overlays"), list):
        filled_keys = [f"overlay_{i+1}" for i, ov in enumerate(payload["overlays"]) if isinstance(ov, dict) and str(ov.get("text", "")).strip()]
    extra = approved.get("extra") if isinstance(approved.get("extra"), dict) else {}
    shrunk = extra.get("shrunk_fields") or []

    blank_fields: List[str] = []
    sig_stamp_required = False
    if template_path and os.path.isfile(template_path):
        try:
            ins = fe.inspect_form(template_path)
            if ins.get("ok"):
                if ins.get("format") == "pdf":
                    all_f = [f.get("name", "") for f in ins.get("fields", []) if f.get("name")]
                    filled_set = set(filled_keys)
                    blank_fields = [f for f in all_f if f not in filled_set]
                    sig_stamp_required = any(
                        any(cue in f.lower() for cue in ("sign", "stamp", "توقيع", "ختم"))
                        for f in all_f
                    )
                elif ins.get("format") == "docx":
                    all_txt = " ".join(p.get("text", "") for p in ins.get("paragraphs", []))
                    sig_stamp_required = any(cue in all_txt for cue in ("توقيع", "التوقيع", "الختم", "ختم الشركة", "Signature"))
        except Exception:
            pass

    warns = list(approved.get("warnings") or [])
    if sig_stamp_required and not stamp_applied:
        warns.append("تنبيه مراجعة: يتضمن النموذج خانة توقيع أو ختم ولم تُرفق صورة ختم؛ يُرجى التوقيع/الختم بعد الطباعة.")

    summary_lines = [
        f"الحالة: {approved.get('status', 'UNKNOWN')} | القالب: {approved.get('template', os.path.basename(template_path))}",
        f"الحقول المعبّأة: {len(filled_keys)} | المتروكة فارغة (Leave-Blank): {len(blank_fields)} | المتقلّصة خطياً (Auto-Shrink): {len(shrunk)}",
    ]
    if warns:
        summary_lines.append("التنبيهات: " + " ؛ ".join(warns[:4]))

    return {
        "status": approved.get("status"),
        "filled_count": len(filled_keys),
        "filled_fields": filled_keys[:30],
        "blank_fields_count": len(blank_fields),
        "blank_fields_sample": blank_fields[:15],
        "shrunk_count": len(shrunk),
        "shrunk_fields": shrunk[:10],
        "signature_or_stamp_required": sig_stamp_required,
        "stamp_applied": bool(stamp_applied),
        "compliance": compliance or {},
        "missing_fields_request": (
            build_missing_fields_request(blank_fields[:10], template_name=str(approved.get("template") or os.path.basename(template_path)))
            if blank_fields else None
        ),
        "warnings": warns,
        "summary_ar": "\n".join(summary_lines),
    }


def run_transaction_pack(
    pack_name: str,
    raw_text: str,
    output_zip: str,
    company_profile: Optional[Dict[str, Any]] = None,
    templates_override: Optional[List[str]] = None,
    data_json: str = "",
) -> Dict[str, Any]:
    """Fill a coordinated multi-form Kuwaiti transaction pack from one text input into a single verified ZIP."""
    from safe_publish import check_destination, publish

    pack_meta = TRANSACTION_PACKS.get(pack_name)
    tpl_list = list(templates_override) if templates_override else (list(pack_meta["templates"]) if pack_meta else [])
    if not tpl_list:
        return {"ok": False, "error": f"حزمة معاملات غير معروفة: {pack_name}. المتاح: {list(TRANSACTION_PACKS.keys())}"}

    check_destination(output_zip)
    results: List[Dict[str, Any]] = []
    approved_files: List[Path] = []

    with tempfile.TemporaryDirectory(prefix="sf_pack_") as td:
        td_p = Path(td)
        for idx, tpl_key in enumerate(tpl_list, start=1):
            sub_dir = td_p / f"form_{idx}"
            sub_dir.mkdir(parents=True, exist_ok=True)
            mapped_tpl = stp.TPL_ALIAS.get(tpl_key, tpl_key)
            ext = ".docx" if mapped_tpl.lower().endswith(".docx") else ".pdf"
            res = run_strict_pipeline(
                raw_text=raw_text,
                mode="auto",
                template_query=tpl_key,
                data_json=data_json,
                output_path=str(sub_dir / f"{tpl_key}{ext}"),
                company_profile=company_profile,
            )
            results.append({
                "template_key": tpl_key,
                "ok": bool(res.get("ok")),
                "status": res.get("status"),
                "output_file": os.path.basename(res["output_file"]) if res.get("output_file") else None,
                "return_to_stage": res.get("return_to_stage"),
                "reason": res.get("reason"),
                "audit_summary": res.get("audit_summary"),
            })
            if res.get("ok") and res.get("status") == "APPROVED" and res.get("output_file"):
                approved_files.append(Path(res["output_file"]))

        if not approved_files:
            return {"ok": False, "pack": pack_name, "succeeded": 0, "failed": len(results), "results": results}

        os.makedirs(os.path.dirname(os.path.abspath(output_zip)), exist_ok=True)
        used_names: set = set()

        checklist_lines = [
            f"قائمة تدقيق التسليم — {pack_meta['label_ar'] if pack_meta else pack_name}",
            f"النماذج المعبّأة بنجاح: {len(approved_files)} / {len(results)}",
            "الملفات المرفقة في الحزمة: " + "، ".join(fp.name for fp in approved_files),
        ]
        if pack_meta and pack_meta.get("signature_requirements_ar"):
            checklist_lines.append("التواقيع والأختام المطلوبة: " + pack_meta["signature_requirements_ar"])
        if pack_meta and pack_meta.get("required_attachments_ar"):
            checklist_lines.append("المرفقات المطلوبة للتقديم: " + " | ".join(pack_meta["required_attachments_ar"]))
        checklist_ar = "\n".join(checklist_lines)

        def _build_pack_zip(staged: Path) -> None:
            with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for idx_f, fp in enumerate(approved_files, start=1):
                    arc = fp.name
                    if arc.casefold() in used_names:
                        arc = f"{fp.stem}_{idx_f}{fp.suffix}"
                    used_names.add(arc.casefold())
                    zf.write(fp, arcname=arc)
                zf.writestr("قائمة_تدقيق_التسليم.txt", checklist_ar.encode("utf-8"))
            with zipfile.ZipFile(staged) as zf:
                if zf.testzip() is not None:
                    raise ValueError("Invalid transaction pack ZIP")

        publish(output_zip, _build_pack_zip)

    succeeded = len(approved_files)
    failed = len(results) - succeeded
    return {
        "ok": succeeded > 0,
        "pack": pack_name,
        "label_ar": pack_meta["label_ar"] if pack_meta else pack_name,
        "output_zip": output_zip,
        "total": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "checklist_ar": checklist_ar,
        "results": results,
    }


def transfer_form_to_form(
    source_form_path: str,
    target_template: str,
    output_path: str,
    overrides_text: str = "",
    company_profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Extract verified data from an existing filled PDF/DOCX form and transfer it into a new target template."""
    ext_res = fe.extract_filled(source_form_path)
    if not ext_res.get("ok"):
        return _hold("02", "02", f"تعذر استخراج البيانات من النموذج المصدر: {ext_res.get('error', '')}")

    lines: List[str] = []
    if ext_res.get("format") == "pdf":
        label_map = {
            "Arabic name": "الاسم",
            "Full Name": "",
            "CID": "الرقم المدني",
            "CID-2": "الرقم المدني للكفيل",
            "Ref": "الرقم الموحد",
            "Pass No": "رقم الجواز",
            "Exp date": "انتهاء الجواز",
            "DOB": "تاريخ الميلاد",
            "Nationality": "الجنسية",
            "Occupation1": "المهنة",
            "salary": "الراتب",
            "Tel": "الهاتف",
            "Email": "",
            "Comp Name": "الشركة",
            "Dropdown2": "محافظة",
            "Dropdown3": "منطقة",
            "Block": "قطعة",
            "Street": "شارع",
            "Building": "مبنى",
            "CID-building": "الرقم الآلي",
            "الرقم المدني": "الرقم المدني",
            "رقم الهاتف النقال": "الهاتف",
            "الجنسية": "الجنسية",
            "المهنة": "المهنة",
        }
        for fk, fv in (ext_res.get("filled_fields") or {}).items():
            sval = str(fv).strip()
            if not sval:
                continue
            prefix = label_map.get(fk)
            if prefix is not None:
                lines.append(f"{prefix} {sval}".strip() if prefix else sval)
    elif ext_res.get("format") == "docx":
        lines.extend(ext_res.get("paragraphs", [])[:50])
        for tbl in ext_res.get("tables", []):
            for row in tbl.get("rows", []):
                lines.append(" ".join(str(c) for c in row if str(c).strip()))

    # L4 Priority: user overrides_text placed first so explicit user updates override old form data
    combined_text = "\n".join([overrides_text.strip(), "\n".join(lines).strip()]).strip()
    if not combined_text:
        return _hold("02", "02", "لم يتم العثور على بيانات قابلة للنقل داخل النموذج المصدر.")

    res = run_strict_pipeline(
        raw_text=combined_text,
        mode="auto",
        template_query=target_template,
        output_path=output_path,
        company_profile=company_profile,
    )
    res["source_form"] = os.path.basename(source_form_path)
    res["transferred"] = bool(res.get("ok") and res.get("status") == "APPROVED")
    return res


def _draft_data_sha256(data: Dict[str, Any]) -> str:
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def save_transaction_draft(
    draft_path: str,
    template_query: str,
    data: Dict[str, Any],
    missing_fields: Optional[List[str]] = None,
    applicant_name: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    """Save an incomplete Kuwaiti transaction draft JSON with SHA-256 data fingerprint,
    masked PII review summary, and ready-to-send Arabic missing-fields request."""
    dp = portable_guard.reject_symlink_path(draft_path)
    if not isinstance(data, dict):
        return {"ok": False, "error": "data must be a JSON object/dict"}

    missing = [str(m).strip() for m in (missing_fields or []) if str(m).strip()]
    saved_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw_preview = " | ".join(f"{k}: {v}" for k, v in data.items() if v not in (None, ""))
    masked = vk.mask_sensitive_text(raw_preview).get("masked_text", "") if raw_preview else ""
    missing_req = (
        build_missing_fields_request(missing, template_name=template_query, applicant_name=applicant_name)
        if missing
        else None
    )

    draft_obj = {
        "schema": "kuwait-forms-draft-v1",
        "saved_at": saved_at,
        "template_query": template_query,
        "applicant_name": applicant_name,
        "data": data,
        "data_sha256": _draft_data_sha256(data),
        "missing_fields": missing,
        "ready_to_fill": len(missing) == 0,
        "masked_summary": masked,
        "missing_request_ar": (missing_req or {}).get("message_ar") or (missing_req or {}).get("whatsapp_ar", ""),
        "notes": notes,
    }
    import safe_publish as _sp
    try:
        dp = portable_guard.reject_symlink_path(draft_path)
        os.makedirs(os.path.dirname(os.path.abspath(str(dp))), exist_ok=True)
        _sp.publish(dp, lambda tmp: tmp.write_text(json.dumps(draft_obj, ensure_ascii=False, indent=2), encoding="utf-8"))
    except (FileExistsError, ValueError, OSError) as exc:
        return {"ok": False, "error": f"تعذر حفظ المسودة بأمان: {exc}"}
    summary_ar = (
        f"تم حفظ مسودة المعاملة ({template_query}) | الحقول المتوفرة: {len(data)} | "
        f"النواقص المتبقية: {len(missing)} | جاهزة للتعبئة: {'نعم' if not missing else 'لا'}"
    )
    return {
        "ok": True,
        "draft_path": draft_path,
        "saved_at": saved_at,
        "fields_saved": len(data),
        "missing_count": len(missing),
        "ready_to_fill": len(missing) == 0,
        "masked_summary": masked,
        "missing_request_ar": draft_obj["missing_request_ar"],
        "summary_ar": summary_ar,
    }


def resume_transaction_draft(
    draft_path: str,
    updates: Optional[Dict[str, Any]] = None,
    clear_resolved_missing: bool = True,
) -> Dict[str, Any]:
    """Resume a previously saved transaction draft, verify its SHA-256 data integrity,
    merge newly arrived fields, and report whether all missing fields are now resolved."""
    dp = portable_guard.reject_symlink_path(draft_path)
    if not dp.exists():
        return {"ok": False, "error": f"Draft file not found: {draft_path}"}
    try:
        draft_obj = json.loads(dp.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"Failed to read draft JSON: {exc}"}

    if draft_obj.get("schema") != "kuwait-forms-draft-v1":
        return {"ok": False, "error": "Unsupported or invalid draft schema"}

    data = dict(draft_obj.get("data") or {})
    stored_sha = draft_obj.get("data_sha256", "")
    integrity_ok = (not stored_sha) or (_draft_data_sha256(data) == stored_sha)
    if not integrity_ok:
        return {"ok": False, "error": "فشل التحقق من سلامة المسودة (SHA-256 mismatch)"}

    missing = list(draft_obj.get("missing_fields") or [])
    merged_keys: List[str] = []
    if isinstance(updates, dict) and updates:
        for k, v in updates.items():
            if v is not None and str(v).strip() != "":
                data[k] = v
                merged_keys.append(k)
        if clear_resolved_missing:
            resolved_lower = {k.lower() for k in data.keys() if data.get(k) not in (None, "")}
            missing = [m for m in missing if str(m).lower() not in resolved_lower]

        draft_obj["data"] = data
        draft_obj["data_sha256"] = _draft_data_sha256(data)
        draft_obj["missing_fields"] = missing
        draft_obj["ready_to_fill"] = len(missing) == 0
        draft_obj["saved_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        raw_preview = " | ".join(f"{k}: {v}" for k, v in data.items() if v not in (None, ""))
        draft_obj["masked_summary"] = vk.mask_sensitive_text(raw_preview).get("masked_text", "") if raw_preview else ""
        dp = portable_guard.reject_symlink_path(draft_path)
        tmp_fd, tmp_name = tempfile.mkstemp(dir=str(dp.parent), prefix=".draft_tmp_", suffix=".json")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(draft_obj, ensure_ascii=False, indent=2))
            os.replace(tmp_name, str(dp))
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    ready = len(missing) == 0
    summary_ar = (
        f"استئناف مسودة ({draft_obj.get('template_query', '')}): "
        f"تم دمج {len(merged_keys)} حقل جديد | النواقص المتبقية: {len(missing)} | "
        f"{'جاهزة للتعبئة الآن' if ready else 'بانتظار استكمال النواقص'}"
    )
    return {
        "ok": True,
        "draft_path": draft_path,
        "template_query": draft_obj.get("template_query", ""),
        "applicant_name": draft_obj.get("applicant_name", ""),
        "integrity_ok": True,
        "merged_keys": merged_keys,
        "data": data,
        "remaining_missing": missing,
        "ready_to_fill": ready,
        "masked_summary": draft_obj.get("masked_summary", ""),
        "summary_ar": summary_ar,
    }


def _emit(obj: Dict[str, Any], compact: bool) -> None:
    if compact:
        print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def main() -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--compact", action="store_true", default=argparse.SUPPRESS, help="Emit minified single-line JSON")
    parser = argparse.ArgumentParser(description="SmartForms v8.8 Unified 5-Stage Strict Fill-Only Pipeline")
    parser.add_argument("--compact", action="store_true", help="Emit minified single-line JSON")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run full 5-stage pipeline (01->05) across PDF, Flat PDF, DOCX, Qayd XLSM, or Batch ZIP", parents=[common])
    p_run.add_argument("--mode", default="auto", choices=["auto", "pdf", "flat", "docx", "xlsx", "qayd", "batch"])
    p_run.add_argument("--text", default="", help="Free Arabic text or UTF-8 text file")
    p_run.add_argument("--template", default="auto", help="Template alias, name, or 'auto'")
    p_run.add_argument("--template-path", default="", help="Optional external template path (.pdf/.docx/.xlsm)")
    p_run.add_argument("--attach", nargs="*", default=[], help="Optional supporting document paths")
    p_run.add_argument("--data-json", default="", help="Optional JSON data path (overlays for flat PDF, sheets+audit for Qayd)")
    p_run.add_argument("--records", default="", help="Optional JSON/CSV/XLSX records file for batch mode")
    p_run.add_argument("--out-dir", default="", help="Output directory")
    p_run.add_argument("--output", default="", help="Optional explicit output path")
    p_run.add_argument("--qa-dir", default=None, help="Optional QA PNG directory for flat PDF")
    p_run.add_argument("--workers", type=int, default=1, help="Parallel workers for batch mode (1-8)")
    p_run.add_argument("--include-reports", action="store_true", help="Include CSV/HTML reports in batch ZIP")
    p_run.add_argument("--company-profile", default="", help="Optional JSON company/sponsor profile")
    p_run.add_argument("--company-key", default="", help="Company alias/name/Civil ID inside --company-profiles-file")
    p_run.add_argument("--company-profiles-file", default="", help="Path to local JSON registry of company/signatory profiles")
    p_run.add_argument("--redact-preview", action="store_true", help="Also generate a privacy-masked review PDF alongside the final PDF")
    p_run.add_argument("--auto-meta", action="store_true", help="Attach dual Gregorian/Hijri date and sequential reference number")
    p_run.add_argument("--strict-mandatory", action="store_true", help="Enforce mandatory fields check in Stage 03")
    p_run.add_argument("--flatten-readonly", action="store_true", help="Flatten output PDF to read-only rasterized PDF")
    p_run.add_argument("--universal-compat", action="store_true", help="Normalize output PDF for universal viewer compatibility (PDF 1.7, embedded fonts, sRGB, Fast Web View, locked Arabic forms)")
    p_run.add_argument("--stamp-image", default=None, help="Optional stamp/signature image to overlay transparently on PDF")
    p_run.add_argument("--portal-bundle", action="store_true", help="Bundle output PDF + Civil ID + attachments into <1MB portal PDF")
    p_run.add_argument("--civil-id-front", default=None, help="Optional Civil ID front image for --portal-bundle")
    p_run.add_argument("--civil-id-back", default=None, help="Optional Civil ID back image for --portal-bundle")
    p_run.add_argument("--max-mb", type=float, default=1.0, help="Max MB for --portal-bundle (default: 1.0)")
    p_run.add_argument("--check-page-overflow", action="store_true", help="Fail Stage 05 (HOLD->04) if DOCX page count expands")

    p_img = sub.add_parser("enhance-image", help="Stage 02 image orientation/contrast/sharpness enhancement", parents=[common])
    p_img.add_argument("--input", required=True)
    p_img.add_argument("--output", required=True)

    p_pack = sub.add_parser("run-pack", help="Fill a multi-form Kuwaiti transaction pack into a single verified ZIP", parents=[common])
    p_pack.add_argument("--pack", required=True, choices=sorted(TRANSACTION_PACKS.keys()))
    p_pack.add_argument("--text", required=True, help="Free Arabic text or UTF-8 text file")
    p_pack.add_argument("--output-zip", required=True, help="Output ZIP path")
    p_pack.add_argument("--company-profile", default="")
    p_pack.add_argument("--company-key", default="")
    p_pack.add_argument("--company-profiles-file", default="")

    p_tr = sub.add_parser("transfer", help="Transfer verified data from an existing filled PDF/DOCX form into a new target template", parents=[common])
    p_tr.add_argument("--source-form", required=True, help="Previously filled PDF or DOCX form")
    p_tr.add_argument("--template", required=True, help="Target template alias or name")
    p_tr.add_argument("--output", required=True, help="Output filled form path")
    p_tr.add_argument("--overrides-text", default="", help="Optional user overrides (highest priority)")
    p_tr.add_argument("--company-profile", default="")

    p_df = sub.add_parser("diff", help="Compare two filled PDF, DOCX, or XLSX forms and emit Arabic change audit", parents=[common])
    p_df.add_argument("--old", required=True, help="Older filled form path")
    p_df.add_argument("--new", required=True, help="Newer filled form path")

    p_mr = sub.add_parser("missing-request", help="Generate a ready-to-send Arabic WhatsApp/Email request for missing fields", parents=[common])
    p_mr.add_argument("--fields", nargs="+", required=True, help="List of missing field keys")
    p_mr.add_argument("--template", default="", help="Optional template name")
    p_mr.add_argument("--applicant", default="", help="Optional applicant name")

    p_sq = sub.add_parser("scan-quality", help="Check scanned ID/passport image quality & optional auto-crop", parents=[common])
    p_sq.add_argument("--input", required=True)
    p_sq.add_argument("--auto-crop-out", default=None)

    p_mn = sub.add_parser("manifest", help="Build auditable SHA-256 transaction delivery manifest", parents=[common])
    p_mn.add_argument("--files", nargs="+", required=True)
    p_mn.add_argument("--portal", default=None)
    p_mn.add_argument("--out-json", default=None)

    sub.add_parser("doctor", help="Fast diagnostic check of SHA-256 integrity, modules, and 21 templates", parents=[common])

    p_sd = sub.add_parser("save-draft", help="Save incomplete transaction draft JSON with missing fields list & masked summary", parents=[common])
    p_sd.add_argument("--draft", required=True, help="Output draft JSON path")
    p_sd.add_argument("--template", required=True, help="Target template alias or name")
    p_sd.add_argument("--data-json", required=True, help="Path to partial data JSON file")
    p_sd.add_argument("--missing", nargs="*", default=[], help="List of missing field keys")
    p_sd.add_argument("--applicant", default="", help="Optional applicant name")
    p_sd.add_argument("--notes", default="", help="Optional notes")

    p_rd = sub.add_parser("resume-draft", help="Resume saved transaction draft JSON and optionally merge newly arrived fields", parents=[common])
    p_rd.add_argument("--draft", required=True, help="Saved draft JSON path")
    p_rd.add_argument("--updates-json", default=None, help="Optional JSON file with newly arrived field values")

    args = parser.parse_args()
    if args.cmd == "enhance-image":
        res = enhance_document_image(args.input, args.output)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "run-pack":
        inp_p = Path(args.text)
        raw_p = inp_p.read_text(encoding="utf-8") if (len(args.text.encode("utf-8")) < 240 and inp_p.is_file()) else args.text
        cp_p = json.loads(Path(args.company_profile).read_text(encoding="utf-8")) if args.company_profile else None
        res = run_transaction_pack(args.pack, raw_p, args.output_zip, company_profile=cp_p)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "transfer":
        cp_t = json.loads(Path(args.company_profile).read_text(encoding="utf-8")) if args.company_profile else None
        res = transfer_form_to_form(args.source_form, args.template, args.output, overrides_text=args.overrides_text, company_profile=cp_t)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "diff":
        res = fe.diff_filled_forms(args.old, args.new)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "missing-request":
        res = build_missing_fields_request(args.fields, template_name=args.template, applicant_name=args.applicant)
        _emit(res, args.compact)
        return 0

    if args.cmd == "scan-quality":
        res = scan_quality_gate(args.input, auto_crop_out=args.auto_crop_out)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "manifest":
        res = build_transaction_manifest(args.files, portal=args.portal, output_json=args.out_json)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "doctor":
        res = run_doctor()
        _emit(res, args.compact)
        return 0 if res.get("healthy") else 2

    if args.cmd == "save-draft":
        d_payload = json.loads(Path(args.data_json).read_text(encoding="utf-8"))
        res = save_transaction_draft(
            args.draft, args.template, d_payload,
            missing_fields=args.missing, applicant_name=args.applicant, notes=args.notes,
        )
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    if args.cmd == "resume-draft":
        upd = json.loads(Path(args.updates_json).read_text(encoding="utf-8")) if args.updates_json else None
        res = resume_transaction_draft(args.draft, updates=upd)
        _emit(res, args.compact)
        return 0 if res.get("ok") else 2

    raw = ""
    if args.text:
        inp_p = Path(args.text)
        raw = inp_p.read_text(encoding="utf-8") if (len(args.text.encode("utf-8")) < 240 and inp_p.is_file()) else args.text
    cp = json.loads(Path(args.company_profile).read_text(encoding="utf-8")) if args.company_profile else None
    if cp is None and getattr(args, "company_key", "") and getattr(args, "company_profiles_file", ""):
        loaded_cp = stp.load_company_profile_by_key(args.company_profiles_file, args.company_key)
        if not loaded_cp.get("ok"):
            _emit(loaded_cp, args.compact)
            return 2
        cp = loaded_cp["profile"]
    eff_stamp = args.stamp_image or (cp.get("stamp_image") if isinstance(cp, dict) else None)
    res = run_strict_pipeline(
        raw_text=raw,
        mode=args.mode,
        template_query=args.template,
        template_path=args.template_path,
        attachments=args.attach,
        data_json=args.data_json,
        records_path=args.records,
        out_dir=args.out_dir,
        output_path=args.output,
        company_profile=cp,
        qa_dir=args.qa_dir,
        workers=args.workers,
        include_reports=args.include_reports,
        strict_mandatory=args.strict_mandatory,
        flatten_readonly=args.flatten_readonly,
        stamp_image=eff_stamp,
        portal_bundle=(
            {"enabled": True, "civil_id_front": args.civil_id_front, "civil_id_back": args.civil_id_back, "attachments": args.attach, "max_mb": args.max_mb}
            if args.portal_bundle else None
        ),
        check_page_overflow=args.check_page_overflow,
        redact_preview=args.redact_preview,
        auto_meta=args.auto_meta,
        universal_compat=args.universal_compat,
    )
    _emit(res, args.compact)
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
