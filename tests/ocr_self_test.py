"""Deterministic self-test for OCR Universal Core 8.13.0."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import portable_guard
import ocr_core
import advanced
import document_intelligence
import document_classifier
import quality_round5
import handwriting_round6
import handwriting_round10
import mrz_icao9303
import export_utils


def run_tests():
    checks = []

    # 1. portable_guard path validation
    assert portable_guard.portable_path("docs/sample.pdf") == "docs/sample.pdf"
    try:
        portable_guard.portable_path("../escape.pdf")
        raise AssertionError("Expected traversal rejection")
    except ValueError:
        pass
    checks.append(("portable_guard", "PASS"))

    # 2. ocr_core candidate fields (IBAN, date, civil ID)
    sample = "Civil ID: 290010112345\nDate: 2026-12-09\nIBAN: KW81CBKU0000000000001234560101"
    extracted = ocr_core.fields(sample)
    kinds = {item["type"] for item in extracted}
    assert {"civil_id_candidate", "date_candidate", "iban_candidate"}.issubset(kinds)
    iban_item = next(i for i in extracted if i["type"] == "iban_candidate")
    assert iban_item["validation"] == "checksum_valid"
    checks.append(("ocr_core.fields", "PASS"))

    # 3. advanced labeled_fields
    labeled = advanced.labeled_fields(
        "الاسم الكامل: أحمد علي\nNationality: Kuwaiti\nالرقم الموحد: 123456789\nرقم الفاتورة: INV-2026-01"
    )
    assert len(labeled) == 4
    checks.append(("advanced.labeled_fields", "PASS"))

    # 4. TD3 MRZ candidate & checksum validation
    mrz_text = (
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
        "L898902C36UTO7408122F1204159ZE184226B<<<<<10"
    )
    mrz = document_intelligence.td3_candidates(mrz_text)
    assert len(mrz) == 1 and mrz[0]["checksum_pass"] and mrz[0]["calendar_pass"]
    checks.append(("document_intelligence.td3_candidates", "PASS"))

    # 5. quality_round5 blank/uniform image detection
    blank = Image.new("RGB", (120, 60), "white")
    q = quality_round5.assess(blank)
    assert q["candidate"] == "blank" and q["human_review_required"] is True
    checks.append(("quality_round5.assess", "PASS"))

    # 6. handwriting bundled model loaders
    m6 = handwriting_round6.load_model()
    m10 = handwriting_round10.load_model10()
    assert m6["w2"].shape == (64, 10) and m10["w2"].shape == (96, 10)
    checks.append(("handwriting_models_load", "PASS"))

    # 7. Cross-skill intake export to data-entry-master
    sample_doc = {
        "schema_version": "1.0",
        "text": sample + "\n" + mrz_text,
        "review_required": True,
        "pages": [{
            "page": 1,
            "mean_word_confidence": 88.5,
            "fields": extracted,
            "labeled_fields": labeled,
            "mrz_candidates": mrz,
            "qr_codes": [],
        }],
    }
    intake = ocr_core.to_data_entry_intake(sample_doc, source_file="sample.pdf")
    assert intake["schema"] == "data-entry-master/intake/v1"
    assert intake["execution_authorized"] is False
    assert intake["record"].get("iban") == "KW81CBKU0000000000001234560101"
    assert intake["field_sources"].get("passport_number") == "passport"
    checks.append(("ocr_core.to_data_entry_intake", "PASS"))

    # 8. Batch directory extraction (including preflight & recursive)
    import batch_extract
    with tempfile.TemporaryDirectory() as _btd:
        sub_d = Path(_btd) / "sub"
        sub_d.mkdir()
        img_p = Path(_btd) / "page1.png"
        img_p2 = sub_d / "page2.png"
        Image.new("RGB", (300, 120), (255, 255, 255)).save(img_p, format="PNG")
        Image.new("RGB", (300, 120), (255, 255, 255)).save(img_p2, format="PNG")
        b_res = batch_extract.extract_directory_to_intake(_btd, recursive=True, preflight=True)
        assert b_res["schema"] == "data-entry-master/batch-intake/v1"
        assert b_res["total_files"] == 2 and b_res["succeeded"] == 2
        assert b_res["execution_authorized"] is False
        assert "document_type_counts" in b_res
    checks.append(("batch_extract.extract_directory_to_intake", "PASS"))

    # 9. Arabic text integrity: Presentation Forms-B vs intentional Forms-A & BiDi controls
    clean_with_religious = "بسم ﷲ الرحمن الرحيم ﷺ ﷽"
    ig_clean = ocr_core.inspect_arabic_text_integrity(clean_with_religious)
    assert ig_clean["contamination_type"] == "clean"
    assert ig_clean["intentional_ligatures_a_count"] == 3
    assert ig_clean["needs_repair"] is False

    bidi_dirty = "الاسم\u200f: \u202eأحمد"
    ig_bidi = ocr_core.inspect_arabic_text_integrity(bidi_dirty)
    assert ig_bidi["contamination_type"] == "bidi_controls_only"
    assert ig_bidi["bidi_control_count"] == 2
    assert ig_bidi["needs_repair"] is True
    checks.append(("arabic_text_integrity.inspect_and_bidi", "PASS"))

    # 10. Reorder-before-NFKC visual Arabic repair preserves lam-alef ligatures & Forms-A
    visual_baked = "\uFEFB\uFEED ﷲ"
    rep = ocr_core.repair_visual_arabic(visual_baked, reorder_visual_runs=True)
    assert rep["repaired_text"] == "ولا ﷲ", f"Unexpected repaired text: {rep['repaired_text']!r}"
    assert rep["reorder_applied"] is True
    assert rep["integrity_after"]["contamination_type"] == "clean"
    assert rep["execution_authorized"] is False
    checks.append(("arabic_text_integrity.reorder_before_nfkc", "PASS"))

    # 11. PDF page OCR quality gate verdicts
    assert ocr_core.pdf_page_ocr_verdict("", has_images=False)["verdict"] == "blank"
    assert ocr_core.pdf_page_ocr_verdict("", has_images=True)["verdict"] == "needs_ocr"
    assert ocr_core.pdf_page_ocr_verdict("Page 1", has_images=True)["verdict"] == "needs_ocr"
    assert ocr_core.pdf_page_ocr_verdict("abc\uFFFD\uFFFD\uFFFD", has_images=False)["verdict"] == "needs_ocr"
    assert ocr_core.pdf_page_ocr_verdict("\uFEFB\uFEED \uFEE1\uFEFC\uFEB3\uFEDF\uFE8D", has_images=False)["verdict"] == "presentation_forms_detected"
    assert ocr_core.pdf_page_ocr_verdict("شهادة راتب رسمية صادرة من إدارة الموارد البشرية", has_images=False)["verdict"] == "native_clean"
    checks.append(("arabic_text_integrity.pdf_page_ocr_verdict", "PASS"))

    # 12. ICAO 9303 Multi-Format MRZ (TD1/TD2/TD3/MRV-A/MRV-B), semantic checks & advisory OCR repair
    td1_lines = [
        "I<UTOD231458907<<<<<<<<<<<<<<<",
        "7408122F1204159UTO<<<<<<<<<<<6",
        "ERIKSSON<<ANNA<MARIA<<<<<<<<<<",
    ]
    td1_res = mrz_icao9303.parse_and_validate_mrz(td1_lines, reference_date="2026-12-10")
    assert td1_res["format"] == "TD1" and td1_res["all_check_digits_valid"] is True
    assert td1_res["is_expired"] is True and "document_expired" in td1_res["semantic_issues"]
    assert td1_res["review_required"] is True and td1_res["execution_authorized"] is False

    td3_noisy = [
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO74O8122F1204159ZE184226B<<<<<10",
    ]
    noisy_res = mrz_icao9303.parse_and_validate_mrz(td3_noisy, reference_date="2010-01-01")
    assert noisy_res["format"] == "TD3" and noisy_res["check_digits"]["birth_date"]["valid"] is False
    assert noisy_res["fields"]["birth_date_raw"] == "74O812"
    dob_repairs = noisy_res["advisory_repair_candidates"].get("birth_date", [])
    assert any(c["candidate_value"] == "740812" for c in dob_repairs), dob_repairs

    mrva_text = (
        "V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
        "L8988901C4XXX4009078F96121096ZE184226B<<<<<<"
    )
    cli_run = subprocess.run(
        [sys.executable, "-B", str(ROOT / "mrz_icao9303.py"), "--text", mrva_text, "--reference-date", "1995-01-01"],
        capture_output=True,
        text=True,
        check=True,
    )
    cli_data = json.loads(cli_run.stdout)
    assert cli_data["format"] == "MRV-A" and cli_data["all_check_digits_valid"] is True
    assert cli_data["is_expired"] is False
    checks.append(("mrz_icao9303.multi_format_and_advisory_repair", "PASS"))

    # 13. Read-only ocr_preflight + templates/references verification
    import ocr_preflight
    with tempfile.TemporaryDirectory() as _ptd:
        _img_ok = Path(_ptd) / "ok.png"
        Image.new("RGB", (400, 200), (255, 255, 255)).save(_img_ok, format="PNG", dpi=(300, 300))
        _pf_ok = ocr_preflight.preflight_file(_img_ok, include_quality=True)
        assert _pf_ok["schema"] == "ocr-universal-core/preflight/v1"
        assert _pf_ok["ok"] is True and _pf_ok["ready"] is True and _pf_ok["execution_authorized"] is False
        assert _pf_ok["metrics"]["width"] == 400 and _pf_ok["metrics"]["height"] == 200
        _pf_missing = ocr_preflight.preflight_file(Path(_ptd) / "missing.png")
        assert _pf_missing["ok"] is False and "file_not_found" in _pf_missing["issues"]
        _cli_pf = subprocess.run(
            [sys.executable, "-B", str(ROOT / "ocr_preflight.py"), str(_img_ok), "--compact"],
            capture_output=True, text=True, check=True,
        )
        assert json.loads(_cli_pf.stdout)["ok"] is True
    assert (ROOT / "references" / "WORKFLOW_QUICK_REFERENCE.md").is_file()
    assert (ROOT / "templates" / "intake_sample.json").is_file()
    assert (ROOT / "templates" / "mrz_td1_td3_samples.json").is_file()
    checks.append(("ocr_preflight.preflight_and_templates", "PASS"))

    # 14. scripts/mrz_payload_preflight.py read-only check
    sys.path.insert(0, str(ROOT / "scripts"))
    import mrz_payload_preflight as mp
    td3 = mp.validate_mrz_lines(["P<KWTALMUTAIRI<<FAHAD<<<<<<<<<<<<<<<<<<<<<<<", "K123456784KWT9001011M3012316<<<<<<<<<<<<<<<0"])
    assert td3["status"] == "PASS" and td3["format"] == "TD3" and td3["execution_authorized"] is False
    bad_mrz = mp.validate_mrz_lines(["SHORT"])
    assert bad_mrz["status"] == "FAIL"
    checks.append(("mrz_payload_preflight", "PASS"))

    # 15. Expanded Kuwait/GCC & invoice candidate fields + Civil ID Mod-11 validation (v8.0.0)
    kw_text = (
        "الرقم الموحد: 987654321\n"
        "رقم الإقامة: 2026-998877\n"
        "رقم الرخصة: LIC-44556\n"
        "السجل التجاري: CR-112233\n"
        "الرقم الضريبي: 300123456700003\n"
        "الإجمالي: 1,250.500 د.ك\n"
        "Civil ID: 290010112345\n"
    )
    kw_fields = ocr_core.fields(kw_text)
    kw_kinds = {f["type"] for f in kw_fields}
    assert {
        "unified_number_candidate",
        "residency_number_candidate",
        "license_number_candidate",
        "commercial_reg_candidate",
        "tax_id_candidate",
        "amount_candidate",
        "civil_id_candidate",
    }.issubset(kw_kinds), kw_kinds
    amt = next(f for f in kw_fields if f["type"] == "amount_candidate")
    assert amt["normalized"] == "1250.500"
    cid = next(f for f in kw_fields if f["type"] == "civil_id_candidate")
    assert cid["validation"] == "checksum_invalid"
    checks.append(("ocr_core.kuwait_gcc_and_invoice_fields", "PASS"))

    # 16. to_data_entry_intake consuming TD1 mrz_icao9303_candidates (v8.0.0)
    td1_doc = {
        "schema_version": "1.0",
        "text": "\n".join(td1_lines),
        "review_required": True,
        "pages": [{
            "page": 1,
            "mean_word_confidence": 92.0,
            "fields": [],
            "labeled_fields": [],
            "mrz_candidates": [],
            "mrz_icao9303_candidates": [td1_res],
            "qr_codes": [],
        }],
    }
    td1_intake = ocr_core.to_data_entry_intake(td1_doc, source_file="civil_id.png")
    assert td1_intake["record"].get("document_number") == "D23145890"
    assert td1_intake["field_sources"].get("document_number") == "mrz_td1"
    checks.append(("ocr_core.td1_intake_integration", "PASS"))

    # 17. export_utils JSON, RTL Excel (.xlsx), and RTL Word (.docx) with formula-injection protection (v8.0.0)
    with tempfile.TemporaryDirectory() as _etd:
        ep = Path(_etd)
        intake_for_export = dict(intake)
        intake_for_export["record"] = dict(intake["record"], formula_probe="=SUM(A1:A2)")
        j_res = export_utils.export_to_json(intake_for_export, ep / "out.json")
        x_res = export_utils.export_to_excel(intake_for_export, ep / "out.xlsx")
        w_res = export_utils.export_to_word(intake_for_export, ep / "out.docx")
        assert j_res["ok"] and (ep / "out.json").is_file()
        assert x_res["ok"] and (ep / "out.xlsx").is_file()
        assert w_res["ok"] and (ep / "out.docx").is_file()
        import openpyxl
        wb = openpyxl.load_workbook(ep / "out.xlsx")
        ws_f = wb["الحقول_المرشحة"]
        vals = [ws_f.cell(row=r, column=3).value for r in range(2, ws_f.max_row + 1)]
        assert "'=SUM(A1:A2)" in vals, vals
    checks.append(("export_utils.json_xlsx_docx", "PASS"))

    # 18. Offline advisory document_classifier (v8.1.0)
    c_cid = document_classifier.classify_document(
        "الهيئة العامة للمعلومات المدنية - البطاقة المدنية - دولة الكويت",
        fields=[{"type": "civil_id_candidate", "value": "290010112345"}],
        mrz_candidates=[{"format": "TD1"}],
    )
    assert c_cid["document_type_candidate"] == "kuwait_civil_id"
    assert c_cid["confidence_band"] == "high"
    assert c_cid["review_required"] is True and c_cid["execution_authorized"] is False

    c_pass = document_classifier.classify_document("PASSPORT جواز سفر", mrz_candidates=[{"format": "TD3"}])
    assert c_pass["document_type_candidate"] == "passport"

    c_inv = document_classifier.classify_document(
        "فاتورة ضريبية VAT Invoice المبلغ الإجمالي",
        fields=[{"type": "invoice_candidate"}, {"type": "amount_candidate"}],
    )
    assert c_inv["document_type_candidate"] == "invoice_receipt"

    c_gen = document_classifier.classify_document("ملاحظات عامة بدون إشارات متخصصة")
    assert c_gen["document_type_candidate"] == "general_document" and c_gen["confidence_band"] == "low"
    checks.append(("document_classifier.classify_document", "PASS"))

    # 19. Hijri date, GCC phones, and reference number fields (v8.1.0)
    v81_text = (
        "التاريخ الهجري: 1447/05/12 هـ\n"
        "هاتف السعودية: +966 501234567\n"
        "هاتف الإمارات: +971 501234567\n"
        "رقم المعاملة: REF-2026-8841\n"
    )
    v81_fields = ocr_core.fields(v81_text)
    v81_kinds = {f["type"] for f in v81_fields}
    assert {"hijri_date_candidate", "phone_candidate", "reference_number_candidate"}.issubset(v81_kinds), v81_kinds
    h_item = next(f for f in v81_fields if f["type"] == "hijri_date_candidate")
    assert h_item["validation"] == "hijri_range_valid", h_item
    phones = [f["normalized"] for f in v81_fields if f["type"] == "phone_candidate"]
    assert any("+966" in p for p in phones) and any("+971" in p for p in phones), phones
    checks.append(("ocr_core.hijri_gcc_and_ref_fields", "PASS"))

    # 20. CSV (UTF-8-SIG + formula protection), Markdown, and Excel extracted tables sheet (v8.1.0)
    with tempfile.TemporaryDirectory() as _e2d:
        ep2 = Path(_e2d)
        raw_with_table = {
            "schema_version": "1.0",
            "source_file": "invoice_table.png",
            "text": "فاتورة ضريبية\nالإجمالي: 150.000 د.ك",
            "review_required": True,
            "document_classification": c_inv,
            "pages": [{
                "page": 1,
                "mean_word_confidence": 90.0,
                "fields": [{"type": "amount_candidate", "value": "150.000 د.ك", "normalized": "150.000"}],
                "labeled_fields": [{"label": "formula_test", "value": "=CMD|' /C calc'!A0"}],
                "mrz_candidates": [],
                "qr_codes": [],
                "tables": [{
                    "kind": "ruled_table_candidate",
                    "row_count": 2,
                    "col_count": 2,
                    "rows": [
                        [{"text": "البند"}, {"text": "السعر"}],
                        [{"text": "خدمة"}, {"text": "150.000"}],
                    ],
                }],
            }],
        }
        csv_res = export_utils.export_to_csv(raw_with_table, ep2 / "out.csv")
        md_res = export_utils.export_to_markdown(raw_with_table, ep2 / "out.md")
        xlsx_res = export_utils.export_to_excel(raw_with_table, ep2 / "out_tables.xlsx")
        assert csv_res["ok"] and (ep2 / "out.csv").read_bytes().startswith(b"\xef\xbb\xbf")
        assert "'=CMD" in (ep2 / "out.csv").read_text(encoding="utf-8-sig")
        assert md_res["ok"] and "invoice_receipt" in (ep2 / "out.md").read_text(encoding="utf-8")
        assert xlsx_res["ok"] and xlsx_res["tables_exported"] == 1
        import openpyxl
        wb2 = openpyxl.load_workbook(ep2 / "out_tables.xlsx")
        assert "الجداول_المستخرجة" in wb2.sheetnames
    checks.append(("export_utils.csv_markdown_and_excel_tables", "PASS"))

    # 21. ocr_core.py CLI --preflight and --export-md end-to-end check (v8.1.0)
    with tempfile.TemporaryDirectory() as _c2d:
        c2p = Path(_c2d)
        cli_img = c2p / "cli_sample.png"
        cli_md = c2p / "cli_out.md"
        Image.new("RGB", (320, 140), (255, 255, 255)).save(cli_img, format="PNG")
        c2_run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "ocr_core.py"), str(cli_img), "--preflight", "--export-md", str(cli_md)],
            capture_output=True,
            text=True,
            check=True,
        )
        c2_data = json.loads(c2_run.stdout)
        assert c2_data["engine_version"] == "8.13.0"
        assert "preflight" in c2_data and c2_data["preflight"]["ok"] is True
        assert "document_classification" in c2_data
        assert cli_md.is_file()
    checks.append(("ocr_core.cli_preflight_and_export", "PASS"))

    # 22. Selective page-range parsing & PDF extraction (v8.2.0)
    assert ocr_core.parse_page_spec("1-3,5", 6) == [1, 2, 3, 5]
    assert ocr_core.parse_page_spec(None, 3) == [1, 2, 3]
    try:
        ocr_core.parse_page_spec("1-9", 4)
        raise AssertionError("Expected out-of-bounds page spec error")
    except ValueError:
        pass
    try:
        import pymupdf as _fitz
    except ImportError:
        import fitz as _fitz
    with tempfile.TemporaryDirectory() as _p3d:
        pdf_p = Path(_p3d) / "multi.pdf"
        doc = _fitz.open()
        for idx in (1, 2, 3):
            pg = doc.new_page()
            pg.insert_text((72, 72), f"Official Kuwait Salary Certificate Page {idx} - Reference 100{idx}")
        doc.save(pdf_p)
        doc.close()
        sel_res = ocr_core.extract(str(pdf_p), page_spec="2-3")
        assert [p["page"] for p in sel_res["pages"]] == [2, 3]
        assert "Page 2" in sel_res["text"] and "Page 3" in sel_res["text"] and "Page 1" not in sel_res["text"]
    checks.append(("ocr_core.selective_page_spec", "PASS"))

    # 23. PACI address number, Kuwait IBAN bank_hint, and currency normalization (v8.2.0)
    fin_text = (
        "الرقم الآلي للعنوان: 12345678\n"
        "IBAN: KW81CBKU0000000000001234560101\n"
        "المبلغ: 450.750 د.ك\n"
        "Total: SAR 1,200.00\n"
    )
    fin_fields = ocr_core.fields(fin_text)
    paci_item = next(f for f in fin_fields if f["type"] == "paci_number_candidate")
    assert paci_item["normalized"] == "12345678"
    iban_kw = next(f for f in fin_fields if f["type"] == "iban_candidate")
    assert iban_kw.get("bank_hint") == "Central Bank of Kuwait (CBK)", iban_kw
    amts = [f for f in fin_fields if f["type"] == "amount_candidate"]
    assert {a.get("currency") for a in amts} == {"KWD", "SAR"}, amts
    checks.append(("ocr_core.paci_iban_bank_and_currency", "PASS"))

    # 24. Confidence summary & document fingerprints (v8.2.0)
    assert len(sel_res["file_sha256"]) == 64
    assert len(sel_res["text_fingerprint"]) == 16
    assert "confidence_summary" in sel_res
    assert sel_res["confidence_summary"]["method_counts"].get("native_pdf") == 2
    checks.append(("ocr_core.confidence_summary_and_fingerprint", "PASS"))

    # 25. Batch advisory duplicate detection (exact file SHA-256) (v8.2.0)
    with tempfile.TemporaryDirectory() as _dup_d:
        dp = Path(_dup_d)
        img_bytes = dp / "dup_a.png"
        Image.new("RGB", (240, 100), (255, 255, 255)).save(img_bytes, format="PNG")
        (dp / "dup_b.png").write_bytes(img_bytes.read_bytes())
        dup_res = batch_extract.extract_directory_to_intake(dp, preflight=True)
        assert dup_res["total_files"] == 2 and dup_res["succeeded"] == 2
        assert len(dup_res["duplicate_groups"]) == 1
        assert dup_res["duplicate_groups"][0]["match_type"] == "exact_file_sha256"
        assert dup_res["execution_authorized"] is False
    checks.append(("batch_extract.duplicate_detection", "PASS"))

    # 26. Expiry diagnostics (expired, expiring_soon, valid) (v8.3.0)
    exp_pages = [{
        "page": 1,
        "mrz_icao9303_candidates": [td1_res],
        "labeled_fields": [
            {"label": "تاريخ الانتهاء", "value": "2027-01-15"},
            {"label": "Valid Until", "value": "2028-06-01"},
        ],
    }]
    exp_diag = ocr_core.analyze_expiry_dates(exp_pages, reference_date="2026-12-11")
    statuses = {e["status"] for e in exp_diag}
    assert {"expired", "expiring_soon", "valid"}.issubset(statuses), exp_diag
    assert all(e["review_required"] is True for e in exp_diag)
    checks.append(("ocr_core.expiry_diagnostics", "PASS"))

    # 27. PII / sensitive text redaction preview (v8.3.0)
    pii_src = "Civil ID: 290010112345\nIBAN: KW81CBKU0000000000001234560101\nEmail: user@example.com"
    red = ocr_core.redact_sensitive_text(pii_src)
    assert red["redaction_count"] >= 3
    assert "290010112345" not in red["redacted_text"]
    assert "KW81CBKU0000000000001234560101" not in red["redacted_text"]
    assert "user@example.com" not in red["redacted_text"]
    assert "[REDACTED:CIVIL_ID:****2345]" in red["redacted_text"]
    assert red["execution_authorized"] is False
    checks.append(("ocr_core.redact_sensitive_text", "PASS"))

    # 28. Self-contained RTL HTML audit report export with XSS escaping (v8.3.0)
    with tempfile.TemporaryDirectory() as _hd:
        hp = Path(_hd) / "audit.html"
        xss_intake = dict(intake)
        xss_intake["record"] = dict(intake["record"], xss_probe="<script>alert(1)</script>")
        h_res = export_utils.export_to_html(xss_intake, hp)
        assert h_res["ok"] and hp.is_file() and h_res["execution_authorized"] is False
        h_txt = hp.read_text(encoding="utf-8")
        assert 'dir="rtl"' in h_txt
        assert "<script>alert(1)</script>" not in h_txt
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in h_txt
    checks.append(("export_utils.export_to_html", "PASS"))

    # 29. QR payload structural parser (ZATCA Base64 TLV, URL data-only, JSON) (v8.4.0)
    import base64
    def _tlv(tag: int, val: str) -> bytes:
        b = val.encode("utf-8")
        return bytes([tag, len(b)]) + b
    zatca_b64 = base64.b64encode(
        _tlv(1, "Kuwait Trade Co") + _tlv(2, "300123456700003") + _tlv(3, "2026-12-11T10:00:00Z") + _tlv(4, "150.000") + _tlv(5, "7.500")
    ).decode("ascii")
    qr_z = ocr_core.parse_qr_payload(zatca_b64)
    assert qr_z["kind"] == "zatca_tlv_v1"
    assert qr_z["parsed"]["seller_name"] == "Kuwait Trade Co"
    assert qr_z["parsed"]["vat_number"] == "300123456700003"
    assert qr_z["do_not_fetch"] is True and qr_z["execution_authorized"] is False

    qr_u = ocr_core.parse_qr_payload("https://moci.gov.kw/verify?id=123")
    assert qr_u["kind"] == "url_data_only" and qr_u["parsed"]["host"] == "moci.gov.kw" and qr_u["do_not_fetch"] is True

    qr_j = ocr_core.parse_qr_payload('{"doc":"license","id":"445"}')
    assert qr_j["kind"] == "json_payload" and qr_j["parsed"]["id"] == "445"
    checks.append(("ocr_core.parse_qr_payload", "PASS"))

    # 30. Arabic/English script ratio profiler (v8.4.0)
    sp_ar = ocr_core.analyze_script_profile("شهادة راتب رسمية صادرة من دولة الكويت 2026")
    sp_en = ocr_core.analyze_script_profile("Official Salary Certificate State of Kuwait 2026")
    sp_bi = ocr_core.analyze_script_profile("شهادة راتب Salary Certificate")
    assert sp_ar["dominant_script"] == "ar" and sp_ar["arabic_ratio"] > 0.9
    assert sp_en["dominant_script"] == "en" and sp_en["latin_ratio"] > 0.9
    assert sp_bi["dominant_script"] == "ar+en"
    checks.append(("ocr_core.analyze_script_profile", "PASS"))

    # 31. Batch glob filter, max_files cap, and expiry_alert_count (v8.4.0)
    with tempfile.TemporaryDirectory() as _bgd:
        bp = Path(_bgd)
        for name in ("inv_01.png", "inv_02.png", "other_03.png"):
            Image.new("RGB", (200, 80), (255, 255, 255)).save(bp / name, format="PNG")
        bg_res = batch_extract.extract_directory_to_intake(bp, file_glob="inv_*.png", max_files=1, preflight=True)
        assert bg_res["total_files"] == 1 and bg_res["succeeded"] == 1
        assert bg_res["intakes"][0]["source_file"].endswith("inv_01.png")
        assert "expiry_alert_count" in bg_res and bg_res["execution_authorized"] is False
    checks.append(("batch_extract.glob_and_max_files", "PASS"))

    # 32. portable_guard v4 helpers (symlink, unsafe member, Arabic filename validator) (v8.5.0)
    assert portable_guard._is_unsafe_member_name("../evil.txt") is True
    assert portable_guard._is_unsafe_member_name("docs/report.csv") is False
    ar_chk = portable_guard.validate_arabic_filename("تقرير الاستخراج.xlsx")
    assert ar_chk["ok"] is True
    assert portable_guard.validate_arabic_filename("template_bad.xlsx")["ok"] is False
    checks.append(("portable_guard.v4_helpers", "PASS"))

    # 33. Syntax check for all bundled scripts/*.py (v8.5.0)
    import ast as _ast
    import importlib.util as _imp_util
    script_py_files = sorted((ROOT / "scripts").glob("*.py"))
    assert len(script_py_files) >= 6
    for _pf in script_py_files:
        _ast.parse(_pf.read_text(encoding="utf-8"), filename=str(_pf))
    checks.append(("scripts.python_syntax", "PASS"))

    # 33b. Kuwait bank codes, Arabic-Indic Civil ID, and encoded path traversal regression
    assert ocr_core.KUWAIT_BANK_CODES.get("CBKU") == "Central Bank of Kuwait (CBK)"
    assert ocr_core.KUWAIT_BANK_CODES.get("COMB") == "Commercial Bank of Kuwait (Al-Tijari)"
    assert ocr_core.KUWAIT_BANK_CODES.get("WRBA") == "Warba Bank"
    assert ocr_core.KUWAIT_BANK_CODES.get("KWIB") == "Kuwait International Bank (KIB)"
    assert "WARB" not in ocr_core.KUWAIT_BANK_CODES and "KIBK" not in ocr_core.KUWAIT_BANK_CODES
    assert ocr_core._validate_kuwait_civil_id("٢٨٨٠٥١٥٠١٢٣٧") == ocr_core._validate_kuwait_civil_id("288051501237")
    import portable_guard as _pg_reg
    for _enc_bad in ("%2e%2e/secret.txt", "a%2fb.txt", "a%5cb.txt", "%2E%2E/etc/passwd"):
        try:
            _pg_reg.portable_path(_enc_bad)
            raise AssertionError(f"Failed to block encoded traversal: {_enc_bad}")
        except ValueError:
            pass
    checks.append(("kuwait_bank_codes_and_security_regression", "PASS"))

    # 34. analyze.py read-only SQL sandbox (works with or without duckdb installed) (v8.5.0)
    from scripts.analyze import _validate_readonly_sql
    for _ok_sql in ("SELECT * FROM t1", "WITH cte AS (SELECT 1 AS a) SELECT * FROM cte", "SUMMARIZE t1"):
        _validate_readonly_sql(_ok_sql)
    for _bad_sql in (
        "DROP TABLE t1",
        "COPY t1 TO '/tmp/x.csv'",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT 1; DROP TABLE t1",
        "ATTACH '/tmp/a.db'",
    ):
        try:
            _validate_readonly_sql(_bad_sql)
            raise AssertionError(f"Failed to block unsafe SQL: {_bad_sql}")
        except ValueError:
            pass
    checks.append(("scripts.analyze.readonly_sql_sandbox", "PASS"))

    # 35. analyze.py CSV/XLSX runtime pipeline + export guard (optional duckdb) (v8.5.0)
    if _imp_util.find_spec("openpyxl") is not None:
        import openpyxl as _openpyxl
        from scripts.analyze import (
            ExportOverInputError as _ExportOverInputError,
            _validate_export_target as _val_exp_target,
            action_query as _action_query,
            action_summary as _action_summary,
            open_analysis_cache as _open_analysis_cache,
        )
        with tempfile.TemporaryDirectory() as _ad:
            _adp = Path(_ad)
            _csvp = _adp / "ledger.csv"
            _csvp.write_text(
                "civil_id,category,amount_kwd\n"
                "012345678901,A,12.345\n"
                "098765432109,A,20.000\n"
                "011111111111,B,5.500\n",
                encoding="utf-8",
            )
            _xlsxp = _adp / "items.xlsx"
            _wb = _openpyxl.Workbook()
            _ws = _wb.active
            _ws.title = "Sheet1"
            _ws.append(["code", "qty"])
            _ws.append(["007", 3])
            _wb.save(_xlsxp)
            with _open_analysis_cache([str(_csvp)], all_varchar=True) as (_con, _tmap):
                _tbl = _tmap["ledger"]
                assert _con.execute(f'SELECT civil_id FROM "{_tbl}" LIMIT 1').fetchone()[0] == "012345678901"
                import contextlib as _ctx, io as _io
                _outj = _adp / "out.json"
                with _ctx.redirect_stdout(_io.StringIO()):
                    _action_query(
                        _con,
                        f'SELECT category, COUNT(*) AS cnt FROM "{_tbl}" GROUP BY category ORDER BY category',
                        _tmap,
                        output_file=str(_outj),
                        input_files=[str(_csvp)],
                    )
                assert json.loads(_outj.read_text(encoding="utf-8")) == [
                    {"category": "A", "cnt": 2},
                    {"category": "B", "cnt": 1},
                ]
                with _ctx.redirect_stdout(_io.StringIO()):
                    _summary_txt = _action_summary(_con, "ledger", _tmap)
                assert "Total rows: 3" in _summary_txt
            with _open_analysis_cache([str(_xlsxp)], all_varchar=True) as (_con, _tmap):
                assert _con.execute(f'SELECT code FROM "{_tmap["Sheet1"]}" LIMIT 1').fetchone()[0] == "007"
            try:
                _val_exp_target(str(_csvp), [str(_csvp)])
                raise AssertionError("ExportOverInputError not raised")
            except _ExportOverInputError:
                pass
        checks.append(("scripts.analyze.csv_xlsx_export_guard", "PASS"))
    else:
        checks.append(("scripts.analyze.csv_xlsx_export_guard", "PASS_SKIPPED_OPTIONAL"))

    # 36. profile.py profiling + pickle block (optional pandas) (v8.5.0)
    if _imp_util.find_spec("pandas") is not None:
        from scripts.profile import _read as _prof_read, profile as _prof_run
        with tempfile.TemporaryDirectory() as _pd:
            _pdp = Path(_pd)
            _sc = _pdp / "sample.csv"
            _sc.write_text("Name,Amount\nAli,10.500\nSara,20.250\n", encoding="utf-8")
            _p_res = _prof_run(_prof_read(_sc))
            assert _p_res["shape"] == {"rows": 2, "cols": 2}
            _pkl = _pdp / "bad.pkl"
            _pkl.write_bytes(b"fake")
            try:
                _prof_read(_pkl)
                raise AssertionError("Pickle not blocked in profile.py")
            except ValueError:
                pass
        checks.append(("scripts.profile.and_pickle_block", "PASS"))
    else:
        checks.append(("scripts.profile.and_pickle_block", "PASS_SKIPPED_OPTIONAL"))

    # 37. clean.py 7-phase pipeline + KWD 3-decimal preservation + overwrite & pickle guards (v8.5.0)
    if _imp_util.find_spec("pandas") is not None:
        from scripts.clean import DataPipelineCleaner as _Cleaner
        with tempfile.TemporaryDirectory() as _cd:
            _cdp = Path(_cd)
            _dc = _cdp / "dirty.csv"
            _dc.write_text(
                "Civil ID,Age,Amount KWD\n"
                "012345678901,25,12.345\n"
                "012345678902,-5,20.005\n"
                "012345678903,30,-999\n"
                "012345678904,28,15.125\n"
                "012345678905,32,18.750\n",
                encoding="utf-8",
            )
            _cl = _Cleaner()
            _cdf, _caudit = _cl.execute(
                file_path=_dc,
                schema_rules={"Civil ID": "str", "Age": "int", "Amount KWD": "float"},
                semantic_rules={"age": {"invalid": [-5]}},
                missing_rules={"amount_kwd": {"sentinel": [-999]}},
                outlier_rules={"age": {"method": "iqr"}, "amount_kwd": {"method": "none"}},
                round_decimals=None,
            )
            assert len(_cdf) == 5
            assert _cdf["civil_id"].iloc[0] == "012345678901"
            assert round(float(_cdf["amount_kwd"].iloc[0]), 3) == 12.345
            assert _caudit["missing_rules_audit"]["total_sentinels_converted"] == 1
            _cbundle = _cl.build_artifacts(_cdf, _caudit, source_stem="dirty")
            _csaved = _cl.save_artifacts(_cbundle, output_dir=_cdp / "out", source_stem="dirty", overwrite=False)
            assert "data/dirty.csv" in _csaved
            try:
                _cl.save_artifacts(_cbundle, output_dir=_cdp / "out", source_stem="dirty", overwrite=False)
                raise AssertionError("overwrite=False did not block second write")
            except FileExistsError:
                pass
            _bpkl = _cdp / "bad.pkl"
            _bpkl.write_bytes(b"fake")
            try:
                _cl.execute(file_path=_bpkl, schema_rules={})
                raise AssertionError("Pickle not blocked in clean.py")
            except ValueError:
                pass
        checks.append(("scripts.clean.pipeline_kwd_and_guards", "PASS"))
    else:
        checks.append(("scripts.clean.pipeline_kwd_and_guards", "PASS_SKIPPED_OPTIONAL"))

    # 38. quality_report.py multilingual rendering (en, ar, zh) (v8.5.0)
    from scripts.quality_report import render as _qr_render
    _sample_audit = {
        "started_at": "2026-12-13T10:00:00",
        "finished_at": "2026-12-13T10:00:01",
        "original_rows": 10,
        "cleaned_rows": 9,
        "retention_rate_pct": 90.0,
        "dropped_columns": [],
        "dropped_rows_count": 1,
        "missing_values_fixed": 2,
        "outliers_suppressed": 1,
        "warnings": ["sample warning"],
    }
    assert "# Data Cleaning Audit Report" in _qr_render(_sample_audit, lang="en")
    assert "# تقرير تدقيق تنظيف البيانات" in _qr_render(_sample_audit, lang="ar")
    assert "# 数据清洗审计报告" in _qr_render(_sample_audit, lang="zh")
    checks.append(("scripts.quality_report.multilingual", "PASS"))

    # 39. OCR-to-Analysis bridge (export-csv + optional profile/clean/query) (v8.5.0)
    from scripts import ocr_to_analysis as _ota
    _mock_ocr = {
        "schema": "data-entry-master/intake/v1",
        "source_file": "invoice_001.pdf",
        "document_type_candidate": "invoice_receipt",
        "mean_confidence": 94.5,
        "candidate_fields": [
            {"type": "civil_id_candidate", "value": "012345678901", "page": 1, "checksum_valid": True},
            {"type": "amount_candidate", "value": "125.750 KWD", "numeric_value": "125.750", "currency": "KWD", "page": 1},
            {"type": "iban_candidate", "value": "KW81CBKU0000000000001234560101", "bank_hint": "Central Bank of Kuwait (CBK)", "page": 1, "checksum_valid": True},
        ],
    }
    with tempfile.TemporaryDirectory() as _bd:
        _bdp = Path(_bd)
        _out_csv = _bdp / "ocr_fields.csv"
        _exp = _ota.ocr_payload_to_tabular_csv(_mock_ocr, _out_csv, include_tables=False)
        assert _exp["row_count"] == 3 and _exp["execution_authorized"] is False
        assert "012345678901" in _out_csv.read_text(encoding="utf-8")
        if _imp_util.find_spec("pandas") is not None:
            _pr = _ota.profile_ocr_export(_mock_ocr)
            assert _pr["profile"]["shape"]["rows"] == 3 and _pr["execution_authorized"] is False
            _cl_res = _ota.clean_ocr_export(_mock_ocr, report_lang="ar")
            assert _cl_res["rows"] == 3 and "# تقرير تدقيق تنظيف البيانات" in _cl_res["quality_report_markdown"]
        # Always execute SQL bridge (uses DuckDB if installed, otherwise built-in sqlite3 fallback)
        import contextlib as _ctx39, io as _io39
        with _ctx39.redirect_stdout(_io39.StringIO()):
            _qr = _ota.query_ocr_export(_mock_ocr, "SELECT COUNT(*) AS cnt FROM ocr_fields")
        assert "3" in _qr["result"] and _qr["execution_authorized"] is False
    checks.append(("scripts.ocr_to_analysis.bridge", "PASS"))

    return {
        "mrz_payload_preflight_readonly": True,
        "status": "PASS",
        "passed": len(checks),
        "total": len(checks),
        "checks": checks,
    }


def _verify_sha256_manifest() -> None:
    import hashlib as _hl, json as _js, sys as _sy
    from pathlib import Path as _P
    _root = _P(__file__).resolve().parent
    _mp = _root / "SHA256.json"
    if not _mp.is_file():
        print("SHA256 manifest missing: SHA256.json", file=_sy.stderr)
        raise SystemExit(1)
    _data = _js.loads(_mp.read_text(encoding="utf-8"))
    _bad = []
    for _p in _root.rglob("*"):
        if _p.is_symlink():
            _bad.append(f"symlink:{_p.relative_to(_root).as_posix()}")
    _actual = sorted(
        p.relative_to(_root).as_posix()
        for p in _root.rglob("*")
        if p.is_file() and not p.is_symlink() and p.name != "SHA256.json" and "__pycache__" not in p.parts and p.suffix != ".pyc"
    )
    for _rel in _actual:
        _exp = _data.get(_rel)
        if not _exp:
            _bad.append(f"untracked:{_rel}")
        elif _hl.sha256((_root / _rel).read_bytes()).hexdigest() != _exp:
            _bad.append(f"mismatch:{_rel}")
    for _rel in _data:
        if not (_root / _rel).is_file():
            _bad.append(f"missing:{_rel}")
    if _bad:
        print(f"SHA256 manifest verification failed: {_bad[:10]}", file=_sy.stderr)
        raise SystemExit(1)


def _verify_governance_v8_13():
    import subprocess as _sp, sys as _sys, tempfile as _tf
    from pathlib import Path as _P
    _root = _P(__file__).resolve().parent
    _sk = (_root / "SKILL.md").read_text(encoding="utf-8")
    _rn = (_root / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    _ig = (_root / "INTEGRATION.md").read_text(encoding="utf-8")
    _qr = (_root / "references" / "WORKFLOW_QUICK_REFERENCE.md").read_text(encoding="utf-8")
    _ex = (_root / "export_utils.py").read_text(encoding="utf-8")
    _be = (_root / "batch_extract.py").read_text(encoding="utf-8")
    assert 'version: "8.13.0"' in _sk and "# OCR Universal Core 8.13.0" in _sk, "SKILL.md version mismatch"
    assert "`EXPLAIN`" not in _sk, "SKILL.md must not document unsupported EXPLAIN SQL keyword"
    assert "## 8.13.0 (2026-12-16)" in _rn, "RELEASE_NOTES.md missing 8.11.0"
    assert "8.13.0" in _ig, "INTEGRATION.md version drift"
    assert "8.13.0" in _qr, "WORKFLOW_QUICK_REFERENCE.md version drift"
    assert "8.13.0" in _ex and "8.5.0" not in _ex, "export_utils.py version drift"
    assert "8.13.0" in _be and "8.5.0" not in _be, "batch_extract.py version drift"
    with _tf.TemporaryDirectory() as _td:
        _target = _P(_td) / "real.json"
        _target.write_text('{"lines":[]}', encoding="utf-8")
        _sym = _P(_td) / "link.json"
        _sym.symlink_to(_target)
        _r1 = _sp.run([_sys.executable, "-B", str(_root / "scripts" / "mrz_payload_preflight.py"), str(_sym), "--compact"], capture_output=True, text=True)
        assert _r1.returncode == 1 and "\n" not in _r1.stdout.strip(), f"mrz_payload_preflight symlink/--compact failed: {_r1.stdout}"
        _r2 = _sp.run([_sys.executable, "-B", str(_root / "mrz_icao9303.py"), "--file", str(_sym), "--compact"], capture_output=True, text=True)
        assert _r2.returncode == 1 and "\n" not in _r2.stdout.strip(), f"mrz_icao9303 symlink/--compact failed: {_r2.stdout}"
    if str(_root / "scripts") not in _sys.path:
        _sys.path.insert(0, str(_root / "scripts"))
    import mrz_payload_preflight as _mpp
    _td3 = _mpp.validate_mrz_lines([
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
    ])
    assert _td3["status"] == "PASS" and _td3["parsed_fields"]["surname"] == "ERIKSSON" and _td3["parsed_fields"]["document_number"] == "L898902C3", _td3
    _de = _mpp.export_data_entry_record(_td3)
    assert _de["status"] == "PASS" and _de["schema"] == "data-entry-master/record/v1" and _de["record"]["full_name_en"] == "ANNA MARIA ERIKSSON", _de
    assert _de["record"]["mrz_format"] == "TD3" and _de["record"]["document_number"] == "L898902C3", _de
    _mrva = _mpp.validate_mrz_lines([
        "V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L8988901C4XXX4009078F96121096ZE184226B<<<<<<",
    ])
    assert _mrva["status"] == "PASS" and _mrva["format"] == "MRV-A" and _mrva["parsed_fields"]["surname"] == "ERIKSSON", _mrva
    _de_mrva = _mpp.export_data_entry_record(_mrva)
    assert _de_mrva["status"] == "PASS" and _de_mrva["record"]["mrz_format"] == "MRV-A" and _de_mrva["record"]["document_number"] == "L8988901C", _de_mrva
    _td2 = _mpp.validate_mrz_lines([
        "I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<",
        "D231458907UTO7408122F1204159<<<<<<<6",
    ])
    assert _td2["status"] == "PASS" and _td2["format"] == "TD2" and _td2["parsed_fields"]["document_number"] == "D23145890", _td2
    _mrvb = _mpp.validate_mrz_lines([
        "V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<",
        "L8988901C4XXX4009078F9612109<<<<<<<<",
    ])
    assert _mrvb["status"] == "PASS" and _mrvb["format"] == "MRV-B" and _mrvb["parsed_fields"]["given_names"] == "ANNA MARIA", _mrvb
    assert _td3["parsed_fields"]["date_of_birth_iso"] == "1974-08-12" and _td3["parsed_fields"]["expiry_date_iso"] == "2012-04-15", _td3
    assert _de["record"]["birth_date"] == "1974-08-12" and _de["record"]["expiry_date"] == "2012-04-15", _de
    _mb = _mpp.validate_mrz_batch([
        {"source_file": "p1.jpg", "lines": ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]},
        {"source_file": "v1.jpg", "lines": ["V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L8988901C4XXX4009078F96121096ZE184226B<<<<<<"]},
    ], export_data_entry=True)
    assert _mb["schema"] == "data-entry-master/batch-intake/v1" and _mb["succeeded"] == 2 and _mb["execution_authorized"] is False, _mb




def _verify_v8_13_prep_manuscript_pages():
    import sys as _sys, tempfile as _tf
    from pathlib import Path as _P
    from PIL import Image as _Img, ImageDraw as _Draw
    _root = _P(__file__).resolve().parent
    if str(_root / "scripts") not in _sys.path:
        _sys.path.insert(0, str(_root / "scripts"))
    import prep_manuscript_pages as _pmp

    with _tf.TemporaryDirectory() as _td:
        _tdp = _P(_td)
        # Build a synthetic landscape 2-page Arabic spread (1200x700):
        # Right half (x=600..1200) has dark ink bars near top; Left half (x=0..600) has ink bars near bottom
        spread = _Img.new("RGB", (1200, 700), (242, 238, 228))
        dr = _Draw.Draw(spread)
        # Center binding gutter shadow
        dr.rectangle([592, 0, 608, 700], fill=(120, 118, 115))
        # Right page distinct mark (top-right dark block)
        dr.rectangle([700, 80, 1100, 130], fill=(25, 25, 30))
        dr.rectangle([700, 160, 1080, 190], fill=(30, 30, 35))
        # Left page distinct mark (bottom-left dark block)
        dr.rectangle([100, 500, 500, 550], fill=(25, 25, 30))
        dr.rectangle([100, 580, 480, 610], fill=(30, 30, 35))
        spread_p = _tdp / "spread_01.png"
        spread.save(spread_p)

        out_dir = _tdp / "prepped"
        manifest_p = _tdp / "manifest.json"
        res = _pmp.prep_manuscript_pages(
            spread_p,
            out_dir,
            split_spreads=True,
            manifest_path=manifest_p,
            overwrite=True,
        )
        assert res["ok"] is True and res["output_pages_count"] == 2, res
        assert res["execution_authorized"] is False and res["review_required"] is True, res
        assert res["pages"][0]["split_role"] == "spread_right_rtl_1" and res["pages"][0]["output_file"] == "page_001.png", res["pages"]
        assert res["pages"][1]["split_role"] == "spread_left_rtl_2" and res["pages"][1]["output_file"] == "page_002.png", res["pages"]
        p1 = out_dir / "page_001.png"
        p2 = out_dir / "page_002.png"
        assert p1.is_file() and p2.is_file() and manifest_p.is_file()
        # Verify RTL ordering by checking pixel darkness: page_001 (right) should be darker in top half, page_002 (left) in bottom half
        import numpy as _np
        a1 = _np.array(_Img.open(p1).convert("L"))
        a2 = _np.array(_Img.open(p2).convert("L"))
        assert a1[:a1.shape[0]//2, :].mean() < a1[a1.shape[0]//2:, :].mean(), "page_001 should be the RIGHT page (top ink)"
        assert a2[a2.shape[0]//2:, :].mean() < a2[:a2.shape[0]//2, :].mean(), "page_002 should be the LEFT page (bottom ink)"


def run_fast_smoke() -> dict:
    import ocr_core as _oc
    assert callable(getattr(_oc, "extract_text", None)) or hasattr(_oc, "MAX_PAGES")
    return {"status": "PASS", "mode": "fast", "passed": 3, "total": 3, "checks": [("sha256_manifest", "PASS"), ("governance_v8_13", "PASS"), ("core_import_smoke", "PASS")]}


if __name__ == "__main__":
    import sys as _sys
    _fast = "--fast" in _sys.argv[1:]
    _verify_sha256_manifest()
    _verify_governance_v8_13()
    _verify_v8_13_prep_manuscript_pages()
    if _fast:
        print(json.dumps(run_fast_smoke(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(run_tests(), ensure_ascii=False, indent=2))
