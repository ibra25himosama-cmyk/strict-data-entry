#!/usr/bin/env python3
"""Automated unit & integration test suite for strict-data-entry toolkit."""

from __future__ import annotations

import csv
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
CLI = SCRIPTS / "strict_entry.py"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
    )


class TestStrictDataEntrySuite(unittest.TestCase):
    def test_verify_pass_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            src, ok, bad = p / "src.csv", p / "ok.csv", p / "bad.csv"
            rows = [["id", "name"], ["00412", "أحمد العلي"], ["00413", ""]]
            bad_rows = [["id", "name"], ["412", "احمد العلي"], ["00413", "N/A"]]
            for path, data in [(src, rows), (ok, rows), (bad, bad_rows)]:
                with path.open("w", encoding="utf-8", newline="") as f:
                    csv.writer(f).writerows(data)

            self.assertEqual(run_cli("verify", str(src), str(ok)).returncode, 0)
            r_bad = run_cli("verify", str(src), str(bad))
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn("00412", r_bad.stdout)
            self.assertIn("أحمد العلي", r_bad.stdout)

    def test_passport_td3_td1_and_tampered(self) -> None:
        td3_ok = (
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
            "L898902C36UTO7408122F1204159ZE184226B<<<<<10"
        )
        td3_bad = (
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
            "L898902C46UTO7408122F1204159ZE184226B<<<<<10"
        )
        td1_ok = (
            "I<UTOD231458907<<<<<<<<<<<<<<<\n"
            "7408122F1204159UTO<<<<<<<<<<<6\n"
            "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"
        )
        self.assertEqual(run_cli("passport", "--text", td3_ok, "--current-year", "2026").returncode, 0)
        self.assertEqual(run_cli("passport", "--text", td1_ok, "--current-year", "2026").returncode, 0)
        r_bad = run_cli("passport", "--text", td3_bad, "--current-year", "2026")
        self.assertEqual(r_bad.returncode, 1)
        self.assertIn("CHECK_DIGIT_FAILED", r_bad.stdout)

    def test_passport_domain_flags(self) -> None:
        noisy = (
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<C<<<\n"
            "L898902C36UT07408122F1204159ZE184226B<<<<<10"
        )
        r = run_cli("passport", "--text", noisy, "--current-year", "2026")
        self.assertEqual(r.returncode, 1)
        self.assertIn("INVALID_FIELD_CHAR", r.stdout)
        self.assertIn("SUSPICIOUS_FILLER_NOISE", r.stdout)

    def test_kuwait_civil_id_checksum(self) -> None:
        # Construct a valid 12-digit Kuwait Civil ID dynamically using official weights
        weights = (2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
        base11 = "29005120001"
        cd = 11 - (sum(int(base11[i]) * weights[i] for i in range(11)) % 11)
        if cd >= 10:
            base11 = "29005120002"
            cd = 11 - (sum(int(base11[i]) * weights[i] for i in range(11)) % 11)
        valid_id = f"{base11}{cd}"
        bad_id = f"{base11}{(cd + 1) % 10}"

        self.assertEqual(run_cli("validate-id", "kuwait-civil-id", valid_id).returncode, 0)
        self.assertEqual(run_cli("validate-id", "kuwait-civil-id", bad_id).returncode, 1)
        self.assertEqual(run_cli("validate-id", "kuwait-civil-id", "12345").returncode, 1)

    def test_iban_and_gcc_phone_and_email(self) -> None:
        # Valid Kuwait IBAN (MOD-97)
        self.assertEqual(run_cli("validate-id", "iban", "KW81CBKU0000000000001234560101").returncode, 0)
        self.assertEqual(run_cli("validate-id", "iban", "KW00CBKU0000000000001234560101").returncode, 1)
        self.assertEqual(run_cli("validate-id", "gcc-phone", "+96550123456").returncode, 0)
        self.assertEqual(run_cli("validate-id", "gcc-phone", "123").returncode, 1)
        self.assertEqual(run_cli("validate-id", "email", "user@example.com").returncode, 0)
        self.assertEqual(run_cli("validate-id", "email", "not-an-email").returncode, 1)

    def test_fill_docx_and_xlsx_templates(self) -> None:
        import openpyxl
        from docx import Document

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            data_json = p / "data.json"
            data_json.write_text(json.dumps({"name": "أحمد العلي", "id": "00412"}, ensure_ascii=False), encoding="utf-8")

            # DOCX
            tpl_d = p / "tpl.docx"
            out_d = p / "out.docx"
            doc = Document()
            doc.add_paragraph("الاسم: {{name}} | الرقم: {{id}}")
            doc.save(tpl_d)
            r_d = run_cli("fill", str(tpl_d), str(data_json), str(out_d), "--strict")
            self.assertEqual(r_d.returncode, 0)
            filled_doc = Document(out_d)
            self.assertEqual(filled_doc.paragraphs[0].text, "الاسم: أحمد العلي | الرقم: 00412")

            # XLSX (leading zero preserved as text)
            tpl_x = p / "tpl.xlsx"
            out_x = p / "out.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws["A1"] = "{{id}}"
            ws["B1"] = "{{missing_key}}"
            wb.save(tpl_x)
            r_x_strict = run_cli("fill", str(tpl_x), str(data_json), str(out_x), "--strict")
            self.assertEqual(r_x_strict.returncode, 1)
            wb2 = openpyxl.load_workbook(out_x)
            ws2 = wb2.active
            self.assertEqual(ws2["A1"].value, "00412")
            self.assertEqual(ws2["A1"].number_format, "@")
            self.assertEqual(ws2["B1"].value, "{{missing_key}}")

    def test_schema_and_audit_and_extract(self) -> None:
        schema = SCRIPTS.parent / "references" / "schema_example.json"
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            good = p / "good.csv"
            good.write_text(
                "id,name,phone,nationality,date_of_birth,status\n"
                "00412,أحمد العلي,0501234567,KWT,1990-05-01,ACTIVE\n",
                encoding="utf-8",
            )
            self.assertEqual(run_cli("validate", str(good), str(schema)).returncode, 0)

            audit = p / "audit.jsonl"
            r_a = run_cli("audit", str(good), str(good), "--log-file", str(audit))
            self.assertEqual(r_a.returncode, 0)
            entry = json.loads(audit.read_text(encoding="utf-8").strip())
            self.assertTrue(entry["verification"]["exact_match"])
            self.assertEqual(len(entry["source"]["sha256"]), 64)

    def test_universal_pdf_filler_and_smartforms_commands(self) -> None:
        from pypdf import PdfWriter
        from pypdf.generic import (
            ArrayObject,
            DictionaryObject,
            NameObject,
            NumberObject,
            TextStringObject,
        )

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            tpl_pdf = p / "form.pdf"
            out_pdf = p / "filled.pdf"
            data_json = p / "data.json"

            # Build a minimal fillable AcroForm PDF with one text field
            writer = PdfWriter()
            page = writer.add_blank_page(width=400, height=400)
            field = DictionaryObject({
                NameObject("/FT"): NameObject("/Tx"),
                NameObject("/T"): TextStringObject("full_name"),
                NameObject("/V"): TextStringObject(""),
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/Rect"): ArrayObject([NumberObject(50), NumberObject(300), NumberObject(250), NumberObject(330)]),
                NameObject("/P"): page.indirect_reference,
            })
            field_ref = writer._add_object(field)
            page[NameObject("/Annots")] = ArrayObject([field_ref])
            writer._root_object[NameObject("/AcroForm")] = DictionaryObject({
                NameObject("/Fields"): ArrayObject([field_ref]),
            })
            with tpl_pdf.open("wb") as f:
                writer.write(f)

            r_ins = run_cli("fill-pdf", "inspect", str(tpl_pdf), "--json-report")
            self.assertEqual(r_ins.returncode, 0)
            ins_data = json.loads(r_ins.stdout)
            self.assertTrue(ins_data["is_fillable"])
            self.assertEqual(ins_data["field_count"], 1)

            data_json.write_text(json.dumps({"full_name": "Ahmad Alali"}), encoding="utf-8")
            r_fill = run_cli("fill-pdf", "fill", str(tpl_pdf), str(data_json), str(out_pdf), "--strict", "--json-report")
            self.assertEqual(r_fill.returncode, 0)
            fill_res = json.loads(r_fill.stdout)
            self.assertTrue(fill_res["ok"])
            self.assertEqual(fill_res["filled_count"], 1)

        # Verify merged smartforms gateway & preflight work cleanly
        sample_payload = SCRIPTS.parent / "templates" / "fill_payload_sample.json"
        r_pre = run_cli("preflight", "--file", str(sample_payload))
        self.assertEqual(r_pre.returncode, 0)

        r_gw = run_cli("gateway", "official-forms", "--local-only")
        self.assertEqual(r_gw.returncode, 0)
        self.assertIn("pifss_form_102", r_gw.stdout)

    def test_flat_pdf_overlay(self) -> None:
        from pypdf import PdfReader, PdfWriter

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            src_pdf = p / "blank.pdf"
            spec_json = p / "overlays.json"
            out_pdf = p / "overlaid.pdf"

            writer = PdfWriter()
            writer.add_blank_page(width=595, height=842)
            with src_pdf.open("wb") as f:
                writer.write(f)

            spec = {
                "overlays": [
                    {"page": 1, "x": 80, "y": 750, "text": "ID: 00412", "font_size": 12, "align": "left"},
                    {"page": 1, "x": 500, "y": 720, "text": "أحمد العلي", "font_size": 12, "align": "right"},
                ]
            }
            spec_json.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

            r = run_cli("fill-flat-pdf", str(src_pdf), str(spec_json), str(out_pdf), "--json-report")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            res = json.loads(r.stdout)
            self.assertTrue(res["ok"])
            self.assertEqual(res["applied_count"], 2)
            self.assertEqual(len(PdfReader(str(out_pdf)).pages), 1)
            extracted = PdfReader(str(out_pdf)).pages[0].extract_text() or ""
            self.assertIn("00412", extracted)

    def test_merged_ocr_and_humanizer_commands(self) -> None:
        # mrz-scan works on official TD3 specimen
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            mrz_file = p / "mrz.txt"
            mrz_file.write_text(
                "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
                "L898902C36UTO7408122F1204159ZE184226B<<<<<10\n",
                encoding="utf-8",
            )
            r_mrz = run_cli("mrz-scan", "--file", str(mrz_file), "--scan")
            self.assertEqual(r_mrz.returncode, 0, r_mrz.stderr + r_mrz.stdout)
            self.assertIn("TD3", r_mrz.stdout)

            # humanize-lint responds cleanly
            r_hl = run_cli("humanize-lint", "--help")
            self.assertEqual(r_hl.returncode, 0, r_hl.stderr + r_hl.stdout)

            # ocr-preflight responds cleanly
            r_pf = run_cli("ocr-preflight", "--help")
            self.assertEqual(r_pf.returncode, 0, r_pf.stderr + r_pf.stdout)

    def test_rename_arabic(self) -> None:
        r = run_cli("rename", "إشعارات_خصم-نوفمبر2026_Q4ـنهائي .pdf")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stdout.strip(), "إشعارات خصم نوفمبر 2026 Q4 نهائي.pdf")

    def test_batch_fill(self) -> None:
        import zipfile
        from docx import Document

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            data_csv = p / "rows.csv"
            data_csv.write_text(
                "name,id\n"
                "أحمد_العلي,00412\n"
                "فاطمة_سالم,00413\n",
                encoding="utf-8",
            )
            tpl_doc = p / "tpl.docx"
            doc = Document()
            doc.add_paragraph("الاسم: {{name}} | الرقم: {{id}}")
            doc.save(tpl_doc)

            out_dir = p / "out"
            out_zip = p / "bundle.zip"
            r = run_cli(
                "batch-fill",
                str(data_csv),
                str(tpl_doc),
                str(out_dir),
                "--name-col", "name",
                "--prefix", "شهادة",
                "--zip", str(out_zip),
                "--json-report",
            )
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            res = json.loads(r.stdout)
            self.assertEqual(res["generated_count"], 2)
            self.assertEqual(res["error_count"], 0)
            names = [f["output_file"] for f in res["files"]]
            self.assertIn("شهادة أحمد العلي.docx", names)
            self.assertIn("شهادة فاطمة سالم.docx", names)
            self.assertTrue(out_zip.exists())
            with zipfile.ZipFile(out_zip, "r") as zf:
                self.assertIn("audit manifest.json", zf.namelist())

            # verify-batch should PASS on untouched outputs
            # Note: name column holds 'أحمد_العلي' while filled value is verbatim 'أحمد_العلي'
            rv_ok = run_cli("verify-batch", str(out_dir))
            self.assertEqual(rv_ok.returncode, 0, rv_ok.stderr + rv_ok.stdout)

            # Tamper one output file -> verify-batch must catch SHA-256 mismatch
            tampered = out_dir / "شهادة أحمد العلي.docx"
            d_t = Document(tampered)
            d_t.paragraphs[0].text = "تم التعديل"
            d_t.save(tampered)
            rv_bad = run_cli("verify-batch", str(out_dir))
            self.assertEqual(rv_bad.returncode, 1)
            self.assertIn("FILE_SHA256_MISMATCH", rv_bad.stdout)
            self.assertIn("VALUE_NOT_FOUND", rv_bad.stdout)

    def test_arabize_name(self) -> None:
        import openpyxl

        r = run_cli("arabize-name", "MOHAMMED AHMED ALMUTAIRI", "--json-report")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        res = json.loads(r.stdout)
        self.assertTrue(res["review_required"])
        self.assertEqual(res["arabic_suggested"], "محمد أحمد المطيري")

        r2 = run_cli("arabize-name", "FATIMA AL ALI", "--json-report")
        self.assertEqual(r2.returncode, 0)
        self.assertEqual(json.loads(r2.stdout)["arabic_suggested"], "فاطمة العلي")

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            custom_dict = p / "dict.json"
            custom_dict.write_text(json.dumps({"ERIKSSON": "إريكسون"}, ensure_ascii=False), encoding="utf-8")
            r3 = run_cli("arabize-name", "ERIKSSON", "--dict", str(custom_dict), "--json-report")
            self.assertEqual(r3.returncode, 0)
            self.assertEqual(json.loads(r3.stdout)["arabic_suggested"], "إريكسون")

            pdir = p / "passports"
            pdir.mkdir()
            (pdir / "p1.txt").write_text(
                "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
                "L898902C36UTO7408122F1204159ZE184226B<<<<<10\n",
                encoding="utf-8",
            )
            out_xlsx = p / "out.xlsx"
            rb = run_cli(
                "passports-batch", str(pdir), str(out_xlsx),
                "--arabize-name", "--dict", str(custom_dict), "--current-year", "2026",
            )
            self.assertEqual(rb.returncode, 0, rb.stderr + rb.stdout)
            wb = openpyxl.load_workbook(out_xlsx)
            ws = wb.active
            headers = [c.value for c in ws[1]]
            self.assertIn("arabic_name_suggested", headers)
            self.assertIn("arabic_review_required", headers)
            row2 = {headers[i]: ws.cell(2, i + 1).value for i in range(len(headers))}
            self.assertEqual(row2["arabic_review_required"], "YES")
            self.assertIn("إريكسون", row2["arabic_name_suggested"])
            self.assertEqual(row2["full_name"], "ANNA MARIA ERIKSSON")

    def test_passport_full_name_and_truncation(self) -> None:
        # 39-char full-length name field with NO trailing '<' -> POSSIBLE_NAME_TRUNCATION
        line1 = "P<KWTALMUTAIRI<<MOHAMMED<AHMED<ABDULLAHSAQER"
        assert len(line1) == 44
        line2 = "L898902C36KWT7408122M3004159<<<<<<<<<<<<<<00"
        r = run_cli("passport", "--text", f"{line1}\n{line2}", "--current-year", "2026", "--json-report")
        res = json.loads(r.stdout)
        self.assertEqual(res["fields"]["full_name"], "MOHAMMED AHMED ABDULLAHSAQER ALMUTAIRI")
        self.assertTrue(any("POSSIBLE_NAME_TRUNCATION" in f for f in res["flags"]))

        # VIZ mismatch flag check on valid TD3
        td3_ok = (
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
            "L898902C36UTO7408122F1204159ZE184226B<<<<<10"
        )
        rv = run_cli(
            "passport", "--text", td3_ok, "--current-year", "2026",
            "--full-name-viz", "ANNA MARIA SOPHIA ERIKSSON", "--json-report",
        )
        self.assertEqual(rv.returncode, 1)
        rv_res = json.loads(rv.stdout)
        self.assertEqual(rv_res["fields"]["full_name"], "ANNA MARIA ERIKSSON")
        self.assertEqual(rv_res["fields"]["full_name_viz"], "ANNA MARIA SOPHIA ERIKSSON")
        self.assertTrue(any("VIZ_MRZ_NAME_MISMATCH" in f for f in rv_res["flags"]))

        # Auto VIZ extraction from labeled OCR text (Surname + Given Names)
        ocr_text = (
            "Surname: ERIKSSON\n"
            "Given Names: ANNA MARIA SOPHIA\n"
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
            "L898902C36UTO7408122F1204159ZE184226B<<<<<10"
        )
        ra = run_cli("passport", "--text", ocr_text, "--current-year", "2026", "--json-report")
        self.assertEqual(ra.returncode, 1)
        ra_res = json.loads(ra.stdout)
        self.assertEqual(ra_res["fields"]["full_name_viz"], "ANNA MARIA SOPHIA ERIKSSON")
        self.assertTrue(any("VIZ_MRZ_NAME_MISMATCH" in f for f in ra_res["flags"]))

    def test_gcc_pii_and_arabic_digits(self) -> None:
        # Arabic-Indic digit normalization
        r_n = run_cli("gcc-pii", "normalize-digits", "٢٩٠٠٥١٢٠٠٠١٨")
        self.assertEqual(r_n.returncode, 0, r_n.stderr)
        self.assertEqual(r_n.stdout.strip(), "290051200018")

        # Scan with Arabic-Indic Kuwait Civil ID + IBAN + phone + email
        sample = "المدني: ٢٩٠٠٥١٢٠٠٠١٨ | IBAN: KW81CBKU0000000000001234560101 | هاتف: +96550123456 | a@b.com"
        r_s = run_cli("gcc-pii", "scan", "--text", sample, "--json-report")
        self.assertEqual(r_s.returncode, 0, r_s.stderr)
        types = {f["type"] for f in json.loads(r_s.stdout)["findings"]}
        self.assertIn("KUWAIT_CIVIL_ID", types)
        self.assertIn("GCC_IBAN", types)
        self.assertIn("GCC_PHONE", types)
        self.assertIn("EMAIL", types)

        # Redact
        r_r = run_cli("gcc-pii", "redact", "--text", sample, "--json-report")
        self.assertEqual(r_r.returncode, 0)
        red = json.loads(r_r.stdout)["redacted_text"]
        self.assertIn("[REDACTED:KUWAIT_CIVIL_ID]", red)
        self.assertNotIn("290051200018", red)

    def test_zatca_qr(self) -> None:
        r_enc = run_cli(
            "zatca-qr", "encode",
            "--seller", "شركة الاختبار التجارية",
            "--vat", "300000000000003",
            "--timestamp", "2026-12-22T07:30:00Z",
            "--total", "115.00",
            "--vat-total", "15.00",
        )
        self.assertEqual(r_enc.returncode, 0, r_enc.stderr)
        b64 = r_enc.stdout.strip()

        r_dec = run_cli("zatca-qr", "decode", b64, "--json-report")
        self.assertEqual(r_dec.returncode, 0, r_dec.stderr)
        dec = json.loads(r_dec.stdout)
        self.assertTrue(dec["ok"])
        self.assertEqual(dec["fields"]["seller_name"], "شركة الاختبار التجارية")

        r_lint_ok = run_cli("zatca-qr", "lint", b64, "--json-report")
        self.assertEqual(r_lint_ok.returncode, 0, r_lint_ok.stderr)
        self.assertTrue(json.loads(r_lint_ok.stdout)["valid"])

        # Bad VAT + VAT > total must fail lint
        r_bad_enc = run_cli(
            "zatca-qr", "encode",
            "--seller", "Test",
            "--vat", "12345",
            "--timestamp", "not-a-date",
            "--total", "10.00",
            "--vat-total", "50.00",
        )
        r_lint_bad = run_cli("zatca-qr", "lint", r_bad_enc.stdout.strip(), "--json-report")
        self.assertEqual(r_lint_bad.returncode, 1)
        flags = json.loads(r_lint_bad.stdout)["flags"]
        self.assertTrue(any("INVALID_VAT_NUMBER" in f for f in flags))
        self.assertTrue(any("INVALID_TIMESTAMP" in f for f in flags))
        self.assertTrue(any("VAT_EXCEEDS_TOTAL" in f for f in flags))

    def test_key_diff_and_fuzzy_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            s = p / "src.csv"
            t = p / "tgt.csv"
            s.write_text("id,name\n001,أحمد العلي\n002,فاطمة سالم\n", encoding="utf-8")
            # Reordered rows + 1 changed + 1 added
            t.write_text("id,name\n002,فاطمة سالم\n001,احمد العلي\n003,سالم حمد\n", encoding="utf-8")

            r_eq = run_cli("key-diff", str(s), str(s), "--key", "id")
            self.assertEqual(r_eq.returncode, 0, r_eq.stderr)

            r_df = run_cli("key-diff", str(s), str(t), "--key", "id", "--json-report")
            self.assertEqual(r_df.returncode, 1)
            df = json.loads(r_df.stdout)
            self.assertEqual(df["added_count"], 1)
            self.assertEqual(df["removed_count"], 0)
            self.assertEqual(df["changed_count"], 1)
            self.assertEqual(df["changed"][0]["key"], "001")

            fd_csv = p / "names.csv"
            fd_csv.write_text("name\nأحمد العلي\nاحمد العلي\nMOHAMMED SALEM\nMUHAMMAD SALEM\nخالد سعد\n", encoding="utf-8")
            r_fd = run_cli("fuzzy-dedup", str(fd_csv), "--column", "name", "--threshold", "85", "--json-report")
            self.assertEqual(r_fd.returncode, 1)
            fd = json.loads(r_fd.stdout)
            self.assertGreaterEqual(fd["suspected_pair_count"], 2)

    def test_template_immutability_and_create_new(self) -> None:
        import openpyxl
        from docx import Document

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            data_json = p / "data.json"
            data_json.write_text(json.dumps({"الاسم": "أحمد العلي", "الرقم": "00412"}, ensure_ascii=False), encoding="utf-8")

            # 1. Existing template must NEVER be overwritten in place
            tpl = p / "tpl.docx"
            doc = Document()
            doc.add_paragraph("{{الاسم}}")
            doc.save(tpl)
            r_block = run_cli("fill", str(tpl), str(data_json), str(tpl), "--json-report")
            self.assertEqual(r_block.returncode, 1)
            self.assertIn("TEMPLATE_OVERWRITE_BLOCKED", r_block.stdout)

            # 2. Missing DOCX template -> creates a brand-new DOCX
            missing_d = p / "nonexistent.docx"
            new_d = p / "created.docx"
            r_cd = run_cli("fill", str(missing_d), str(data_json), str(new_d), "--json-report")
            self.assertEqual(r_cd.returncode, 0, r_cd.stderr + r_cd.stdout)
            self.assertTrue(json.loads(r_cd.stdout)["created_new_file"])
            self.assertTrue(new_d.exists())
            cdoc = Document(new_d)
            self.assertEqual(cdoc.tables[0].rows[2].cells[1].text, "00412")

            # 3. Missing XLSX template -> creates a brand-new RTL XLSX with '@' text format
            missing_x = p / "nonexistent.xlsx"
            new_x = p / "created.xlsx"
            r_cx = run_cli("fill", str(missing_x), str(data_json), str(new_x), "--json-report")
            self.assertEqual(r_cx.returncode, 0, r_cx.stderr + r_cx.stdout)
            self.assertTrue(json.loads(r_cx.stdout)["created_new_file"])
            wb = openpyxl.load_workbook(new_x)
            ws = wb.active
            self.assertTrue(ws.views.sheetView[0].rightToLeft)
            self.assertEqual(ws.cell(3, 2).value, "00412")
            self.assertEqual(ws.cell(3, 2).number_format, "@")


if __name__ == "__main__":
    unittest.main(verbosity=2)
