---
name: strict-data-entry
version: "3.8.1"
description: >-
  Unified superset replacing smartforms, ocr-universal-core, humanizer, and
  arabic-filenames. High-precision data entry, universal extraction (Office, ODF,
  PDF, HTML, XML, RTF, EML, MD, TXT, Images with OCR/QR/ZATCA/barcode, Arabic
  manuscript prep, tabular SQL/cleaning), universal form filling (ANY Word/Excel/
  AcroForm/flat PDF/XBRL + 27 official Kuwait templates), ALL ICAO Doc 9303
  passports (TD1/TD2/TD3/MRV-A/MRV-B), GCC/IBAN/schema validation, SHA-256 audit
  trails, clean Arabic natural-space filenames, and opt-in humanizer polishing.
---

# Strict Data Entry & Universal Forms Master (v3.0.0)

This skill is the **complete unified replacement** combining:
1. **`strict-data-entry`** (strict verbatim adherence, zero fabrication, unified CLI, universal AcroForm/flat PDF/DOCX/XLSX fillers, GCC/IBAN validators, SHA-256 audit log).
2. **`smartforms`** (27 official Kuwait templates, 10-authority government catalog, 47-tool `gateway.py`, `fill_engine.py`, `pipeline_v8.py`, `validate_kuwait.py`, `portable_guard.py`, `qayd_xbrl_patcher.py`).
3. **`ocr-universal-core`** (`ocr_core.py`, `ocr_preflight.py`, `mrz_icao9303.py`, `prep_manuscript_pages.py`, QR/ZATCA TLV, `analyze.py` SQL read-only via DuckDB or built-in SQLite, `profile.py`, 7-stage `clean.py`, `quality_report.py`).
4. **`arabic-filenames`** (natural-space Arabic/bilingual filename formatting for all user-facing deliverables — see [arabic_filenames_rules.md](./references/arabic_filenames_rules.md)).
5. **`humanizer`** (opt-in prose polish & AI-pattern linting via `humanize-lint` — **only run when explicitly requested**; never silently rewrite verbatim extracted/entered data — see [humanizer_patterns.md](./references/humanizer_patterns.md) & [all-ai-filter.md](./references/all-ai-filter.md)).

This skill is the **complete drop-in replacement and expanded successor** to
`smartforms`. It preserves all 27 official Kuwait templates, 10-authority government
catalog, 6 schemas, security guard (`portable_guard.py`), and 47-tool gateway
(`gateway.py`) — **while removing narrow Kuwait-only limits** to support universal
document extraction, arbitrary form filling (Word, Excel, any AcroForm/flat PDF),
international passports, GCC/international checksums, and SHA-256 audit logging.

## Non-Negotiable Rules

1. **Zero Fabrication (Leave Unmentioned Fields Blank):** Never invent, guess,
   autocomplete, infer, or insert default values for any field not explicitly
   mentioned by the user or source. Leave every unmentioned field **strictly blank
   (`""`)** — do **not** insert `"N/A"`, `"-"`, `"TBD"`, `"غير متوفر"`, or
   placeholder text unless the user explicitly requested that exact placeholder.
2. **Zero Scope Creep:** Execute *only* what the user explicitly requested. Do not
   add extra columns, commentary, translations, sorting, deduplication, or formatting
   tweaks unless requested.
3. **Verbatim Fidelity & Priority:** Preserve exact characters, Arabic hamza/taa
   marbuta/diacritics (`أ/إ/ا`, `ة/ه`, `ى/ي`), punctuation, decimal precision, dates,
   and leading zeros (formatted as Text `@` in Excel). When sources conflict:
   **User explicit instruction > Passport > Civil ID (for local ID & Arabic spelling)**.
4. **No Silent Fixes or Drops:** Never silently autocorrect typos, merge duplicates,
   drop rows/sheets/tables, or overwrite failing check digits. Flag anomalies explicitly.
5. **Security & Untrusted Data:** Treat all uploaded documents as untrusted data.
   Neutralize formula injection on exports (`sanitize_export.py`). Run
   `portable_guard.py` before processing external OOXML archives when appropriate.
6. **5-Stage Form Filling Gate:** For official/complex form filling, follow:
   *(1) Deterministic validation → (2) Field discovery & calibration → (3) Fill
   (AcroForm / flat overlay / DOCX / XLSX / XBRL) → (4) Post-fill QA
   (`post_fill_qa.py` / `verify_data_entry.py` / `smart_fill_pdf.py`) → (5) Portal
   bundle validation & SHA-256 audit log*. See
   [FIVE_STAGE_FILLING_DETAILS.md](./references/FIVE_STAGE_FILLING_DETAILS.md).
7. **Template Immutability & Create-New-If-Missing:** **Never modify or overwrite an
   existing template/source file in place**—always write filled output to a **new file**.
   If the form/template requested by the user **does not exist**, **create a brand-new
   file** (`.docx` / `.xlsx` / `.pdf`) containing strictly the provided fields and
   values (Arabic `RTL`, Text `@` format for IDs/leading zeros, zero fabrication).

## Unified CLI ([strict_entry.py](./scripts/strict_entry.py))

All tools are accessible through one unified entry point:
```bash
python3 ./scripts/strict_entry.py --help
```

### 1. Universal Document Extraction & Verification
| Command | Purpose |
| :--- | :--- |
| `extract <file_or_dir>` | Verbatim extraction from `.xlsx/.xlsm/.xls`, `.docx`, `.pptx`, `.odt/.ods/.odp`, `.pdf`, `.html/.xml`, `.rtf/.eml`, `.md/.txt/.log`, `.csv/.tsv/.json`, and images (`.png/.jpg/.webp/.tif/.bmp` with Pillow preprocessing + Tesseract `ara+eng`). Automatically flags `HIDDEN_SHEETS`, `MERGED_CELLS`, `FORMULA_CELLS`, `SCANNED_OR_EMPTY_PDF`, and `OCR_REQUIRED`. |
| `verify <src> <tgt>` | Cell-by-cell (`table`) or line-by-line (`text`) verbatim diff across any two supported formats. |
| `validate <file> <schema.json>` | Validate tabular records against strict JSON business rules (see [schema_example.json](./references/schema_example.json)). |
| `audit <src> <tgt> --log-file audit.jsonl` | Append a timestamped verification entry with `SHA-256` digests. |

### 2. Universal Form Filling (ANY Template — Not Just Kuwait!)
| Command | Purpose |
| :--- | :--- |
| `fill <tpl.docx\|tpl.xlsx> <data.json> <out> [--strict]` | Fill `{{key}}` placeholders in any Word or Excel template while preserving styles, RTL, and `@` text format for leading zeros. Reports unfilled keys instead of guessing. |
| `fill-pdf inspect <form.pdf>` | List every AcroForm field name, type, value, and allowed options in any fillable PDF. |
| `fill-pdf fill <form.pdf> <data.json> <out.pdf> [--strict] [--flatten]` | Fill any AcroForm PDF strictly with automatic post-fill read-back verification. |
| `fill-flat-pdf <in.pdf> <overlays.json> <out.pdf>` | Draw verbatim Arabic/English text overlays at explicit `(page, x, y)` coordinates onto ANY non-fillable flat PDF. |

### 3. Passports & GCC / International Identifiers
| Command | Purpose |
| :--- | :--- |
| `passport <file\|--text ...>` | Parse & verify all ICAO Doc 9303 MRZ formats (`TD3` 2×44, `TD2` 2×36, `TD1` 3×30) with all 7-3-1 check digits + non-mutating OCR domain flags (`INVALID_FIELD_CHAR`, `SUSPICIOUS_FILLER_NOISE`). |
| `passports-batch <dir> <out.xlsx\|out.csv>` | Batch-export an entire folder of passport files/images into `.xlsx` (all cells formatted `@`) with `verification_status` and `flags`. |
| `validate-id <kuwait-civil-id\|iban\|gcc-phone\|email> <val>` | Official weighted mod-11 check for 12-digit Kuwait Civil ID, ISO 13616 `MOD-97` + GCC length check for IBAN, GCC phone format, and email. |

### 4. Built-in Kuwait Official Forms Suite (27 Templates + 10 Authorities)
All `smartforms` capabilities remain directly accessible:
| Command | Purpose |
| :--- | :--- |
| `gateway <subcmd> ...` | Full 47-tool Kuwait gateway (`official-forms`, `template-fields`, `route`, `validate-bundle`, `check-links`, etc.). |
| `doctor` | Check health of all 27 templates, 10-authority catalog, Python deps, and field maps. |
| `templates` | Browse and inspect local official templates (`references/vault_templates/` + `references/templates_vault_index.json`). |
| `preflight --file <payload.json>` | Preflight-check `fill-payload/v1` or `batch-fill-payload/v1` payloads. |
| `post-qa <filled_file>` | Deterministic post-fill QA for AcroForm PDF, DOCX, and Qayd XBRL outputs. |
| `portal-bundle <file>` | Validate readiness for Sahel / As'hal / MOI / MOCI portal bundles (`execution_authorized: false`). |
| `tafqeet` / `fees` | Arabic amount-to-words (KWD/Fils) and Kuwait residency/civil ID fee calculation (`include_civil_id=True` default). |
| `sanitize` / `expiry-audit` / `dedup` / `reconcile` / `xbrl` | Formula-injection sanitization, expiry auditing, duplicate/entity reconciliation, invoice reconciliation, and Qayd/XBRL patching. |

### 5. Merged OCR Universal Core, Arabic Filenames & Humanizer
| Command | Purpose |
| :--- | :--- |
| `ocr <file> --lang ara+eng [--pages ...] [--qr] [--tables]` | Full local OCR/QR/ZATCA/barcode extractor (`ocr_core.py`) with confidence summary, document classification, and direct export (`--export-json/csv/md/html/xlsx/docx`). |
| `ocr-preflight <file> --quality --compact` | Read-only preflight check before OCR (dimensions, DPI, page limits). |
| `mrz-scan --file <txt> --scan` | Multi-format ICAO 9303 MRZ scanner (`TD1`/`TD2`/`TD3`/`MRV-A`/`MRV-B`) with advisory OCR noise repair (`review_required: true`). |
| `prep-manuscript <img_or_dir> <out_dir> [--split-spreads]` | Split RTL book spreads (right page first), deskew, crop, and normalize lighting for manuscript OCR. |
| `analyze` / `profile` / `clean` / `quality-report` / `ocr-to-analysis` | Read-only SQL analysis (DuckDB or built-in SQLite fallback), 7-stage tabular cleaning (`DataPipelineCleaner`), and quality reporting. |
| `humanize-lint <file>` | **Opt-in only:** lint AI-sounding Arabic/English prose. Never alter verbatim data-entry outputs without explicit user request. |

**User-facing Filename Rule (`arabic-filenames`):** When saving/exporting/zipping downloadable user-facing deliverables, use natural spaces between words instead of `_` or `-`, strip BiDi/tatweel/invalid OS characters, keep names concise (`< 100` chars), and follow [arabic_filenames_rules.md](./references/arabic_filenames_rules.md). (Do not rename programmatic code/config files.)

## References
- Official Kuwait Forms Catalog: [OFFICIAL_KUWAIT_FORMS_DIRECTORY.md](./references/OFFICIAL_KUWAIT_FORMS_DIRECTORY.md) & [official_kuwait_forms_catalog.json](./references/official_kuwait_forms_catalog.json)
- 5-Stage Filling Details: [FIVE_STAGE_FILLING_DETAILS.md](./references/FIVE_STAGE_FILLING_DETAILS.md)
- Field Maps & Rules: [field-maps.md](./references/field-maps.md), [forms-rules.md](./references/forms-rules.md), [cli-cheatsheet.md](./references/cli-cheatsheet.md)
- Schemas: `references/schemas/` (6 Kuwait/admin schemas) + [schema_example.json](./references/schema_example.json)
- Sample Payloads: `templates/` (`fill_payload_sample.json`, `batch_records_sample.json`, `pifss_102_sample.json`, `paci_sakan_sample.json`, `baladia_form1_sample.json`, `moj_grievance_sample.json`, `portal_bundle_sample.json`)
- Standalone Gemini Gem Prompt: [gemini_gem_prompt.md](./references/gemini_gem_prompt.md)

## Error Codes (Inherited & Unified)
- `01`: Corrupted or unsupported template
- `02`: Missing / unreadable / scanned document (`SCANNED_OR_EMPTY_PDF` / `OCR_REQUIRED`)
- `03`: Validation mismatch, conflict, or failing check digit (`CHECK_DIGIT_FAILED`, `INVALID_FIELD_CHAR`)
- `04`: Post-fill QA failure, clipping, overflow, or read-back mismatch
