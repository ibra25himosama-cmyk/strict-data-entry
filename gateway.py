#!/usr/bin/env python3
"""
kuwait-forms-master v66.6.0 — Unified Fast Read/Validation/Data-Entry/Fill/QA Gateway.
Integrates kuwait-forms-master + data-entry-master into a single explicit TOOLS
registry (44 tools) with lazy-loaded CLI entry points so validation, routing,
fees, tafqeet, preflight, post-fill QA, bundle checks, template/pack resolution,
tabular audit gates, formula-safe sanitization, column mapping, deduplication,
invoice reconciliation, expiry audit, OCR-to-forms bridge, unified table-to-forms
preparation, end-to-end table/pack ZIP filling, AST security audit, and health
diagnostics run cleanly from one entrypoint.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent
SCRIPTS = ROOT / "scripts"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

VERSION = "66.6.0"


def _norm_ar(text: Any) -> str:
    s = str(text or "").lower()
    for ch in "\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655\u0670\u0640":
        s = s.replace(ch, "")
    return s.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"}))

TOOLS: Dict[str, Dict[str, Any]] = {
    "route": {"mode": "read_only", "desc": "Classify Arabic/English form & data-entry intent via arabic_forms_v23 (REVIEW only)."},
    "validate-id": {"mode": "read_only", "desc": "Validate Kuwait PACI 12-digit Civil ID with Mod-11 & DOB."},
    "validate-iban": {"mode": "read_only", "desc": "Validate Kuwait 30-char IBAN (ISO 13616 Mod-97) & bank code."},
    "fees": {"mode": "read_only", "desc": "Calculate Kuwait residency/visit/driving fees & daily fines (Law 114/2024)."},
    "tafqeet": {"mode": "read_only", "desc": "Convert KWD amount (with fils) into formal Arabic & English words."},
    "preflight": {"mode": "read_only", "desc": "Audit a fill payload JSON for readiness & missing fields without writing."},
    "qa-file": {"mode": "read_only", "desc": "Run deterministic post-fill QA on a filled PDF, DOCX, or XBRL file."},
    "inspect-xbrl": {"mode": "read_only", "desc": "Inspect a Qayd XBRL .xlsm template (sheets, VBA & signature layout)."},
    "patch-xbrl": {"mode": "safe_write", "desc": "Patch a Qayd XBRL .xlsm template from a spec JSON into a NEW atomic .xlsm file."},
    "diff-xbrl": {"mode": "read_only", "desc": "Diff two Qayd XBRL .xlsm workbooks (cell changes without openpyxl)."},
    "inspect-form": {"mode": "read_only", "desc": "Inspect a PDF (AcroForm/Flat) or DOCX template (fields, paragraphs, tables) with optional --slim."},
    "validate-bundle": {"mode": "read_only", "desc": "Validate a Kuwait government portal attachment bundle JSON."},
    "bundle-portal": {"mode": "safe_write", "desc": "Bundle filled PDF + Civil ID front/back + attachments into a <max_mb portal PDF (atomic, no overwrite)."},
    "export-portal-csv": {"mode": "safe_write", "desc": "Export validated employee records into an Ashal (PAM) or PIFSS portal-ready CSV/XLSX (atomic)."},
    "reconcile-payroll": {"mode": "read_only", "desc": "Cross-check payroll CSV/XLSX/JSON against form records by Civil ID & 3-decimal KWD salary."},
    "templates": {"mode": "read_only", "desc": "List or resolve bundled local templates via template_vault (O(1))."},
    "template-fields": {"mode": "read_only", "desc": "Return supported semantic/AcroForm fields, sample payload, and matching packs for a bundled template key."},
    "official-forms": {"mode": "read_only", "desc": "Search or list official Kuwaiti government forms directory (.gov.kw URLs, portals, and local vault mapping)."},
    "check-links": {"mode": "read_only", "desc": "Verify official .gov.kw URLs in official_kuwait_forms_catalog.json (supports --offline, --authority, --timeout)."},
    "list-packs": {"mode": "read_only", "desc": "List all 10 Kuwaiti multi-form transaction packs and their bundled forms."},
    "run-pack": {"mode": "safe_write", "desc": "Execute a multi-form transaction pack into a NEW atomic ZIP archive (refuses overwrites/symlinks)."},
    "audit-gate": {"mode": "read_only", "desc": "Run unified CSV/JSON/XLSX pre-commit data-entry audit gate (PASS/REVIEW/BLOCK)."},
    "sanitize": {"mode": "read_only", "desc": "Sanitize tabular records (BiDi, digits, formula injection) with optional safe export."},
    "map-columns": {"mode": "read_only", "desc": "Map Arabic/English tabular headers onto a standard JSON schema."},
    "dedup": {"mode": "read_only", "desc": "Detect exact/orthography duplicates and entity conflicts without blind merges."},
    "reconcile-invoices": {"mode": "read_only", "desc": "Reconcile vendor invoices against bank transactions (3-decimal KWD)."},
    "audit-expiries": {"mode": "read_only", "desc": "Audit passport/residency/civil-ID/license expiry windows across tables."},
    "ocr-to-forms": {"mode": "read_only", "desc": "Convert OCR intake JSON into validated Kuwait forms fill-payload/v1."},
    "check-schema": {"mode": "read_only", "desc": "Validate JSON schema contract and optional dataset header compatibility."},
    "list-schemas": {"mode": "read_only", "desc": "List all bundled standard JSON schemas and their required fields."},
    "prepare-table": {"mode": "read_only", "desc": "End-to-end CSV/JSON/XLSX -> map -> audit_gate -> sanitize -> Kuwait forms batch preflight."},
    "export-ready-batch": {"mode": "safe_write", "desc": "Audit, sanitize, and atomically publish a NEW batch-fill-payload/v1 JSON (refuses BLOCK/overwrites)."},
    "fill-from-table": {"mode": "safe_write", "desc": "End-to-end CSV/JSON/XLSX -> audit_gate -> sanitize -> template fill -> NEW atomic ZIP archive + SHA-256."},
    "parse-text": {"mode": "read_only", "desc": "Parse free Arabic/English text into a deterministic Kuwait form fill payload (dry-run)."},
    "fill-form": {"mode": "safe_write", "desc": "Run 5-stage strict fill pipeline from text/JSON into a NEW PDF or DOCX (refuses overwrites/symlinks)."},
    "transfer-form": {"mode": "safe_write", "desc": "Transfer verified fields from an existing filled PDF/DOCX into a NEW target template."},
    "save-draft": {"mode": "safe_write", "desc": "Save an incomplete transaction draft JSON with SHA-256 fingerprint & masked PII summary."},
    "resume-draft": {"mode": "safe_write", "desc": "Verify & resume a saved transaction draft JSON, merging new field updates atomically."},
    "build-manifest": {"mode": "safe_write", "desc": "Build a SHA-256 transaction manifest JSON for completed form files & attachments."},
    "mask-pii": {"mode": "read_only", "desc": "Mask Kuwait Civil IDs, IBANs, phones, and passports in text before sharing."},
    "scan-quality": {"mode": "read_only", "desc": "Check scanned ID/passport/document image resolution, sharpness, and aspect ratio."},
    "parse-mrz": {"mode": "read_only", "desc": "Parse & verify ICAO 9303 TD3 (passport 2x44) or TD1 (ID 3x30) MRZ lines."},
    "batch-diff": {"mode": "read_only", "desc": "Compare baseline vs. incoming CSV/JSON/XLSX batches for deletions & critical changes."},
    "audit-security": {"mode": "read_only", "desc": "Deterministic audit of SHA-256, UTF-8 cleanliness, version parity, AST dangerous-call & write-site inventory."},
    "doctor": {"mode": "read_only", "desc": "Run full SHA-256, dependency, and bundled template health check."},
    "self-test": {"mode": "read_only", "desc": "Run root self_test.py (--fast or --full)."},
    "list-tools": {"mode": "read_only", "desc": "Return the gateway TOOLS registry metadata."},
}


def _emit(obj: Any, compact: bool) -> None:
    if compact:
        print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def _scan_ast_dangerous_calls(root: Path) -> List[Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root).as_posix()
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as exc:
            hits.append({"file": rel, "line": exc.lineno or 0, "issue": f"SyntaxError: {exc.msg}"})
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if name in {"eval", "exec"}:
                    hits.append({"file": rel, "line": node.lineno, "issue": f"forbidden_builtin:{name}"})
                elif isinstance(fn, ast.Attribute) and fn.attr == "system" and isinstance(fn.value, ast.Name) and fn.value.id == "os":
                    hits.append({"file": rel, "line": node.lineno, "issue": "forbidden_os_system"})
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        hits.append({"file": rel, "line": node.lineno, "issue": "subprocess_shell_true"})
    return hits


def _scan_production_write_sites(root: Path) -> int:
    skip = {"self_test.py", "scripts/self_test.py", "test_smartforms_suite.py", "scripts/safe_publish.py"}
    count = 0
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root).as_posix()
        if rel in skip:
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Attribute) and fn.attr in {"write_text", "write_bytes"}:
                    count += 1
                elif isinstance(fn, ast.Name) and fn.id == "open":
                    for arg in node.args[1:2]:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and any(m in arg.value for m in ("w", "a", "x", "+")):
                            count += 1
    return count


def dispatch(cmd: str, args: argparse.Namespace) -> tuple[Dict[str, Any], int]:
    if cmd == "list-tools":
        return {"ok": True, "skill": "kuwait-forms-master", "version": VERSION, "tool_count": len(TOOLS), "execution_authorized": False, "tools": TOOLS}, 0

    if cmd == "route":
        import arabic_forms_v23 as af
        import pipeline_v8 as p8
        res = af.advisory(args.text)
        res["ok"] = True
        res["execution_authorized"] = False
        cat_path = ROOT / "references" / "official_kuwait_forms_catalog.json"
        if cat_path.is_file():
            cat = json.loads(cat_path.read_text(encoding="utf-8"))
            tokens = [t for t in _norm_ar(args.text).replace("/", " ").replace("،", " ").replace(",", " ").split() if len(t) >= 3]
            matches = []
            matched_keys: set[str] = set()
            for a in cat.get("authorities", []):
                blob = _norm_ar(" ".join([
                    a.get("code", ""), a.get("name_ar", ""), a.get("name_en", ""),
                    " ".join(a.get("official_forms", [])),
                    " ".join(a.get("local_vault_template_keys", [])),
                ]))
                if any(tok in blob for tok in tokens):
                    keys = a.get("local_vault_template_keys", [])
                    matched_keys.update(keys)
                    matches.append({
                        "code": a.get("code"),
                        "name_ar": a.get("name_ar"),
                        "recommended_portal": a.get("recommended_portal"),
                        "digital_portals": a.get("digital_portals", []),
                        "official_urls": a.get("official_urls", []),
                        "required_attachments_ar": a.get("required_attachments_ar", []),
                        "local_vault_template_keys": keys,
                        "local_template_ready": bool(keys),
                    })
            res["official_forms_matches"] = matches
            res["local_template_ready"] = any(m["local_template_ready"] for m in matches)
            res["matching_packs"] = [
                {"pack": pk, "label_ar": pv.get("label_ar", ""), "templates": pv.get("templates", [])}
                for pk, pv in p8.TRANSACTION_PACKS.items()
                if any(tk in matched_keys for tk in (pv.get("templates") or []))
            ]
        return res, 0

    if cmd == "validate-id":
        import kuwait_identifiers as ki
        res = ki.validate_paci(args.civil_id)
        res["execution_authorized"] = False
        return res, 0 if res.get("valid") else 2

    if cmd == "validate-iban":
        import kuwait_identifiers as ki
        res = ki.validate_kuwait_iban(args.iban)
        res["execution_authorized"] = False
        return res, 0 if res.get("valid") else 2

    if cmd == "fees":
        import kuwait_fees as kf
        res = kf.calculate_kuwait_residency_fees(
            args.service,
            expiry_date_str=args.expiry,
            renewal_date_str=args.check_date,
            years=args.years,
            include_civil_id=not bool(getattr(args, "no_civil_id", False)),
        )
        res["execution_authorized"] = False
        return res, 0 if res.get("valid") else 2

    if cmd == "tafqeet":
        import kuwait_tafqeet as kt
        res = kt.tafqeet_kwd(args.amount)
        res["execution_authorized"] = False
        return res, 0 if res.get("valid") else 2

    if cmd == "preflight":
        import portable_guard as pg
        import payload_preflight as pp
        raw = json.loads(pg.reject_symlink_path(args.file).read_text(encoding="utf-8"))
        res = pp.preflight_payload(raw)
        return res, 0 if res.get("ok") else 2

    if cmd == "qa-file":
        import portable_guard as pg
        import post_fill_qa as pfq
        target = pg.reject_symlink_path(args.file)
        res = pfq.verify_filled_form(str(target))
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "inspect-xbrl":
        import qayd_xbrl_patcher as qxp
        res = qxp.inspect_template(args.file)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "patch-xbrl":
        import portable_guard as pg
        import qayd_xbrl_patcher as qxp
        pg.reject_symlink_path(args.template)
        out_p = pg.reject_symlink_path(args.out)
        if out_p.exists() or out_p.is_symlink():
            return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {args.out}", "execution_authorized": False}, 2
        spec_obj = json.loads(pg.reject_symlink_path(args.spec).read_text(encoding="utf-8"))
        out_p.parent.mkdir(parents=True, exist_ok=True)
        res = qxp.patch_qayd_xlsm(args.template, str(out_p), spec_obj)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "diff-xbrl":
        import portable_guard as pg
        import qayd_xbrl_patcher as qxp
        pg.reject_symlink_path(args.old_xlsm)
        pg.reject_symlink_path(args.new_xlsm)
        res = qxp.diff_qayd_xlsm(args.old_xlsm, args.new_xlsm)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "inspect-form":
        import portable_guard as pg
        import fill_engine as fe
        pg.reject_symlink_path(args.file)
        res = fe.inspect_form(args.file)
        if args.slim:
            res = fe.slim_inspect_result(res, limit=args.limit)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "validate-bundle":
        import portable_guard as pg
        import portal_bundle_validator as pbv
        raw = json.loads(pg.reject_symlink_path(args.file).read_text(encoding="utf-8"))
        res = pbv.validate_portal_bundle(raw, authority=getattr(args, "authority", None), pack=getattr(args, "pack", None))
        return res, 0 if res.get("status") == "PASS" else 2

    if cmd == "bundle-portal":
        import portable_guard as pg
        import fill_engine as fe
        pg.reject_symlink_path(args.form_pdf)
        pg.reject_symlink_path(args.out)
        if args.civil_id_front:
            pg.reject_symlink_path(args.civil_id_front)
        if args.civil_id_back:
            pg.reject_symlink_path(args.civil_id_back)
        for att in (args.attachment or []):
            pg.reject_symlink_path(att)
        res = fe.bundle_portal_submission(
            args.form_pdf,
            args.out,
            attachments=args.attachment or None,
            civil_id_front=args.civil_id_front,
            civil_id_back=args.civil_id_back,
            max_mb=args.max_mb,
            portal=args.portal,
            grayscale=args.grayscale,
        )
        return res, 0 if res.get("ok") else 2

    if cmd == "reconcile-payroll":
        import portable_guard as pg
        import batch_runner as br
        pg.reject_symlink_path(args.payroll)
        pg.reject_symlink_path(args.forms)
        res = br.reconcile_payroll_batch(args.payroll, args.forms, salary_tolerance_kwd=args.tolerance)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "export-portal-csv":
        import portable_guard as pg
        import batch_runner as br
        pg.reject_symlink_path(args.file)
        out_p = pg.reject_symlink_path(args.out)
        if out_p.exists() or out_p.is_symlink():
            return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {args.out}", "execution_authorized": False}, 2
        out_p.parent.mkdir(parents=True, exist_ok=True)
        res = br.export_pifss_batch(args.file, str(out_p)) if args.portal == "pifss" else br.export_ashal_batch(args.file, str(out_p))
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "official-forms":
        cat_path = ROOT / "references" / "official_kuwait_forms_catalog.json"
        cat = json.loads(cat_path.read_text(encoding="utf-8"))
        authorities = cat.get("authorities", [])
        auth_filter = _norm_ar(getattr(args, "authority", None)).strip()
        q_filter = _norm_ar(getattr(args, "query", None)).strip()
        if auth_filter:
            authorities = [
                a for a in authorities
                if auth_filter in _norm_ar(a.get("code", ""))
                or auth_filter in _norm_ar(a.get("name_ar", ""))
                or auth_filter in _norm_ar(a.get("name_en", ""))
            ]
        if q_filter:
            matched = []
            for a in authorities:
                blob = _norm_ar(" ".join([
                    a.get("code", ""),
                    a.get("name_ar", ""),
                    a.get("name_en", ""),
                    " ".join(a.get("digital_portals", [])),
                    " ".join(a.get("official_forms", [])),
                    " ".join(a.get("local_vault_template_keys", [])),
                ]))
                if q_filter in blob:
                    matched.append(a)
            authorities = matched
        portal_filter = (getattr(args, "portal", None) or "").strip().lower()
        if portal_filter:
            authorities = [
                a for a in authorities
                if portal_filter in str(a.get("recommended_portal") or "").lower()
                or any(portal_filter in str(p).lower() for p in (a.get("digital_portals") or []))
            ]
        if bool(getattr(args, "local_only", False)):
            authorities = [a for a in authorities if a.get("local_vault_template_keys")]
        total_urls = len({u for a in authorities for u in a.get("official_urls", [])})
        total_local_keys = sum(len(a.get("local_vault_template_keys", [])) for a in authorities)
        with_local = sum(1 for a in authorities if a.get("local_vault_template_keys"))
        return {
            "ok": True,
            "schema": cat.get("schema"),
            "updated_at": cat.get("updated_at"),
            "central_portals": cat.get("central_portals", {}),
            "authority_count": len(authorities),
            "summary": {
                "authorities_matched": len(authorities),
                "authorities_with_local_templates": with_local,
                "local_templates_mapped": total_local_keys,
                "unique_official_urls": total_urls,
            },
            "authorities": authorities,
            "execution_authorized": False,
        }, 0

    if cmd == "check-links":
        import urllib.parse
        import urllib.request
        import urllib.error
        import ssl
        cat_path = ROOT / "references" / "official_kuwait_forms_catalog.json"
        cat = json.loads(cat_path.read_text(encoding="utf-8"))
        auth_filter = (getattr(args, "authority", None) or "").strip().lower()
        offline = bool(getattr(args, "offline", False))
        timeout = float(getattr(args, "timeout", 8.0) or 8.0)
        urls_seen: set[str] = set()
        candidates: List[Dict[str, str]] = []
        cp = cat.get("central_portals", {})
        if not auth_filter:
            for k in ("kgo_forms_ar", "kgo_forms_en"):
                u = cp.get(k)
                if u and u not in urls_seen:
                    urls_seen.add(u)
                    candidates.append({"authority": "kgo_central", "url": u})
        for a in cat.get("authorities", []):
            if auth_filter and not (
                auth_filter in a.get("code", "").lower()
                or auth_filter in a.get("name_ar", "").lower()
                or auth_filter in a.get("name_en", "").lower()
            ):
                continue
            for u in a.get("official_urls", []):
                if u not in urls_seen:
                    urls_seen.add(u)
                    candidates.append({"authority": a.get("code", ""), "url": u})
        ua = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
        ctx = ssl.create_default_context()
        results = []
        invalid_domain = 0
        broken = 0
        for item in candidates:
            u = item["url"]
            parsed = urllib.parse.urlparse(u)
            host = (parsed.hostname or "").lower()
            domain_ok = (parsed.scheme == "https") and (host == "gov.kw" or host.endswith(".gov.kw"))
            if not domain_ok:
                invalid_domain += 1
                results.append({"authority": item["authority"], "url": u, "status": "invalid_domain", "http_code": None})
                continue
            if offline:
                results.append({"authority": item["authority"], "url": u, "status": "valid_gov_kw_url_offline", "http_code": None})
                continue
            try:
                req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": ua})
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                    code = resp.status
                st = "ok" if 200 <= code < 400 else "broken"
                if st == "broken":
                    broken += 1
                results.append({"authority": item["authority"], "url": u, "status": st, "http_code": code})
            except urllib.error.HTTPError as he:
                if he.code == 405:
                    try:
                        req2 = urllib.request.Request(u, method="GET", headers={"User-Agent": ua})
                        with urllib.request.urlopen(req2, timeout=timeout, context=ctx) as resp2:
                            code2 = resp2.status
                        results.append({"authority": item["authority"], "url": u, "status": "ok" if 200 <= code2 < 400 else "broken", "http_code": code2})
                    except Exception as exc2:
                        broken += 1
                        results.append({"authority": item["authority"], "url": u, "status": "broken", "http_code": getattr(exc2, "code", None)})
                elif he.code in (401, 403):
                    results.append({"authority": item["authority"], "url": u, "status": "waf_protected_live", "http_code": he.code})
                else:
                    broken += 1
                    results.append({"authority": item["authority"], "url": u, "status": "broken", "http_code": he.code})
            except Exception as exc:
                broken += 1
                results.append({"authority": item["authority"], "url": u, "status": "unreachable", "http_code": None, "error": str(exc)[:120]})
        ok_all = (invalid_domain == 0) and (broken == 0)
        return {
            "ok": ok_all,
            "mode": "offline" if offline else "live",
            "checked_count": len(results),
            "invalid_domain_count": invalid_domain,
            "broken_count": broken,
            "results": results,
            "execution_authorized": False,
        }, 0 if ok_all else 2

    if cmd == "template-fields":
        import template_vault as tv
        import fill_engine as fe
        import pipeline_v8 as p8
        tv_res = tv.resolve_template(args.template)
        if not tv_res.get("matched") or not tv_res.get("local_path"):
            return {"ok": False, "error": f"template_not_found:{args.template}", "execution_authorized": False}, 2
        local_p = Path(tv_res["local_path"])
        key = str(tv_res.get("key") or local_p.stem)
        ins = fe.inspect_form(str(local_p))
        calibrated_specs = {
            "pifss_form_102_bayanat_furu": {
                "mode": "pdf_acroform_semantic",
                "semantic_fields": sorted(p8.PIFSS_102_SEMANTIC_MAP.keys()),
                "sample_payload": "templates/pifss_102_sample.json",
                "supports_free_text_auto_detect": True,
            },
            "paci_iqrar_sakan": {
                "mode": "pdf_flat_calibrated",
                "semantic_fields": ["area", "block", "street", "building", "floor", "unit_no", "unit_type", "paci_building_no", "paci_unit_no", "person_1_name..person_8_name", "person_1_civil_id..person_8_civil_id", "person_1_phone..person_8_phone", "concerned_name", "concerned_civil_id", "concerned_phone", "declarant_name", "declarant_civil_id", "declarant_phone", "owner_name", "owner_civil_id", "owner_phone", "doc_date"],
                "sample_payload": "templates/paci_sakan_sample.json",
                "supports_free_text_auto_detect": True,
            },
            "baladia_form_1_ittila": {
                "mode": "pdf_flat_calibrated",
                "semantic_fields": ["applicant_name", "civil_id", "job_title", "phone", "email", "info_1..info_5", "doc_1..doc_5", "reason", "relation", "doc_date"],
                "sample_payload": "templates/baladia_form1_sample.json",
                "supports_free_text_auto_detect": True,
            },
            "moj_grievance": {
                "mode": "pdf_flat_calibrated",
                "semantic_fields": ["request_no", "grievance_date", "decision_date", "authority_name", "applicant_name", "civil_id", "phone", "email", "subject", "reasons", "supporting_docs", "signer_name", "receipt_authority", "receipt_subject", "receipt_date"],
                "sample_payload": "templates/moj_grievance_sample.json",
                "supports_free_text_auto_detect": True,
            },
        }
        cal = calibrated_specs.get(key)
        raw_fields = [f.get("name") for f in (ins.get("fields") or []) if isinstance(f, dict) and f.get("name")]
        packs = [pk for pk, pv in p8.TRANSACTION_PACKS.items() if key in (pv.get("templates") or [])]
        official_authority = None
        cat_path = ROOT / "references" / "official_kuwait_forms_catalog.json"
        if cat_path.is_file():
            try:
                cat = json.loads(cat_path.read_text(encoding="utf-8"))
                for a in cat.get("authorities", []):
                    if key in (a.get("local_vault_template_keys") or []):
                        official_authority = {
                            "code": a.get("code"),
                            "name_ar": a.get("name_ar"),
                            "recommended_portal": a.get("recommended_portal"),
                            "official_urls": a.get("official_urls", []),
                            "required_attachments_ar": a.get("required_attachments_ar", []),
                        }
                        break
            except Exception:
                official_authority = None
        sem_fields = cal["semantic_fields"] if cal else raw_fields[:40]
        sample_rel = cal["sample_payload"] if cal else None
        out_tf: Dict[str, Any] = {
            "ok": True,
            "template_key": key,
            "title": tv_res.get("title", local_p.name),
            "format": ins.get("format", local_p.suffix.lstrip(".")),
            "mode": cal["mode"] if cal else ("pdf_flat" if ins.get("is_flat_pdf") else f"{ins.get('format', 'file')}_native"),
            "semantic_fields": sem_fields,
            "native_fields_count": len(raw_fields),
            "sample_payload": sample_rel,
            "supports_free_text_auto_detect": bool(cal["supports_free_text_auto_detect"]) if cal else False,
            "matching_packs": packs,
            "official_authority": official_authority,
            "execution_authorized": False,
        }
        if bool(getattr(args, "skeleton", False)):
            def _blankify(val: Any) -> Any:
                if isinstance(val, dict):
                    return {k: _blankify(v) for k, v in val.items()}
                if isinstance(val, list):
                    return [_blankify(val[0])] if val else []
                return ""
            skel: Dict[str, Any] = {}
            if sample_rel and (ROOT / sample_rel).is_file():
                try:
                    raw_sample = json.loads((ROOT / sample_rel).read_text(encoding="utf-8"))
                    if isinstance(raw_sample, dict):
                        skel = _blankify(raw_sample)
                except Exception:
                    skel = {}
            if not skel:
                skel = {f: "" for f in sem_fields if ".." not in str(f)}
            out_tf["payload_skeleton"] = skel
        return out_tf, 0

    if cmd == "templates":
        import template_vault as tv
        auth_f = _norm_ar(getattr(args, "authority", None)).strip()
        ext_f = str(getattr(args, "ext", None) or "").strip().lower().lstrip(".")
        if args.query and not auth_f and not ext_f:
            res = tv.resolve_template(args.query)
        else:
            res = tv.list_templates()
            tpl_to_auth: Dict[str, List[str]] = {}
            cat_path = ROOT / "references" / "official_kuwait_forms_catalog.json"
            if cat_path.is_file():
                try:
                    cat = json.loads(cat_path.read_text(encoding="utf-8"))
                    for a in cat.get("authorities", []):
                        ac = str(a.get("code") or "")
                        for tk in (a.get("local_vault_template_keys") or []):
                            tpl_to_auth.setdefault(tk, []).append(ac)
                except Exception:
                    tpl_to_auth = {}
            items = list(tv.load_vault_index().get("templates") or [])
            enriched = []
            q_f = _norm_ar(args.query).strip() if args.query else ""
            for item in items:
                acodes = sorted(set(tpl_to_auth.get(str(item.get("key") or ""), [])))
                it = {
                    "key": item.get("key"),
                    "title": item.get("title"),
                    "ext": item.get("ext"),
                    "local_bundled": bool(item.get("local_bundled_path")),
                    "authority_codes": acodes,
                }
                if auth_f and not any(auth_f in _norm_ar(ac) for ac in acodes):
                    continue
                if ext_f and str(it.get("ext") or "").lower().lstrip(".") != ext_f:
                    continue
                if q_f:
                    blob = _norm_ar(" ".join([str(it.get("key") or ""), str(it.get("title") or ""), " ".join(acodes)]))
                    if q_f not in blob:
                        continue
                enriched.append(it)
            res["templates"] = enriched
            res["count"] = len(enriched)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "list-packs":
        import pipeline_v8 as p8
        tpl_to_auth: Dict[str, List[str]] = {}
        cat_path = ROOT / "references" / "official_kuwait_forms_catalog.json"
        if cat_path.is_file():
            try:
                cat = json.loads(cat_path.read_text(encoding="utf-8"))
                for a in cat.get("authorities", []):
                    ac = str(a.get("code") or "")
                    for tk in (a.get("local_vault_template_keys") or []):
                        tpl_to_auth.setdefault(tk, []).append(ac)
            except Exception:
                tpl_to_auth = {}
        q_f = _norm_ar(getattr(args, "query", None)).strip()
        a_f = _norm_ar(getattr(args, "authority", None)).strip()
        packs: Dict[str, Any] = {}
        for k, v in p8.TRANSACTION_PACKS.items():
            tpls = list(v.get("templates") or [])
            acodes = sorted({ac for tk in tpls for ac in tpl_to_auth.get(tk, [])})
            if a_f and not any(a_f in _norm_ar(ac) for ac in acodes) and a_f not in _norm_ar(k) and a_f not in _norm_ar(v.get("label_ar", "")):
                continue
            if q_f:
                blob = _norm_ar(" ".join([k, str(v.get("label_ar", "")), " ".join(tpls), " ".join(acodes)]))
                if q_f not in blob:
                    continue
            packs[k] = {
                "label_ar": v.get("label_ar", ""),
                "templates": tpls,
                "authority_codes": acodes,
                "required_attachments_ar": v.get("required_attachments_ar", []),
            }
        return {"ok": True, "pack_count": len(packs), "packs": packs, "execution_authorized": False}, 0

    if cmd == "run-pack":
        import portable_guard as pg
        import pipeline_v8 as p8
        out_p = pg.reject_symlink_path(args.out)
        if out_p.exists() or out_p.is_symlink():
            return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {args.out}", "execution_authorized": False}, 2
        payload_path = getattr(args, "payload_json", None)
        data_json_str = ""
        raw_text = ""
        if payload_path:
            data_json_str = str(pg.reject_symlink_path(payload_path))
        if args.text_file:
            raw_text = pg.reject_symlink_path(args.text_file).read_text(encoding="utf-8")
        elif args.text:
            raw_text = args.text
        if not raw_text and not data_json_str:
            return {"ok": False, "error": "يجب تمرير --text أو --text-file أو --payload-json.", "execution_authorized": False}, 2
        out_p.parent.mkdir(parents=True, exist_ok=True)
        res = p8.run_transaction_pack(args.pack, raw_text, str(out_p), data_json=data_json_str)
        return res, 0 if res.get("ok") else 2

    if cmd == "audit-gate":
        import audit_gate as ag
        res = ag.run_audit_gate(
            args.file,
            key_field=args.key_field,
            name_field=args.name_field,
            schema=args.schema,
            as_of=args.as_of,
            baseline=args.baseline,
            sheet=args.sheet,
        )
        return res, 0

    if cmd == "sanitize":
        import sanitize_export as se
        if args.out:
            res = se.export_clean_table(args.file, args.out, sheet=args.sheet)
        else:
            rows = se.load_tabular_records(args.file, sheet=args.sheet)
            full = se.sanitize_records(rows)
            res = {k: v for k, v in full.items() if k != "records"}
            res["dry_run"] = True
        return res, 0

    if cmd == "map-columns":
        import portable_guard as pg
        import sanitize_export as se
        import column_mapper as cm
        rows = se.load_tabular_records(args.file, sheet=args.sheet)
        schema_obj = json.loads(pg.reject_symlink_path(args.schema).read_text(encoding="utf-8"))
        headers: List[str] = []
        seen = set()
        for r in rows:
            for k in r.keys():
                if k not in seen:
                    seen.add(k)
                    headers.append(str(k))
        res = cm.suggest_column_mapping(headers, schema_obj)
        return res, 0 if res.get("ok") else 2

    if cmd == "dedup":
        import sanitize_export as se
        import duplicate_reconcile as dr
        import entity_dedup_audit as eda
        rows = se.load_tabular_records(args.file, sheet=args.sheet)
        res = {
            "ok": True,
            "duplicates": dr.detect_duplicates({"key_field": args.key_field, "name_field": args.name_field, "records": rows}),
            "entities": eda.resolve_entities(rows),
            "review_required": True,
            "execution_authorized": False,
        }
        return res, 0

    if cmd == "reconcile-invoices":
        import portable_guard as pg
        import reconcile_invoices as ri
        payload = json.loads(pg.reject_symlink_path(args.file).read_text(encoding="utf-8"))
        res = ri.reconcile_invoices_with_bank(
            payload.get("invoices") or [],
            payload.get("bank_transactions") or [],
            currency=args.currency,
        )
        return res, 0

    if cmd == "audit-expiries":
        import expiry_audit as ea
        res = ea.audit_expiries(args.file, as_of=args.as_of, sheet=args.sheet)
        return res, 0

    if cmd == "ocr-to-forms":
        import portable_guard as pg
        import bridge as br
        raw = json.loads(pg.reject_symlink_path(args.file).read_text(encoding="utf-8"))
        res = br.run_ocr_to_downstream_pipeline(raw, target="kuwait_forms", form_id=args.form_id)
        return res, 0

    if cmd == "check-schema":
        import portable_guard as pg
        import schema_contract_check as scc
        schema_obj = json.loads(pg.reject_symlink_path(args.schema).read_text(encoding="utf-8"))
        if args.data:
            headers = scc._load_headers(Path(args.data))
            res = scc.check_dataset_against_schema(schema_obj, headers)
        else:
            res = scc.validate_schema_contract(schema_obj)
            res.pop("alias_map", None)
        return res, 0 if res.get("ok") else 2

    if cmd == "list-schemas":
        schema_dir = ROOT / "references" / "schemas"
        schemas = {}
        for sp in sorted(schema_dir.glob("*.schema.json")):
            obj = json.loads(sp.read_text(encoding="utf-8"))
            schema_key = sp.stem.replace(".schema", "")
            fields_map = obj.get("fields") or obj.get("properties") or {}
            req_list = obj.get("required")
            if not req_list and isinstance(obj.get("fields"), dict):
                req_list = [k for k, v in obj["fields"].items() if isinstance(v, dict) and v.get("required")]
            schemas[schema_key] = {
                "file": sp.relative_to(ROOT).as_posix(),
                "title": obj.get("title") or schema_key,
                "required": req_list or [],
                "property_count": len(fields_map),
                "unique_key": obj.get("unique_key", []),
            }
        return {"ok": True, "schema_count": len(schemas), "schemas": schemas, "execution_authorized": False}, 0

    if cmd == "prepare-table":
        import unified_data_forms as udf
        res = udf.prepare_table_for_kuwait_forms(
            args.file,
            form_id=args.form_id,
            schema_path=args.schema,
            sheet=args.sheet,
            as_of=args.as_of,
        )
        out = {k: v for k, v in res.items() if k != "batch_payload"}
        return out, 0 if out["decision"] != "BLOCK" else 2

    if cmd == "parse-text":
        import smart_text_parser as stp
        res = stp.parse_free_text(args.text, forced_template=args.template)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "fill-form":
        import portable_guard as pg
        import pipeline_v8 as p8
        out_p = pg.reject_symlink_path(args.out)
        if out_p.exists() or out_p.is_symlink():
            return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {args.out}", "execution_authorized": False}, 2
        raw_text = ""
        if args.text_file:
            raw_text = pg.reject_symlink_path(args.text_file).read_text(encoding="utf-8")
        elif args.text:
            raw_text = args.text
        data_json = str(pg.reject_symlink_path(args.data)) if args.data else None
        if not raw_text and not data_json:
            return {"ok": False, "error": "يجب تمرير --text أو --text-file أو --data.", "execution_authorized": False}, 2
        out_p.parent.mkdir(parents=True, exist_ok=True)
        res = p8.run_strict_pipeline(
            raw_text=raw_text,
            template_query=args.template,
            data_json=data_json,
            output_path=str(out_p),
            strict_mandatory=args.strict,
        )
        return res, 0 if res.get("ok") else 2

    if cmd == "scan-quality":
        import portable_guard as pg
        import pipeline_v8 as p8
        pg.reject_symlink_path(args.image)
        res = p8.scan_quality_gate(args.image, min_width=args.min_width, min_sharpness=args.min_sharpness)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "transfer-form":
        import portable_guard as pg
        import pipeline_v8 as p8
        pg.reject_symlink_path(args.source)
        out_p = pg.reject_symlink_path(args.out)
        if out_p.exists() or out_p.is_symlink():
            return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {args.out}", "execution_authorized": False}, 2
        out_p.parent.mkdir(parents=True, exist_ok=True)
        res = p8.transfer_form_to_form(args.source, args.target, str(out_p), overrides_text=args.overrides or "")
        return res, 0 if res.get("ok") else 2

    if cmd == "save-draft":
        import portable_guard as pg
        import pipeline_v8 as p8
        data_obj = json.loads(pg.reject_symlink_path(args.data).read_text(encoding="utf-8"))
        missing_list = [m.strip() for m in (args.missing or "").split(",") if m.strip()]
        res = p8.save_transaction_draft(
            args.out,
            args.template,
            data_obj,
            missing_fields=missing_list,
            applicant_name=args.applicant or "",
            notes=args.notes or "",
        )
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "resume-draft":
        import portable_guard as pg
        import pipeline_v8 as p8
        updates_obj = json.loads(pg.reject_symlink_path(args.updates).read_text(encoding="utf-8")) if args.updates else None
        res = p8.resume_transaction_draft(args.draft, updates=updates_obj)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "build-manifest":
        import portable_guard as pg
        import pipeline_v8 as p8
        for f in args.files:
            pg.reject_symlink_path(f)
        out_json = None
        if args.out:
            out_p = pg.reject_symlink_path(args.out)
            if out_p.exists() or out_p.is_symlink():
                return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {args.out}", "execution_authorized": False}, 2
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_json = str(out_p)
        res = p8.build_transaction_manifest(args.files, ref_number=args.ref, portal=args.portal, output_json=out_json)
        res["execution_authorized"] = False
        return res, 0 if res.get("ok") else 2

    if cmd == "mask-pii":
        import validate_kuwait as vk
        res = vk.mask_sensitive_text(args.text)
        res["ok"] = True
        res["execution_authorized"] = False
        return res, 0

    if cmd == "parse-mrz":
        import validate_kuwait as vk
        if args.line3:
            res = vk.parse_mrz_td1(args.line1, args.line2, args.line3)
        else:
            res = vk.parse_mrz_td3(args.line1, args.line2)
        res["execution_authorized"] = False
        return res, 0 if res.get("valid") else 2

    if cmd == "batch-diff":
        import portable_guard as pg
        import batch_diff_audit as bda
        pg.reject_symlink_path(args.baseline)
        pg.reject_symlink_path(args.incoming)
        res = bda.diff_batches(args.baseline, args.incoming, key_field=args.key_field)
        res["execution_authorized"] = False
        return res, 0

    if cmd == "export-ready-batch":
        import unified_data_forms as udf
        res = udf.export_ready_batch(
            args.file,
            args.out,
            form_id=args.form_id,
            schema_path=args.schema,
            sheet=args.sheet,
            as_of=args.as_of,
        )
        return res, 0 if res.get("ok") else 2

    if cmd == "fill-from-table":
        import unified_data_forms as udf
        res = udf.fill_table_to_zip(
            args.file,
            args.out,
            form_id=args.form_id,
            schema_path=args.schema,
            sheet=args.sheet,
            as_of=args.as_of,
            workers=args.workers,
            dry_run=args.dry_run,
            include_reports=args.include_reports,
            html_report=args.html_report,
        )
        return res, 0 if res.get("ok") else 2

    if cmd == "audit-security":
        import hashlib
        manifest = json.loads((ROOT / "SHA256.json").read_text(encoding="utf-8"))
        files_map = manifest.get("files", manifest)
        sha_mismatches = [
            rel for rel, h in files_map.items()
            if rel != "SHA256.json" and isinstance(h, str) and (not (ROOT / rel).is_file() or hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() != h)
        ]
        utf8_bad = []
        for f in sorted(ROOT.rglob("*.py")):
            if chr(0xFFFD) in f.read_text(encoding="utf-8", errors="replace"):
                utf8_bad.append(f.relative_to(ROOT).as_posix())
        ver_files = {
            "SKILL.md": f'version: "{VERSION}"',
            "evals/evals.json": f'"version": "{VERSION}"',
            "RELEASE_NOTES.md": f"## {VERSION} ",
            "scripts/self_test.py": f'"version": "{VERSION}"',
        }
        ver_drift = [rel for rel, needle in ver_files.items() if needle not in (ROOT / rel).read_text(encoding="utf-8")]
        ast_bad = _scan_ast_dangerous_calls(ROOT)
        write_sites = _scan_production_write_sites(ROOT)
        ok = (not sha_mismatches) and (not utf8_bad) and (not ver_drift) and (not ast_bad)
        return {
            "ok": ok,
            "version": VERSION,
            "sha256_checked": len(files_map),
            "sha256_mismatches": sha_mismatches,
            "utf8_corrupted_files": utf8_bad,
            "version_drift": ver_drift,
            "ast_dangerous_calls": ast_bad,
            "production_write_sites_audited": write_sites,
            "tool_count": len(TOOLS),
            "execution_authorized": False,
        }, 0 if ok else 2

    if cmd == "doctor":
        import pipeline_v8 as p8
        res = p8.run_doctor()
        res["execution_authorized"] = False
        return res, 0 if res.get("healthy") else 2

    if cmd == "self-test":
        import importlib.util
        spec = importlib.util.spec_from_file_location("kuwait_forms_root_self_test", str(ROOT / "self_test.py"))
        st = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(st)
        argv: List[str] = ["--compact"] if args.compact else []
        argv.append("--fast" if args.fast else "--full")
        rc = st.main(argv)
        return {"_already_emitted": True}, rc

    return {"ok": False, "error": f"unknown_command:{cmd}", "execution_authorized": False}, 2


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"Unified fast gateway for kuwait-forms-master v{VERSION}.")
    ap.add_argument("--compact", action="store_true", help="Compact single-line JSON output.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-tools")
    p_lp = sub.add_parser("list-packs")
    p_lp.add_argument("--query", default=None)
    p_lp.add_argument("--authority", default=None)
    sub.add_parser("list-schemas")

    p_rp = sub.add_parser("run-pack")
    p_rp.add_argument("pack")
    p_rp.add_argument("--out", required=True)
    p_rp.add_argument("--text", default=None)
    p_rp.add_argument("--text-file", default=None)
    p_rp.add_argument("--payload-json", default=None)

    p_route = sub.add_parser("route")
    p_route.add_argument("text")

    p_id = sub.add_parser("validate-id")
    p_id.add_argument("civil_id")

    p_iban = sub.add_parser("validate-iban")
    p_iban.add_argument("iban")

    p_fees = sub.add_parser("fees")
    p_fees.add_argument("service")
    p_fees.add_argument("--expiry", default=None)
    p_fees.add_argument("--check-date", default=None)
    p_fees.add_argument("--years", type=int, default=1)
    p_fees.add_argument("--no-civil-id", action="store_true")

    p_taf = sub.add_parser("tafqeet")
    p_taf.add_argument("amount")

    p_pf = sub.add_parser("preflight")
    p_pf.add_argument("file")

    p_qa = sub.add_parser("qa-file")
    p_qa.add_argument("file")

    p_ix = sub.add_parser("inspect-xbrl")
    p_ix.add_argument("file")

    p_px = sub.add_parser("patch-xbrl")
    p_px.add_argument("--template", required=True)
    p_px.add_argument("--spec", required=True)
    p_px.add_argument("--out", required=True)

    p_dx = sub.add_parser("diff-xbrl")
    p_dx.add_argument("old_xlsm")
    p_dx.add_argument("new_xlsm")

    p_if = sub.add_parser("inspect-form")
    p_if.add_argument("file")
    p_if.add_argument("--slim", action="store_true")
    p_if.add_argument("--limit", type=int, default=40)

    p_pb = sub.add_parser("validate-bundle")
    p_pb.add_argument("file")
    p_pb.add_argument("--authority", default=None)
    p_pb.add_argument("--pack", default=None)

    p_bp = sub.add_parser("bundle-portal")
    p_bp.add_argument("--form-pdf", required=True)
    p_bp.add_argument("--out", required=True)
    p_bp.add_argument("--civil-id-front", default=None)
    p_bp.add_argument("--civil-id-back", default=None)
    p_bp.add_argument("--attachment", action="append", default=[])
    p_bp.add_argument("--portal", default=None)
    p_bp.add_argument("--max-mb", type=float, default=1.0)
    p_bp.add_argument("--grayscale", action="store_true")

    p_rp2 = sub.add_parser("reconcile-payroll")
    p_rp2.add_argument("payroll")
    p_rp2.add_argument("forms")
    p_rp2.add_argument("--tolerance", type=float, default=0.001)

    p_ep = sub.add_parser("export-portal-csv")
    p_ep.add_argument("file")
    p_ep.add_argument("--portal", choices=["ashal", "pifss"], required=True)
    p_ep.add_argument("--out", required=True)

    p_tpl = sub.add_parser("templates")
    p_tpl.add_argument("--query", default=None)
    p_tpl.add_argument("--authority", default=None)
    p_tpl.add_argument("--ext", default=None)
    p_tf2 = sub.add_parser("template-fields")
    p_tf2.add_argument("template")
    p_tf2.add_argument("--skeleton", action="store_true")
    p_of = sub.add_parser("official-forms")
    p_of.add_argument("--authority", default=None)
    p_of.add_argument("--query", default=None)
    p_of.add_argument("--portal", default=None)
    p_of.add_argument("--local-only", action="store_true")
    p_cl = sub.add_parser("check-links")
    p_cl.add_argument("--authority", default=None)
    p_cl.add_argument("--offline", action="store_true")
    p_cl.add_argument("--timeout", type=float, default=8.0)

    p_ag = sub.add_parser("audit-gate")
    p_ag.add_argument("file")
    p_ag.add_argument("--key-field", default="civil_id")
    p_ag.add_argument("--name-field", default="full_name")
    p_ag.add_argument("--schema", default=None)
    p_ag.add_argument("--as-of", default=None)
    p_ag.add_argument("--baseline", default=None)
    p_ag.add_argument("--sheet", default=None)

    p_san = sub.add_parser("sanitize")
    p_san.add_argument("file")
    p_san.add_argument("--out", default=None)
    p_san.add_argument("--sheet", default=None)

    p_mc = sub.add_parser("map-columns")
    p_mc.add_argument("file")
    p_mc.add_argument("schema")
    p_mc.add_argument("--sheet", default=None)

    p_dd = sub.add_parser("dedup")
    p_dd.add_argument("file")
    p_dd.add_argument("--key-field", default="civil_id")
    p_dd.add_argument("--name-field", default="full_name")
    p_dd.add_argument("--sheet", default=None)

    p_ri = sub.add_parser("reconcile-invoices")
    p_ri.add_argument("file")
    p_ri.add_argument("--currency", default="KWD")

    p_ae = sub.add_parser("audit-expiries")
    p_ae.add_argument("file")
    p_ae.add_argument("--as-of", required=True)
    p_ae.add_argument("--sheet", default=None)

    p_ob = sub.add_parser("ocr-to-forms")
    p_ob.add_argument("file")
    p_ob.add_argument("--form-id", default="namoudhaj_jawazat")

    p_cs = sub.add_parser("check-schema")
    p_cs.add_argument("schema")
    p_cs.add_argument("--data", default=None)

    p_pt = sub.add_parser("prepare-table")
    p_pt.add_argument("file")
    p_pt.add_argument("--form-id", default="namoudhaj_jawazat")
    p_pt.add_argument("--schema", default=None)
    p_pt.add_argument("--sheet", default=None)
    p_pt.add_argument("--as-of", default=None)

    p_txt = sub.add_parser("parse-text")
    p_txt.add_argument("text")
    p_txt.add_argument("--template", default="auto")

    p_ff = sub.add_parser("fill-form")
    p_ff.add_argument("--template", default=None)
    p_ff.add_argument("--text", default=None)
    p_ff.add_argument("--text-file", default=None)
    p_ff.add_argument("--data", default=None)
    p_ff.add_argument("--out", required=True)
    p_ff.add_argument("--strict", action="store_true")

    p_sq = sub.add_parser("scan-quality")
    p_sq.add_argument("image")
    p_sq.add_argument("--min-width", type=int, default=600)
    p_sq.add_argument("--min-sharpness", type=float, default=35.0)

    p_tf = sub.add_parser("transfer-form")
    p_tf.add_argument("--source", required=True)
    p_tf.add_argument("--target", required=True)
    p_tf.add_argument("--out", required=True)
    p_tf.add_argument("--overrides", default="")

    p_sd = sub.add_parser("save-draft")
    p_sd.add_argument("--out", required=True)
    p_sd.add_argument("--template", required=True)
    p_sd.add_argument("--data", required=True)
    p_sd.add_argument("--missing", default="")
    p_sd.add_argument("--applicant", default="")
    p_sd.add_argument("--notes", default="")

    p_rd = sub.add_parser("resume-draft")
    p_rd.add_argument("draft")
    p_rd.add_argument("--updates", default=None)

    p_bm = sub.add_parser("build-manifest")
    p_bm.add_argument("files", nargs="+")
    p_bm.add_argument("--ref", default=None)
    p_bm.add_argument("--portal", default=None)
    p_bm.add_argument("--out", default=None)

    p_mp = sub.add_parser("mask-pii")
    p_mp.add_argument("text")

    p_mrz = sub.add_parser("parse-mrz")
    p_mrz.add_argument("--line1", required=True)
    p_mrz.add_argument("--line2", required=True)
    p_mrz.add_argument("--line3", default=None)

    p_bd = sub.add_parser("batch-diff")
    p_bd.add_argument("baseline")
    p_bd.add_argument("incoming")
    p_bd.add_argument("--key-field", default="civil_id")

    p_eb = sub.add_parser("export-ready-batch")
    p_eb.add_argument("file")
    p_eb.add_argument("--out", required=True)
    p_eb.add_argument("--form-id", default="namoudhaj_jawazat")
    p_eb.add_argument("--schema", default=None)
    p_eb.add_argument("--sheet", default=None)
    p_eb.add_argument("--as-of", default=None)

    p_fft = sub.add_parser("fill-from-table")
    p_fft.add_argument("file")
    p_fft.add_argument("--out", required=True)
    p_fft.add_argument("--form-id", default="namoudhaj_jawazat")
    p_fft.add_argument("--schema", default=None)
    p_fft.add_argument("--sheet", default=None)
    p_fft.add_argument("--as-of", default=None)
    p_fft.add_argument("--workers", type=int, default=2)
    p_fft.add_argument("--dry-run", action="store_true")
    p_fft.add_argument("--include-reports", action="store_true")
    p_fft.add_argument("--html-report", default=None)

    sub.add_parser("audit-security")
    sub.add_parser("doctor")

    p_st = sub.add_parser("self-test")
    p_st.add_argument("--fast", action="store_true")

    args = ap.parse_args(argv)
    try:
        res, rc = dispatch(args.cmd, args)
    except Exception as exc:
        _emit({"ok": False, "error": str(exc), "execution_authorized": False}, args.compact)
        return 2
    if not res.get("_already_emitted"):
        _emit(res, args.compact)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
