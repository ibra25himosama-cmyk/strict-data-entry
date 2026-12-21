# OCR Universal Core 8.13.0 — Quick Reference

## 1. Read-Only Preflight (Before OCR)
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B ocr_preflight.py document.pdf --compact
PYTHONDONTWRITEBYTECODE=1 python3 -B ocr_preflight.py scan.png --quality
```
Checks bounds (`100 MiB`, `20 MP`, `50` PDF pages), image readability/DPI, and optional `quality_round5` without running Tesseract.

## 2. Primary Extraction, Page Ranges, QR (ZATCA TLV), Redaction Preview & Direct Export
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B ocr_core.py input.pdf --pages 1-3,5 --qr --lang ara+eng --preflight --redact-preview --export-html audit.html --export-xlsx out.xlsx
PYTHONDONTWRITEBYTECODE=1 python3 -B ocr_core.py input.png --auto-orient --deskew --to-data-entry --export-csv out.csv
```
Automatically attaches `document_classification`, `script_profile`, `confidence_summary`, `expiry_diagnostics`, `file_sha256`, and `text_fingerprint`.

## 3. Batch Directory Extraction, Filtering, Duplicate Detection & Safe Export
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B batch_extract.py INPUT_DIR --recursive --glob "*.pdf" --max-files 50 --export-html audit.html --export-xlsx out.xlsx --export-csv out.csv --export-md out.md --export-docx out.docx
```
Reports `document_type_counts`, `expiry_alert_count`, and advisory `duplicate_groups` (`exact_file_sha256` and `normalized_text_fingerprint`) without mutating files.

## 4. Multi-Format MRZ Validation (ICAO 9303)
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B mrz_icao9303.py --file ocr_output.txt --scan --reference-date 2026-12-13
```
Supports `TD1`, `TD2`, `TD3`, `MRV-A`, `MRV-B` with advisory-only OCR-noise repair (`review_required: true`).

## 5. Arabic Text Integrity & PDF Gate
- `ocr_core.inspect_arabic_text_integrity(text)`: Detects Presentation Forms-B & BiDi controls while preserving intentional Forms-A (`ﷲ`, `ﷺ`, `﷽`).
- `ocr_core.repair_visual_arabic(text, reorder_visual_runs=True)`: Visual reorder before NFKC.
- `ocr_core.pdf_page_ocr_verdict(text, has_images=...)`: Returns `blank`, `needs_ocr`, `presentation_forms_detected`, or `native_clean`.

## 6. Tabular Analysis (DuckDB Read-Only SQL) & 7-Phase Cleaning Suite
- **Inspect / Query / Summary (`scripts/analyze.py`):**
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/analyze.py --files out.xlsx --action inspect --all-varchar
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/analyze.py --files out.csv --action query --sql "SELECT field_type, COUNT(*) AS cnt FROM out GROUP BY field_type ORDER BY cnt DESC"
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/analyze.py --files out.csv --action summary --table out
  ```
- **Profile & Clean (`scripts/profile.py`, `scripts/clean.py`, `scripts/quality_report.py`):**
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/profile.py out.csv
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/quality_report.py cleaned_data/audit.json --lang ar
  ```
- **Direct OCR-to-Analysis Bridge (`scripts/ocr_to_analysis.py`):**
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action export-csv --out-csv ocr_fields.csv
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action profile
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action clean --output-dir cleaned_ocr --lang ar
  PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action query --sql "SELECT field_type, COUNT(*) AS cnt FROM ocr_out_fields GROUP BY field_type"
  ```

## 7. Self-Test (39 Deterministic Checks)
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B self_test.py
```
