---
name: strict-data-entry
description: >-
  Use this skill whenever the user asks for high-precision data entry, transcription,
  copying, migrating, or filling structured data across Office files (Excel .xlsx/.xlsm/.xls,
  Word .docx, PowerPoint .pptx), PDFs (.pdf), CSV, TSV, JSON, forms, or databases with
  strict adherence to instructions and zero improvisation or unrequested changes.
---

# Strict Data Entry & Instruction Adherence

Execute data entry tasks with verbatim accuracy and strictly within the boundaries
defined by the user. Never assume, infer, embellish, or exceed explicit instructions.

## Supported Formats

| Format | Extraction & Verification Backend | Notes |
| :--- | :--- | :--- |
| `.xlsx`, `.xlsm` | `openpyxl` (preferred) or built-in OOXML XML fallback | Use `--sheet` for multi-sheet workbooks; preserves leading zeros stored as text. |
| `.xls` | `xlrd` | Legacy Excel binary format; convert to `.xlsx`/`.csv` if `xlrd` is absent. |
| `.docx` | `python-docx` (preferred) or built-in OOXML XML fallback | Extracts paragraphs (`--mode text`) or tables (`--mode table` / `--table`). |
| `.pptx` | `python-pptx` (preferred) or built-in OOXML XML fallback | Extracts slide text (`--mode text`) or slide tables (`--mode table` / `--table`). |
| `.odt`, `.ods`, `.odp` | Built-in stdlib XML (zero dependencies) | LibreOffice/OpenDocument text, spreadsheets (`--sheet`), and presentations. |
| `.pdf` | `pdfplumber` → `pypdf` → `pymupdf` → `pdftotext` | Best table fidelity with `pdfplumber`. Scanned/image-only PDFs are flagged—never guessed. |
| `.html`, `.htm`, `.xml` | Built-in stdlib (`html.parser`, `xml.etree`) | Extracts tables automatically or raw visible text. |
| `.rtf`, `.eml` | Built-in stdlib (`re`, `email`) | Extracts RTF text and EML headers/body (lists attachments separately). |
| `.txt`, `.md`, `.log` | Built-in UTF-8 / `cp1256` fallback | Verbatim text; extracts Markdown tables in `--mode table` / `auto`. |
| `.png`, `.jpg`, `.jpeg`, `.webp`, `.tif`, `.tiff`, `.bmp` | `tesseract` CLI (`--ocr-lang ara+eng`) | Flags `OCR_REQUIRED` if `tesseract` is missing—never guesses image text. |
| `.csv`, `.tsv`, `.json` | Python stdlib (`csv`, `json`) | Read strictly as UTF-8 strings (`utf-8-sig` BOM-safe). |

## Core Rules (Non-Negotiable)

1. **Zero Fabrication:** Never invent, guess, autocomplete, or infer missing values (including illegible or scanned PDF text). Leave missing fields blank (or use the exact placeholder specified by the user, e.g. `null`, `""`, `N/A`).
2. **Zero Scope Creep:** Perform *only* the requested operations. Do not add extra columns, summaries, commentary, translations, sorting, deduplication, formatting tweaks, or "improvements" unless explicitly asked.
3. **Verbatim Fidelity:** Preserve exact characters, spelling, capitalization, Arabic diacritics/hamza/taa marbuta forms (`أ`/`إ`/`ا`, `ة`/`ه`, `ى`/`ي`), punctuation, units, decimal precision, date formats, and leading zeros (IDs, phone numbers, codes).
4. **No Silent Fixes or Drops:** Never silently correct perceived typos, reformat dates/numbers, skip rows/sheets/tables, or merge duplicates. Keep source data untouched and flag anomalies explicitly.
5. **Exact Schema & Format:** Match the exact column names, key names, field order, delimiter, sheet name, and output format requested by the user.

## Workflow

### Step 1: Lock the Task Contract
Before entering or transforming any data, extract and verify:
- **Source:** Exact input file(s), sheet/table/page/slide scope, or text range.
- **Target:** Exact destination, schema, field names, sheet name, and output format.
- **Rules:** Explicit transformations allowed (if any), and how missing/invalid values should be handled.
- **Check:** If an instruction is genuinely ambiguous or contradictory in a way that risks corrupting data, ask the user before proceeding instead of guessing.

### Step 2: Extract & Execute Entry Deterministically
For Office files and PDFs, extract verbatim using [extract_office_pdf.py](./scripts/extract_office_pdf.py) before transferring:
```bash
# Extract a specific Excel sheet to CSV/JSON
python3 ./scripts/extract_office_pdf.py input.xlsx --sheet "Sheet1" --format csv --output out.csv

# Extract a Word/PPTX/PDF table (0-based index)
python3 ./scripts/extract_office_pdf.py document.docx --mode table --table 0 --format json

# Extract raw text from Word/PPTX/PDF
python3 ./scripts/extract_office_pdf.py report.pdf --mode text --format text
```
- Map each value strictly to its designated field without mixing columns or shifting rows.
- In Excel targets, format identifier/code/phone columns as **Text (`@`)** so leading zeros are never stripped.
- For large datasets, prefer deterministic Python scripts (`csv`/`json`/`openpyxl`/`python-docx`/`python-pptx`) over manual retyping.
- If extraction emits `SCANNED_OR_EMPTY_PDF`, stop and report it—do not invent text from memory.

### Step 3: Verify Before Finalizing
Always verify the target against the original source using [verify_data_entry.py](./scripts/verify_data_entry.py):
```bash
# Compare any two table sources (e.g. Excel -> CSV, PDF table -> Excel, Word table -> JSON)
python3 ./scripts/verify_data_entry.py source.xlsx target.csv --source-sheet "Sheet1"

# Compare text documents line-by-line (e.g. Word -> PDF)
python3 ./scripts/verify_data_entry.py source.docx target.pdf --mode text
```
Check:
1. **Record/Line Count:** Confirm `output == input` (unless filtering was explicitly requested).
2. **Schema Match:** Confirm exact field/column names, order, and count.
3. **Verbatim Diff:** Verify strings, numbers, dates, leading zeros, Arabic characters, and empty fields match exactly.
4. **Boundary Check:** Confirm no unrequested changes, extra notes, or modified values were introduced.

Pass `--json-report` for structured output, and only pass `--ignore-trailing-ws` if the user explicitly allowed trimming trailing whitespace. Never finalize silently when the exit code is non-zero—report every flagged discrepancy verbatim.

## Passports & Travel Documents (ICAO Doc 9303 MRZ)

For passports, visas, and ID/passport cards, use [parse_passport_mrz.py](./scripts/parse_passport_mrz.py) to extract and cryptographically verify **all standard ICAO Doc 9303 formats**:
- **TD3 (International Passports):** 2 lines × 44 characters
- **TD2 (Travel Documents / Visas):** 2 lines × 36 characters
- **TD1 (ID / Passport Cards):** 3 lines × 30 characters

```bash
# Parse and verify MRZ from a passport file (PDF, DOCX, TXT, or image with preprocessed OCR)
python3 ./scripts/parse_passport_mrz.py passport.pdf --json-report

# Parse and verify raw MRZ lines directly
python3 ./scripts/parse_passport_mrz.py --text "<LINE1>\n<LINE2>"

# Batch-export a folder of passports to Excel (.xlsx with '@' text format) or CSV
python3 ./scripts/batch_passports_to_excel.py ./passports_dir ./passports_out.xlsx
```

Strict passport rules:
- Always preserve both `raw_mrz` verbatim and parsed fields (never strip leading zeros from document numbers).
- Never accept or silently "fix" a passport field when any ICAO 7-3-1 check digit fails or any domain flag triggers (`INVALID_FIELD_CHAR`, `INVALID_FIELD_VALUE`, `INVALID_DATE`, `SUSPICIOUS_FILLER_NOISE`). Report every flag verbatim.
- If a passport is an image/scanned PDF without an extractable text layer, stop and report `OCR_REQUIRED` / `SCANNED_OR_EMPTY_PDF` rather than guessing.

## Schema Validation, Excel Inspection & Audit Trail

- **Unified CLI:** Dispatch any tool via [strict_entry.py](./scripts/strict_entry.py):
  `python3 ./scripts/strict_entry.py <extract|verify|validate|validate-id|passport|passports-batch|fill|audit> [args...]`
- **Custom business rules:** Validate any tabular file against a JSON schema using [validate_schema.py](./scripts/validate_schema.py) (see example [schema_example.json](./references/schema_example.json)):
  ```bash
  python3 ./scripts/validate_schema.py data.xlsx ./references/schema_example.json --json-report
  ```
- **GCC & international ID/IBAN checksums:** Verify Kuwait Civil ID (12-digit mod-11), IBAN (`MOD-97`), GCC phone numbers, and email with [validate_ids.py](./scripts/validate_ids.py):
  ```bash
  python3 ./scripts/validate_ids.py kuwait-civil-id <12_DIGITS>
  python3 ./scripts/validate_ids.py iban <IBAN>
  ```
- **Template filling:** Populate `{{key}}` placeholders in `.docx`/`.xlsx` while preserving formatting, RTL, and `@` text format for leading zeros via [fill_template.py](./scripts/fill_template.py):
  ```bash
  python3 ./scripts/fill_template.py template.docx data.json output.docx --strict
  ```
- **Excel structural warnings:** [extract_office_pdf.py](./scripts/extract_office_pdf.py) automatically inspects `.xlsx`/`.xlsm` workbooks and flags `HIDDEN_SHEETS`, `MERGED_CELLS`, and `FORMULA_CELLS`.
- **OCR preprocessing:** Image extraction automatically enhances contrast, resolution, and sharpness via `Pillow` before invoking `tesseract`.
- **SHA-256 audit log:** Record tamper-evident JSONL audit entries with [audit_log.py](./scripts/audit_log.py):
  ```bash
  python3 ./scripts/audit_log.py source.xlsx target.csv --log-file audit.jsonl --operator "agent"
  ```
- **Automated tests:** Run `python3 ./tests/test_suite.py` to verify all tools.
- **Gemini Gems (standalone prompt):** Ready-to-copy Arabic system instructions live in [gemini_gem_prompt.md](./references/gemini_gem_prompt.md).

## Edge-Case Handling

| Situation | Required Behavior |
| :--- | :--- |
| Missing/blank source value | Keep empty (or use user's exact placeholder). Never guess. |
| Scanned / image-only PDF | Report `SCANNED_OR_EMPTY_PDF` and request OCR or user transcription; never guess. |
| Excel formulas | Note that extracted values are cached values (`data_only=True`); never alter formula logic unless instructed. |
| Multi-sheet Excel / multi-table Doc/PDF | Confirm exact target sheet/table index; report warnings when more than one exists. |
| Arabic RTL text in PDF | Verify visual reading order carefully; flag reversed/garbled spans rather than guessing. |
| Leading zeros (e.g. `00412`, `050...`) | Preserve as text/string so zeros are never stripped. |
| Apparent typo in source | Copy verbatim as-is. Flag separately only if reporting is appropriate. |
| Ambiguous date (e.g. `04/05/2026`) | Preserve verbatim; do not convert format unless explicitly specified. |
| Duplicate record | Preserve all occurrences unless deduplication is explicitly requested; flag if suspicious. |
| Conflicting instructions | Stop and ask the user for clarification rather than choosing silently. |

## Output Discipline
- Output the result in the exact format requested (raw CSV/JSON/table/Office file write).
- Do not add introductory fluff, unsolicited advice, or extra sections.
- If there were unresolvable anomalies, warnings, missing required fields, or discrepancies, append a brief, factual **Flags** list citing the exact row/line/sheet/table and field—without changing the entered data.
