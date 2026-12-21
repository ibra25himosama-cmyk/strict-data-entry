"""Unified root deterministic self-test suite for kuwait-forms-master v66.6.0."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run_tests() -> dict:
    details = []

    def check(name: str, fn):
        try:
            detail = fn()
            details.append({"test": name, "ok": True, "detail": detail})
        except Exception as exc:
            details.append({"test": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"})

    def test_portable_guard():
        sys.path.insert(0, str(ROOT))
        import portable_guard
        assert hasattr(portable_guard, "archive_layout") and hasattr(portable_guard, "portable_path")
        assert portable_guard.portable_path("forms/jawazat.pdf") == "forms/jawazat.pdf"
        for bad in ("../etc/passwd", "../secret.pdf", "CON.pdf", "doc\u202epdf.pdf"):
            blocked = False
            try:
                portable_guard.portable_path(bad)
            except ValueError:
                blocked = True
            assert blocked, f"unsafe path was not rejected: {bad!r}"
        return "portable_path_accept_and_traversal_reject"

    def test_scripts_self_test():
        r = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "self_test.py"), "--compact"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, (r.stderr or r.stdout).strip()[:400]
        return "scripts_self_test_rc0"

    def test_pipeline_doctor():
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import pipeline_v8
        data = pipeline_v8.run_doctor()
        assert data.get("ok") is True or data.get("healthy") is True or data.get("status") in ("ok", "OK", "healthy", "PASS"), data
        return "pipeline_v8_doctor_ok"

    def test_advisory_router():
        r = subprocess.run(
            [sys.executable, "-B", str(ROOT / "arabic_forms_v23.py")],
            input="عبّئ نموذج الجوازات لتجديد الإقامة",
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(r.stdout)
        assert data.get("execution_authorized") is False
        return f"status={data.get('status')}, intent={data.get('intent', data.get('candidate'))}"

    def test_bridge_payload_intake():
        sys.path.insert(0, str(ROOT / "scripts"))
        import pipeline_v8
        res = pipeline_v8.from_bridge_payload({
            "schema": "kuwait-forms-master/fill-payload/v1",
            "source_skill": "data-entry-master",
            "form_id": "namoudhaj_jawazat",
            "payload": {"full_name_ar": "خالد السالم", "sponsor_name": ""},
            "leave_blank_fields": ["sponsor_name"],
        })
        assert res["template_match"] == "references/namoudhaj_jawazat.pdf"
        assert "sponsor_name" in res["leave_blank_fields"]
        assert res["execution_authorized"] is False
        return f"template={res['template_match']}"

    def test_v386_bridge_validation_iban_and_acroform_rtl():
        sys.path.insert(0, str(ROOT / "scripts"))
        import fill_engine
        import pipeline_v8
        import validate_kuwait

        # 1. Strict 4-letter Kuwait IBAN bank code check
        assert validate_kuwait.validate_kuwait_iban("KW81CBKU0000000000001234560101")["valid"] is True
        assert validate_kuwait.validate_kuwait_iban("KW81CB1U0000000000001234560101")["valid"] is False

        # 2. from_bridge_payload actually invokes validate_paci & validate_kuwait_iban
        bad = pipeline_v8.from_bridge_payload({
            "schema": "kuwait-forms-master/fill-payload/v1",
            "source_skill": "data-entry-master",
            "form_id": "namoudhaj_jawazat",
            "payload": {"civil_id": "285010100139", "iban": "KW81CB1U0000000000001234560101"},
        })
        assert any(i.startswith("civil_id:") for i in bad["validation_issues"]), bad["validation_issues"]
        assert any(i.startswith("iban:") for i in bad["validation_issues"]), bad["validation_issues"]

        good = pipeline_v8.from_bridge_payload({
            "schema": "kuwait-forms-master/fill-payload/v1",
            "source_skill": "data-entry-master",
            "form_id": "namoudhaj_jawazat",
            "payload": {"civil_id": "285010100138", "iban": "KW81CBKU0000000000001234560101"},
        })
        assert good["validation_issues"] == [], good["validation_issues"]

        # 3. AcroForm BiDi control stripping & Arabic /Q=2 right-alignment
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

        with tempfile.TemporaryDirectory() as td:
            src_pdf = Path(td) / "sample_acro.pdf"
            out_pdf = Path(td) / "filled_acro.pdf"
            w = PdfWriter()
            page = w.add_blank_page(width=595, height=842)
            field = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Tx"),
                NameObject("/T"): TextStringObject("ArabicName"),
                NameObject("/Rect"): ArrayObject([NumberObject(50), NumberObject(700), NumberObject(300), NumberObject(730)]),
                NameObject("/DA"): TextStringObject("/Helv 12 Tf 0 g"),
            })
            fref = w._add_object(field)
            page[NameObject("/Annots")] = ArrayObject([fref])
            w._root_object[NameObject("/AcroForm")] = DictionaryObject({
                NameObject("/Fields"): ArrayObject([fref]),
            })
            with open(src_pdf, "wb") as f:
                w.write(f)

            res = fill_engine.fill_acroform_pdf(
                str(src_pdf),
                str(out_pdf),
                {"ArabicName": "\u202bخالد\u200f السالم\u202c"},
            )
            assert res.get("ok") is True, res
            vr = PdfReader(str(out_pdf))
            vf = (vr.get_fields() or {})["ArabicName"]
            assert str(vf.get("/V")) == "خالد السالم"
            raw_field = vr.trailer["/Root"]["/AcroForm"].get_object()["/Fields"][0].get_object()
            assert int(raw_field.get("/Q")) == 2

        return "bridge_validation_iban_strict_and_acroform_rtl_ok"

    def test_v387_post_fill_verifier_pdf_docx_xbrl():
        sys.path.insert(0, str(ROOT / "scripts"))
        import post_fill_qa
        from pypdf import PdfWriter
        from pypdf.generic import ArrayObject, BooleanObject, DictionaryObject, NameObject, NumberObject, TextStringObject

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            # 1. AcroForm PDF with invalid Civil ID & leftover placeholder
            pdf_bad = tdir / "filled_bad.pdf"
            w = PdfWriter()
            page = w.add_blank_page(width=595, height=842)
            f1 = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Tx"),
                NameObject("/T"): TextStringObject("CivilID"),
                NameObject("/V"): TextStringObject("285010100139"),
                NameObject("/Rect"): ArrayObject([NumberObject(50), NumberObject(700), NumberObject(250), NumberObject(720)]),
            })
            f2 = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Tx"),
                NameObject("/T"): TextStringObject("ApplicantName"),
                NameObject("/V"): TextStringObject("{{full_name}}"),
                NameObject("/Rect"): ArrayObject([NumberObject(50), NumberObject(660), NumberObject(250), NumberObject(680)]),
            })
            r1, r2 = w._add_object(f1), w._add_object(f2)
            page[NameObject("/Annots")] = ArrayObject([r1, r2])
            w._root_object[NameObject("/AcroForm")] = DictionaryObject({
                NameObject("/Fields"): ArrayObject([r1, r2]),
                NameObject("/NeedAppearances"): BooleanObject(True),
            })
            with open(pdf_bad, "wb") as f:
                w.write(f)

            pdf_res = post_fill_qa.verify_filled_form(pdf_bad, required_fields=["CivilID", "MissingField"])
            codes = {i["code"] for i in pdf_res["issues"]}
            assert pdf_res["ok"] is False and pdf_res["return_to_stage"] == "03"
            assert {"INVALID_KUWAIT_CIVIL_ID", "LEFTOVER_PLACEHOLDER", "MISSING_REQUIRED_FIELD"}.issubset(codes)

            # 2. Clean DOCX check
            docx_ok = tdir / "نموذج شهادة راتب.docx"
            with zipfile.ZipFile(docx_ok, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:body><w:p><w:r><w:t>خالد السالم 285010100138 KW81CBKU0000000000001234560101</w:t></w:r></w:p></w:body>'
                    '</w:document>',
                )
            docx_res = post_fill_qa.verify_filled_form(docx_ok, expected_values={"name": "خالد السالم"})
            assert docx_res["ok"] is True and docx_res["error_count"] == 0

            # 3. XBRL instance with orphaned contextRef & CLI check
            xbrl_bad = tdir / "qayd_bad.xbrl"
            xbrl_bad.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
                'xmlns:link="http://www.xbrl.org/2003/linkbase" '
                'xmlns:xlink="http://www.w3.org/1999/xlink" '
                'xmlns:kw="http://moci.gov.kw/xbrl">'
                '<link:schemaRef xlink:type="simple" xlink:href="qayd.xsd"/>'
                '<xbrli:context id="c1"/>'
                '<xbrli:unit id="u_kwd"><xbrli:measure>iso4217:KWD</xbrli:measure></xbrli:unit>'
                '<kw:Assets contextRef="c_missing" unitRef="u_kwd">1500.250</kw:Assets>'
                '</xbrli:xbrl>',
                encoding="utf-8",
            )
            cli = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts" / "post_fill_qa.py"), str(xbrl_bad)],
                capture_output=True,
                text=True,
            )
            assert cli.returncode == 1
            xbrl_data = json.loads(cli.stdout)
            assert xbrl_data["return_to_stage"] == "03"
            assert any(i["code"] == "ORPHANED_CONTEXT_REF" for i in xbrl_data["issues"])

        return "post_fill_qa_pdf_docx_xbrl_ok"


    def test_v388_templates_and_payload_preflight():
        sample_p = ROOT / "templates" / "fill_payload_sample.json"
        batch_p = ROOT / "templates" / "batch_records_sample.json"
        assert sample_p.exists() and batch_p.exists(), "missing templates/"
        r = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "payload_preflight.py"), "--file", str(sample_p), "--compact"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, (r.stderr or r.stdout).strip()
        rep = json.loads(r.stdout)
        assert rep["ok"] is True
        assert rep["filled_fields_count"] == 5
        assert rep["leave_blank_fields"] == ["sponsor_name"]
        assert rep["execution_authorized"] is False

        sys.path.insert(0, str(ROOT / "scripts"))
        import payload_preflight
        iso_ok = payload_preflight.preflight_payload({
            "schema": "kuwait-forms-master/fill-payload/v1",
            "source_skill": "data-entry-master",
            "form_id": "namoudhaj_jawazat",
            "payload": {"phone": "99887766", "uniform_number": "123456789", "expiry_date": "2026-05-01"},
        })
        assert iso_ok["ok"] is True, f"ISO date should be accepted: {iso_ok}"
        bad = payload_preflight.preflight_payload({
            "schema": "kuwait-forms-master/fill-payload/v1",
            "source_skill": "data-entry-master",
            "form_id": "namoudhaj_jawazat",
            "payload": {"phone": "12345", "uniform_number": "123", "expiry_date": "2026-02-30"},
        })
        assert bad["ok"] is False and bad["return_to_stage"] == "03"
        assert len(bad["validation_issues"]) >= 3
        return "templates_and_payload_preflight_ok"

    check("portable_guard_policy", test_portable_guard)
    check("scripts_self_test_suite", test_scripts_self_test)
    check("pipeline_v8_doctor", test_pipeline_doctor)
    check("arabic_forms_v23_advisory", test_advisory_router)
    check("bridge_payload_intake", test_bridge_payload_intake)
    check("v386_bridge_validation_iban_and_acroform_rtl", test_v386_bridge_validation_iban_and_acroform_rtl)
    check("v387_post_fill_verifier_pdf_docx_xbrl", test_v387_post_fill_verifier_pdf_docx_xbrl)
    def test_v389_portal_bundle_validator():
        sys.path.insert(0, str(ROOT / "scripts"))
        import portal_bundle_validator as pbv
        sample = json.loads((ROOT / "templates" / "portal_bundle_sample.json").read_text(encoding="utf-8"))
        res = pbv.validate_portal_bundle(sample)
        assert res["status"] == "PASS" and res["execution_authorized"] is False
        bad = pbv.validate_portal_bundle({"portal": "unknown", "civil_id": "123", "attachments": [{"filename": "x.exe", "size_mb": 9.0}]})
        assert bad["status"] == "FAIL" and len(bad["errors"]) >= 3
        return "portal_bundle_validator_ok"

    check("v388_templates_and_payload_preflight", test_v388_templates_and_payload_preflight)
    check("v389_portal_bundle_validator", test_v389_portal_bundle_validator)

    def test_v391_tafqeet_billion_and_grammar():
        sys.path.insert(0, str(ROOT / "scripts"))
        import validate_kuwait
        r1 = validate_kuwait.tafqeet_kwd(1_000_000_000)
        assert r1["valid"] is True and "مليار" in r1["arabic_words"] and "Billion" in r1["english_words"], r1
        r2 = validate_kuwait.tafqeet_kwd(103)
        assert r2["valid"] is True and "دنانير كويتية" in r2["arabic_words"], r2
        r3 = validate_kuwait.tafqeet_kwd(100)
        assert r3["valid"] is True and "مائة دينار كويتي" in r3["arabic_words"], r3
        return "tafqeet_billion_and_103_grammar_ok"

    check("v391_tafqeet_billion_and_grammar", test_v391_tafqeet_billion_and_grammar)

    def test_sha256_manifest():
        import hashlib
        manifest_path = ROOT / "SHA256.json"
        assert manifest_path.is_file(), "SHA256.json missing"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files_map = manifest.get("files", manifest)
        tracked = {}
        for rel_p, expected_hash in files_map.items():
            if rel_p == "SHA256.json" or not isinstance(expected_hash, str):
                continue
            target = ROOT / rel_p
            assert not target.is_symlink(), f"Symlink manifest file refused: {rel_p}"
            assert target.is_file(), f"Missing manifest file: {rel_p}"
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
            assert actual == expected_hash, f"SHA256 mismatch for {rel_p}"
            tracked[rel_p] = expected_hash
        # Scan entire skill directory to catch untracked files and broken symlinks
        disk_files = []
        for entry in ROOT.rglob("*"):
            if entry.is_symlink():
                raise AssertionError(f"Symlink not allowed inside skill directory: {entry.relative_to(ROOT).as_posix()}")
            if entry.is_file():
                rel = entry.relative_to(ROOT).as_posix()
                if rel == "SHA256.json" or "__pycache__" in entry.parts or entry.suffix == ".pyc":
                    continue
                disk_files.append(rel)
        untracked = sorted(set(disk_files) - set(tracked.keys()))
        assert not untracked, f"Untracked files found outside SHA256.json: {untracked}"
        return "sha256_manifest_ok"

    check("sha256_manifest_integrity", test_sha256_manifest)

    def test_governance_v57_0():
        sk = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        rn_t = (ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")
        sst = (ROOT / "scripts" / "self_test.py").read_text(encoding="utf-8")
        assert 'version: "66.6.0"' in sk and "# Kuwait Forms Master 66.6.0" in sk
        assert "include_civil_id=True" in sk and len(sk) < 6500
        assert "## 66.6.0 (2026-12-18)" in rn_t
        assert '"version": "66.6.0"' in sst and '"version": "39.2.0"' not in sst
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import pipeline_v8 as _p8, payload_preflight as _pp, portal_bundle_validator as _pbv
        sample_fp = json.loads((ROOT / "templates" / "fill_payload_sample.json").read_text(encoding="utf-8"))
        batch_fp = {
            "schema": "kuwait-forms-master/batch-fill-payload/v1",
            "source_skill": "data-entry-master",
            "form_id": sample_fp["form_id"],
            "payloads": [sample_fp, sample_fp],
            "execution_authorized": False,
        }
        b_intake = _p8.from_bridge_payload(batch_fp)
        assert b_intake["schema"] == "kuwait-forms-master/batch-intake-ready/v1" and b_intake["ready_count"] == 2 and b_intake["execution_authorized"] is False, b_intake
        b_pf = _pp.preflight_batch_payloads(batch_fp)
        assert b_pf["ok"] is True and b_pf["passed_count"] == 2 and b_pf["ready_for_fill_count"] == 2 and b_pf["execution_authorized"] is False, b_pf
        dup_bundle = {
            "portal": "sahel",
            "civil_id": "285010100138",
            "attachments": [
                {"filename": "civil_id.pdf", "size_mb": 0.4},
                {"filename": "CIVIL_ID.PDF", "size_mb": 0.3},
            ],
        }
        pb_res = _pbv.validate_portal_bundle(dup_bundle)
        assert pb_res["status"] == "FAIL" and pb_res["total_size_mb"] == 0.7 and any(e.startswith("duplicate_filename:") for e in pb_res["errors"]), pb_res
        import post_fill_qa as _qa
        mrz_pf = _pp.preflight_payload({
            "schema": "kuwait-forms-master/fill-payload/v1",
            "form_id": sample_fp["form_id"],
            "payload": {"full_name_en": "ANNA MARIA ERIKSSON", "dob_yymmdd": "740812", "expiry_yymmdd": "301231", "civil_id": "285010100138"},
        })
        assert mrz_pf["ok"] is True and mrz_pf["execution_authorized"] is False, mrz_pf
        b_qa = _qa.verify_batch_outputs([ROOT / "references" / "namoudhaj_jawazat.pdf"])
        assert b_qa["schema"] == "kuwait-forms-master/batch-post-fill-qa/v1" and b_qa["total_files"] == 1 and b_qa["execution_authorized"] is False, b_qa
        # v39.8.0 recursive blocked_apps, tafqeet guard, ashal parity, and router checks
        assert _p8.check_blocked_apps_policy({"payload": {"meta": {"source_app": "google_sheets"}}}) is not None
        assert _p8.check_blocked_apps_policy({"payload": {"notes": "https://docs.google.com/spreadsheets/d/abc/edit"}}) is not None
        import validate_kuwait as _vk, fill_engine as _fe, arabic_forms_v23 as _af
        assert _vk.tafqeet_kwd("1000000000000000").get("valid") is False
        assert _fe.KUWAIT_PORTAL_PRESETS["ashal"]["max_mb"] == _pbv.PORTAL_MAX_MB["ashal"] == 2.0
        assert _af.classify("اشرح لي شروط الإقامة مادة 18 بدون تعبئة نموذج") is None
        assert _af.classify("عبّئ نماذج الجوازات لدفعة 20 موظف من ملف الإكسل") == "batch"
        # v40.0.0 gateway + 2 new bundled sanitized templates
        import gateway as _gw, template_vault as _tv, smart_text_parser as _stp
        assert len(_gw.TOOLS) >= 47 and _gw.VERSION == "66.6.0"
        t_list = _tv.list_templates()
        assert t_list["local_bundled_count"] >= 23, t_list
        assert _tv.resolve_template("غرامة مستفيد فعلي")["key"] == "gharamat_mustafeed_feeli"
        assert _tv.resolve_template("محضر اجتماع الجمعية العمومية")["key"] == "mahdar_ijtima_jamiya_umumiya"
        p_bo = _stp.parse_free_text("تظلم غرامة مستفيد فعلي لشركة الخليج للتجارة رقم مدني 285010100138")
        assert p_bo["ok"] and p_bo["target_template"] == "vault_templates/gharamat_mustafeed_feeli.docx", p_bo
        p_ga = _stp.parse_free_text("محضر اجتماع الجمعية العمومية لشركة الخليج للتجارة رقم مدني 285010100138")
        assert p_ga["ok"] and p_ga["target_template"] == "vault_templates/mahdar_ijtima_jamiya_umumiya.docx", p_ga
        # v41.0.0 merged data-entry-master modules & schemas verification
        import audit_gate as _ag, sanitize_export as _se, bridge as _br, column_mapper as _cm
        import entity_dedup_audit as _eda, reconcile_invoices as _ri, schema_contract_check as _scc
        sc_obj = json.loads((ROOT / "references" / "schemas" / "kuwait-admin.schema.json").read_text(encoding="utf-8"))
        assert _scc.validate_schema_contract(sc_obj)["ok"] is True
        ag_res = _ag.run_audit_gate([{"civil_id": "285010100138", "full_name": "أحمد علي"}])
        assert ag_res["decision"] == "PASS" and ag_res["execution_authorized"] is False, ag_res
        san_res = _se.sanitize_records([{"civil_id": "٢٨٥٠١٠١٠٠١٣٨", "note": "=CMD()"}])
        assert san_res["records"][0]["civil_id"] == "285010100138" and san_res["records"][0]["note"].startswith("'="), san_res
        cm_res = _cm.suggest_column_mapping(["الرقم المدني", "الاسم"], sc_obj)
        assert cm_res["ok"] is True and cm_res["exact_mapping"]["الرقم المدني"] == "civil_id", cm_res
        br_res = _br.run_ocr_to_downstream_pipeline({"record": {"civil_id": "285010100138", "full_name": "أحمد علي"}}, target="kuwait_forms")
        assert br_res["downstream"]["schema"] == "kuwait-forms-master/fill-payload/v1" and br_res["execution_authorized"] is False, br_res
        ri_res = _ri.reconcile_invoices_with_bank([{"invoice_no": "INV-1", "amount": "125.500"}], [{"ref": "INV-1", "amount": "125.500"}])
        assert ri_res["summary"]["matched_count"] == 1 and ri_res["summary"]["total_matched"] == "125.500", ri_res
        # v42.0.0 unified_data_forms end-to-end + merged router intents
        import unified_data_forms as _udf
        udf_res = _udf.prepare_table_for_kuwait_forms(
            [{"الرقم المدني": "285010100138", "الاسم": "أحمد علي"}],
            form_id="namoudhaj_jawazat",
            schema_path=ROOT / "references" / "schemas" / "kuwait-admin.schema.json",
        )
        assert udf_res["decision"] in ("PASS", "REVIEW") and udf_res["record_count"] == 1 and udf_res["execution_authorized"] is False, udf_res
        assert _af.classify("طابق الفواتير مع كشف البنك") == "reconcile"
        assert _af.classify("دقق التكرارات في ملف الموظفين") == "dedup"
        assert _af.classify("نظف ملف الإكسل من حقن الصيغ") == "sanitize"
        # v43.0.0 Pack #10 + unified bridge bank-code IBAN validation
        assert len(_p8.TRANSACTION_PACKS) >= 10 and "moci_beneficial_owner_pack" in _p8.TRANSACTION_PACKS
        assert _br._valid_civil_id("285010100138") is True and _br._valid_civil_id("123456789012") is False
        assert _br._valid_iban("KW81CBKU0000000000001234560101") is True and _br._valid_iban("KW00ZZZZ0000000000001234560101") is False
        # v44.0.0 export_ready_batch + audit-security
        import tempfile
        with tempfile.TemporaryDirectory() as _td:
            out_b = Path(_td) / "ready_batch.json"
            eb = _udf.export_ready_batch([{"civil_id": "285010100138", "full_name": "أحمد علي"}], out_b)
            assert eb["ok"] is True and out_b.is_file(), eb
            eb_dup = _udf.export_ready_batch([{"civil_id": "285010100138", "full_name": "أحمد علي"}], out_b)
            assert eb_dup["ok"] is False, eb_dup
        # v45.0.0 fill_table_to_zip + audit-security AST scan
        sec_res, sec_rc = _gw.dispatch("audit-security", type("A", (), {"compact": True})())
        assert sec_rc == 0 and sec_res.get("ok") is True and sec_res.get("tool_count") >= 47, sec_res
        of_res, of_rc = _gw.dispatch("official-forms", __import__('types').SimpleNamespace(authority=None, query=None))
        assert of_rc == 0 and of_res.get("ok") is True and of_res.get("authority_count", 0) >= 10 and of_res.get("execution_authorized") is False, of_res
        of_moi, of_moi_rc = _gw.dispatch("official-forms", __import__('types').SimpleNamespace(authority='moi', query='إقامة'))
        assert of_moi_rc == 0 and of_moi.get("ok") is True and of_moi.get("authority_count") == 1 and "jawazat" in of_moi["authorities"][0]["local_vault_template_keys"], of_moi
        of_loc, of_loc_rc = _gw.dispatch("official-forms", __import__('types').SimpleNamespace(authority=None, query=None, local_only=True))
        of_pt, of_pt_rc = _gw.dispatch("official-forms", __import__('types').SimpleNamespace(authority=None, query=None, portal='sahel', local_only=False))
        assert of_pt_rc == 0 and of_pt['ok'] is True and of_pt['authority_count'] >= 3 and of_pt['execution_authorized'] is False, of_pt
        of_ar, of_ar_rc = _gw.dispatch("official-forms", __import__('types').SimpleNamespace(authority=None, query='اقرار سكن', portal=None, local_only=False))
        assert of_ar_rc == 0 and any(a['code'] == 'paci' for a in of_ar['authorities']), of_ar
        rt_ar, rt_ar_rc = _gw.dispatch("route", __import__('types').SimpleNamespace(text='اريد تعبئه اقرار سكن بلديه'))
        assert rt_ar_rc == 0 and rt_ar['execution_authorized'] is False and any(p['pack'] == 'paci_address_declaration' for p in rt_ar.get('matching_packs', [])), rt_ar
        lp_res, lp_rc = _gw.dispatch("list-packs", __import__('types').SimpleNamespace(query='اقرار', authority='paci'))
        assert lp_rc == 0 and lp_res['ok'] is True and 'paci_address_declaration' in lp_res['packs'] and 'paci' in lp_res['packs']['paci_address_declaration']['authority_codes'], lp_res
        vb_pk, vb_pk_rc = _gw.dispatch("validate-bundle", __import__('types').SimpleNamespace(file=str(ROOT / 'templates' / 'portal_bundle_sample.json'), authority=None, pack='paci_address_declaration'))
        assert vb_pk_rc == 0 and vb_pk['status'] == 'PASS' and vb_pk['pack_checklist']['pack'] == 'paci_address_declaration' and vb_pk['execution_authorized'] is False, vb_pk
        fe_with, fe_rc1 = _gw.dispatch("fees", __import__('types').SimpleNamespace(service='article_18', expiry='2026-01-01', check_date='2026-02-05', years=1, no_civil_id=False))
        assert fe_rc1 == 0 and fe_with['valid'] is True and fe_with['total_kwd_str'] == '85.000' and fe_with['execution_authorized'] is False, fe_with
        fe_no, fe_rc2 = _gw.dispatch("fees", __import__('types').SimpleNamespace(service='article_18', expiry='2026-01-01', check_date='2026-02-05', years=1, no_civil_id=True))
        assert fe_rc2 == 0 and fe_no['valid'] is True and fe_no['include_civil_id'] is False and fe_no['total_kwd_str'] == '80.000', fe_no
        tp_res, tp_rc = _gw.dispatch("templates", __import__('types').SimpleNamespace(query=None, authority='paci', ext='pdf'))
        assert tp_rc == 0 and tp_res['ok'] is True and any(t['key'] == 'paci_iqrar_sakan' for t in tp_res['templates']) and tp_res['execution_authorized'] is False, tp_res
        assert of_loc_rc == 0 and of_loc.get("ok") is True and of_loc.get("authority_count", 0) >= 6 and of_loc.get("summary", {}).get("local_templates_mapped", 0) >= 20, of_loc
        rt_res, rt_rc = _gw.dispatch("route", __import__('types').SimpleNamespace(text="إقرار سكن المعلومات المدنية"))
        assert rt_rc == 0 and rt_res.get("ok") is True and rt_res.get("local_template_ready") is True and any(m["code"] == "paci" for m in rt_res.get("official_forms_matches", [])), rt_res
        cl_res, cl_rc = _gw.dispatch("check-links", __import__('types').SimpleNamespace(authority=None, offline=True, timeout=5.0))
        assert cl_rc == 0 and cl_res.get("ok") is True and cl_res.get("invalid_domain_count") == 0 and cl_res.get("checked_count", 0) >= 12 and cl_res.get("execution_authorized") is False, cl_res
        pb_auth = _pbv.validate_portal_bundle({"portal": "sahel", "civil_id": "285010100138", "attachments": [{"filename": "paci_iqrar_sakan.pdf", "size_mb": 0.2}]}, authority="paci")
        assert pb_auth.get("status") == "PASS" and pb_auth.get("authority_checklist", {}).get("authority_code") == "paci" and len(pb_auth["authority_checklist"]["required_attachments_ar"]) >= 2, pb_auth
        assert "missing_attachments_ar" in pb_auth["authority_checklist"] and "completeness_pct" in pb_auth["authority_checklist"], pb_auth
        pb_full = _pbv.validate_portal_bundle({"portal": "sahel", "civil_id": "285010100138", "attachments": [{"filename": "civil_id.pdf", "size_mb": 0.2}, {"filename": "lease_address.pdf", "size_mb": 0.2}]}, authority="paci")
        assert pb_full["authority_checklist"]["completeness_pct"] == 100.0 and not pb_full["authority_checklist"]["missing_attachments_ar"], pb_full
        assert "pifss_branches_102" in _p8.TRANSACTION_PACKS and "paci_address_declaration" in _p8.TRANSACTION_PACKS
        import fill_engine as _fe, tempfile as _tf
        p102_map = _p8.map_pifss_102_fields({"employer_name": "شركة الخليج للتجارة", "registration_no": "12345", "responsible_name": "أحمد العتيبي"})
        assert p102_map.get("01") == "شركة الخليج للتجارة" and p102_map.get("02") == "12345" and p102_map.get("29") == "أحمد العتيبي", p102_map
        with _tf.TemporaryDirectory() as _td:
            _out102 = str(Path(_td) / "pifss102_filled.pdf")
            _fres = _fe.fill_acroform_pdf(str(ROOT / "references" / "vault_templates" / "pifss_form_102_bayanat_furu.pdf"), _out102, p102_map)
            assert _fres.get("ok") is True and Path(_out102).is_file(), _fres
            _out_paci = str(Path(_td) / "paci_filled.pdf")
            _paci_ovs = _p8.build_paci_iqrar_sakan_overlays({"area": "حولي", "block": "4", "paci_building_no": "12345678", "person_1_name": "أحمد العتيبي", "person_1_civil_id": "285010100138"})
            _rpaci = _fe.fill_flat_pdf(str(ROOT / "references" / "vault_templates" / "paci_iqrar_sakan.pdf"), _out_paci, _paci_ovs)
            assert _rpaci.get("ok") is True and Path(_out_paci).is_file(), _rpaci
            _out_bal = str(Path(_td) / "baladia_filled.pdf")
            _bal_ovs = _p8.build_baladia_form_1_overlays({"applicant_name": "أحمد العتيبي", "civil_id": "285010100138", "email": "ahmed@example.com", "doc_date": "18/12/2026"})
            _rbal = _fe.fill_flat_pdf(str(ROOT / "references" / "vault_templates" / "baladia_form_1_ittila.pdf"), _out_bal, _bal_ovs)
            assert _rbal.get("ok") is True and Path(_out_bal).is_file(), _rbal
            for _tpl_k, _samp_rel in (("pifss_form_102_bayanat_furu", "templates/pifss_102_sample.json"), ("paci_iqrar_sakan", "templates/paci_sakan_sample.json"), ("baladia_form_1_ittila", "templates/baladia_form1_sample.json"), ("moj_grievance", "templates/moj_grievance_sample.json")):
                _gw_out = str(Path(_td) / f"gw_{_tpl_k}.pdf")
                _gw_res, _gw_rc = _gw.dispatch("fill-form", __import__('types').SimpleNamespace(template=_tpl_k, text=None, text_file=None, data=str(ROOT / _samp_rel), out=_gw_out, strict=False))
                assert _gw_rc == 0 and _gw_res.get("ok") is True and _gw_res.get("fields_filled", 0) > 0 and _gw_res.get("audit_summary", {}).get("filled_count", 0) > 0 and Path(_gw_out).is_file(), (_tpl_k, _gw_res)
            _ft_sample = "الاسم: أحمد محمد علي العتيبي، الرقم المدني 285010100138، الهاتف 99887766، البريد ahmed@example.com، المنطقة حولي قطعة 4 شارع ابن خلدون قسيمة 18 دور 3 شقة 12، الوظيفة مهندس مدني"
            for _ft_tpl in ("paci_iqrar_sakan", "baladia_form_1_ittila", "moj_grievance"):
                _ft_out = str(Path(_td) / f"ft_{_ft_tpl}.pdf")
                _ft_res, _ft_rc = _gw.dispatch("fill-form", __import__('types').SimpleNamespace(template=_ft_tpl, text=_ft_sample, text_file=None, data=None, out=_ft_out, strict=False))
                assert _ft_rc == 0 and _ft_res.get("ok") is True and Path(_ft_out).is_file(), (_ft_tpl, _ft_res)
            _ft102_out = str(Path(_td) / "ft_pifss102.pdf")
            _ft102_res, _ft102_rc = _gw.dispatch("fill-form", __import__('types').SimpleNamespace(template="pifss_form_102_bayanat_furu", text="صاحب العمل: شركة الخليج للتجارة، رقم التسجيل: 12345، اسم المسؤول: أحمد العتيبي، الصفة: المدير العام، الفرع: فرع حولي، رقم الترخيص: 44556", text_file=None, data=None, out=_ft102_out, strict=False))
            assert _ft102_rc == 0 and _ft102_res.get("ok") is True and Path(_ft102_out).is_file(), _ft102_res
            for _auto_idx, (_auto_txt, _expect_tpl) in enumerate((
                ("إقرار سكن الاسم: أحمد العتيبي الرقم المدني 285010100138 المنطقة حولي قطعة 4", "paci_iqrar_sakan.pdf"),
                ("استمارة 102 صاحب العمل: شركة الخليج، رقم التسجيل: 12345", "pifss_form_102_bayanat_furu.pdf"),
                ("طلب الاطلاع بلدية الاسم: أحمد العتيبي الرقم المدني 285010100138", "baladia_form_1_ittila.pdf"),
                ("تظلم وزارة العدل الاسم: أحمد العتيبي الرقم المدني 285010100138", "moj_grievance.pdf"),
            )):
                _auto_out = str(Path(_td) / f"auto_{_auto_idx}.pdf")
                _ares, _arc = _gw.dispatch("fill-form", __import__('types').SimpleNamespace(template=None, text=_auto_txt, text_file=None, data=None, out=_auto_out, strict=False))
                assert _arc == 0 and _ares.get("ok") is True and _expect_tpl in str(_ares.get("target_template", "")) and Path(_auto_out).is_file(), (_expect_tpl, _ares)
            for _pk_name, _pk_txt in (
                ("paci_address_declaration", "إقرار سكن الاسم: أحمد العتيبي الرقم المدني 285010100138 المنطقة حولي قطعة 4"),
                ("pifss_branches_102", "استمارة 102 صاحب العمل: شركة الخليج، رقم التسجيل: 12345، اسم المسؤول: أحمد العتيبي"),
                ("baladia_info_request_pack", "طلب الاطلاع بلدية الاسم: أحمد العتيبي الرقم المدني 285010100138"),
                ("moj_grievance_pack", "تظلم وزارة العدل الاسم: أحمد العتيبي الرقم المدني 285010100138"),
            ):
                _pk_out = str(Path(_td) / f"{_pk_name}.zip")
                _pk_res, _pk_rc = _gw.dispatch("run-pack", __import__('types').SimpleNamespace(pack=_pk_name, out=_pk_out, text=_pk_txt, text_file=None))
                assert _pk_rc == 0 and _pk_res.get("ok") is True and Path(_pk_out).is_file(), (_pk_name, _pk_res)
            tf_paci, tf_rc = _gw.dispatch("template-fields", __import__('types').SimpleNamespace(template="paci_iqrar_sakan"))
            tf_sk, tf_sk_rc = _gw.dispatch("template-fields", __import__('types').SimpleNamespace(template="paci_iqrar_sakan", skeleton=True))
            assert tf_sk_rc == 0 and tf_sk["ok"] is True and tf_sk["official_authority"]["code"] == "paci" and isinstance(tf_sk.get("payload_skeleton"), dict) and len(tf_sk["payload_skeleton"]) >= 5 and tf_sk["execution_authorized"] is False, tf_sk
            assert tf_rc == 0 and tf_paci.get("ok") is True and tf_paci.get("mode") == "pdf_flat_calibrated" and "paci_building_no" in tf_paci.get("semantic_fields", []) and "paci_address_declaration" in tf_paci.get("matching_packs", []), tf_paci
            tf_102, tf_102_rc = _gw.dispatch("template-fields", __import__('types').SimpleNamespace(template="pifss_form_102_bayanat_furu"))
            assert tf_102_rc == 0 and tf_102.get("ok") is True and tf_102.get("native_fields_count", 0) >= 39 and "employer_name" in tf_102.get("semantic_fields", []), tf_102
            for _pf_samp in ("templates/pifss_102_sample.json", "templates/paci_sakan_sample.json", "templates/baladia_form1_sample.json", "templates/moj_grievance_sample.json"):
                _pf_r, _pf_rc = _gw.dispatch("preflight", __import__('types').SimpleNamespace(file=str(ROOT / _pf_samp)))
                assert _pf_rc == 0 and _pf_r.get("ok") is True and _pf_r.get("ready_for_fill") is True and _pf_r.get("execution_authorized") is False, (_pf_samp, _pf_r)
        assert sec_res.get("ast_dangerous_calls") == [] and sec_res.get("production_write_sites_audited", 0) > 0, sec_res
        with tempfile.TemporaryDirectory() as _td47:
            out_z = Path(_td47) / "filled_batch.zip"
            fft = _udf.fill_table_to_zip([{"civil_id": "285010100138", "full_name": "أحمد علي"}], out_z, form_id="namoudhaj_jawazat", workers=1)
            assert fft["ok"] is True and out_z.is_file() and fft["batch_result"]["succeeded"] == 1, fft
            zv = fft.get("zip_verification") or {}
            assert zv.get("crc_ok") is True and zv.get("zip_entry_count", 0) >= 1 and len(zv.get("output_zip_sha256", "")) == 64, zv
            fft_dup = _udf.fill_table_to_zip([{"civil_id": "285010100138", "full_name": "أحمد علي"}], out_z, form_id="namoudhaj_jawazat", workers=1)
            assert fft_dup["ok"] is False, fft_dup
            pay_f = Path(_td47) / "payroll.json"
            frm_f = Path(_td47) / "forms.json"
            pay_f.write_text(json.dumps([{"civil_id": "285010100138", "full_name": "أحمد علي", "salary": "500.000"}], ensure_ascii=False), encoding="utf-8")
            frm_f.write_text(json.dumps([{"civil_id": "285010100138", "full_name": "أحمد علي", "salary": "500.000"}], ensure_ascii=False), encoding="utf-8")
            rp_res, rp_rc = _gw.dispatch("reconcile-payroll", type("A", (), {"payroll": str(pay_f), "forms": str(frm_f), "tolerance": 0.001, "compact": True})())
            assert rp_rc == 0 and rp_res.get("ok") is True and rp_res.get("execution_authorized") is False, rp_res
            ashal_out = Path(_td47) / "ashal_export.csv"
            ep_res, ep_rc = _gw.dispatch("export-portal-csv", type("A", (), {"file": str(pay_f), "portal": "ashal", "out": str(ashal_out), "compact": True})())
            assert ep_rc == 0 and ep_res.get("ok") is True and ashal_out.is_file() and ep_res.get("execution_authorized") is False, ep_res
            d_in = Path(_td47) / "draft_in.json"
            d_upd = Path(_td47) / "draft_upd.json"
            d_out = Path(_td47) / "tx_draft.json"
            d_in.write_text(json.dumps({"civil_id": "285010100138"}, ensure_ascii=False), encoding="utf-8")
            d_upd.write_text(json.dumps({"passport_no": "A1234567"}, ensure_ascii=False), encoding="utf-8")
            sd_res, sd_rc = _gw.dispatch("save-draft", type("A", (), {"out": str(d_out), "template": "jawazat", "data": str(d_in), "missing": "passport_no", "applicant": "أحمد", "notes": "", "compact": True})())
            assert sd_rc == 0 and sd_res.get("ok") is True and sd_res.get("ready_to_fill") is False, sd_res
            rd_res, rd_rc = _gw.dispatch("resume-draft", type("A", (), {"draft": str(d_out), "updates": str(d_upd), "compact": True})())
            assert rd_rc == 0 and rd_res.get("ok") is True and rd_res.get("ready_to_fill") is True, rd_res
            bm_out = Path(_td47) / "tx_manifest.json"
            bm_res, bm_rc = _gw.dispatch("build-manifest", type("A", (), {"files": [str(out_z)], "ref": "KW-57", "portal": "ashal", "out": str(bm_out), "compact": True})())
            assert bm_rc == 0 and bm_res.get("ok") is True and bm_out.is_file(), bm_res
            bd_res, bd_rc = _gw.dispatch("batch-diff", type("A", (), {"baseline": str(pay_f), "incoming": str(frm_f), "key_field": "civil_id", "compact": True})())
            assert bd_rc == 0 and bd_res.get("execution_authorized") is False, bd_res
        qa_res, qa_rc = _gw.dispatch("qa-file", type("A", (), {"file": str(ROOT / "references" / "namoudhaj_jawazat.pdf"), "compact": True})())
        assert qa_rc in (0, 2) and "ok" in qa_res and qa_res.get("execution_authorized") is False, qa_res
        ls_res, ls_rc = _gw.dispatch("list-schemas", type("A", (), {"compact": True})())
        assert ls_rc == 0 and ls_res.get("ok") is True and ls_res.get("schema_count") == 6, ls_res
        mrz_res, mrz_rc = _gw.dispatch("parse-mrz", type("A", (), {"line1": "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "line2": "L898902C36UTO7408122F1204159ZE184226B<<<<<10", "line3": None, "compact": True})())
        assert mrz_rc in (0, 2) and "fields" in mrz_res and mrz_res.get("execution_authorized") is False, mrz_res
        if_res, if_rc = _gw.dispatch("inspect-form", type("A", (), {"file": str(ROOT / "references" / "namoudhaj_jawazat.pdf"), "slim": True, "limit": 40, "compact": True})())
        assert if_rc == 0 and if_res.get("ok") is True and if_res.get("fmt") == "pdf" and if_res.get("execution_authorized") is False, if_res
        mp_res, mp_rc = _gw.dispatch("mask-pii", type("A", (), {"text": "المدني 285010100138", "compact": True})())
        assert mp_rc == 0 and "285010100138" not in mp_res.get("masked_text", ""), mp_res
        return "governance_v57_0_ok"

    check("governance_v57_0", test_governance_v57_0)

    def test_preflight_readiness_v39_4():
        if str(ROOT / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "scripts"))
        import payload_preflight as _pp
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = _pp.main(["--file", str(ROOT / "templates" / "fill_payload_sample.json"), "--summary-only", "--compact"])
        assert rc == 0, buf.getvalue()
        obj = json.loads(buf.getvalue().strip())
        assert obj["ready_for_fill"] is True and obj["completion_pct"] > 0 and obj["execution_authorized"] is False, obj
        b_res = _pp.audit_identifier_batch([{"civil_id": "123456789012", "iban": "KW00BAD"}])
        assert b_res["status"] == "FAIL" and b_res["invalid_count"] == 2 and b_res["execution_authorized"] is False, b_res
        return "preflight_readiness_and_id_batch_ok"

    check("preflight_readiness_v39_4", test_preflight_readiness_v39_4)

    def test_unified_residency_fee_parity():
        sys.path.insert(0, str(ROOT / "scripts"))
        import validate_kuwait as _vk
        r18 = _vk.calculate_kuwait_residency_fees("article_18", "2026-01-01", "2026-02-05", years=1)
        assert r18["valid"] and r18["include_civil_id"] is True and r18["total_kwd_str"] == "85.000", r18
        rv = _vk.calculate_kuwait_residency_fees("visit_visa", "2026-01-01", "2026-01-06")
        assert rv["valid"] and rv["daily_fine_kwd"] == "10.000" and rv["total_kwd_str"] == "53.000", rv
        rd = _vk.calculate_kuwait_residency_fees("driving_license", years=2)
        assert rd["valid"] and rd["include_civil_id"] is False and rd["total_kwd_str"] == "4.000", rd
        return "unified_residency_fee_parity_ok"

    check("unified_residency_fee_parity", test_unified_residency_fee_parity)


    passed = sum(1 for d in details if d["ok"])
    failed = len(details) - passed
    return {"skill": "kuwait-forms-master", "ok": failed == 0, "passed": passed, "failed": failed, "details": details}


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Self-test for kuwait-forms-master.")
    ap.add_argument("--fast", action="store_true", help="Run fast SHA256 + fee/Civil-ID smoke check.")
    ap.add_argument("--full", action="store_true", help="Run full regression suite (default).")
    ap.add_argument("--compact", action="store_true", help="Compact single-line JSON output.")
    args = ap.parse_args(argv)
    _dump = (lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))) if args.compact else (lambda o: json.dumps(o, ensure_ascii=False, indent=2))
    if args.fast:
        import hashlib
        sys.path.insert(0, str(ROOT / "scripts"))
        import validate_kuwait as _vk
        manifest = json.loads((ROOT / "SHA256.json").read_text(encoding="utf-8"))
        files_map = manifest.get("files", manifest)
        sha_ok = all(
            (ROOT / rel).is_file() and hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == h
            for rel, h in files_map.items()
            if rel != "SHA256.json" and isinstance(h, str)
        )
        import gateway as _gw, unified_data_forms as _udf
        r = _vk.calculate_kuwait_residency_fees("article_18", "2026-01-01", "2026-02-05", years=1)
        paci_ok = _vk.validate_paci("2850101-00138")["valid"] is True
        gw_ok = len(_gw.TOOLS) >= 47 and _gw.VERSION == "66.6.0"
        udf_ok = _udf.prepare_table_for_kuwait_forms([{"civil_id": "285010100138", "full_name": "أحمد علي"}])["decision"] in ("PASS", "REVIEW")
        ok = sha_ok and r["valid"] and r["total_kwd_str"] == "85.000" and paci_ok and gw_ok and udf_ok
        print(_dump({"skill": "kuwait-forms-master", "version": "66.6.0", "mode": "fast", "ok": ok, "sha256_ok": sha_ok, "gateway_tools": len(_gw.TOOLS), "passed": 5 if ok else 0, "failed": 0 if ok else 1}))
        return 0 if ok else 1
    result = run_tests()
    print(_dump(result))
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
