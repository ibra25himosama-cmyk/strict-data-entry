# Release Notes — OCR Universal Core

## 8.13.0 (2026-12-16)
- Added `scripts/prep_manuscript_pages.py` (`prep-manuscript-pages`): batch preprocessor for photographed handwritten Arabic book/notebook pages with optional Arabic RTL two-page spread splitting (`--split-spreads`, right page first then left page), automatic deskew, conservative dark/blank border trimming, shadow/CLAHE illumination & contrast enhancement (with pure-Pillow fallback), sequentially numbered PNG outputs (`page_001.png`, `page_002.png`, ...), symlink protection, and optional JSON manifest (`execution_authorized: false`, `review_required: true`).
- Added `_verify_v8_13_prep_manuscript_pages()` regression test in `self_test.py` and regenerated `SHA256.json`.

## 8.12.0 (2026-12-15)
- Added `yymmdd_to_iso()` century-aware ICAO 9303 date resolver in `scripts/mrz_payload_preflight.py`, populating `date_of_birth_iso` and `expiry_date_iso` in `parsed_fields` and canonical `birth_date`/`expiry_date` in `export_data_entry_record()`.
- Added `validate_mrz_batch()` and `--batch` CLI flag to `scripts/mrz_payload_preflight.py` for direct `data-entry-master/batch-intake/v1` MRZ batch exports.
- Synchronized version `8.12.0` across all modules and docs and upgraded `_verify_governance_v8_12()` in `self_test.py`.

## 8.11.0 (2026-12-15)
- Extended `scripts/mrz_payload_preflight.py::validate_mrz_lines()` to extract `parsed_fields` for all 5 ICAO 9303 formats (`TD1`, `TD2`, `TD3`, `MRV-A`, `MRV-B`).
- Enhanced `export_data_entry_record()` with `mrz_format` and canonical `document_number` (preserving `passport_number` for backward compatibility).
- Synchronized version `8.11.0` across all modules and docs (including fixing `INTEGRATION.md` drift) and upgraded `_verify_governance_v8_11()` in `self_test.py`.

## 8.10.0 (2026-12-14)
- Added `export_data_entry_record()` and `--export-data-entry` CLI flag to `scripts/mrz_payload_preflight.py` for direct OCR→`data-entry-master/record/v1` handoffs.
- Expanded `_verify_governance_v8_10()` in `self_test.py`.

## 8.9.0 (2026-12-14)
- Added structured ICAO 9303 field extraction (`parsed_fields` for valid TD3 and TD1 documents) to `scripts/mrz_payload_preflight.py`.
- Expanded `_verify_governance_v8_9()` in `self_test.py` with TD3 field parsing verification.

## 8.8.0 (2026-12-14)
- Removed undocumented `EXPLAIN` from `SKILL.md` read-only SQL list to match `scripts/analyze.py::_validate_readonly_sql` (`SELECT`/`WITH`/`DESCRIBE`/`SHOW`/`SUMMARIZE`).
- Hardened `scripts/mrz_payload_preflight.py` and `mrz_icao9303.py` with `portable_guard.reject_symlink_path(...)` on file inputs and structured JSON error handling.
- Added `--compact` single-line JSON output flag to `scripts/mrz_payload_preflight.py`, `mrz_icao9303.py`, and `scripts/ocr_to_analysis.py`.
- Synchronized version `8.8.0` across all modules and documentation, and extended `_verify_governance_v8_8()` in `self_test.py`.

## 8.7.0 (2026-12-14)
- Synchronized version metadata across `SKILL.md`, `ocr_core.py`, `batch_extract.py`, `document_classifier.py`, `export_utils.py`, `ocr_preflight.py`, `scripts/ocr_to_analysis.py`, `INTEGRATION.md`, and `references/WORKFLOW_QUICK_REFERENCE.md` to `8.7.0`, and added permanent `_verify_governance_v8_7()` checks in `self_test.py`.

## 8.6.0 (2026-12-14)
- **SQLite Fallback Hardening (`scripts/analyze.py`):** Blocked `format()` memory amplification and depth `>= 2` nested `replace()`/`regexp_replace()` calls in `_validate_readonly_sql`; added a 200,000 VM-operation `set_progress_handler` step cap on `_SqliteCompatConn` to terminate Cartesian CTE and `LIKE` backtracking DoS queries.
- **Code Hygiene & Version Alignment:** Removed dead `if True:`/`else:` branch in `self_test.py` and unified version metadata to `8.6.0` across `ocr_core.py`, `self_test.py`, `RELEASE_NOTES.md`, `references/WORKFLOW_QUICK_REFERENCE.md`, and `INTEGRATION.md`.

## 8.5.0 (2026-12-13)
- **Full Data Analysis & Cleaning Suite Integration (`scripts/analyze.py`, `scripts/profile.py`, `scripts/clean.py`, `scripts/quality_report.py`):** Merged the complete offline DuckDB read-only SQL analysis engine (`inspect`/`query`/`summary` with `--all-varchar` and export overwrite guards), 14-format dataset profiler (pickle blocked), 7-phase `DataPipelineCleaner` (IQR/percentile outlier handling, semantic vs. missing sentinel rules, KWD 3-decimal preservation, non-destructive `save_artifacts`), multilingual Markdown quality report renderer (`ar`, `en`, `zh`), example config (`assets/clean_config.example.json`), and reference guide (`references/cleaning_strategies.md`).
- **OCR-to-Analysis Bridge (`scripts/ocr_to_analysis.py`):** Added direct CLI and Python bridge (`ocr_payload_to_tabular_csv`, `profile_ocr_export`, `clean_ocr_export`, `query_ocr_export`) connecting `ocr_core.extract()`, `to_data_entry_intake()`, and `batch_extract()` outputs (including extracted tables) into DuckDB SQL, profiling, cleaning, and Arabic/English quality reports while preserving leading zeros on IDs and KWD 3-decimal precision (`review_required: True`, `execution_authorized: False`).
- **Hardened Portability Guard v4 (`portable_guard.py`):** Upgraded to unified v4 (`_is_unsafe_member_name`, `_is_symlink_info`, `validate_arabic_filename`, aggregate ZIP compression ratio limit) while preserving `str | os.PathLike` path support in `archive_layout()`.
- **Verification & Manifest Integrity:** Unified version metadata to `8.5.0`, expanded `self_test.py` to 39 deterministic checks (31 OCR + 7 data-analysis + 1 OCR-to-analysis bridge), and regenerated `SHA256.json` covering all 44 tracked files.

## 8.4.0 (2026-12-11)
- **QR Payload Structural Parser (`ocr_core.py`):** Added offline, data-only `parse_qr_payload()` (`do_not_fetch: True`, `execution_authorized: False`) supporting GCC/ZATCA Base64 TLV e-invoice decoding (Tags 1–5: Seller, VAT Number, Timestamp, Invoice Total, VAT Total), URL host extraction, JSON objects, and plain text, wired automatically onto QR results in `extract()`.
- **Arabic/English Script Ratio Profiler (`ocr_core.py`):** Added `analyze_script_profile()` attached as `script_profile` in `extract()` (`arabic_chars`, `latin_chars`, `digit_chars`, `arabic_ratio`, `latin_ratio`, `dominant_script`).
- **Batch Filtering & Expiry Rollup (`batch_extract.py`, `ocr_core.py`):** Added `--glob` (`file_glob`), `--max-files` (`max_files`), and `--fail-fast` (`fail_fast`) controls plus `expiry_alert_count` in the batch intake envelope, propagating `expiry_diagnostics` into `to_data_entry_intake()`.
- **Verification & Manifest Integrity:** Unified version metadata to `8.4.0`, expanded `self_test.py` to 31 deterministic checks, and regenerated `SHA256.json` covering all 36 tracked files.

## 8.3.0 (2026-12-11)
- **Advisory Expiry Diagnostics (`ocr_core.py`):** Added `analyze_expiry_dates()` wired into `ocr_core.extract()` (`expiry_diagnostics`) to flag `expired`, `expiring_soon` (<= 90 days), and `valid` dates from MRZ and Arabic/English labeled expiry fields (`review_required: True`).
- **Sensitive-Data Redaction Preview (`ocr_core.py`):** Added `redact_sensitive_text()` and `--redact-preview` CLI flag to generate a masked preview of Civil IDs, IBANs, passports, emails, phones, and residency/unified numbers without mutating raw extracted text (`execution_authorized: False`).
- **Self-Contained RTL HTML Audit Report (`export_utils.py`, `ocr_core.py`, `batch_extract.py`):** Added `export_to_html()` and `--export-html` CLI flag generating an offline, XSS-safe (`html.escape`) RTL Arabic audit report with KPI cards, warnings, candidate fields table, and raw text preview.
- **Verification & Manifest Integrity:** Unified version metadata to `8.3.0`, expanded `self_test.py` to 28 deterministic checks, and regenerated `SHA256.json` covering all 36 tracked files.

## 8.2.0 (2026-12-11)
- **Selective Page-Range Processing (`ocr_core.py`):** Added `parse_page_spec()` and `page_spec` / `--pages` CLI support (e.g. `--pages 1-3,5`) for targeted multi-page PDF and multi-frame image extraction while preserving 1-based source page numbers.
- **Kuwait PACI, Bank Hint & Currency Enrichment (`ocr_core.py`):** Added `paci_number_candidate` (Kuwait PACI address number), advisory `bank_hint` resolution on Kuwait IBANs (`KUWAIT_BANK_CODES`), and ISO `currency` normalization (`KWD`/`SAR`/`AED`/`USD`/`EUR`) on `amount_candidate`.
- **Confidence Summary, Fingerprints & Batch Duplicate Detection (`ocr_core.py`, `batch_extract.py`, `export_utils.py`):** Added `file_sha256`, `text_fingerprint`, and `confidence_summary` (`mean_confidence`, `min_page_confidence`, `low_confidence_pages`, `needs_arabic_repair_pages`, `method_counts`) in `ocr_core.extract()`; added advisory `duplicate_groups` detection (exact SHA-256 and normalized text fingerprint) in `batch_extract.py`; added `متوسط الثقة` column in Excel Summary export.
- **Verification & Manifest Integrity:** Unified version metadata to `8.2.0`, expanded `self_test.py` to 25 deterministic checks, and regenerated `SHA256.json` covering all 36 tracked files.

## 8.1.0 (2026-12-11)
- **Offline Advisory Document Classifier (`document_classifier.py`):** Added deterministic, offline rule-based document-type classification (`passport`, `kuwait_civil_id`, `residency_permit`, `commercial_license`, `invoice_receipt`, `bank_document`, `official_letter`, `general_document`) wired into `ocr_core.extract()`, `to_data_entry_intake()`, and `batch_extract.py` (`document_type_counts`) with `review_required: True` and `execution_authorized: False`.
- **Shadow Normalization & GCC Field Expansion (`ocr_core.py`):** Added `background_normalized` Gaussian-division shadow/illumination normalization pass in `ocr_image()` for unevenly lit camera scans; added `hijri_date_candidate` with range validation (`hijri_range_valid`), GCC phone prefixes (`+965/+966/+971/+974/+973/+968`), and `reference_number_candidate`.
- **Expanded Safe Export & Single-File CLI (`export_utils.py`, `ocr_core.py`, `batch_extract.py`):** Added `export_to_csv` (UTF-8-SIG with formula-injection neutralization), `export_to_markdown`, and automatic `الجداول_المستخرجة` sheet in `export_to_excel` when tables are present; added `--preflight` and `--export-json/--export-csv/--export-md/--export-xlsx/--export-docx` flags to `ocr_core.py` and `--export-csv/--export-md` to `batch_extract.py`.
- **Verification & Manifest Integrity:** Unified version strings to `8.1.0`, expanded `self_test.py` to 21 deterministic checks, and regenerated `SHA256.json` covering all 36 tracked files.

## 8.0.0 (2026-12-11)
- **Kuwait/GCC & Invoice Field Expansion (`ocr_core.py`, `advanced.py`):** Added `unified_number_candidate`, `residency_number_candidate`, `license_number_candidate`, `commercial_reg_candidate`, `tax_id_candidate`, suffix-currency `amount_candidate`, general Mod-97 `iban_candidate`, and Kuwait Civil ID Mod-11 + calendar validation (`_validate_kuwait_civil_id`), plus expanded Arabic/English `labeled_fields`.
- **OCR Accuracy & Arabic Pipeline (`ocr_core.py`, `document_intelligence.py`):** Added optional `clahe_denoise` and `adaptive_binarized` fallback passes when initial confidence is below threshold, morphological closing on ruled table borders with table dimension metadata, wired `mrz_icao9303` multi-format MRZ extraction into `ocr_core.extract()` and `to_data_entry_intake()`, and attached non-mutating `arabic_repair_suggestion` when Arabic integrity issues are detected.
- **Batch & Export Integration (`batch_extract.py`, `export_utils.py`):** Added `export_utils.py` (`export_to_json`, `export_to_excel` RTL `.xlsx` with `@` text formatting and formula-injection neutralization, `export_to_word` RTL `.docx`), and upgraded `batch_extract.py` with `recursive`, `preflight`, enhancement flags, and full CLI.
- **Audit & Version Unification:** Unified version metadata to `8.0.0`, eliminated PyMuPDF `fitz` deprecation warnings, expanded `self_test.py` to 17 deterministic checks, and regenerated `SHA256.json`.

## v7.8.0
- Added read-only `scripts/mrz_payload_preflight.py` (`execution_authorized: false`) and `mrz_payload_preflight_readonly` check.

## 7.7.0
- Added read-only `ocr_preflight.py` (`execution_authorized: false`) for size/dimension/DPI/PDF-page bounds checking before running Tesseract.
- Added `references/WORKFLOW_QUICK_REFERENCE.md` and `templates/` (`intake_sample.json`, `mrz_td1_td3_samples.json`).
- Expanded `self_test.py` to 13 deterministic checks and regenerated `SHA256.json`.

## 7.6.0 (2026-12-10)
- Added pure-Python `mrz_icao9303.py` providing multi-format ICAO 9303 MRZ parsing and check-digit validation (`TD1` 3×30 ID/residency cards, `TD2` 2×36 travel docs, `TD3` 2×44 passports, `MRV-A` 2×44 and `MRV-B` 2×36 visas), semantic/logical checks, and conservative advisory OCR-confusion repair diagnostics (`review_required: true`, `execution_authorized: false`).

## 7.5.0 (2026-12-10)
- Added pure-Python `arabic_text_integrity.py` and wired Arabic integrity checks and PDF page OCR verdicts into `ocr_core.extract()`.

## 7.4.0 (2026-12-09)
- Added package-wide `SHA256.json` cryptographic integrity manifest covering all tracked files.

## 7.3.0 (2026-12-09)
- Quoted `version: "7.3.0"` and `languages: "ar,en"`, folded `batch_extract.py::extract_directory_to_intake`, and added V6 standing policy alignment in `SKILL.md`.

## 7.0.0
- Standardized `SKILL.md` to concise bilingual format with explicit `Do NOT trigger for` boundaries and added `portable_guard.py` and `self_test.py`.
