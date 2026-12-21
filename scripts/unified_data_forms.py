#!/usr/bin/env python3
"""
kuwait-forms-master v47.0.0 — Unified Data-Entry -> Kuwait Forms Orchestrator.
Fuses data-entry-master (column mapping, pre-commit audit gate, formula-safe
sanitization, duplicate/conflict detection) with kuwait-forms-master (Kuwait
form batch payload generation, readiness preflight, atomic ZIP batch fill, and
ZIP manifest + SHA-256 verification) in one deterministic pipeline.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import portable_guard
import audit_gate as ag
import bridge as br
import column_mapper as cm
import payload_preflight as pp
import sanitize_export as se


def prepare_table_for_kuwait_forms(
    source: Sequence[Dict[str, Any]] | str | Path,
    *,
    form_id: str = "namoudhaj_jawazat",
    schema_path: Optional[str | Path] = None,
    sheet: Optional[str] = None,
    as_of: Optional[str] = None,
    required_fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run column mapping -> audit gate -> sanitization -> Kuwait forms batch payload -> preflight."""
    if isinstance(source, (str, Path)):
        portable_guard.reject_symlink_path(source)
    rows = se.load_tabular_records(source, sheet=sheet)

    mapping_plan: Optional[Dict[str, Any]] = None
    working_rows = rows
    if schema_path is not None:
        sp = portable_guard.reject_symlink_path(schema_path)
        schema_obj = json.loads(sp.read_text(encoding="utf-8"))
        headers: List[str] = []
        seen = set()
        for r in rows:
            for k in r.keys():
                if k not in seen:
                    seen.add(k)
                    headers.append(str(k))
        mapping_plan = cm.suggest_column_mapping(headers, schema_obj)
        if mapping_plan.get("exact_mapping"):
            working_rows = cm.remap_records(rows, mapping_plan["exact_mapping"], keep_unmapped=True)["records"]

    gate_res = ag.run_audit_gate(
        working_rows,
        schema=schema_path,
        as_of=as_of,
    )
    san_res = se.sanitize_records(working_rows, escape_formulas=True)
    clean_rows = san_res["records"]

    batch_payload: Optional[Dict[str, Any]] = None
    preflight_res: Optional[Dict[str, Any]] = None
    if clean_rows:
        batch_payload = br.batch_to_kuwait_forms_payloads(
            clean_rows,
            form_id=form_id,
            required_fields=required_fields,
        )
        preflight_res = pp.preflight_batch_payloads(batch_payload)

    gate_decision = gate_res.get("decision", "BLOCK")
    pf_ok = bool(preflight_res and preflight_res.get("ok"))
    if gate_decision == "BLOCK" or not clean_rows:
        overall = "BLOCK"
    elif gate_decision == "REVIEW" or not pf_ok:
        overall = "REVIEW"
    else:
        overall = "PASS"

    return {
        "schema": "kuwait-forms-master/unified-batch-readiness/v1",
        "version": "47.0.0",
        "form_id": form_id,
        "decision": overall,
        "record_count": len(clean_rows),
        "column_mapping": mapping_plan,
        "audit_gate": {
            "decision": gate_decision,
            "score_pct": gate_res.get("score_pct", 0),
            "blocker_count": gate_res.get("blocker_count", 0),
            "warning_count": gate_res.get("warning_count", 0),
            "blockers": gate_res.get("blockers", []),
            "warnings": gate_res.get("warnings", []),
        },
        "sanitization_summary": san_res.get("summary", {}),
        "batch_payload_summary": {
            "schema": (batch_payload or {}).get("schema"),
            "total_records": (batch_payload or {}).get("total_records", 0),
            "valid_count": (batch_payload or {}).get("valid_count", 0),
            "invalid_count": (batch_payload or {}).get("invalid_count", 0),
        },
        "preflight": {
            "ok": pf_ok,
            "passed_count": (preflight_res or {}).get("passed_count", 0),
            "ready_for_fill_count": (preflight_res or {}).get("ready_for_fill_count", 0),
        },
        "batch_payload": batch_payload,
        "review_required": True,
        "execution_authorized": False,
    }


def export_ready_batch(
    source: Sequence[Dict[str, Any]] | str | Path,
    output_json: str | Path,
    *,
    form_id: str = "namoudhaj_jawazat",
    schema_path: Optional[str | Path] = None,
    sheet: Optional[str] = None,
    as_of: Optional[str] = None,
    required_fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Audit, sanitize, and atomically publish a ready batch-fill-payload/v1 JSON (refuses BLOCK, symlinks, or overwrite)."""
    import safe_publish as _sp
    out_p = portable_guard.reject_symlink_path(output_json)
    if out_p.exists() or out_p.is_symlink():
        return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {output_json}", "execution_authorized": False}
    prep = prepare_table_for_kuwait_forms(
        source,
        form_id=form_id,
        schema_path=schema_path,
        sheet=sheet,
        as_of=as_of,
        required_fields=required_fields,
    )
    if prep["decision"] == "BLOCK" or not prep.get("batch_payload"):
        return {
            "ok": False,
            "decision": "BLOCK",
            "error": "تم إيقاف التصدير بسبب وجود عوائق حرجة في بوابة التدقيق المسبق.",
            "audit_gate": prep["audit_gate"],
            "execution_authorized": False,
        }
    out_p.parent.mkdir(parents=True, exist_ok=True)
    _sp.publish(out_p, lambda tmp: tmp.write_text(json.dumps(prep["batch_payload"], ensure_ascii=False, indent=2), encoding="utf-8"))
    summary = {k: v for k, v in prep.items() if k != "batch_payload"}
    summary["ok"] = True
    summary["exported_batch_json"] = str(out_p)
    return summary


def fill_table_to_zip(
    source: Sequence[Dict[str, Any]] | str | Path,
    output_zip: str | Path,
    *,
    form_id: str = "namoudhaj_jawazat",
    schema_path: Optional[str | Path] = None,
    sheet: Optional[str] = None,
    as_of: Optional[str] = None,
    required_fields: Optional[List[str]] = None,
    workers: int = 2,
    dry_run: bool = False,
    include_reports: bool = False,
    html_report: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """End-to-end CSV/JSON/XLSX -> map -> audit_gate -> sanitize -> template_vault -> atomic ZIP batch fill + manifest verification."""
    import batch_runner as _br
    import template_vault as _tv

    out_p = portable_guard.reject_symlink_path(output_zip)
    if not dry_run and (out_p.exists() or out_p.is_symlink()):
        return {"ok": False, "error": f"ملف الإخراج موجود مسبقاً؛ يُمنع الكتابة فوقه: {output_zip}", "execution_authorized": False}
    html_p: Optional[Path] = None
    if html_report is not None:
        html_p = portable_guard.reject_symlink_path(html_report)
        if html_p.exists() or html_p.is_symlink():
            return {"ok": False, "error": f"ملف التقرير موجود مسبقاً؛ يُمنع الكتابة فوقه: {html_report}", "execution_authorized": False}

    prep = prepare_table_for_kuwait_forms(
        source,
        form_id=form_id,
        schema_path=schema_path,
        sheet=sheet,
        as_of=as_of,
        required_fields=required_fields,
    )
    if prep["decision"] == "BLOCK" or not prep.get("batch_payload"):
        return {
            "ok": False,
            "decision": "BLOCK",
            "error": "تم إيقاف التعبئة الجماعية بسبب وجود عوائق حرجة في بوابة التدقيق المسبق.",
            "audit_gate": prep["audit_gate"],
            "execution_authorized": False,
        }

    tpl_info = _tv.resolve_template(form_id)
    tpl_file = tpl_info.get("local_path") or tpl_info.get("path")
    if not tpl_info.get("ok") or not tpl_file:
        return {
            "ok": False,
            "error": f"تعذر العثور على القالب المطلوب في المخزن المحلي: {form_id}",
            "execution_authorized": False,
        }
    tpl_path = Path(tpl_file)
    mode = "docx" if tpl_path.suffix.lower() == ".docx" else "pdf"
    batch_records = [
        item["payload"] for item in prep["batch_payload"].get("payloads", [])
        if isinstance(item, dict) and isinstance(item.get("payload"), dict)
    ]

    if not dry_run:
        out_p.parent.mkdir(parents=True, exist_ok=True)
    if html_p is not None:
        html_p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kuwait_forms_tbl_") as td:
        rec_json = Path(td) / "sanitized_records.json"
        rec_json.write_text(json.dumps(batch_records, ensure_ascii=False, indent=2), encoding="utf-8")
        batch_res = _br.run_batch(
            str(tpl_path),
            str(rec_json),
            str(out_p),
            mode=mode,
            workers=workers,
            dry_run=dry_run,
            include_reports=include_reports,
            html_report=str(html_p) if html_p is not None else None,
        )

    zip_verification: Optional[Dict[str, Any]] = None
    if not dry_run and batch_res.get("ok") and out_p.is_file():
        with zipfile.ZipFile(out_p, "r") as zf:
            names = zf.namelist()
            crc_ok = zf.testzip() is None
        zip_verification = {
            "crc_ok": crc_ok,
            "zip_entry_count": len(names),
            "zip_entries": names[:50],
            "output_zip_bytes": out_p.stat().st_size,
            "output_zip_sha256": hashlib.sha256(out_p.read_bytes()).hexdigest(),
        }

    summary = {k: v for k, v in prep.items() if k != "batch_payload"}
    summary.update({
        "ok": bool(batch_res.get("ok")),
        "template_path": str(tpl_path),
        "mode": mode,
        "output_zip": str(out_p),
        "dry_run": dry_run,
        "zip_verification": zip_verification,
        "batch_result": batch_res,
    })
    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Unified Data-Entry -> Kuwait Forms batch readiness pipeline.")
    ap.add_argument("input_path", help="Path to CSV, JSON, or XLSX table.")
    ap.add_argument("--form-id", default="namoudhaj_jawazat", help="Target Kuwait form ID.")
    ap.add_argument("--schema", default=None, help="Optional references/schemas/*.schema.json path.")
    ap.add_argument("--sheet", default=None, help="Optional sheet name for multi-sheet XLSX.")
    ap.add_argument("--as-of", default=None, help="Optional ISO date (YYYY-MM-DD) for expiry checks.")
    ap.add_argument("--compact", action="store_true", help="Compact single-line JSON output.")
    args = ap.parse_args(argv)

    res = prepare_table_for_kuwait_forms(
        args.input_path,
        form_id=args.form_id,
        schema_path=args.schema,
        sheet=args.sheet,
        as_of=args.as_of,
    )
    out = {k: v for k, v in res.items() if k != "batch_payload"}
    if args.compact:
        print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["decision"] != "BLOCK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
