#!/usr/bin/env python3
"""
Unified CLI entry point for strict-data-entry v2.0 (Universal Forms + Data Entry + Kuwait Official Forms).

Universal Data Entry & Extraction:
  extract          Extract data verbatim from any Office/ODF/PDF/HTML/XML/RTF/EML/MD/TXT/Image folder.
  verify           Compare source vs target verbatim (table or text mode).
  validate         Validate tabular data against a JSON schema.
  validate-id      Verify Kuwait Civil ID, IBAN (MOD-97), GCC phone, or email.
  passport         Parse & verify ICAO Doc 9303 passport/ID MRZ (TD3/TD2/TD1).
  passports-batch  Batch-export a folder of passports to Excel (.xlsx '@') or CSV.
  fill             Fill {{placeholder}} values in any Word (.docx) or Excel (.xlsx) template.
  fill-pdf         Inspect or fill ANY fillable AcroForm PDF with read-back verification.
  audit            Run verification and append a SHA-256 JSONL audit entry.

Kuwait Official Forms & SmartForms Suite (27 templates + 10 authorities):
  gateway          Dispatch the full 47-tool Kuwait forms gateway (gateway.py).
  doctor           Run full diagnostics on templates, schemas, modules, and SHA-256 integrity.
  preflight        Validate fill-payload/v1 or batch-fill-payload/v1 before filling.
  post-qa          Run deterministic post-fill QA on PDF/DOCX/XBRL outputs.
  portal-bundle    Validate Sahel / As'hal / MOI / MOCI portal attachment bundles.
  templates        Browse and inspect the 27-template Kuwait official vault.
  tafqeet          Convert numeric amounts into Arabic words (KWD/Fils).
  fees             Calculate Kuwait residency & civil ID fees.
  sanitize         Sanitize CSV/Excel exports against formula injection.
  expiry-audit     Audit document/passport/residency expiry dates.
  dedup            Audit duplicate entity records across datasets.
  reconcile        Reconcile invoice totals and records.
  xbrl             Patch Qayd / XBRL financial form packages.

Usage:
    python3 strict_entry.py <subcommand> [args...]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPTS_DIR.parent

COMMANDS: dict[str, tuple[Path, list[str]]] = {
    # Universal toolkit
    "extract": (SCRIPTS_DIR / "extract_office_pdf.py", []),
    "verify": (SCRIPTS_DIR / "verify_data_entry.py", []),
    "validate": (SCRIPTS_DIR / "validate_schema.py", []),
    "validate-id": (SCRIPTS_DIR / "validate_ids.py", []),
    "passport": (SCRIPTS_DIR / "parse_passport_mrz.py", []),
    "passports-batch": (SCRIPTS_DIR / "batch_passports_to_excel.py", []),
    "fill": (SCRIPTS_DIR / "fill_template.py", []),
    "fill-pdf": (SCRIPTS_DIR / "smart_fill_pdf.py", []),
    "fill-flat-pdf": (SCRIPTS_DIR / "flat_pdf_overlay.py", []),
    "audit": (SCRIPTS_DIR / "audit_log.py", []),
    # Kuwait official forms & SmartForms suite
    "gateway": (ROOT_DIR / "gateway.py", []),
    "doctor": (SCRIPTS_DIR / "pipeline_v8.py", ["doctor"]),
    "preflight": (SCRIPTS_DIR / "payload_preflight.py", []),
    "post-qa": (SCRIPTS_DIR / "post_fill_qa.py", []),
    "portal-bundle": (SCRIPTS_DIR / "portal_bundle_validator.py", []),
    "templates": (SCRIPTS_DIR / "template_vault.py", []),
    "tafqeet": (SCRIPTS_DIR / "kuwait_tafqeet.py", []),
    "fees": (SCRIPTS_DIR / "kuwait_fees.py", []),
    "sanitize": (SCRIPTS_DIR / "sanitize_export.py", []),
    "expiry-audit": (SCRIPTS_DIR / "expiry_audit.py", []),
    "dedup": (SCRIPTS_DIR / "entity_dedup_audit.py", []),
    "reconcile": (SCRIPTS_DIR / "reconcile_invoices.py", []),
    "xbrl": (SCRIPTS_DIR / "qayd_xbrl_patcher.py", []),
    # Merged OCR Universal Core (v8) & Humanizer (v7)
    "ocr": (ROOT_DIR / "ocr_core.py", []),
    "ocr-preflight": (ROOT_DIR / "ocr_preflight.py", []),
    "mrz-scan": (ROOT_DIR / "mrz_icao9303.py", []),
    "prep-manuscript": (SCRIPTS_DIR / "prep_manuscript_pages.py", []),
    "analyze": (SCRIPTS_DIR / "analyze.py", []),
    "profile": (SCRIPTS_DIR / "profile.py", []),
    "clean": (SCRIPTS_DIR / "clean.py", []),
    "quality-report": (SCRIPTS_DIR / "quality_report.py", []),
    "ocr-to-analysis": (SCRIPTS_DIR / "ocr_to_analysis.py", []),
    "humanize-lint": (SCRIPTS_DIR / "humanizer_lint.py", []),
    "rename": (SCRIPTS_DIR / "rename_arabic.py", []),
    "batch-fill": (SCRIPTS_DIR / "batch_fill.py", []),
    "verify-batch": (SCRIPTS_DIR / "verify_batch.py", []),
    "arabize-name": (SCRIPTS_DIR / "transliterate_ar.py", []),
    "gcc-pii": (SCRIPTS_DIR / "gcc_pii.py", []),
    "zatca-qr": (SCRIPTS_DIR / "zatca_qr.py", []),
    "key-diff": (SCRIPTS_DIR / "key_diff.py", []),
    "fuzzy-dedup": (SCRIPTS_DIR / "fuzzy_dedup.py", []),
    "local-ai": (SCRIPTS_DIR / "local_ai_ollama.py", []),
}


def print_help() -> None:
    print("strict-data-entry v3.0 unified CLI")
    print("Usage: python3 strict_entry.py <command> [args...]\n")
    print("Commands:")
    for cmd, (path, extra) in COMMANDS.items():
        rel = path.relative_to(ROOT_DIR)
        suffix = f" {' '.join(extra)}" if extra else ""
        print(f"  {cmd:<16} -> {rel}{suffix}")


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print_help()
        return 0

    sub = sys.argv[1]
    spec = COMMANDS.get(sub)
    if not spec:
        print(f"Unknown command: {sub!r}\n", file=sys.stderr)
        print_help()
        return 2

    target, prefix_args = spec
    proc = subprocess.run([sys.executable, "-B", str(target), *prefix_args, *sys.argv[2:]])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
