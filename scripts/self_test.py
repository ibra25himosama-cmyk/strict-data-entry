#!/usr/bin/env python3
"""
SmartForms 36.1.45 (Fill-Only) — Regression, 5-Stage Pipeline, 21-Template & AST Security Suite
"""
import ast
import datetime
import importlib
import json
import os
import py_compile
import re
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
REFS_DIR = SKILL_ROOT / "references"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import validate_kuwait as vk
import fill_engine as fe
import qayd_xbrl_patcher as qxp
import batch_runner as br
import pipeline_v8 as p8
import smart_text_parser as stp

SECRET_PATTERNS = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("openai_or_sk_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("github_pat", re.compile(r"\bghp_[A-Za-z0-9]{36}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{25,}\b")),
]


def _build_valid_paci(prefix11: str = "29005150123") -> str:
    total = sum(int(prefix11[i]) * vk.PACI_WEIGHTS[i] for i in range(11))
    chk = 11 - (total % 11)
    assert 1 <= chk <= 9
    return prefix11 + str(chk)


def _run_ast_security_audit() -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    py_files = sorted(SCRIPT_DIR.glob("*.py"))
    for pf in py_files:
        rel = pf.name
        text = pf.read_text(encoding="utf-8", errors="replace")
        for pat_name, pat_re in SECRET_PATTERNS:
            for m in pat_re.finditer(text):
                findings.append({"file": rel, "line": text.count("\n", 0, m.start()) + 1, "rule": pat_name})
        tree = ast.parse(text, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id in {"eval", "exec"}:
                    findings.append({"file": rel, "line": node.lineno, "rule": f"unsafe_call:{fn.id}"})
                elif isinstance(fn, ast.Attribute):
                    parent = fn.value.id if isinstance(fn.value, ast.Name) else ""
                    call_s = f"{parent}.{fn.attr}" if parent else ""
                    if call_s in {"builtins.eval", "builtins.exec", "os.system", "os.popen", "pickle.load", "pickle.loads", "marshal.loads"}:
                        findings.append({"file": rel, "line": node.lineno, "rule": f"unsafe_call:{call_s}"})
                    elif call_s == "yaml.load":
                        has_safe = any(kw.arg == "Loader" and "Safe" in ast.dump(kw.value) for kw in node.keywords)
                        if not has_safe:
                            findings.append({"file": rel, "line": node.lineno, "rule": "unsafe_yaml_load"})
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        findings.append({"file": rel, "line": node.lineno, "rule": "subprocess_shell_true"})
                    if kw.arg == "trust_remote_code" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        findings.append({"file": rel, "line": node.lineno, "rule": "trust_remote_code_true"})
    return {"py_scanned": len(py_files), "critical_count": len(findings), "findings": findings}


def run_health_check() -> dict:
    mods = {}
    for m in ("pypdf", "docx", "openpyxl", "reportlab", "PIL", "pymupdf"):
        try:
            importlib.import_module(m)
            mods[m] = True
        except Exception:
            mods[m] = False
    expected_templates = [
        "namoudhaj_jawazat.pdf", "isdar_rukhsat_qiyada.pdf", "tajdeed_rukhsat_qiyada.pdf",
        "istilam_user_dakhiliya.docx", "iqrar_user_dakhiliya.docx", "iqrar_ziyara.docx",
        "talab_ijaza.docx", "kitab_khasm.docx",
    ]
    missing = [t for t in expected_templates if not (REFS_DIR / t).is_file()]
    vault_dir = REFS_DIR / "vault_templates"
    expected_vault = [
        "tasreeh_anshita_tijariya.pdf", "shahadat_ratib_ar.docx", "shahadat_ratib_en.docx",
        "aqd_amal_ar.docx", "aqd_amal_ar_en.docx", "aqd_amal_muaddal.docx",
        "aqd_amal_farigh.docx", "talab_simat_dukhul.docx", "itimad_tawqee_muroor.docx",
        "taahud_mudeer_jadeed.docx", "taahud_mudeer_sabiq.docx", "naql_milkiyat_alama_tijariya.docx",
        "mahdar_ijtima_mudeer.docx",
        "gharamat_mustafeed_feeli.docx", "mahdar_ijtima_jamiya_umumiya.docx",
    ]
    missing_vault = [t for t in expected_vault if not (vault_dir / t).is_file()]
    arabic_ready = bool(mods.get("pymupdf") and (hasattr(importlib.import_module("pymupdf").Page, "insert_htmlbox") or (importlib.util.find_spec("arabic_reshaper") and importlib.util.find_spec("bidi"))))
    return {
        "skill": "kuwait-forms-master",
        "version": "66.6.0",
        "mode": "fill_only",
        "python_modules": mods,
        "templates_total": len(expected_templates),
        "templates_missing": missing,
        "vault_templates_total": len(expected_vault),
        "vault_templates_missing": missing_vault,
        "all_local_templates_total": len(expected_templates) + len(expected_vault),
        "arabic_flat_pdf_ready": arabic_ready,
        "ready": arabic_ready and all(mods.values()) and len(missing) == 0 and len(missing_vault) == 0,
    }


def run_self_test() -> dict:
    tests = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        tests.append({"test": name, "ok": bool(cond), "detail": detail})

    with tempfile.TemporaryDirectory() as _pyc_td:
        for pyf in sorted(SCRIPT_DIR.glob("*.py")):
            try:
                py_compile.compile(str(pyf), cfile=str(Path(_pyc_td) / f"{pyf.stem}.pyc"), doraise=True)
                check(f"syntax_{pyf.stem}", True)
            except Exception as exc:
                check(f"syntax_{pyf.stem}", False, str(exc))

    ast_aud = _run_ast_security_audit()
    check("ast_security_zero_criticals", ast_aud["critical_count"] == 0, str(ast_aud))
    skill_md = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    fm_ok = (skill_md.startswith("---\nname: smartforms\n") or skill_md.startswith("---\nname: kuwait-forms-master\n")) and "Fill-Only" in skill_md[:600]
    check("skill_md_fill_only_and_concise", fm_ok and len(skill_md) < 8000, f"chars={len(skill_md)}")

    hc = run_health_check()
    check("health_check_23_templates", hc["ready"] is True and hc["all_local_templates_total"] == 23, str(hc))
    all_tpl_paths = [REFS_DIR / t for t in [
        "namoudhaj_jawazat.pdf", "isdar_rukhsat_qiyada.pdf", "tajdeed_rukhsat_qiyada.pdf",
        "istilam_user_dakhiliya.docx", "iqrar_user_dakhiliya.docx", "iqrar_ziyara.docx",
        "talab_ijaza.docx", "kitab_khasm.docx",
    ]] + sorted((REFS_DIR / "vault_templates").glob("*"))
    bad_inspects = [p.name for p in all_tpl_paths if not fe.inspect_form(str(p)).get("ok")]
    check("all_23_templates_inspect_ok", len(bad_inspects) == 0, f"bad={bad_inspects}")

    valid_cid = _build_valid_paci("29005150123")
    bad_cid = valid_cid[:11] + str((int(valid_cid[11]) + 1) % 10)
    today = datetime.date(2026, 12, 1)
    check("paci_valid_and_blocked", vk.validate_paci(valid_cid, today=today)["valid"] and not vk.validate_paci(bad_cid, today=today)["valid"])
    mrz = vk.parse_mrz_td3(
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
        today=datetime.date(2010, 1, 1),
    )
    check("mrz_td3_valid", mrz["valid"] and mrz["fields"]["passport_no"] == "L898902C3")
    ib_ok = vk.validate_kuwait_iban("KW81CBKU0000000000001234560101")
    check("kuwait_iban_mod97", ib_ok["valid"] and "المركزي" in ib_ok["bank_name_ar"])

    with tempfile.TemporaryDirectory(prefix="sf_v81_") as td:
        td_p = Path(td)

        # Deterministic routing across all major forms (no ML model needed)
        r_jaw = stp.parse_free_text(f"عبّئ نموذج جوازات تجديد إقامة مادة 18 للموظف أحمد علي المدني {valid_cid}")
        r_sal = stp.parse_free_text(f"عبّئ شهادة راتب عربي للموظف جاسم محمد العلي المدني {valid_cid} راتب 750.5")
        r_lic = stp.parse_free_text(f"عبّئ تجديد رخصة قيادة للموظف سالم فهد المدني {valid_cid}")
        r_naq = stp.parse_free_text(f"نقل ملكية علامة تجارية مسجلة رقم التسجيل KW991122 الاسم أحمد علي المدني {valid_cid}")
        check(
            "deterministic_router_v81",
            r_jaw["target_template"] == "namoudhaj_jawazat.pdf"
            and r_sal["target_template"] == "vault_templates/shahadat_ratib_ar.docx"
            and r_lic["target_template"] == "tajdeed_rukhsat_qiyada.pdf"
            and r_naq["target_template"] == "vault_templates/naql_milkiyat_alama_tijariya.docx",
        )

        # AcroForm PDF fill
        pdf_out = str(td_p / "اختبار جوازات.pdf")
        pdf_res = fe.fill_acroform_pdf(
            str(REFS_DIR / "namoudhaj_jawazat.pdf"), pdf_out,
            fields={"Arabic name": "أحمد علي سالم", "CID": valid_cid, "Dropdown2": "محافظة حولي"},
            radio_buttons={"Group1": "/1"},
        )
        check("fill_acroform_pdf_verified", pdf_res.get("ok") and pdf_res.get("verified"))

        # Adobe Acrobat Reader AcroForm compatibility: radio /V vs /Opt and stale /I removal on cleared /Ch fields
        pdf_adobe_out = str(td_p / "اختبار جوازات أدوبي.pdf")
        pdf_adobe_res = fe.fill_acroform_pdf(
            str(REFS_DIR / "namoudhaj_jawazat.pdf"), pdf_adobe_out,
            fields={"Arabic name": "أحمد علي سالم", "CID": valid_cid, "EntrType": "عمالة منزلية"},
            radio_buttons={"Group1": "/0"},
        )
        from pypdf import PdfReader as _PdfReader
        _ar = _PdfReader(pdf_adobe_out)
        _raw_fields = {
            str(ref.get_object().get("/T", "")): ref.get_object()
            for ref in _ar.trailer["/Root"]["/AcroForm"].get_object().get("/Fields", [])
        }
        _g1 = _raw_fields.get("Group1", {})
        _g1_kids_as = [str(k.get_object().get("/AS", "")) for k in _g1.get("/Kids", [])]
        _cleared_ch_ok = all(
            ("/I" not in _raw_fields[fn]) and (str(_raw_fields[fn].get("/V", "")) == "")
            for fn in ("--- اختار اسم المحافظه ---", "restype", "Absance")
            if fn in _raw_fields
        )
        check(
            "acroform_adobe_reader_compat",
            bool(pdf_adobe_res.get("ok") and pdf_adobe_res.get("verified"))
            and str(_g1.get("/V", "")) == "/Choice2"
            and _g1_kids_as == ["/0", "/Off", "/Off"]
            and _cleared_ch_ok,
            f"v={_g1.get('/V')} kids={_g1_kids_as} cleared_ch_ok={_cleared_ch_ok}",
        )

        # DOCX headers, footers, textboxes
        from docx import Document
        from lxml import etree
        sample_docx = str(td_p / "hf_txbx_tpl.docx")
        d = Document()
        d.sections[0].header.paragraphs[0].text = "ترويسة: {COMP}"
        d.sections[0].footer.paragraphs[0].text = "تذييل: {REF}"
        txbx_xml = etree.fromstring(
            '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:r><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:textbox>'
            '<w:txbxContent><w:p><w:r><w:t>مربع نص: {BOX}</w:t></w:r></w:p></w:txbxContent>'
            '</v:textbox></v:shape></w:pict></w:r></w:p>'
        )
        d.element.body.append(txbx_xml)
        d.save(sample_docx)
        hf_out = str(td_p / "hf_txbx_out.docx")
        hf_res = fe.fill_docx_bidi(
            sample_docx, hf_out,
            spec={"global_replacements": [
                {"old": "{COMP}", "new": "شركة الخليج"},
                {"old": "{REF}", "new": "998877"},
                {"old": "{BOX}", "new": "معتمد"},
            ]},
        )
        hf_ext = fe.extract_filled(hf_out)
        check(
            "docx_headers_footers_textboxes",
            hf_res.get("ok") and hf_ext.get("ok")
            and any("شركة الخليج" in h for h in hf_ext.get("headers", []))
            and any("998877" in f for f in hf_ext.get("footers", []))
            and any("معتمد" in line for tb in hf_ext.get("textboxes", []) for line in tb),
        )

        # Qayd XBRL audit
        ok_aud = qxp.audit_financials(
            {"audit_no": "251234", "fiscal_year": "2025", "balance_sheet": {"current": {"assets": 100000, "equity": 60000, "liabilities": 40000, "cash": 25000}}, "pnl": {"current": {"revenues": 50000, "expenses": -30000, "net_profit": 20000}}, "cash_flow": {"current": {"ending_cash": 25000, "net_profit": 20000}}, "equity": {"current": {"opening": 40000, "ending": 60000, "net_profit": 20000, "reserve_transfer_sum": 0}}},
            {},
        )
        check("qayd_audit_ok", ok_aud["ok"])

        # Batch parallel ZIP
        rec_json = td_p / "batch.json"
        rec_json.write_text(json.dumps([
            {"filename": "سجل صحيح", "validation": {"civil_id": valid_cid}, "fields": {"Arabic name": "أحمد علي", "CID": valid_cid}},
            {"filename": "سجل مرفوض", "validation": {"civil_id": bad_cid}, "fields": {"Arabic name": "مرفوض", "CID": bad_cid}},
        ], ensure_ascii=False), encoding="utf-8")
        out_zip = str(td_p / "دفعة اختبار.zip")
        b_res = br.run_batch(str(REFS_DIR / "namoudhaj_jawazat.pdf"), str(rec_json), out_zip, mode="pdf", workers=2)
        with zipfile.ZipFile(out_zip, "r") as zf:
            zip_names = zf.namelist()
        check("batch_parallel_isolation_zip", b_res["succeeded"] == 1 and b_res["failed"] == 1 and len(zip_names) == 1)

        # 5-Stage Pipeline APPROVED + Error Routing HOLD
        from PIL import Image as _P8Img
        raw_img = str(td_p / "scan_id.png")
        enh_img = str(td_p / "scan_id_clean.png")
        _P8Img.new("RGB", (600, 400), (240, 240, 240)).save(raw_img)
        enh_res = p8.enhance_document_image(raw_img, enh_img)
        p8_ok = p8.run_strict_pipeline(
            raw_text=f"عبّئ طلب إجازة للموظف خالد ناصر العلي المدني {valid_cid} الجنسية مصر من 01/07/2026 إلى 15/07/2026",
            template_query="leave", attachments=[enh_img], out_dir=str(td_p),
        )
        p8_hold_01 = p8.run_strict_pipeline(raw_text="بيانات", template_query="قالب غير موجود نهائيا", out_dir=str(td_p))
        p8_hold_02 = p8.run_strict_pipeline(raw_text="طلب إجازة", template_query="leave", attachments=[str(td_p / "missing.png")], out_dir=str(td_p))
        p8_hold_03 = p8.run_strict_pipeline(raw_text=f"طلب إجازة المدني {bad_cid}", template_query="leave", out_dir=str(td_p))
        # v8.2: Unified pipeline_v8 across Flat PDF, Qayd XLSM, and Batch ZIP
        import pymupdf
        flat_tpl = str(td_p / "flat_tpl.pdf")
        fdoc = pymupdf.open()
        fdoc.new_page(width=595, height=842)
        fdoc.save(flat_tpl)
        fdoc.close()
        flat_data = str(td_p / "flat_data.json")
        Path(flat_data).write_text(json.dumps({"overlays": [{"page": 0, "x": 100, "y": 150, "text": "أحمد علي", "size": 12, "width": 200}]}, ensure_ascii=False), encoding="utf-8")
        p8_flat = p8.run_strict_pipeline(mode="flat", template_path=flat_tpl, data_json=flat_data, output_path=str(td_p / "flat_out.pdf"))

        qayd_tpl = str(td_p / "qayd_tpl.xlsm")
        with zipfile.ZipFile(qayd_tpl, "w") as zq:
            zq.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>')
            zq.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="بيانات التوثيق" sheetId="1" r:id="rId1"/></sheets></workbook>')
            zq.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
            zq.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="10"><c r="D10"><v>0</v></c></row></sheetData></worksheet>')
            zq.writestr("xl/vbaProject.bin", b"VBA_DUMMY")
        qayd_data = str(td_p / "qayd_data.json")
        Path(qayd_data).write_text(json.dumps({"sheets": {"بيانات التوثيق": {"D10": "251234"}}, "audit": {"audit_no": "251234", "fiscal_year": "2025"}}, ensure_ascii=False), encoding="utf-8")
        p8_qayd = p8.run_strict_pipeline(mode="qayd", template_path=qayd_tpl, data_json=qayd_data, output_path=str(td_p / "qayd_out.xlsm"))

        p8_batch = p8.run_strict_pipeline(mode="batch", template_query="jawazat", records_path=str(rec_json), output_path=str(td_p / "p8_batch.zip"), workers=2)
        check(
            "pipeline_v82_unified_flat_qayd_batch",
            p8_flat.get("status") == "APPROVED"
            and p8_qayd.get("status") == "APPROVED"
            and p8_batch.get("status") == "APPROVED"
            and os.path.isfile(p8_flat["output_file"])
            and os.path.isfile(p8_qayd["output_file"])
            and os.path.isfile(p8_batch["output_file"]),
            str((p8_flat.get("status"), p8_qayd.get("status"), p8_batch.get("status"))),
        )

        # v8.3: Auto-Shrink + Overflow Gate (HOLD -> 04) + Labor Contract w:txbxContent fill
        shrink_data = str(td_p / "shrink_data.json")
        Path(shrink_data).write_text(json.dumps({"overlays": [{"page": 0, "x": 50, "y": 150, "text": "عبدالله محمد علي الكويتي للإنشاءات", "size": 14, "width": 95, "height": 22}]}, ensure_ascii=False), encoding="utf-8")
        p8_shrink = p8.run_strict_pipeline(mode="flat", template_path=flat_tpl, data_json=shrink_data, output_path=str(td_p / "flat_shrink.pdf"))
        ov_data = str(td_p / "ov_data.json")
        Path(ov_data).write_text(json.dumps({"overlays": [{"page": 0, "x": 50, "y": 150, "text": "نص طويل جداً يتجاوز حدود الصندوق الصغير حتى بعد التصغير", "size": 12, "width": 25, "height": 12}]}, ensure_ascii=False), encoding="utf-8")
        p8_ov_hold = p8.run_strict_pipeline(mode="flat", template_path=flat_tpl, data_json=ov_data, output_path=str(td_p / "flat_ov.pdf"))
        check(
            "auto_shrink_and_overflow_gate",
            p8_shrink.get("status") == "APPROVED"
            and len(p8_shrink.get("extra", {}).get("shrunk_fields", [])) == 1
            and p8_ov_hold.get("status") == "HOLD"
            and p8_ov_hold.get("return_to_stage") == "04",
            str((p8_shrink.get("extra", {}).get("shrunk_fields"), p8_ov_hold.get("return_to_stage"))),
        )

        aqd_out = str(td_p / "aqd_out.docx")
        aqd_res = fe.fill_docx_bidi(
            str(SKILL_ROOT / "references" / "vault_templates" / "aqd_amal_muaddal.docx"),
            aqd_out,
            {"textboxes": [
                {"textbox": 2, "paragraph": 5, "replacements": [{"old": "__________", "new": "شركة الخليج للتجارة"}]},
                {"textbox": 4, "paragraph": 5, "replacements": [{"old": "__________", "new": "شركة الخليج للتجارة"}]},
            ]},
        )
        check("aqd_amal_muaddal_textboxes_fill", aqd_res.get("ok") and aqd_res.get("changes", 0) >= 2)

        # v8.4: 4 Labor Contracts deterministic routing & full 5-stage pipeline fill
        c_mu = p8.run_strict_pipeline(
            raw_text=f"عبّئ عقد العمل المعدل لشركة الخليج للتجارة المفوض بالتوقيع سالم فهد المدني للطرف الثاني الموظف أحمد علي المدني {valid_cid} الجنسية مصر بمهنة مهندس راتب 650 إدارة عمل حولي مجال المقاولات التاريخ 06/12/2026",
            out_dir=str(td_p),
            output_path=str(td_p / "عقد_معدل_v84.docx"),
        )
        c_bi = stp.parse_free_text(f"عبّئ عقد عمل عربي إنجليزي لشركة النور للتجارة للموظف علي حسن الاسم الانجليزي ALI HASSAN المدني {valid_cid} جواز AB123456 راتب 400")
        c_ar = stp.parse_free_text(f"عبّئ عقد عمل عربي للموظف سالم علي المدني {valid_cid} راتب 300")
        c_fa = stp.parse_free_text(f"عبّئ عقد عمل فارغ للموظف فهد سالم المدني {valid_cid} راتب 350")
        check(
            "labor_contracts_4_templates_v84",
            c_mu.get("status") == "APPROVED"
            and c_mu.get("target_template") == "vault_templates/aqd_amal_muaddal.docx"
            and c_bi["target_template"] == "vault_templates/aqd_amal_ar_en.docx"
            and c_ar["target_template"] == "vault_templates/aqd_amal_ar.docx"
            and c_fa["target_template"] == "vault_templates/aqd_amal_farigh.docx",
            str((c_mu.get("status"), c_mu.get("target_template"), c_bi["target_template"], c_ar["target_template"], c_fa["target_template"])),
        )

        # v8.4: Stage 02/03 Attachment PDF Text + TD3 MRZ Extraction & Stage 05 DOCX QA Preview
        mrz_pdf = str(td_p / "passport_mrz.pdf")
        mdoc = pymupdf.open()
        mpage = mdoc.new_page(width=595, height=842)
        mpage.insert_text(
            pymupdf.Point(40, 100),
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10",
            fontsize=10,
        )
        mdoc.save(mrz_pdf)
        mdoc.close()
        ocr_res = p8.extract_text_from_attachments([mrz_pdf])
        qa_docx_dir = str(td_p / "qa_docx")
        qa_imgs = p8.render_docx_qa_previews(str(td_p / "عقد_معدل_v84.docx"), qa_docx_dir)
        check(
            "ocr_mrz_and_docx_qa_preview_v84",
            bool(ocr_res.get("mrz", {}).get("valid"))
            and ocr_res["extracted_fields"].get("passport_no") == "L898902C3"
            and len(qa_imgs) >= 1
            and os.path.isfile(qa_imgs[0]),
            str((ocr_res.get("extracted_fields", {}).get("passport_no"), len(qa_imgs))),
        )

        # v8.5: MRZ TD1 (3x30) + Kuwait PACI extraction
        td1_doc = "123456789"
        td1_doc_cd = vk.mrz_check_digit(td1_doc)
        td1_l1 = f"IDKWT{td1_doc}{td1_doc_cd}{valid_cid}<<<"
        td1_dob = "900515"
        td1_exp = "300515"
        td1_l2_base = f"{td1_dob}{vk.mrz_check_digit(td1_dob)}M{td1_exp}{vk.mrz_check_digit(td1_exp)}KWT<<<<<<<<<<<"
        td1_comp = td1_l1[5:30] + td1_l2_base[0:7] + td1_l2_base[8:15] + td1_l2_base[18:29]
        td1_l2 = td1_l2_base + str(vk.mrz_check_digit(td1_comp))
        td1_l3 = "ALALI<<AHMED<SALEM<<<<<<<<<<<<"
        td1_res = vk.parse_mrz_td1(td1_l1, td1_l2, td1_l3, today=today)
        check("mrz_td1_valid", td1_res["valid"] and td1_res["fields"]["civil_id"] == valid_cid, str(td1_res.get("errors")))

        # v8.5: Batch Arabic free columns CSV + Flat PDF batch mode
        ar_csv = td_p / "ar_batch.csv"
        ar_csv.write_text(f"الاسم,المدني,المحافظة\nأحمد علي,{valid_cid},حولي\n", encoding="utf-8-sig")
        ar_zip = str(td_p / "ar_batch.zip")
        ar_bres = br.run_batch(str(REFS_DIR / "namoudhaj_jawazat.pdf"), str(ar_csv), ar_zip, mode="pdf")
        flat_batch_json = td_p / "flat_batch.json"
        flat_batch_json.write_text(json.dumps([
            {"filename": "مسطح واحد", "fields": {"الاسم": "خالد سالم"}, "overlays": [{"page": 0, "x": 100, "y": 150, "text": "خالد سالم", "size": 12, "width": 200}]}
        ], ensure_ascii=False), encoding="utf-8")
        flat_zip = str(td_p / "flat_batch.zip")
        flat_bres = br.run_batch(flat_tpl, str(flat_batch_json), flat_zip, mode="flat")
        check("batch_arabic_columns_and_flat_pdf", ar_bres["succeeded"] == 1 and flat_bres["succeeded"] == 1)

        # v8.5: Pipeline Portal Bundle (<1MB) + Flatten Read-Only
        cid_img = str(td_p / "cid_front.png")
        _P8Img.new("RGB", (600, 380), (220, 230, 240)).save(cid_img)
        p8_pb = p8.run_strict_pipeline(
            raw_text=f"عبّئ نموذج جوازات تجديد إقامة مادة 18 للموظف أحمد علي المدني {valid_cid}",
            template_query="jawazat",
            output_path=str(td_p / "portal_bundle.pdf"),
            portal_bundle={"enabled": True, "civil_id_front": cid_img, "max_mb": 1.0},
        )
        p8_fl = p8.run_strict_pipeline(
            raw_text=f"عبّئ نموذج جوازات تجديد إقامة مادة 18 للموظف أحمد علي المدني {valid_cid}",
            template_query="jawazat",
            output_path=str(td_p / "flattened_ro.pdf"),
            flatten_readonly=True,
        )
        check(
            "pipeline_v85_portal_bundle_and_flatten",
            p8_pb.get("status") == "APPROVED"
            and p8_pb.get("extra", {}).get("portal_bundle", {}).get("within_limit") is True
            and p8_fl.get("status") == "APPROVED"
            and p8_fl.get("extra", {}).get("flattened_readonly") is True,
            str((p8_pb.get("status"), p8_fl.get("status"))),
        )

        # v8.5: Stage 05 DOCX Page Overflow Gate (preserved -> APPROVED, expanded -> HOLD->04)
        p8_pg_ok = p8.run_strict_pipeline(
            raw_text=f"عبّئ طلب إجازة للموظف خالد ناصر المدني {valid_cid}",
            template_query="leave",
            output_path=str(td_p / "pg_ok.docx"),
            check_page_overflow=True,
        )
        ov_docx_tpl = str(td_p / "ov_tpl.docx")
        d_ov = Document()
        d_ov.add_paragraph("{BODY}")
        d_ov.save(ov_docx_tpl)
        ov_docx_data = str(td_p / "ov_docx_data.json")
        Path(ov_docx_data).write_text(json.dumps({"global_replacements": [{"old": "{BODY}", "new": ("سطر طويل جداً\n" * 80)}]}, ensure_ascii=False), encoding="utf-8")
        p8_pg_hold = p8.run_strict_pipeline(
            mode="docx",
            template_path=ov_docx_tpl,
            data_json=ov_docx_data,
            output_path=str(td_p / "pg_hold.docx"),
            check_page_overflow=True,
        )
        check(
            "pipeline_v85_docx_page_overflow_gate",
            p8_pg_ok.get("status") == "APPROVED"
            and p8_pg_hold.get("status") == "HOLD"
            and p8_pg_hold.get("return_to_stage") == "04",
            str((p8_pg_ok.get("status"), p8_pg_hold.get("status"), p8_pg_hold.get("return_to_stage"))),
        )

        # v8.6: MRV-A & MRV-B Visa MRZ parser
        mrv_no = "V12345678"
        mrv_l1 = "V<KWTALALI<<AHMED<SALEM<<<<<<<<<<<<<<<<<<<<<"
        mrv_l2 = f"{mrv_no}{vk.mrz_check_digit(mrv_no)}EGY900515{vk.mrz_check_digit('900515')}M280515{vk.mrz_check_digit('280515')}<<<<<<<<<<<<<<<<"
        mrv_res = vk.parse_mrz_mrv(mrv_l1, mrv_l2, today=today)
        check("mrz_mrv_visa_valid", mrv_res["valid"] and mrv_res["format"] == "MRV-A" and mrv_res["fields"]["visa_no"] == mrv_no, str(mrv_res.get("errors")))

        # v8.6: TD3 vs TD1 cross-document DOB conflict -> HOLD -> 03
        conflict_pdf = str(td_p / "conflict_docs.pdf")
        cdoc = pymupdf.open()
        cpg = cdoc.new_page(width=595, height=842)
        cpg.insert_text(
            pymupdf.Point(30, 80),
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\nL898902C36UTO7408122F1204159ZE184226B<<<<<10\n"
            + f"{td1_l1}\n{td1_l2}\n{td1_l3}",
            fontsize=9,
        )
        cdoc.save(conflict_pdf)
        cdoc.close()
        p8_conf = p8.run_strict_pipeline(
            raw_text="عبّئ طلب إجازة",
            template_query="leave",
            attachments=[conflict_pdf],
            out_dir=str(td_p),
        )
        check(
            "td3_td1_cross_doc_conflict_hold_v86",
            p8_conf.get("status") == "HOLD" and p8_conf.get("return_to_stage") == "03",
            str((p8_conf.get("status"), p8_conf.get("return_to_stage"))),
        )

        # v8.6: Bundled DOCX auto-mapped Batch ZIP from free Arabic CSV (zero manual docx_spec)
        sal_csv = td_p / "salary_batch.csv"
        sal_csv.write_text(
            f"الاسم,المدني,الجنسية,المهنة,الراتب,الشركة\nجاسم محمد العلي,{valid_cid},مصر,محاسب,650.000,شركة الخليج للتجارة\n",
            encoding="utf-8-sig",
        )
        sal_zip = str(td_p / "salary_batch.zip")
        sal_bres = br.run_batch(
            str(REFS_DIR / "vault_templates" / "shahadat_ratib_ar.docx"),
            str(sal_csv),
            sal_zip,
            mode="docx",
        )
        with zipfile.ZipFile(sal_zip, "r") as zf_s:
            s_names = zf_s.namelist()
            s_doc_xml = zipfile.ZipFile(zf_s.open(s_names[0])).read("word/document.xml").decode("utf-8", errors="replace") if s_names else ""
        check(
            "batch_bundled_docx_auto_map_v86",
            sal_bres["succeeded"] == 1 and "جاسم محمد العلي" in s_doc_xml and "شركة الخليج للتجارة" in s_doc_xml,
            str((sal_bres["succeeded"], len(s_names))),
        )

        # v8.7: Flat PDF vector box detector + coordinate grid PNGs
        box_pdf = str(td_p / "boxed_flat.pdf")
        bdoc = pymupdf.open()
        bpg = bdoc.new_page(width=595, height=842)
        bpg.draw_rect(pymupdf.Rect(100, 120, 320, 148), color=(0, 0, 0), width=1)
        bpg.draw_rect(pymupdf.Rect(100, 170, 320, 198), color=(0, 0, 0), width=1)
        bdoc.save(box_pdf)
        bdoc.close()
        grid_dir = str(td_p / "grid_out")
        det_res = fe.detect_flat_boxes(box_pdf, grid_dir=grid_dir)
        check(
            "detect_flat_boxes_and_grid_v87",
            det_res.get("ok") and det_res["pages_info"][0]["boxes_count"] >= 2 and len(det_res["grid_images"]) == 1 and os.path.isfile(det_res["grid_images"][0]),
            str((det_res["pages_info"][0]["boxes_count"], len(det_res["grid_images"]))),
        )

        # v8.7: Multi-employee free text -> Batch ZIP via pipeline_v8
        valid_cid2 = _build_valid_paci("28803100124")
        multi_txt = (
            f"1- عبّئ شهادة راتب عربي للموظف خالد علي سالم المدني {valid_cid} راتب 500 شركة الخليج\n"
            f"---\n"
            f"2- عبّئ شهادة راتب عربي للموظف فهد ناصر العلي المدني {valid_cid2} راتب 600 شركة الخليج"
        )
        p8_txt_batch = p8.run_strict_pipeline(
            mode="batch",
            template_query="shahadat_ratib_ar",
            raw_text=multi_txt,
            output_path=str(td_p / "text_batch.zip"),
        )
        check(
            "whatsapp_multi_text_to_batch_zip_v87",
            p8_txt_batch.get("status") == "APPROVED" and p8_txt_batch.get("extra", {}).get("succeeded") == 2,
            str((p8_txt_batch.get("status"), p8_txt_batch.get("extra"))),
        )

        # v8.7: L0 Formula Injection Guard in Qayd XBRL inlineStr
        qayd_inj_data = str(td_p / "qayd_inj.json")
        Path(qayd_inj_data).write_text(json.dumps({"sheets": {"بيانات التوثيق": {"D10": "=HYPERLINK(\"http://evil\")"}}}, ensure_ascii=False), encoding="utf-8")
        qayd_inj_out = str(td_p / "qayd_inj_out.xlsm")
        q_inj_res = qxp.patch_qayd_xlsm(qayd_tpl, qayd_inj_out, json.loads(Path(qayd_inj_data).read_text(encoding="utf-8")))
        with zipfile.ZipFile(qayd_inj_out, "r") as zinj:
            sh1_txt = zinj.read("xl/worksheets/sheet1.xml").decode("utf-8", errors="replace")
        check("l0_formula_injection_guard_v87", q_inj_res.get("ok") and "'=HYPERLINK" in sh1_txt)

        # v8.8: Arabic & English text-month date parsing
        d_ar1 = vk.normalize_kuwait_date("15 مايو 2026")
        d_ar2 = vk.normalize_kuwait_date("6 كانون الأول 2026")
        d_en1 = vk.normalize_kuwait_date("15 MAY 2026")
        d_en2 = vk.normalize_kuwait_date("06 Dec 2026")
        check(
            "arabic_and_english_text_dates_v88",
            d_ar1.get("dmy") == "15/05/2026"
            and d_ar2.get("dmy") == "06/12/2026"
            and d_en1.get("dmy") == "15/05/2026"
            and d_en2.get("dmy") == "06/12/2026",
            str((d_ar1.get("dmy"), d_ar2.get("dmy"), d_en1.get("dmy"), d_en2.get("dmy"))),
        )

        # v8.8: Structured Kuwait QR payload parser (JSON & pipe/key-value)
        qr_j = p8._parse_kuwait_qr_payload(json.dumps({"civilId": valid_cid, "passportNo": "A1234567", "name_en": "AHMED ALI"}))
        qr_kv = p8._parse_kuwait_qr_payload(f"cid={valid_cid}|passport=B7654321|exp=15 May 2028")
        check(
            "kuwait_qr_structured_parser_v88",
            qr_j.get("civil_id") == valid_cid
            and qr_j.get("passport_no") == "A1234567"
            and qr_kv.get("civil_id") == valid_cid
            and qr_kv.get("expiry_date") == "15/05/2028",
            str((qr_j, qr_kv)),
        )

        # v8.8: Stage 05 DOCX zero-change guard -> HOLD -> 04
        zc_data = str(td_p / "zero_change.json")
        Path(zc_data).write_text(json.dumps({"global_replacements": [{"old": "{NON_EXISTENT_TOKEN}", "new": "قيمة"}]}, ensure_ascii=False), encoding="utf-8")
        p8_zc = p8.run_strict_pipeline(
            mode="docx",
            template_path=ov_docx_tpl,
            data_json=zc_data,
            output_path=str(td_p / "zc_out.docx"),
        )
        check(
            "docx_zero_change_hold_gate_v88",
            p8_zc.get("status") == "HOLD" and p8_zc.get("return_to_stage") == "04",
            str((p8_zc.get("status"), p8_zc.get("return_to_stage"))),
        )


        # v36.1.46: Kuwaiti government identifiers & residency articles
        un_ok = vk.validate_kuwait_uniform_number("123456789")
        un_bad = vk.validate_kuwait_uniform_number("12345")
        ra_ok = vk.validate_residency_article("مادة 18")
        ra_bad = vk.validate_residency_article("99")
        cr_ok = vk.validate_moci_cr("456789")
        lic_ok = vk.validate_moci_license("1234/2025")
        pam_ok = vk.validate_pam_file_number("987654321")
        pif_ok = vk.validate_pifss_number("11223344")
        check(
            "kuwait_gov_validators_v36146",
            un_ok["valid"] and not un_bad["valid"]
            and ra_ok["valid"] and ra_ok["article"] == "18" and not ra_bad["valid"]
            and cr_ok["valid"] and lic_ok["valid"] and pam_ok["valid"] and pif_ok["valid"]
            and "BBKU" in vk.KUWAIT_IBAN_BANKS and "RJHI" in vk.KUWAIT_IBAN_BANKS,
            str((un_ok["valid"], ra_ok["article"], cr_ok["valid"], lic_ok["valid"], pam_ok["valid"], pif_ok["valid"])),
        )

        # v36.1.46: Hawyti / Sahel QR parser (Base64 JSON, URL query, Arabic KV)
        import base64 as _b64
        b64_qr = _b64.b64encode(json.dumps({"civilId": valid_cid, "uniformNo": "123456789", "paciNo": "12345678"}).encode("utf-8")).decode("ascii")
        qr_b64 = vk.parse_kuwait_qr_payload(b64_qr)
        qr_url = vk.parse_kuwait_qr_payload(f"https://sahel.gov.kw/verify?cid={valid_cid}&passport=K9988776&exp=2029-03-10")
        qr_ar = vk.parse_kuwait_qr_payload(f"الرقم المدني: {valid_cid} | الرقم الموحد: 123456789 | الرقم الآلي: 12345678")
        check(
            "kuwait_qr_hawyti_sahel_formats_v36146",
            qr_b64.get("civil_id") == valid_cid and qr_b64.get("uniform_number") == "123456789" and qr_b64.get("paci_number") == "12345678"
            and qr_url.get("passport_no") == "K9988776" and qr_url.get("expiry_date") == "10/03/2029"
            and qr_ar.get("civil_id") == valid_cid and qr_ar.get("paci_number") == "12345678",
            str((qr_b64, qr_url, qr_ar)),
        )

        # v36.1.46: Flat PDF underline detection & portal preset bundle (grayscale)
        ul_pdf = str(td_p / "underline_form.pdf")
        ul_doc = pymupdf.open()
        ul_pg = ul_doc.new_page(width=595, height=842)
        ul_pg.draw_line(pymupdf.Point(100, 140), pymupdf.Point(340, 140), color=(0, 0, 0), width=1.0)
        ul_doc.save(ul_pdf)
        ul_doc.close()
        ul_det = fe.detect_flat_boxes(ul_pdf)
        ul_boxes = ul_det.get("pages_info", [{}])[0].get("boxes", [])
        portal_out = str(td_p / "sahel_portal_gray.pdf")
        portal_res = fe.bundle_portal_submission(ul_pdf, portal_out, portal="sahel", grayscale=True)
        check(
            "flat_underline_and_portal_presets_v36146",
            ul_det.get("ok") and any(b.get("kind") == "underline" for b in ul_boxes)
            and portal_res.get("ok") and portal_res.get("within_limit") and portal_res.get("portal") == "sahel" and portal_res.get("grayscale"),
            str((len(ul_boxes), portal_res.get("portal"), portal_res.get("within_limit"))),
        )

        # v36.1.46: Qayd standalone audit CLI + KWD 3-decimal & negative cash checks
        q_aud_json = str(td_p / "qayd_audit_spec.json")
        Path(q_aud_json).write_text(
            json.dumps({
                "audit": {
                    "balance_sheet": {"current": {"assets": 100.0, "equity": 60.0, "liabilities": 40.0, "cash": -5.0}},
                },
                "sheets": {"قائمة المركز المالي": {"C5": 12.3456}},
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        import subprocess as _sp
        q_cli = _sp.run(
            [sys.executable, str(SCRIPT_DIR / "qayd_xbrl_patcher.py"), "--compact", "audit", "--data", q_aud_json],
            capture_output=True, text=True, timeout=15, shell=False,
        )
        q_cli_out = json.loads(q_cli.stdout) if q_cli.stdout.strip() else {}
        check(
            "qayd_audit_cli_and_kwd_precision_v36146",
            q_cli.returncode == 0 and q_cli_out.get("ok") and len(q_cli_out.get("warnings", [])) >= 2,
            str((q_cli.returncode, len(q_cli_out.get("warnings", [])))),
        )

        # v36.1.46: Batch Kuwaiti government CSV presets
        preset_ok = True
        for p_name in ("pam_work_permit", "moci_license", "municipality_permit", "pifss_insured"):
            out_c = str(td_p / f"preset_{p_name}.csv")
            r_c = br.generate_template_csv(out_c, form_type=p_name)
            if not (r_c.get("ok") and os.path.isfile(out_c) and len(r_c.get("columns", [])) >= 10):
                preset_ok = False
        check("batch_kuwait_gov_csv_presets_v36146", preset_ok)


        # v36.2.0: Flat PDF vector checkboxes + multi-row tables
        cb_tbl_out = str(td_p / "flat_cb_tbl_out.pdf")
        cb_tbl_res = fe.fill_flat_pdf(
            ul_pdf,
            cb_tbl_out,
            overlays=[
                {"page": 0, "kind": "checkbox", "checked": True, "symbol": "check", "x": 80, "y": 100, "size": 12},
                {"page": 0, "kind": "checkbox", "checked": True, "symbol": "dot", "x": 110, "y": 100, "size": 10},
            ],
            tables=[{
                "page": 0, "start_y": 220, "row_height": 22, "max_rows": 2,
                "columns": [
                    {"key": "name", "x": 300, "width": 180, "align": "right", "size": 10},
                    {"key": "salary", "x": 120, "width": 100, "align": "left", "size": 10},
                ],
                "rows": [
                    {"name": "أحمد علي", "salary": "650.000"},
                    {"name": "سالم فهد", "salary": "720.500"},
                    {"name": "صف فائض", "salary": "100.000"},
                ],
            }],
        )
        check(
            "flat_pdf_checkboxes_and_tables_v3620",
            cb_tbl_res.get("ok") and cb_tbl_res.get("checkboxes_drawn") == 2 and len(cb_tbl_res.get("table_overflows", [])) == 1,
            str((cb_tbl_res.get("checkboxes_drawn"), cb_tbl_res.get("table_overflows"))),
        )

        # v36.2.0: Flat PDF coordinate calibration (calibrate_flat_template)
        cal_pdf = str(td_p / "cal_form.pdf")
        cdoc = pymupdf.open()
        cpg = cdoc.new_page(width=595, height=842)
        cpg.draw_rect(pymupdf.Rect(180, 120, 340, 142), color=(0, 0, 0), width=0.8)
        cpg.insert_text(pymupdf.Point(348, 134), "Civil ID", fontsize=10)
        cdoc.save(cal_pdf)
        cdoc.close()
        cal_res = fe.calibrate_flat_template(cal_pdf)
        check(
            "flat_pdf_coordinate_calibration_v3620",
            cal_res.get("ok") and cal_res.get("calibrated_count", 0) >= 1
            and any(o.get("field") == "civil_id" for o in cal_res.get("calibrated_overlays", [])),
            str((cal_res.get("calibrated_count"), cal_res.get("calibrated_overlays"))),
        )

        # v36.2.0: Auto field-map generator & template_vault.build_vault_entry
        import template_vault as tv
        gfm_res = fe.generate_field_map(str(SKILL_ROOT / "references" / "namoudhaj_jawazat.pdf"))
        vb_res = tv.build_vault_entry(str(SKILL_ROOT / "references" / "talab_ijaza.docx"), key="test_leave_tpl")
        check(
            "auto_field_map_and_vault_entry_v3620",
            gfm_res.get("ok") and gfm_res.get("mapped_count", 0) >= 10 and "### خريطة حقول تلقائية" in gfm_res.get("markdown", "")
            and vb_res.get("ok") and vb_res.get("read_only") and not vb_res.get("allow_modify_drive")
            and vb_res.get("vault_entry", {}).get("key") == "test_leave_tpl",
            str((gfm_res.get("mapped_count"), vb_res.get("vault_entry", {}).get("ext"))),
        )

        # v36.2.0: Ashal & PIFSS portal-ready batch exports
        portal_rec_json = str(td_p / "portal_records.json")
        Path(portal_rec_json).write_text(json.dumps([
            {
                "الاسم العربي": "أحمد محمد علي السالم",
                "الاسم الإنجليزي": "AHMED MOHAMMED ALI ALSALEM",
                "الرقم المدني": valid_cid,
                "الرقم الموحد": "123456789",
                "رقم الجواز": "A1234567",
                "تاريخ انتهاء الجواز": "2029-05-15",
                "الجنسية": "الكويت",
                "المهنة": "محاسب",
                "الراتب الأساسي": "850.5",
                "العلاوة الاجتماعية": "150",
                "رقم التأمينات": "11223344",
                "الآيبان": "KW81CBKU0000000000001234560101",
                "الهاتف": "99112233",
            }
        ], ensure_ascii=False), encoding="utf-8")
        ashal_out = str(td_p / "ashal_export.xlsx")
        pifss_out = str(td_p / "pifss_export.csv")
        ash_res = br.export_ashal_batch(portal_rec_json, ashal_out)
        pif_res = br.export_pifss_batch(portal_rec_json, pifss_out)
        check(
            "ashal_and_pifss_portal_export_v3620",
            ash_res.get("ok") and ash_res.get("succeeded") == 1 and os.path.isfile(ashal_out)
            and pif_res.get("ok") and pif_res.get("succeeded") == 1 and os.path.isfile(pifss_out),
            str((ash_res.get("succeeded"), pif_res.get("succeeded"))),
        )

        # v36.2.0: Payroll-to-forms reconciliation by PACI Civil ID
        payroll_json = str(td_p / "payroll_sheet.json")
        Path(payroll_json).write_text(json.dumps([
            {"الرقم المدني": valid_cid, "الاسم": "أحمد محمد", "الراتب": "900.000", "الآيبان": "KW81CBKU0000000000001234560101"}
        ], ensure_ascii=False), encoding="utf-8")
        rec_res = br.reconcile_payroll_batch(payroll_json, portal_rec_json)
        check(
            "payroll_to_forms_reconciliation_v3620",
            (not rec_res.get("ok")) and rec_res.get("matched_count") == 1
            and len(rec_res.get("salary_mismatches", [])) == 1
            and rec_res["salary_mismatches"][0]["diff_kwd"] == 49.5,
            str(rec_res.get("salary_mismatches")),
        )


        # v36.3.0: KWD Tafqeet (AR+EN) & Hijri <-> Gregorian conversion
        tfq = vk.tafqeet_kwd("850.500")
        h2g = vk.hijri_to_gregorian("1447-09-01")
        g2h = vk.gregorian_to_hijri(h2g["gregorian_dmy"]) if h2g.get("valid") else {}
        check(
            "kwd_tafqeet_and_hijri_v3630",
            tfq.get("valid") and "ثمانمائة" in tfq.get("arabic_words", "") and "خمسمائة" in tfq.get("arabic_words", "")
            and "Eight Hundred Fifty" in tfq.get("english_words", "")
            and h2g.get("valid") and g2h.get("valid") and g2h.get("hijri_month_ar") == "رمضان",
            str((tfq.get("arabic_words"), h2g.get("gregorian_dmy"), g2h.get("hijri_dmy"))),
        )

        # v36.3.0: Kuwait Civil ID Back-Side Parser
        cid_back_txt = "الرقم الآلي: 12345678 | محافظة حولي منطقة السالمية قطعة 4 شارع سالم المبارك مبنى 12 دور 3 شقة 8 | الكفيل: شركة الخليج للتجارة | مادة الإقامة 18 | فصيلة الدم O+"
        cb_res = vk.parse_kuwait_civil_id_back(cid_back_txt)
        cbf = cb_res.get("fields", {})
        check(
            "kuwait_civil_id_back_parser_v3630",
            cb_res.get("ok") and cbf.get("paci_number") == "12345678"
            and cbf.get("governorate") == "محافظة حولي"
            and cbf.get("block") == "4" and cbf.get("residency_article") == "18"
            and cbf.get("blood_type") == "O+" and "شركة الخليج" in cbf.get("sponsor_name", ""),
            str(cbf),
        )

        # v36.3.0: Multi-Form Transaction Pack (employee_renewal -> ZIP)
        pack_zip = str(td_p / "employee_renewal_pack.zip")
        pack_txt = f"الاسم أحمد محمد علي السالم AHMED MOHAMMED ALI الرقم المدني {valid_cid} رقم الجواز A1234567 انتهاء الجواز 15/05/2029 راتب 850 د.ك المهنة محاسب شركة النور للتجارة هاتف 99112233"
        pack_res = p8.run_transaction_pack("employee_renewal", pack_txt, pack_zip)
        check(
            "multi_form_transaction_pack_v3630",
            pack_res.get("ok") and pack_res.get("succeeded") == 2 and os.path.isfile(pack_zip),
            str((pack_res.get("succeeded"), pack_res.get("failed"))),
        )

        # v36.3.0: Form-to-Form Transfer (filled jawazat PDF -> salary cert DOCX)
        tr_out = str(td_p / "transferred_salary_cert.docx")
        tr_res = p8.transfer_form_to_form(
            source_form_path=p8_ok["output_file"],
            target_template="shahadat_ratib_ar",
            output_path=tr_out,
            overrides_text="راتب 950 د.ك شركة الخليج للتجارة",
        )
        check(
            "form_to_form_transfer_v3630",
            tr_res.get("ok") and tr_res.get("transferred") and os.path.isfile(tr_out),
            str((tr_res.get("status"), tr_res.get("transferred"))),
        )

        # v36.3.0: Arabic Audit Summary attached to pipeline result
        aud_sum = p8_ok.get("audit_summary", {})
        check(
            "arabic_audit_summary_v3630",
            isinstance(aud_sum, dict) and aud_sum.get("filled_count", 0) >= 1 and "الحقول المعبّأة" in aud_sum.get("summary_ar", ""),
            str(aud_sum.get("summary_ar", "")[:120]),
        )

        # v36.4.0: Kuwait Commercial License & Signature Authorization Parser
        co_res = vk.parse_kuwait_company_auth(
            "اسم الشركة: شركة الأفق للتجارة العامة ذات مسؤولية محدودة، الرقم المدني للجهة: 12345678، "
            "رقم الملف: 123456789، رقم الترخيص التجاري: 2024/55123، السجل التجاري: 456789، "
            "الرقم المركزي: 9988776، تاريخ انتهاء الترخيص: 30/11/2027، "
            "المفوض بالتوقيع: خالد عبدالله الصباح 285010101234 (منفرد)"
        )
        co_p = co_res.get("parsed", {})
        check(
            "kuwait_company_auth_parser_v3640",
            co_res.get("ok") and co_p.get("company_civil_id") == "12345678"
            and co_p.get("cr_no") == "456789" and co_p.get("signatory_authority") == "منفرد",
            str(co_p),
        )

        # v36.4.0: Kuwait Expiry & Legal Compliance Gate
        comp_res = vk.check_kuwait_compliance_gate(
            {"passport_expiry": "15/02/2026", "civil_id": "260010101236"},
            template_name="namoudhaj_jawazat.pdf",
            today=datetime.date(2026, 1, 1),
        )
        codes = {a["code"] for a in comp_res.get("alerts", [])}
        check(
            "kuwait_compliance_gate_v3640",
            comp_res.get("ok") and "PASSPORT_LT_6_MONTHS" in codes and "PAM_AGE_60_PLUS_RULE" in codes,
            str(codes),
        )

        # v36.4.0: In-Place Standard XLSX Form Filler + Diff Filled Forms
        import openpyxl
        wb_tpl = openpyxl.Workbook()
        ws_tpl = wb_tpl.active
        ws_tpl.title = "WPS"
        ws_tpl.views.sheetView[0].rightToLeft = True
        ws_tpl.merge_cells("B2:C2")
        ws_tpl["A2"] = "الاسم"
        ws_tpl["A3"] = "الراتب"
        xlsx_tpl = str(td_p / "wps_tpl.xlsx")
        wb_tpl.save(xlsx_tpl)
        wb_tpl.close()

        xlsx_out1 = str(td_p / "wps_filled_1.xlsx")
        xlsx_out2 = str(td_p / "wps_filled_2.xlsx")
        xr1 = fe.fill_xlsx_template(xlsx_tpl, xlsx_out1, {
            "cells": {
                "WPS!C2": "أحمد سالم العلي",
                "WPS!B3": {"value": 850.5, "kwd_format": True},
            }
        })
        xr2 = fe.fill_xlsx_template(xlsx_tpl, xlsx_out2, {
            "cells": {
                "WPS!C2": "أحمد سالم العلي",
                "WPS!B3": {"value": 920.75, "kwd_format": True},
            }
        })
        diff_res = fe.diff_filled_forms(xlsx_out1, xlsx_out2)
        check(
            "xlsx_in_place_filler_v3640",
            xr1.get("ok") and xr1.get("cells_updated") == 2 and len(xr1.get("merged_remapped", [])) == 1,
            str(xr1),
        )
        check(
            "diff_filled_forms_v3640",
            diff_res.get("ok") and diff_res.get("changed_count") == 1 and "مقارنة النموذجين" in diff_res.get("summary_ar", ""),
            str(diff_res.get("summary_ar")),
        )

        # v36.4.0: Transparent Stamp Preparation + Multi-Placement PDF & DOCX Stamp
        from PIL import Image, ImageDraw
        raw_stamp = str(td_p / "raw_stamp.png")
        sim = Image.new("RGB", (120, 60), (255, 255, 255))
        ImageDraw.Draw(sim).ellipse((15, 10, 105, 50), outline=(20, 40, 180), width=4)
        sim.save(raw_stamp)
        clean_png = str(td_p / "clean_stamp.png")
        cs_res = fe.prepare_transparent_stamp(raw_stamp, output_png=clean_png)
        stamped_docx = str(td_p / "stamped_salary.docx")
        sdx_res = fe.stamp_docx_image(tr_out, stamped_docx, raw_stamp, anchor_text="التوقيع")
        check(
            "transparent_stamp_engine_v3640",
            cs_res.get("ok") and os.path.isfile(clean_png) and sdx_res.get("ok") and os.path.isfile(stamped_docx),
            str((cs_res.get("width_px"), sdx_res.get("placed_in"))),
        )

        # v36.5.0: Portal Readiness Validator
        v365_pdf = str(td_p / "v365_jawazat.pdf")
        p8.run_strict_pipeline(
            raw_text="الاسم سالم علي SALEM ALI الرقم المدني 290051501233 جواز A1234567 انتهاء 15/05/2029 هاتف 99112233",
            mode="pdf", template_query="jawazat", output_path=v365_pdf,
        )
        pr_raw = fe.check_portal_readiness(v365_pdf, portal="sahel")
        v365_bundled = str(td_p / "v365_sahel_bundled.pdf")
        fe.bundle_portal_submission(v365_pdf, v365_bundled, portal="sahel", grayscale=True)
        pr_ready = fe.check_portal_readiness(v365_bundled, portal="sahel")
        check(
            "portal_readiness_validator_v3650",
            pr_raw.get("ok") and (not pr_raw.get("ready")) and pr_ready.get("ok") and pr_ready.get("ready") and pr_ready.get("unflattened_widgets") == 0,
            f"raw={pr_raw.get('ready')} bundled={pr_ready.get('summary_ar')}",
        )

        # v36.5.0: Multi-Document Cross-Verification
        cv_res = vk.cross_verify_documents({
            "passport": {"dob": "15/05/1990", "passport_no": "A1234567"},
            "civil_id": {"civil_id": "290051501233", "sponsor_name": "شركة الخليج للتجارة"},
            "contract_or_salary": {"civil_id": "290051501233", "passport_no": "A1234567", "sponsor_name": "شركة الأفق للتجارة", "salary_kwd": 850, "payroll_salary_kwd": 900},
            "company_auth": {"company_name_ar": "شركة الخليج للتجارة", "file_number": "123456789"},
        })
        check(
            "multi_doc_cross_verify_v3650",
            cv_res.get("ok") and cv_res.get("consistent") and len(cv_res.get("warnings", [])) >= 2,
            str((cv_res.get("consistent"), len(cv_res.get("warnings", [])))),
        )

        # v36.5.0: Expanded Transaction Packs v2 + Arabic Checklist in ZIP
        pack2_zip = str(td_p / "pack_transfer_v365.zip")
        pk2 = p8.run_transaction_pack(
            "residency_transfer",
            "الاسم فهد سالم العلي FAHAD SALEM الرقم المدني 290051501233 رقم الجواز A1234567 انتهاء الجواز 15/05/2029 راتب 800 د.ك المهنة محاسب شركة الخليج هاتف 99112233",
            pack2_zip,
        )
        with zipfile.ZipFile(pack2_zip) as zf2:
            z_names2 = zf2.namelist()
        check(
            "transaction_packs_v2_checklist_v3650",
            pk2.get("ok") and pk2.get("succeeded") == 2 and "قائمة_تدقيق_التسليم.txt" in z_names2 and "قائمة تدقيق التسليم" in pk2.get("checklist_ar", ""),
            str((pk2.get("succeeded"), z_names2)),
        )

        # v36.5.0: Local Company Profile Loader (--company-key)
        prof_file = str(td_p / "companies.json")
        Path(prof_file).write_text(json.dumps({
            "gulf": {"sponsor_name": "شركة الخليج للتجارة", "company_civil_id": "11223344", "file_number": "123456789"}
        }, ensure_ascii=False), encoding="utf-8")
        lp = stp.load_company_profile_by_key(prof_file, "gulf")
        check(
            "company_profile_loader_v3650",
            lp.get("ok") and lp["profile"]["company_civil_id"] == "11223344",
            str(lp),
        )

        # v36.5.0: PII Masking & Redacted Review Preview PDF
        msk = vk.mask_sensitive_text("المدني 290051501233 هاتف 99112233 آيبان KW81CBKU0000000000001234560101")
        red_pdf = str(td_p / "redacted_preview.pdf")
        rp_res = fe.create_redacted_preview_pdf(v365_pdf, red_pdf)
        check(
            "pii_masking_and_redacted_preview_v3650",
            msk.get("total_redacted") == 3 and "2900****1233" in msk.get("masked_text", "") and rp_res.get("ok") and os.path.isfile(red_pdf),
            str((msk.get("total_redacted"), rp_res.get("redacted_spans"))),
        )

        # v36.6.0: Missing Fields Arabic Request Generator
        mf_res = p8.build_missing_fields_request(["civil_id", "iban", "passport_expiry"], template_name="jawazat", applicant_name="أحمد العلي")
        check(
            "missing_fields_request_v3660",
            mf_res.get("ok") and mf_res.get("missing_count") == 3 and "الرقم المدني" in mf_res.get("message_ar", "") and "الآيبان" in mf_res.get("message_ar", ""),
            str(mf_res.get("missing_count")),
        )

        # v36.6.0: Work Permit & Dhaman Parser
        wp_res = vk.parse_kuwait_work_permit_and_dhaman(
            "رقم إذن العمل: WP-2026-8812، تاريخ بداية إذن العمل: 01/01/2026، تاريخ انتهاء إذن العمل: 31/12/2027، "
            "المهنة المعتمدة: PRO، الراتب المسجل: 650.5، رقم الملف: 123456789، "
            "رقم وثيقة الضمان: DH-998877، انتهاء الضمان الصحي: 31/12/2027"
        )
        wp_p = wp_res.get("parsed", {})
        check(
            "work_permit_and_dhaman_parser_v3660",
            wp_res.get("ok") and wp_p.get("work_permit_no") == "WP-2026-8812" and wp_p.get("pam_job_title") == "مندوب معاملات" and wp_p.get("dhaman_policy_no") == "DH-998877",
            str(wp_p),
        )

        # v36.6.0: Official Kuwait Lookup Normalizer
        lk_a = vk.normalize_kuwait_official_lookup("area", "السالميه")
        lk_n = vk.normalize_kuwait_official_lookup("nationality", "EGY")
        lk_b = vk.normalize_kuwait_official_lookup("bank", "NBK")
        check(
            "kuwait_official_lookup_normalizer_v3660",
            lk_a.get("area") == "السالمية" and lk_a.get("governorate") == "محافظة حولي" and lk_n.get("official") == "مصر" and lk_b.get("official") == "بنك الكويت الوطني",
            str((lk_a.get("area"), lk_a.get("governorate"), lk_n.get("official"), lk_b.get("official"))),
        )

        # v36.6.0: Batch Exception Triage Report
        exc_xlsx = str(td_p / "batch_exceptions.xlsx")
        exc_res = br.build_batch_exception_report([
            {"ok": True, "name": "سالم العلي", "civil_id": "290051501233", "warnings": []},
            {"ok": True, "name": "خالد فهد", "civil_id": "285010101234", "warnings": ["صلاحية الجواز أقل من 6 أشهر"]},
            {"ok": False, "name": "ناصر علي", "status": "HOLD", "return_to_stage": "03", "reason": "رقم مدني غير صالح"},
        ], output_xlsx=exc_xlsx)
        check(
            "batch_exception_report_v3660",
            exc_res.get("ok") and exc_res.get("ready_count") == 1 and exc_res.get("warned_count") == 1 and exc_res.get("hold_count") == 1 and os.path.isfile(exc_xlsx),
            str(exc_res.get("summary_ar")),
        )

        # v36.6.0: Visual Overlap & RTL Guard
        vqa_bad = fe.check_visual_overlap_and_rtl([
            {"page": 0, "x": 100, "y": 100, "width": 120, "height": 20, "text": "أحمد العلي", "align": "left"},
            {"page": 0, "x": 110, "y": 102, "width": 120, "height": 20, "text": "سالم فهد", "align": "left"},
        ])
        check(
            "visual_overlap_and_rtl_guard_v3660",
            vqa_bad.get("ok") and (not vqa_bad.get("clean")) and vqa_bad.get("overlap_count") == 1 and vqa_bad.get("rtl_warning_count") == 2,
            str(vqa_bad.get("summary_ar")),
        )

        # v36.7.0: Qayd XBRL Decimal Balance-Sheet Audit & Diff
        bs_bad = qxp.audit_financials({"total_assets": "10000.000", "total_liabilities": "4000.000", "total_equity": "5500.000", "income_statement_net_profit": "1200.000", "equity_net_profit": "1100.000"}, {})
        bs_ok = qxp.audit_financials({"total_assets": "10000.000", "total_liabilities": "4000.000", "total_equity": "6000.000", "income_statement_net_profit": "1200.000", "equity_net_profit": "1200.000"}, {})
        check(
            "qayd_decimal_bs_and_np_audit_v3670",
            (not bs_bad["ok"]) and len(bs_bad["errors"]) == 2 and bs_ok["ok"],
            str((len(bs_bad["errors"]), bs_ok["ok"])),
        )

        # v36.7.0: Hawyti Digital Card Parser
        hw_res = vk.parse_hawyti_digital_card(
            "الاسم بالعربية: فهد سالم العلي\nFull Name: FAHAD SALEM ALALI\nالرقم المدني: 290051501233\n"
            "الرقم الموحد: 123456789\nرقم الجواز: B7654321\nالجنسية: مصري\nتاريخ الانتهاء: 15/05/2028\n"
            "الرقم الآلي 87654321 محافظة حولي منطقة السالمية قطعة 4 فصيلة O+ الكفيل شركة الخليج مادة 18"
        )
        hw_f = hw_res.get("fields", {})
        check(
            "hawyti_digital_card_parser_v3670",
            hw_res.get("ok") and hw_f.get("civil_id") == "290051501233" and hw_f.get("nationality") == "مصر" and hw_f.get("paci_number") == "87654321",
            str(hw_f),
        )

        # v36.7.0: WPS Payroll Validator
        wps_ok = vk.validate_wps_payroll([
            {"civil_id": "290051501233", "iban": "KW81CBKU0000000000001234560101", "basic_salary": "700.000", "allowances": "150.500", "deductions": "50.000", "net_salary": "800.500"},
        ])
        wps_bad = vk.validate_wps_payroll([
            {"civil_id": "290051501233", "iban": "KW81CBKU0000000000001234560101", "basic_salary": "700", "allowances": "100", "deductions": "0", "net_salary": "850"},
            {"civil_id": "290051501233", "iban": "KW81CBKU0000000000001234560101", "basic_salary": "500", "allowances": "0", "deductions": "0", "net_salary": "500"},
        ])
        check(
            "wps_payroll_validator_v3670",
            wps_ok["ok"] and wps_ok["total_net_kwd"] == "800.500" and (not wps_bad["ok"]) and wps_bad["error_count"] >= 3,
            str((wps_ok["total_net_kwd"], wps_bad["error_count"])),
        )

        # v36.7.0: Auto Dual-Date & Sequential Ref Meta
        am = p8.generate_auto_meta(prefix="KW", today=datetime.date(2026, 2, 18))
        check(
            "auto_meta_dual_date_and_ref_v3670",
            am["ref_number"].startswith("KW-2026-") and am["gregorian_date"] == "18/02/2026" and am["hijri_date"] == "01/09/1447",
            str(am),
        )

        # v36.7.0: Router Hardening for new Kuwaiti flows
        import arabic_forms_v23 as af23
        check(
            "router_hardening_v3670",
            af23.classify("جهز لي حزمة تحويل إقامة من بيانات هويتي وإذن العمل") == "fill"
            and af23.classify("دقق كشف تحويل الرواتب wps وافحص جاهزية نموذج الجوازات لرفع سهل") == "validation"
            and af23.classify("قارن بين ملف قيد xbrl القديم والجديد") == "validation",
            "ok",
        )

        # v36.8.0: Scan Quality Gate & Auto-Crop
        sq_img = str(td_p / "scan_id.png")
        sq_crop = str(td_p / "scan_id_cropped.png")
        sim2 = Image.new("RGB", (700, 420), (5, 5, 5))
        dr2 = ImageDraw.Draw(sim2)
        dr2.rectangle((60, 40, 640, 380), fill=(225, 225, 225))
        for gx in range(80, 620, 20):
            dr2.line((gx, 60, gx, 360), fill=(30, 30, 30), width=2)
        sim2.save(sq_img)
        sq_res = p8.scan_quality_gate(sq_img, auto_crop_out=sq_crop)
        check(
            "scan_quality_gate_and_autocrop_v3680",
            sq_res.get("ok") and sq_res.get("acceptable") and os.path.isfile(sq_crop),
            str(sq_res.get("summary_ar")),
        )

        # v36.8.0: Kuwait Family Docs Parser (Marriage / Birth)
        fam_res = vk.parse_kuwait_family_docs(
            "عقد زواج رقم الوثيقة: MC-2022-4411، تاريخ الزواج: 10/06/2022، "
            "اسم الزوج: أحمد سالم العلي، اسم الزوجة: منى خالد حسن، الجنسية: مصرية"
        )
        fam_p = fam_res.get("parsed", {})
        check(
            "kuwait_family_docs_parser_v3680",
            fam_res.get("ok") and fam_p.get("doc_type") == "عقد زواج" and fam_p.get("document_no") == "MC-2022-4411" and fam_p.get("nationality") == "مصر",
            str(fam_p),
        )

        # v36.8.0: Transaction Delivery Manifest
        mn_json = str(td_p / "manifest.json")
        mn_res = p8.build_transaction_manifest([v365_bundled, tr_out], portal="sahel", output_json=mn_json)
        check(
            "transaction_delivery_manifest_v3680",
            mn_res.get("ok") and mn_res.get("files_count") == 2 and os.path.isfile(mn_json) and mn_res["files"][0].get("portal_ready") is True,
            str(mn_res.get("ref_number")),
        )

        # v36.8.0: DOCX Legal Immutability Verifier
        tpl_sal = str(SKILL_ROOT / "references" / "vault_templates" / "shahadat_ratib_ar.docx")
        vdl_res = fe.verify_docx_legal_immutability(tpl_sal, tr_out)
        check(
            "docx_legal_immutability_v3680",
            vdl_res.get("ok") and vdl_res.get("structure_preserved") and (vdl_res.get("changed_paragraphs_count", 0) + vdl_res.get("changed_cells_count", 0)) >= 1,
            str(vdl_res.get("summary_ar")),
        )

        # v36.8.0: Fast Diagnostic Doctor
        doc_res = p8.run_doctor()
        check(
            "pipeline_doctor_diagnostic_v3680",
            doc_res.get("ok") and doc_res.get("healthy") and doc_res.get("templates_ok", 0) >= 21,
            str(doc_res.get("summary_ar")),
        )

        # v36.9.0: Arabic/Numeric OCR Noise Cleaner
        ocr_dirty = "الرقم المدني: 29OO515O1233\u200f\nهاتف: 99ll2233\n~~~\nKW81CBKUOOOO000000001234560101\nP<KWTALALI<<FAHAD<<<<<<<<<<<<<<<<<<<<<<<<<<"
        ocr_c = vk.clean_arabic_ocr_noise(ocr_dirty)
        ct = ocr_c.get("cleaned_text", "")
        check(
            "arabic_ocr_noise_cleaner_v3690",
            ocr_c.get("ok") and "290051501233" in ct and "99112233" in ct and "KW81CBKU0000000000001234560101" in ct and "<<<" in ct,
            str(ocr_c.get("fixes_applied")),
        )

        # v36.9.0: Compact SKILL.md + CLI Cheatsheet presence
        cs_exists = (SKILL_ROOT / "references" / "cli-cheatsheet.md").is_file()
        sk_len = len((SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8"))
        check(
            "compact_skill_md_and_cli_cheatsheet_v3690",
            cs_exists and sk_len < 6500,
            f"chars={sk_len}, cheatsheet={cs_exists}",
        )

        # v37.0.0: Final Filled Form vs Source Verifier
        vf_res = fe.verify_filled_against_source(v365_pdf, {"civil_id": "290051501233", "passport_no": "A1234567", "phone": "99112233"})
        check(
            "verify_filled_against_source_v3700",
            vf_res.get("ok") and vf_res.get("all_matched") and vf_res.get("matched_count") == 3,
            str(vf_res.get("summary_ar")),
        )

        # v37.0.0: Field-Maps Auditor across all 21 local templates
        afm_res = fe.audit_field_maps()
        check(
            "audit_field_maps_21_templates_v3700",
            afm_res.get("ok") and afm_res.get("clean") and afm_res.get("templates_documented") >= 21,
            str(afm_res.get("summary_ar")),
        )

        # v37.1.0: Vehicle Registration & Driving License Parser
        veh_res = vk.parse_kuwait_vehicle_and_license(
            "رقم اللوحة: 12-54321\nرقم الشاصي: JTMHY7AJ5K4012345\nنوع المركبة: تويوتا لاندكروزر\n"
            "سنة الصنع: 2024\nاللون: أبيض\nانتهاء الدفتر: 15/11/2027\nانتهاء التأمين: 15/11/2027\n"
            "فئة الرخصة: خاصة\nرقم الرخصة: 99887766\nانتهاء الرخصة: 20/08/2030\nالرقم المدني: 290051501233"
        )
        check(
            "parse_kuwait_vehicle_and_license_v3710",
            veh_res.get("ok") and veh_res["parsed"].get("plate_number") == "12-54321"
            and veh_res["parsed"].get("chassis_number") == "JTMHY7AJ5K4012345"
            and veh_res["parsed"].get("license_category") == "خاصة",
            f"fields={veh_res.get('fields_extracted')}",
        )

        # v37.1.0: Deterministic Form Value Normalizer
        nv_res = vk.normalize_form_values({
            "issue_date": "09 Dec 2026",
            "expiry_date": "١٥/٠٥/٢٠٢٩",
            "basic_salary": "1,250.5 د.ك",
            "mobile_phone": "+965 9911-2233",
            "iban": "kw81 cbku 0000 0000 0000 1234 5601 01",
        })
        check(
            "normalize_form_values_v3710",
            nv_res.get("ok")
            and nv_res["normalized"].get("issue_date") == "09/12/2026"
            and nv_res["normalized"].get("expiry_date") == "15/05/2029"
            and nv_res["normalized"].get("basic_salary") == "1,250.500"
            and nv_res["normalized"].get("mobile_phone") == "99112233"
            and "basic_salary_tafqeet_ar" in nv_res["normalized"],
            str(nv_res.get("summary_ar")),
        )

        # v37.1.0: Save & Resume Transaction Draft
        draft_file = str(Path(td) / "tx_draft.json")
        sd_res = p8.save_transaction_draft(
            draft_file, "jawazat", {"full_name_ar": "سالم علي", "civil_id": "290051501233"},
            missing_fields=["passport_no", "iban"], applicant_name="سالم علي",
        )
        rd_res = p8.resume_transaction_draft(draft_file, updates={"passport_no": "A1234567", "iban": "KW81CBKU0000000000001234560101"})
        check(
            "save_and_resume_transaction_draft_v3710",
            sd_res.get("ok") and not sd_res.get("ready_to_fill")
            and rd_res.get("ok") and rd_res.get("ready_to_fill") and len(rd_res.get("remaining_missing", [])) == 0,
            str(rd_res.get("summary_ar")),
        )

        # v37.1.0: Visual Before/After Proof Renderer
        bap_out = str(Path(td) / "before_after_proof.png")
        bap_res = fe.render_before_after_proof(str(SKILL_ROOT / "references" / "namoudhaj_jawazat.pdf"), v365_pdf, bap_out, dpi=100)
        check(
            "render_before_after_proof_v3710",
            bap_res.get("ok") and os.path.isfile(bap_out) and bap_res.get("changed_regions", 0) >= 1,
            str(bap_res.get("summary_ar")),
        )

        # v37.1.0: Signatory Authority Gate (sole vs joint + expiry)
        auth_txt = (
            "اسم الشركة: شركة النور للتجارة ذ.م.م\nتاريخ انتهاء الاعتماد: 31/12/2028\n"
            "المفوض بالتوقيع: خالد ناصر الصباح 280010101234 منفرد\n"
            "المفوض بالتوقيع: بدر فهد العلي 285020201235 مجتمع"
        )
        sig_ok = vk.check_signatory_authority(auth_txt, ["خالد ناصر الصباح"], check_date="2026-12-09")
        sig_joint_fail = vk.check_signatory_authority(auth_txt, ["بدر فهد العلي"], check_date="2026-12-09")
        check(
            "check_signatory_authority_v3710",
            sig_ok.get("authorized") is True and sig_joint_fail.get("authorized") is False
            and any("مجتمع" in b for b in sig_joint_fail.get("blockers", [])),
            str(sig_ok.get("summary_ar")),
        )

        check(
            "pipeline_5_stage_approved_and_hold",
            enh_res.get("ok") and p8_ok.get("status") == "APPROVED" and os.path.isfile(p8_ok["output_file"])
            and p8_hold_01.get("return_to_stage") == "01"
            and p8_hold_02.get("return_to_stage") == "02"
            and p8_hold_03.get("return_to_stage") == "03",
        )

    passed = sum(1 for t in tests if t["ok"])
    failed = len(tests) - passed
    return {
        "skill": "kuwait-forms-master",
        "version": "66.6.0",
        "mode": "fill_only",
        "status": "PASS" if failed == 0 else "FAIL",
        "passed": passed,
        "failed": failed,
        "details": tests,
    }


if __name__ == "__main__":
    compact = "--compact" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print("Usage: python3 scripts/self_test.py [--health-check] [--compact]")
        sys.exit(0)
    def _dump(obj: dict) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(obj, ensure_ascii=False, indent=2)
    if "--health-check" in sys.argv:
        hc = run_health_check()
        print(_dump(hc))
        sys.exit(0 if hc["ready"] else 1)
    res = run_self_test()
    print(_dump(res))
    sys.exit(0 if res["failed"] == 0 else 1)
