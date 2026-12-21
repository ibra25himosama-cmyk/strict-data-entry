"""Read-only / safe export helpers (JSON, CSV, Markdown, Excel .xlsx, Word .docx) for OCR Universal Core 8.13.0.

All exported IDs, IBANs, Civil IDs, and phone numbers are stored as explicit text
with formula-injection neutralization. Outputs always include a human-review notice
and never authorize automatic execution.
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List

_PG_ROOT = str(Path(__file__).resolve().parent)
if _PG_ROOT not in sys.path:
    sys.path.insert(0, _PG_ROOT)
import portable_guard

_FORMULA_PREFIXES = ("=", "+", "-", "\u2212", "@", "\t", "\r")
_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_safe_text(value: Any) -> str:
    """Normalize form-feeds and strip XML-illegal control characters (OOXML/openpyxl/python-docx)."""
    s = "" if value is None else str(value)
    if not s:
        return s
    s = s.replace("\f", "\n")
    return _XML_ILLEGAL_CTRL_RE.sub(" ", s)


def _safe_spreadsheet_text(value: Any) -> str:
    """Convert any value to a safe XML/spreadsheet text string, neutralizing formula prefixes."""
    s = _xml_safe_text(value)
    if not s:
        return s
    def _is_dangerous_line(line: str) -> bool:
        if not line:
            return False
        _danger = ("=", "+", "-", "\u2212", "@", "|", "\t", "\r", "\n", "\u2028", "\u2029", "\x85")
        if line[0] in _FORMULA_PREFIXES or line[0] in _danger or unicodedata.normalize("NFKC", line[0]) in _danger:
            return True
        idx, length = 0, len(line)
        while idx < length and (line[idx].isspace() or unicodedata.category(line[idx]) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Zs")):
            idx += 1
        return idx < length and (
            line[idx] in _FORMULA_PREFIXES
            or line[idx] in _danger
            or unicodedata.normalize("NFKC", line[idx]) in _danger
        )
    if any(ch in s for ch in ("\n", "\r", "\u2028", "\u2029", "\x85")):
        parts = re.split(r"(\r\n|\r|\n|\u2028|\u2029|\x85)", s)
        out_parts = []
        for idx, part in enumerate(parts):
            if idx % 2 == 0 and _is_dangerous_line(part):
                out_parts.append("'" + part)
            else:
                out_parts.append(part)
        res = "".join(out_parts)
        return ("'" + res) if _is_dangerous_line(res) else res
    if _is_dangerous_line(s):
        return "'" + s
    return s


def _normalize_to_intakes(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Accept either extract(), to_data_entry_intake(), or batch_extract() output."""
    if not isinstance(data, dict):
        raise ValueError("data must be a dict")
    schema = data.get("schema")
    if schema == "data-entry-master/batch-intake/v1":
        return list(data.get("intakes") or [])
    if schema == "data-entry-master/intake/v1":
        return [data]
    import ocr_core
    return [ocr_core.to_data_entry_intake(data, source_file=str(data.get("source_file", "")))]


def _collect_tables(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract any ruled/borderless/native tables present in raw extract() output."""
    collected: List[Dict[str, Any]] = []
    if not isinstance(data, dict):
        return collected
    pages = data.get("pages")
    if not isinstance(pages, list):
        return collected
    src = str(data.get("source_file", ""))
    for page in pages:
        if not isinstance(page, dict):
            continue
        pno = page.get("page", 1)
        for key in ("tables", "borderless_tables"):
            for idx, tbl in enumerate(page.get(key) or [], 1):
                if isinstance(tbl, dict):
                    rows = tbl.get("rows") if isinstance(tbl.get("rows"), list) else tbl.get("cells")
                    if isinstance(rows, list) and rows:
                        collected.append({
                            "source_file": src,
                            "page": pno,
                            "table_index": idx,
                            "kind": tbl.get("kind", key),
                            "rows": rows,
                        })
    return collected


def _prepare_output_path(out_path: str | Path, overwrite: bool = False) -> Path:
    p = portable_guard.reject_symlink_path(out_path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing file: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def export_to_json(data: Dict[str, Any], out_path: str | Path, *, overwrite: bool = False) -> Dict[str, Any]:
    """Write structured JSON output to out_path."""
    p = _prepare_output_path(out_path, overwrite=overwrite)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "format": "json",
        "output_path": str(p),
        "review_required": True,
        "execution_authorized": False,
    }


def export_to_csv(data: Dict[str, Any], out_path: str | Path, *, overwrite: bool = False) -> Dict[str, Any]:
    """Export candidate fields to UTF-8-SIG CSV (Excel Arabic-compatible) with formula neutralization."""
    intakes = _normalize_to_intakes(data)
    p = _prepare_output_path(out_path, overwrite=overwrite)
    row_count = 0
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["المصدر", "نوع_المستند_المرشح", "اسم_الحقل", "القيمة_المرشحة", "مصدر_الحقل", "تتطلب_مراجعة"])
        for intake in intakes:
            src = _safe_spreadsheet_text(intake.get("source_file") or "")
            doc_type = _safe_spreadsheet_text(intake.get("document_type_candidate") or "general_document")
            rec = intake.get("record") or {}
            f_src = intake.get("field_sources") or {}
            if not rec:
                writer.writerow([src, doc_type, "", "", "", "نعم"])
                row_count += 1
            else:
                for k, v in rec.items():
                    writer.writerow([
                        src,
                        doc_type,
                        _safe_spreadsheet_text(k),
                        _safe_spreadsheet_text(v),
                        _safe_spreadsheet_text(f_src.get(k, "ocr")),
                        "نعم",
                    ])
                    row_count += 1
    return {
        "ok": True,
        "format": "csv",
        "output_path": str(p),
        "rows_exported": row_count,
        "review_required": True,
        "execution_authorized": False,
    }


def export_to_markdown(data: Dict[str, Any], out_path: str | Path, *, overwrite: bool = False) -> Dict[str, Any]:
    """Export OCR / intake data to a clean Arabic Markdown review report."""
    intakes = _normalize_to_intakes(data)
    lines: List[str] = [
        "# تقرير الاستخراج الآلي للنصوص والبيانات (OCR)",
        "",
        "> تنبيه: جميع البيانات المستخرجة مرشحة وتتطلب مراجعة بشرية قبل الاعتماد.",
        "",
    ]
    for idx, intake in enumerate(intakes, 1):
        src = intake.get("source_file") or "غير مسمى"
        doc_type = intake.get("document_type_candidate") or "general_document"
        lines.append(f"## المستند {idx}: {src}")
        lines.append(f"- **النوع المرشح:** `{doc_type}`")
        lines.append(f"- **عدد الصفحات:** {intake.get('page_count', 1)}")
        warns = intake.get("warnings") or []
        if warns:
            lines.append(f"- **تحذيرات:** {' | '.join(str(w) for w in warns)}")
        lines.append("")
        rec = intake.get("record") or {}
        if rec:
            lines.append("| الحقل | القيمة المرشحة | المصدر |")
            lines.append("| :--- | :--- | :--- |")
            f_src = intake.get("field_sources") or {}
            for k, v in rec.items():
                val = str(v).replace("|", "\\|").replace("\n", " ")
                lines.append(f"| {k} | {val} | {f_src.get(k, 'ocr')} |")
            lines.append("")
        raw_text = str(intake.get("raw_text") or "").strip()
        if raw_text:
            lines.append("### النص الخام")
            lines.append("```text")
            lines.append(raw_text)
            lines.append("```")
            lines.append("")

    p = _prepare_output_path(out_path, overwrite=overwrite)
    p.write_text("\n".join(lines), encoding="utf-8")
    return {
        "ok": True,
        "format": "markdown",
        "output_path": str(p),
        "records_exported": len(intakes),
        "review_required": True,
        "execution_authorized": False,
    }


def export_to_excel(data: Dict[str, Any], out_path: str | Path, *, overwrite: bool = False) -> Dict[str, Any]:
    """Export OCR / intake data to an RTL Arabic-ready Excel (.xlsx) workbook."""
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError as exc:
        raise RuntimeError("openpyxl is required for Excel (.xlsx) export") from exc

    intakes = _normalize_to_intakes(data)
    tables = _collect_tables(data)
    wb = openpyxl.Workbook()

    header_font = Font(name="Arial", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    warn_font = Font(name="Arial", size=10, bold=True, color="9C0006")
    warn_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    rtl_align = Alignment(horizontal="right", vertical="center", wrap_text=True)

    # Sheet 1: Summary
    ws_sum = wb.active
    ws_sum.title = "ملخص_الاستخراج"
    ws_sum.views.sheetView[0].rightToLeft = True
    ws_sum.append(["تنبيه: جميع البيانات المستخرجة مرشحة وتتطلب مراجعة بشرية قبل الاعتماد."])
    ws_sum["A1"].font = warn_font
    ws_sum["A1"].fill = warn_fill
    ws_sum.append(["المصدر", "نوع المستند المرشح", "عدد الصفحات", "متوسط الثقة", "عدد الحقول", "تحذيرات", "تتطلب مراجعة"])
    for cell in ws_sum[2]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = rtl_align

    # Sheet 2: Candidate Fields
    ws_fields = wb.create_sheet("الحقول_المرشحة")
    ws_fields.views.sheetView[0].rightToLeft = True
    ws_fields.append(["المصدر", "اسم الحقل", "القيمة المستخرجة", "مصدر الحقل"])
    for cell in ws_fields[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = rtl_align

    # Sheet 3: Raw Text
    ws_raw = wb.create_sheet("النص_الخام")
    ws_raw.views.sheetView[0].rightToLeft = True
    ws_raw.append(["المصدر", "النص الخام"])
    for cell in ws_raw[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = rtl_align

    sheets = [ws_sum, ws_fields, ws_raw]

    for intake in intakes:
        src = _safe_spreadsheet_text(intake.get("source_file") or "")
        doc_type = _safe_spreadsheet_text(intake.get("document_type_candidate") or "general_document")
        rec = intake.get("record") or {}
        f_src = intake.get("field_sources") or {}
        warns = " | ".join(intake.get("warnings") or [])
        mc_raw = intake.get("mean_confidence")
        mc_val = _safe_spreadsheet_text(mc_raw) if isinstance(mc_raw, str) else (mc_raw if mc_raw is not None else "نص أصلي")
        ws_sum.append([src, doc_type, int(intake.get("page_count") or 1), mc_val, len(rec), _safe_spreadsheet_text(warns), "نعم"])
        for k, v in rec.items():
            row_idx = ws_fields.max_row + 1
            ws_fields.append([src, _safe_spreadsheet_text(k), _safe_spreadsheet_text(v), _safe_spreadsheet_text(f_src.get(k, "ocr"))])
            val_cell = ws_fields.cell(row=row_idx, column=3)
            val_cell.number_format = "@"
            val_cell.alignment = rtl_align
        ws_raw.append([src, _safe_spreadsheet_text(intake.get("raw_text") or "")])

    # Optional Sheet 4: Extracted Tables
    if tables:
        ws_tbl = wb.create_sheet("الجداول_المستخرجة")
        ws_tbl.views.sheetView[0].rightToLeft = True
        ws_tbl.append(["الصفحة", "رقم الجدول", "النوع", "البيانات"])
        for cell in ws_tbl[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = rtl_align
        for tbl in tables:
            for row in tbl["rows"]:
                row_vals = [
                    _safe_spreadsheet_text(c.get("text") if isinstance(c, dict) else c)
                    for c in row
                ]
                ws_tbl.append([tbl["page"], tbl["table_index"], _safe_spreadsheet_text(tbl.get("kind", "")), *row_vals])
        sheets.append(ws_tbl)

    for ws in sheets:
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=12)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 4, 14), 55)

    p = _prepare_output_path(out_path, overwrite=overwrite)
    wb.save(p)
    return {
        "ok": True,
        "format": "xlsx",
        "output_path": str(p),
        "records_exported": len(intakes),
        "tables_exported": len(tables),
        "review_required": True,
        "execution_authorized": False,
    }


def export_to_word(data: Dict[str, Any], out_path: str | Path, *, overwrite: bool = False) -> Dict[str, Any]:
    """Export OCR / intake data to an RTL Arabic-ready Word (.docx) document."""
    try:
        import docx
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt
    except ImportError as exc:
        raise RuntimeError("python-docx is required for Word (.docx) export") from exc

    def _set_rtl(paragraph) -> None:
        ppr = paragraph._p.get_or_add_pPr()
        bidi = OxmlElement("w:bidi")
        bidi.set(qn("w:val"), "1")
        ppr.append(bidi)

    intakes = _normalize_to_intakes(data)
    doc = docx.Document()
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)

    title = doc.add_heading("تقرير الاستخراج الآلي للنصوص والبيانات (OCR)", level=1)
    _set_rtl(title)

    notice = doc.add_paragraph("تنبيه: جميع البيانات المستخرجة مرشحة وتتطلب مراجعة بشرية قبل الاعتماد.")
    _set_rtl(notice)

    for idx, intake in enumerate(intakes, 1):
        src_title = _xml_safe_text(intake.get('source_file') or 'غير مسمى')
        h = doc.add_heading(f"المستند {idx}: {src_title}", level=2)
        _set_rtl(h)
        doc_type = _xml_safe_text(intake.get("document_type_candidate") or "general_document")
        dt_p = doc.add_paragraph(f"نوع المستند المرشح: {doc_type}")
        _set_rtl(dt_p)
        rec = intake.get("record") or {}
        if rec:
            table = doc.add_table(rows=1, cols=3)
            table.style = "Table Grid"
            hdr = table.rows[0].cells
            hdr[0].text = "الحقل"
            hdr[1].text = "القيمة المرشحة"
            hdr[2].text = "المصدر"
            f_src = intake.get("field_sources") or {}
            for k, v in rec.items():
                row = table.add_row().cells
                row[0].text = _xml_safe_text(k)
                row[1].text = _xml_safe_text(v)
                row[2].text = _xml_safe_text(f_src.get(k, "ocr"))
        raw_h = doc.add_paragraph("النص المستخرج:")
        _set_rtl(raw_h)
        raw_p = doc.add_paragraph(_xml_safe_text(intake.get("raw_text") or ""))
        for run in raw_p.runs:
            run.font.size = Pt(11)
        _set_rtl(raw_p)

    p = _prepare_output_path(out_path, overwrite=overwrite)
    doc.save(p)
    return {
        "ok": True,
        "format": "docx",
        "output_path": str(p),
        "records_exported": len(intakes),
        "review_required": True,
        "execution_authorized": False,
    }


def export_to_html(data: Dict[str, Any], out_path: str | Path, *, overwrite: bool = False) -> Dict[str, Any]:
    """Export OCR / intake data to a self-contained RTL Arabic HTML audit report (XSS-safe)."""
    intakes = _normalize_to_intakes(data)
    esc = html.escape
    total_fields = sum(len(i.get("record") or {}) for i in intakes)
    dup_groups = data.get("duplicate_groups") if isinstance(data, dict) else []
    dup_count = len(dup_groups) if isinstance(dup_groups, list) else 0

    sections: List[str] = []
    for idx, intake in enumerate(intakes, 1):
        src = esc(str(intake.get("source_file") or f"مستند {idx}"))
        doc_type = esc(str(intake.get("document_type_candidate") or "general_document"))
        conf = intake.get("mean_confidence")
        conf_str = esc(f"{conf}") if conf is not None else "نص أصلي"
        rec = intake.get("record") or {}
        f_src = intake.get("field_sources") or {}
        warns = intake.get("warnings") or []

        rows_html = []
        for k, v in rec.items():
            rows_html.append(
                f"<tr><td>{esc(str(k))}</td><td class='mono'>{esc(str(v))}</td><td>{esc(str(f_src.get(k, 'ocr')))}</td></tr>"
            )
        fields_tbl = (
            "<table><thead><tr><th>الحقل</th><th>القيمة المرشحة</th><th>المصدر</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>"
            if rows_html
            else "<p class='muted'>لا توجد حقول مرشحة مستخرجة.</p>"
        )
        warns_html = (
            "<ul class='warns'>" + "".join(f"<li>{esc(str(w))}</li>" for w in warns) + "</ul>"
            if warns else ""
        )
        raw_txt = esc((intake.get("raw_text") or "").strip()[:3000])
        sections.append(
            f"<section class='card'>"
            f"<h2>{idx}. {src}</h2>"
            f"<div class='meta'><span>النوع المرشح: <b>{doc_type}</b></span>"
            f"<span>الصفحات: <b>{int(intake.get('page_count') or 1)}</b></span>"
            f"<span>متوسط الثقة: <b>{conf_str}</b></span></div>"
            f"{warns_html}{fields_tbl}"
            f"<details><summary>عرض النص الخام</summary><pre>{raw_txt}</pre></details>"
            f"</section>"
        )

    doc_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<title>تقرير تدقيق الاستخراج — OCR Universal Core 8.13.0</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Tahoma,sans-serif;background:#f5f7fa;color:#1b2430;margin:0;padding:24px;line-height:1.6}}
.wrap{{max-width:1040px;margin:0 auto}}
.banner{{background:#fff3cd;border-right:4px solid #d39e00;padding:12px 16px;border-radius:6px;margin-bottom:18px;font-weight:600}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:20px}}
.kpi{{background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:14px;text-align:center}}
.kpi b{{display:block;font-size:22px;color:#1f4e78}}
.card{{background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:18px;margin-bottom:16px}}
.meta{{display:flex;flex-wrap:wrap;gap:16px;color:#4a5568;margin-bottom:12px;font-size:14px}}
table{{width:100%;border-collapse:collapse;margin:10px 0}}
th,td{{border:1px solid #e2e8f0;padding:8px 10px;text-align:right}}
th{{background:#1f4e78;color:#fff}}
.mono{{font-family:ui-monospace,Consolas,monospace;direction:ltr;unicode-bidi:plaintext}}
.warns{{background:#fdecea;border-radius:6px;padding:10px 24px;color:#8a1c1c}}
pre{{background:#f8fafc;border:1px solid #e2e8f0;padding:12px;border-radius:6px;white-space:pre-wrap;overflow-x:auto}}
.muted{{color:#64748b}}
</style>
</head>
<body>
<div class="wrap">
<h1>تقرير تدقيق الاستخراج البصري (OCR Universal Core 8.13.0)</h1>
<div class="banner">تنبيه: جميع البيانات والتصنيفات المستخرجة مرشحة وتتطلب مراجعة بشرية قبل الاعتماد (execution_authorized: false).</div>
<div class="kpis">
  <div class="kpi"><span>المستندات</span><b>{len(intakes)}</b></div>
  <div class="kpi"><span>إجمالي الحقول المرشحة</span><b>{total_fields}</b></div>
  <div class="kpi"><span>مجموعات التكرار</span><b>{dup_count}</b></div>
</div>
{''.join(sections)}
</div>
</body>
</html>
"""
    p = _prepare_output_path(out_path, overwrite=overwrite)
    p.write_text(doc_html, encoding="utf-8")
    return {
        "ok": True,
        "format": "html",
        "output_path": str(p),
        "records_exported": len(intakes),
        "review_required": True,
        "execution_authorized": False,
    }
