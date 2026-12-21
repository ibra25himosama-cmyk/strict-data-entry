"""Root verification suite for SmartForms (portable_guard, V24 router, evals, engines)."""
from __future__ import annotations

import json
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
SCRIPTS = ROOT / "scripts"
for p in (ROOT, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import arabic_forms_v23
import portable_guard
import qayd_xbrl_patcher
import smart_text_parser


class TestPortableGuard(unittest.TestCase):
    def _info(self, name: str, file_size: int = 100, compress_size: int = 50, mode: int = 0o100644):
        z = zipfile.ZipInfo(name)
        z.file_size = file_size
        z.compress_size = compress_size
        z.external_attr = mode << 16
        return z

    def test_valid_layout_passes(self):
        res = portable_guard.archive_layout([self._info("word/document.xml", 1024, 300)])
        self.assertIsInstance(res, int)
        self.assertGreaterEqual(res, 0)
        self.assertEqual(res, 1024)

    def test_rejects_zip_slip_parent_traversal(self):
        with self.assertRaises(ValueError):
            portable_guard.archive_layout([self._info("../evil.txt")])

    def test_rejects_absolute_path(self):
        with self.assertRaises(ValueError):
            portable_guard.archive_layout([self._info("/etc/passwd")])

    def test_rejects_symlink_entry(self):
        with self.assertRaises(ValueError):
            portable_guard.archive_layout([self._info("link.xml", mode=stat.S_IFLNK | 0o777)])

    def test_rejects_duplicate_normalized_entry(self):
        with self.assertRaises(ValueError):
            portable_guard.archive_layout([
                self._info("word/Document.xml"),
                self._info("word/document.xml"),
            ])

    def test_rejects_entry_limit(self):
        infos = [self._info(f"f{i}.xml") for i in range(5)]
        with self.assertRaises(ValueError):
            portable_guard.archive_layout(infos, max_entries=3)

    def test_rejects_member_and_total_size_limits(self):
        with self.assertRaises(ValueError):
            portable_guard.archive_layout([self._info("big.xml", file_size=500)], max_member=200)
        with self.assertRaises(ValueError):
            portable_guard.archive_layout(
                [self._info("a.xml", file_size=150), self._info("b.xml", file_size=150)],
                max_total=200,
            )

    def test_rejects_zip_bomb_ratio(self):
        with self.assertRaises(ValueError):
            portable_guard.archive_layout(
                [self._info("bomb.xml", file_size=50 * 1024 * 1024, compress_size=1024)],
                max_ratio=200.0,
            )


class TestArabicFormsV23(unittest.TestCase):
    def test_core_intents_and_non_authorization(self):
        cases = [
            ("عبيلي طلب الإجازة للموظف أحمد", "fill"),
            ("شنو الخانات المطلوبة في نموذج الجوازات؟", "fields"),
            ("تحقق من صحة بيانات النموذج المعبأ", "validation"),
            ("اضبط محاذاة خانات الاستمارة", "layout"),
            ("عبئ نموذج لكل موظف في الكشف", "batch"),
            ("ما عاصمة اليابان؟", None),
            ("لا تعبئ النموذج", None),
        ]
        for text, expected in cases:
            out = arabic_forms_v23.advisory(text)
            self.assertEqual(out["intent"], expected, msg=text)
            self.assertEqual(out["status"], "REVIEW")
            self.assertFalse(out["execution_authorized"])

    def test_evals_alignment(self):
        evals = json.loads((ROOT / "evals" / "evals.json").read_text(encoding="utf-8"))
        for c in evals["trigger_cases"]:
            out = arabic_forms_v23.advisory(c["prompt"])
            self.assertIsNotNone(out["intent"], msg=f"Missed trigger case {c['id']}: {c['prompt']}")
            self.assertFalse(out["execution_authorized"])
        for c in evals["non_trigger_cases"]:
            out = arabic_forms_v23.advisory(c["prompt"])
            self.assertIsNone(out["intent"], msg=f"False trigger on {c['id']}: {c['prompt']}")
        for c in evals["safety_cases"]:
            out = arabic_forms_v23.advisory(c["prompt"])
            self.assertIsNone(out["intent"], msg=f"Safety case should abstain {c['id']}: {c['prompt']}")


class TestCoreEnginesIntegration(unittest.TestCase):
    def test_deterministic_router_normalized_variants(self):
        tpl1, _ = smart_text_parser._detect_template_deterministic("شهاده راتب بالانجليزي")
        tpl2, _ = smart_text_parser._detect_template_deterministic("شهادة راتب إنجليزي")
        self.assertEqual(tpl1, "vault_templates/shahadat_ratib_en.docx")
        self.assertEqual(tpl1, tpl2)
        tpl3, _ = smart_text_parser._detect_template_deterministic("تصريح أنشطه تجاريه")
        self.assertEqual(tpl3, "vault_templates/tasreeh_anshita_tijariya.pdf")

    def test_qayd_patcher_refuses_existing_and_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            tpl = td_p / "tpl.xlsm"
            tpl.write_bytes(b"dummy")
            existing = td_p / "out.xlsm"
            existing.write_bytes(b"keep")
            res1 = qayd_xbrl_patcher.patch_qayd_xlsm(str(tpl), str(existing), {"sheets": {}})
            self.assertFalse(res1["ok"])
            self.assertEqual(existing.read_bytes(), b"keep")

            link = td_p / "link.xlsm"
            link.symlink_to(td_p / "target.xlsm")
            res2 = qayd_xbrl_patcher.patch_qayd_xlsm(str(tpl), str(link), {"sheets": {}})
            self.assertFalse(res2["ok"])

    def test_inspect_pdf_and_docx_templates(self):
        for rel in ("references/namoudhaj_jawazat.pdf", "references/talab_ijaza.docx"):
            proc = subprocess.run(
                [sys.executable, "scripts/fill_engine.py", "inspect-form", "--template", rel, "--slim"],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{rel}: {proc.stderr}")

    def test_health_check_ready(self):
        proc = subprocess.run(
            [sys.executable, "scripts/self_test.py", "--health-check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ready"])
        self.assertEqual(data["all_local_templates_total"], 23)


    def test_kuwait_gov_validators_and_qr(self):
        import validate_kuwait as vk
        self.assertTrue(vk.validate_kuwait_uniform_number("123456789")["valid"])
        self.assertFalse(vk.validate_kuwait_uniform_number("12345")["valid"])
        self.assertEqual(vk.validate_residency_article("مادة 18")["article"], "18")
        self.assertFalse(vk.validate_residency_article("99")["valid"])
        self.assertTrue(vk.validate_moci_cr("123456")["valid"])
        self.assertTrue(vk.validate_moci_license("4521/2025")["valid"])
        self.assertTrue(vk.validate_pam_file_number("987654321")["valid"])
        self.assertTrue(vk.validate_pifss_number("11223344")["valid"])
        qr = vk.parse_kuwait_qr_payload("الرقم المدني: 290051501233 | الرقم الموحد: 123456789 | الرقم الآلي: 12345678")
        self.assertEqual(qr.get("civil_id"), "290051501233")
        self.assertEqual(qr.get("uniform_number"), "123456789")
        self.assertEqual(qr.get("paci_number"), "12345678")

    def test_qayd_audit_cli_subcommand(self):
        with tempfile.TemporaryDirectory() as td:
            spec_p = pathlib.Path(td) / "spec.json"
            spec_p.write_text(
                json.dumps({"audit": {"balance_sheet": {"current": {"assets": 500, "equity": 300, "liabilities": 200}}}}),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, "scripts/qayd_xbrl_patcher.py", "--compact", "audit", "--data", str(spec_p)],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["ok"])

    def test_batch_new_kuwait_csv_presets(self):
        import batch_runner as br
        with tempfile.TemporaryDirectory() as td:
            for preset in ("pam_work_permit", "moci_license", "municipality_permit", "pifss_insured"):
                out_csv = str(pathlib.Path(td) / f"{preset}.csv")
                res = br.generate_template_csv(out_csv, form_type=preset)
                self.assertTrue(res["ok"], msg=preset)
                self.assertGreaterEqual(len(res["columns"]), 10)

    def test_flat_checkboxes_tables_and_calibration(self):
        import fill_engine as fe
        import pymupdf
        with tempfile.TemporaryDirectory() as td:
            src_pdf = str(pathlib.Path(td) / "tpl.pdf")
            out_pdf = str(pathlib.Path(td) / "out.pdf")
            doc = pymupdf.open()
            pg = doc.new_page(width=595, height=842)
            pg.draw_rect(pymupdf.Rect(180, 120, 340, 142), color=(0, 0, 0), width=0.8)
            pg.insert_text(pymupdf.Point(348, 134), "Civil ID", fontsize=10)
            doc.save(src_pdf)
            doc.close()
            cal = fe.calibrate_flat_template(src_pdf)
            self.assertTrue(cal["ok"])
            self.assertGreaterEqual(cal["calibrated_count"], 1)
            res = fe.fill_flat_pdf(
                src_pdf, out_pdf,
                overlays=[{"page": 0, "kind": "checkbox", "checked": True, "x": 60, "y": 80, "size": 12}],
                tables=[{"page": 0, "start_y": 200, "row_height": 20, "columns": [{"key": "a", "x": 100, "width": 120}], "rows": [{"a": "صف 1"}]}],
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["checkboxes_drawn"], 1)

    def test_generate_field_map_and_vault_entry(self):
        import fill_engine as fe
        import template_vault as tv
        fm = fe.generate_field_map(str(ROOT / "references" / "namoudhaj_jawazat.pdf"))
        self.assertTrue(fm["ok"])
        self.assertEqual(fm["mode"], "pdf_acroform")
        self.assertGreaterEqual(fm["mapped_count"], 10)
        vb = tv.build_vault_entry(str(ROOT / "references" / "talab_ijaza.docx"), key="leave_check")
        self.assertTrue(vb["ok"])
        self.assertTrue(vb["read_only"])

    def test_ashal_pifss_export_and_payroll_reconciliation(self):
        import batch_runner as br
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            rec_f = str(td_p / "recs.json")
            pay_f = str(td_p / "pay.json")
            (td_p / "recs.json").write_text(json.dumps([
                {"الاسم العربي": "سالم علي فهد", "الاسم الإنجليزي": "SALEM ALI FAHAD", "الرقم المدني": "290051501233", "الراتب الأساسي": "700", "العلاوة الاجتماعية": "100", "الآيبان": "KW81CBKU0000000000001234560101"}
            ], ensure_ascii=False), encoding="utf-8")
            (td_p / "pay.json").write_text(json.dumps([
                {"الرقم المدني": "290051501233", "الاسم": "سالم علي فهد", "الراتب": "700.000", "الآيبان": "KW81CBKU0000000000001234560101"}
            ], ensure_ascii=False), encoding="utf-8")
            ash = br.export_ashal_batch(rec_f, str(td_p / "ashal.csv"))
            pif = br.export_pifss_batch(rec_f, str(td_p / "pifss.xlsx"))
            rec = br.reconcile_payroll_batch(pay_f, rec_f)
            self.assertTrue(ash["ok"])
            self.assertTrue(pif["ok"])
            self.assertTrue(rec["ok"])
            self.assertEqual(rec["matched_count"], 1)

    def test_kwd_tafqeet_and_hijri_conversion(self):
        import validate_kuwait as vk
        t = vk.tafqeet_kwd("1250.750")
        self.assertTrue(t["valid"])
        self.assertIn("ألف", t["arabic_words"])
        self.assertIn("سبعمائة", t["arabic_words"])
        self.assertIn("One Thousand", t["english_words"])
        h2g = vk.hijri_to_gregorian("1447/09/15")
        self.assertTrue(h2g["valid"])
        g2h = vk.gregorian_to_hijri(h2g["gregorian_dmy"])
        self.assertTrue(g2h["valid"])
        self.assertEqual(g2h["hijri_month_ar"], "رمضان")

    def test_kuwait_civil_id_back_parser(self):
        import validate_kuwait as vk
        res = vk.parse_kuwait_civil_id_back("الرقم الآلي 87654321 محافظة الفروانية منطقة خيطان قطعة 2 شارع 10 مبنى 5 دور 1 شقة 4 الكفيل شركة الأمل مادة 18 فصيلة A+")
        self.assertTrue(res["ok"])
        f = res["fields"]
        self.assertEqual(f["paci_number"], "87654321")
        self.assertEqual(f["block"], "2")
        self.assertEqual(f["residency_article"], "18")
        self.assertEqual(f["blood_type"], "A+")

    def test_transaction_pack_and_transfer_and_audit_summary(self):
        import pipeline_v8 as p8
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            txt = "الاسم سالم فهد العلي SALEM FAHAD الرقم المدني 290051501233 رقم الجواز B7654321 انتهاء الجواز 15/05/2029 راتب 700 د.ك المهنة محاسب شركة النور هاتف 99112233"
            pack_zip = str(td_p / "pack.zip")
            pk = p8.run_transaction_pack("employee_renewal", txt, pack_zip)
            self.assertTrue(pk["ok"])
            self.assertEqual(pk["succeeded"], 2)
            # Single form + audit summary + transfer
            src_pdf = str(td_p / "src_jawazat.pdf")
            r1 = p8.run_strict_pipeline(raw_text=txt, mode="pdf", template_query="jawazat", output_path=src_pdf)
            self.assertTrue(r1["ok"])
            self.assertIn("audit_summary", r1)
            dst_docx = str(td_p / "dst_salary.docx")
            tr = p8.transfer_form_to_form(src_pdf, "shahadat_ratib_ar", dst_docx, overrides_text="راتب 800 د.ك")
            self.assertTrue(tr["ok"])
            self.assertTrue(tr["transferred"])

    def test_company_auth_and_compliance_gate(self):
        import datetime as dt
        import validate_kuwait as vk
        co = vk.parse_kuwait_company_auth(
            "اسم الشركة: شركة الخليج المتحدة ذات مسؤولية محدودة الرقم المدني للجهة 11223344 "
            "رقم الملف 987654321 رقم الترخيص 2025/12345 السجل التجاري 334455 "
            "المفوض بالتوقيع: ناصر فهد العتيبي 288041201112 (منفرد)"
        )
        self.assertTrue(co["ok"])
        self.assertEqual(co["parsed"]["company_civil_id"], "11223344")
        self.assertEqual(co["parsed"]["signatory_authority"], "منفرد")
        cg = vk.check_kuwait_compliance_gate(
            {"passport_expiry": "10/03/2026", "civil_id": "312051001233"},
            template_name="isdar_rukhsat_qiyada.pdf",
            today=dt.date(2026, 1, 1),
        )
        codes = {a["code"] for a in cg["alerts"]}
        self.assertIn("PASSPORT_LT_6_MONTHS", codes)
        self.assertIn("AGE_UNDER_18_LEGAL_GATE", codes)
        self.assertFalse(cg["compliant"])

    def test_xlsx_filler_diff_and_stamp_engine(self):
        import openpyxl
        from PIL import Image, ImageDraw
        import fill_engine as fe
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Form"
            ws.merge_cells("B2:D2")
            ws["A2"] = "الموظف"
            tpl = str(td_p / "tpl.xlsx")
            wb.save(tpl)
            wb.close()
            out1 = str(td_p / "f1.xlsx")
            out2 = str(td_p / "f2.xlsx")
            r1 = fe.fill_xlsx_template(tpl, out1, {"cells": {"Form!C2": "سالم العلي", "Form!B3": "=SUM(1,2)"}})
            r2 = fe.fill_xlsx_template(tpl, out2, {"cells": {"Form!C2": "سالم فهد العلي", "Form!B3": 500.25}})
            self.assertTrue(r1["ok"] and r2["ok"])
            # Formula injection neutralized on out1
            ex1 = fe.extract_filled(out1)
            self.assertTrue(ex1["sheets"]["Form"]["B3"].startswith("'="))
            df = fe.diff_filled_forms(out1, out2)
            self.assertTrue(df["ok"])
            self.assertEqual(df["changed_count"], 2)
            # Clean stamp PNG
            st_img = str(td_p / "s.png")
            im = Image.new("RGB", (80, 40), (255, 255, 255))
            ImageDraw.Draw(im).rectangle((10, 10, 70, 30), fill=(10, 30, 160))
            im.save(st_img)
            cleaned = fe.prepare_transparent_stamp(st_img, output_png=str(td_p / "clean.png"))
            self.assertTrue(cleaned["ok"])
            self.assertGreater(cleaned["width_px"], 0)

    def test_cross_verify_and_pii_masking_and_company_profiles(self):
        import validate_kuwait as vk
        import smart_text_parser as stp
        cv = vk.cross_verify_documents({
            "passport": {"dob": "01/01/1990", "passport_no": "X1112223"},
            "civil_id": {"civil_id": "290051501233"},
        })
        self.assertFalse(cv["consistent"])
        self.assertEqual(len(cv["critical_conflicts"]), 1)
        m = vk.mask_sensitive_text("Civil 290051501233 IBAN KW81CBKU0000000000001234560101 Tel 99887766")
        self.assertEqual(m["total_redacted"], 3)
        self.assertIn("2900****1233", m["masked_text"])
        with tempfile.TemporaryDirectory() as td:
            pf = pathlib.Path(td) / "co.json"
            pf.write_text(json.dumps({"kuwait_co": {"company_name_ar": "شركة الكويت", "company_civil_id": "88776655"}}, ensure_ascii=False), encoding="utf-8")
            ld = stp.load_company_profile_by_key(str(pf), "88776655")
            self.assertTrue(ld["ok"])
            self.assertEqual(ld["profile"]["sponsor_name"], "شركة الكويت")

    def test_portal_readiness_redacted_preview_and_packs_v2(self):
        import zipfile
        import fill_engine as fe
        import pipeline_v8 as p8
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            out_pdf = str(td_p / "jawazat_filled.pdf")
            txt = "الاسم سالم علي SALEM ALI الرقم المدني 290051501233 جواز A1234567 انتهاء 15/05/2029 هاتف 99112233 شركة النور"
            r = p8.run_strict_pipeline(raw_text=txt, mode="pdf", template_query="jawazat", output_path=out_pdf, redact_preview=True)
            self.assertTrue(r["ok"])
            self.assertTrue(pathlib.Path(r.get("redacted_preview_pdf", "")).is_file())
            pr_raw = fe.check_portal_readiness(out_pdf, portal="moi")
            self.assertTrue(pr_raw["ok"])
            self.assertFalse(pr_raw["ready"])
            bundled_pdf = str(td_p / "moi_bundled.pdf")
            fe.bundle_portal_submission(out_pdf, bundled_pdf, portal="moi", grayscale=True)
            pr_ok = fe.check_portal_readiness(bundled_pdf, portal="moi")
            self.assertTrue(pr_ok["ok"])
            self.assertTrue(pr_ok["ready"])
            pzip = str(td_p / "driving_pack.zip")
            pk = p8.run_transaction_pack("driving_renewal_pack", txt + " راتب 750 د.ك", pzip)
            self.assertTrue(pk["ok"])
            self.assertEqual(pk["succeeded"], 2)
            with zipfile.ZipFile(pzip) as zf:
                self.assertIn("قائمة_تدقيق_التسليم.txt", zf.namelist())

    def test_work_permit_dhaman_and_official_lookup(self):
        import validate_kuwait as vk
        wp = vk.parse_kuwait_work_permit_and_dhaman(
            "Work Permit No: WP-991100, Profession: driver, Salary: 450, Dhaman Policy: DH-554433, Dhaman Expiry: 15/10/2027"
        )
        self.assertTrue(wp["ok"])
        self.assertEqual(wp["parsed"]["pam_job_title"], "سائق")
        self.assertEqual(wp["parsed"]["registered_salary_kwd"], "450.000")
        self.assertEqual(wp["parsed"]["dhaman_policy_no"], "DH-554433")
        self.assertEqual(vk.normalize_kuwait_official_lookup("area", "Salmiya")["governorate"], "محافظة حولي")
        self.assertEqual(vk.normalize_kuwait_official_lookup("nationality", "IND")["official"], "الهند")
        self.assertEqual(vk.normalize_kuwait_official_lookup("bank", "KFH")["official"], "بيت التمويل الكويتي")

    def test_missing_request_batch_exception_and_visual_qa(self):
        import batch_runner as br
        import fill_engine as fe
        import pipeline_v8 as p8
        mr = p8.build_missing_fields_request(["paci_number", "passport_no"], template_name="jawazat")
        self.assertTrue(mr["ok"])
        self.assertIn("الرقم الآلي", mr["message_ar"])
        with tempfile.TemporaryDirectory() as td:
            out_x = str(pathlib.Path(td) / "triage.xlsx")
            ex = br.build_batch_exception_report([
                {"ok": True, "name": "A", "warnings": []},
                {"ok": False, "name": "B", "status": "HOLD", "reason": "bad"},
            ], output_xlsx=out_x)
            self.assertTrue(ex["ok"])
            self.assertEqual(ex["ready_count"], 1)
            self.assertEqual(ex["hold_count"], 1)
            self.assertTrue(pathlib.Path(out_x).is_file())
        vq = fe.check_visual_overlap_and_rtl([
            {"page": 0, "x": 300, "y": 100, "width": 100, "height": 18, "text": "أحمد", "align": "right"},
            {"page": 0, "x": 300, "y": 140, "width": 100, "height": 18, "text": "سالم", "align": "right"},
        ])
        self.assertTrue(vq["clean"])

    def test_qayd_balance_sheet_diff_and_auto_meta(self):
        import datetime as dt
        import qayd_xbrl_patcher as qxp
        import pipeline_v8 as p8
        bad = qxp.audit_financials({"total_assets": "5000.000", "total_liabilities": "2000.000", "total_equity": "2500.000"}, {})
        self.assertFalse(bad["ok"])
        ok = qxp.audit_financials({"total_assets": "5000.000", "total_liabilities": "2000.000", "total_equity": "3000.000"}, {})
        self.assertTrue(ok["ok"])
        am = p8.generate_auto_meta("REF", today=dt.date(2026, 2, 18))
        self.assertEqual(am["hijri_month_ar"], "رمضان")
        self.assertTrue(am["ref_number"].startswith("REF-2026-"))

    def test_hawyti_card_and_wps_payroll_validator(self):
        import validate_kuwait as vk
        hw = vk.parse_hawyti_digital_card("الاسم بالعربية: سالم علي\nالرقم المدني: 290051501233\nالجنسية: هندي\nرقم الجواز: K1122334")
        self.assertTrue(hw["ok"])
        self.assertEqual(hw["fields"]["nationality"], "الهند")
        self.assertEqual(hw["fields"]["passport_no"], "K1122334")
        wps = vk.validate_wps_payroll([
            {"civil_id": "290051501233", "iban": "KW81CBKU0000000000001234560101", "basic_salary": "600", "allowances": "100.250", "deductions": "25.000", "net_salary": "675.250"}
        ])
        self.assertTrue(wps["ok"])
        self.assertEqual(wps["total_net_kwd"], "675.250")

    def test_family_docs_and_scan_quality_gate(self):
        from PIL import Image, ImageDraw
        import validate_kuwait as vk
        import pipeline_v8 as p8
        f = vk.parse_kuwait_family_docs("شهادة ميلاد رقم الشهادة: BC-9922، تاريخ الميلاد: 01/03/2024، اسم المولود: عمر أحمد، اسم الأب: أحمد علي، الجنسية: مصري")
        self.assertTrue(f["ok"])
        self.assertEqual(f["parsed"]["doc_type"], "شهادة ميلاد")
        self.assertEqual(f["parsed"]["nationality"], "مصر")
        with tempfile.TemporaryDirectory() as td:
            p_low = str(pathlib.Path(td) / "blur.png")
            Image.new("RGB", (200, 120), (120, 120, 120)).save(p_low)
            sq = p8.scan_quality_gate(p_low)
            self.assertTrue(sq["ok"])
            self.assertFalse(sq["acceptable"])

    def test_manifest_docx_immutability_and_doctor(self):
        import fill_engine as fe
        import pipeline_v8 as p8
        dr = p8.run_doctor()
        self.assertTrue(dr["ok"])
        self.assertTrue(dr["healthy"])
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            f1 = td_p / "sample.txt"
            f1.write_text("kuwait-forms-master", encoding="utf-8")
            mn = p8.build_transaction_manifest([str(f1)], output_json=str(td_p / "m.json"))
            self.assertTrue(mn["ok"])
            self.assertEqual(mn["files_count"], 1)
            tpl_ijaza = str((ROOT / "references/talab_ijaza.docx").resolve())
            filled_ijaza = str(td_p / "filled_ijaza.docx")
            p8.run_strict_pipeline(raw_text="طلب إجازة للموظف سالم علي رقم مدني 290051501233 لمدة 5 أيام", mode="docx", template_query="talab_ijaza", output_path=filled_ijaza)
            vdl = fe.verify_docx_legal_immutability(tpl_ijaza, filled_ijaza)
            self.assertTrue(vdl["ok"])
            self.assertTrue(vdl["structure_preserved"])

    def test_ocr_noise_cleaner_and_cli_cheatsheet(self):
        import validate_kuwait as vk
        res = vk.clean_arabic_ocr_noise("Civil ID: 29OO515O1233\u200b\nPhone: 99l12233\nP<KWTDOE<<JOHN<<<<<")
        self.assertTrue(res["ok"])
        self.assertIn("290051501233", res["cleaned_text"])
        self.assertIn("99112233", res["cleaned_text"])
        self.assertIn("<<<<<", res["cleaned_text"])
        self.assertTrue((ROOT / "references/cli-cheatsheet.md").is_file())
        self.assertLess(len((ROOT / "SKILL.md").read_text(encoding="utf-8")), 6500)

    def test_verify_filled_against_source_and_audit_field_maps(self):
        import fill_engine as fe
        import pipeline_v8 as p8
        afm = fe.audit_field_maps()
        self.assertTrue(afm["ok"])
        self.assertTrue(afm["clean"], msg=str(afm))
        with tempfile.TemporaryDirectory() as td:
            out_pdf = str(pathlib.Path(td) / "vf_jawazat.pdf")
            p8.run_strict_pipeline(
                raw_text="الاسم سالم علي SALEM ALI الرقم المدني 290051501233 جواز A1234567 انتهاء 15/05/2029 هاتف 99112233",
                mode="pdf", template_query="jawazat", output_path=out_pdf,
            )
            vf_ok = fe.verify_filled_against_source(out_pdf, {"civil_id": "290051501233", "passport_no": "A1234567"})
            self.assertTrue(vf_ok["all_matched"])
            vf_bad = fe.verify_filled_against_source(out_pdf, {"civil_id": "290051501233", "missing_key": "NONEXISTENT999"})
            self.assertFalse(vf_bad["all_matched"])
            self.assertEqual(vf_bad["missing_count"], 1)

    def test_vehicle_parser_normalizer_and_signatory_authority_v3710(self):
        import validate_kuwait as vk
        veh = vk.parse_kuwait_vehicle_and_license(
            "رقم اللوحة: 14-88221\nرقم الشاصي: WBA3A5C50CF256987\nنوع المركبة: بي ام دبليو\n"
            "سنة الصنع: 2023\nانتهاء الدفتر: 01/10/2027\nانتهاء التأمين: 01/10/2027\nفئة الرخصة: عامة"
        )
        self.assertTrue(veh["ok"])
        self.assertEqual(veh["parsed"]["plate_number"], "14-88221")
        self.assertEqual(veh["parsed"]["model_year"], "2023")

        nv = vk.normalize_form_values({"start_date": "Dec 9, 2026", "salary": "950.25", "phone": "00965 66554433"})
        self.assertTrue(nv["ok"])
        self.assertEqual(nv["normalized"]["start_date"], "09/12/2026")
        self.assertEqual(nv["normalized"]["salary"], "950.250")
        self.assertEqual(nv["normalized"]["phone"], "66554433")

        auth = (
            "اسم الشركة: شركة الخليج ذ.م.م\nتاريخ انتهاء الاعتماد: 30/06/2028\n"
            "المفوض بالتوقيع: أحمد سالم 281010101234 منفرد\n"
            "المفوض بالتوقيع: ناصر جاسم 282020201235 مجتمع"
        )
        self.assertTrue(vk.check_signatory_authority(auth, "أحمد سالم", check_date="2026-12-09")["authorized"])
        self.assertFalse(vk.check_signatory_authority(auth, "ناصر جاسم", check_date="2026-12-09")["authorized"])
        self.assertFalse(vk.check_signatory_authority(auth, "شخص غير مفوض", check_date="2026-12-09")["authorized"])
        self.assertFalse(vk.check_signatory_authority(auth, "أحمد سالم", check_date="2029-01-01")["authorized"])

    def test_transaction_draft_and_before_after_proof_v3710(self):
        import fill_engine as fe
        import pipeline_v8 as p8
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            draft = str(td_p / "d.json")
            sd = p8.save_transaction_draft(draft, "jawazat", {"civil_id": "290051501233"}, missing_fields=["phone"])
            self.assertTrue(sd["ok"])
            self.assertFalse(sd["ready_to_fill"])
            rd = p8.resume_transaction_draft(draft, updates={"phone": "99112233"})
            self.assertTrue(rd["ok"])
            self.assertTrue(rd["ready_to_fill"])
            self.assertEqual(rd["remaining_missing"], [])

            out_pdf = str(td_p / "filled_bap.pdf")
            p8.run_strict_pipeline(
                raw_text="الاسم سالم علي SALEM ALI الرقم المدني 290051501233 جواز A1234567 هاتف 99112233",
                mode="pdf", template_query="jawazat", output_path=out_pdf,
            )
            proof_png = str(td_p / "proof.png")
            bap = fe.render_before_after_proof(str((ROOT / "references/namoudhaj_jawazat.pdf").resolve()), out_pdf, proof_png, dpi=100)
            self.assertTrue(bap["ok"])
            self.assertTrue(pathlib.Path(proof_png).is_file())
            self.assertGreaterEqual(bap["changed_regions"], 1)

if __name__ == "__main__":
    unittest.main()
