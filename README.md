# strict-data-entry v3.0.0

[![CI](https://github.com/ibra25himosama-cmyk/strict-data-entry/actions/workflows/ci.yml/badge.svg)](https://github.com/ibra25himosama-cmyk/strict-data-entry/actions/workflows/ci.yml)

**البديل الموحّد والشامل** لـ `smartforms` و`ocr-universal-core` و`humanizer` و`arabic-filenames` داخل مهارة واحدة جاهزة للاستخدام في **Antigravity** و**Gemini CLI**.

## المهارات المدمجة
| المكون | الوصف |
| :--- | :--- |
| **`strict-data-entry`** | إدخال بيانات حرفي بدون تخمين أو تجاوز، تعبئة أي نموذج (`DOCX`/`XLSX`/`AcroForm PDF`/`Flat PDF`)، فاحصو البطاقة المدنية الكويتية و`IBAN` والهواتف الخليجية، وسجل تدقيق `SHA-256`. |
| **`smartforms`** | `27` قالباً كويتياً رسمياً + دليل `10` جهات حكومية + بوابة `gateway.py` (47 أداة) + `fill_engine.py` + `pipeline_v8.py` + `payload_preflight.py` + `post_fill_qa.py` + `portal_bundle_validator.py` + `qayd_xbrl_patcher.py`. |
| **`ocr-universal-core`** | `ocr_core.py` (OCR/QR/ZATCA TLV/Barcode)، `mrz_icao9303.py` (`TD1`/`TD2`/`TD3`/`MRV-A`/`MRV-B`)، تهيئة صفحات المخطوطات (`RTL`)، تحليل SQL للقراءة فقط (`DuckDB`/SQLite)، وتنظيف البيانات من 7 مراحل. |
| **`arabic-filenames`** | قواعد وسكربت `rename_arabic.py` لتوحيد أسماء الملفات العربية والمزدوجة بمسافات طبيعية. |
| **`humanizer`** | فاحص تنقيح النصوص العربية والإنجليزية `humanizer_lint.py` (**اختياري عند الطلب فقط** — لا يعدّل البيانات الحرفية تلقائياً). |

## التثبيت السريع
```bash
git clone https://github.com/ibra25himosama-cmyk/strict-data-entry.git ~/.gemini/config/skills/strict-data-entry
pip install -r ~/.gemini/config/skills/strict-data-entry/requirements.txt
pip install pdfplumber openpyxl python-docx python-pptx xlrd defusedxml pypdf reportlab arabic-reshaper python-bidi pymupdf Pillow
```
> لقراءة الصور والمخطوطات الممسوحة: `sudo apt-get install -y tesseract-ocr tesseract-ocr-eng tesseract-ocr-ara`

## أوامر الواجهة الموحّدة (`scripts/strict_entry.py`)
```bash
python3 scripts/strict_entry.py --help
python3 scripts/strict_entry.py doctor
python3 scripts/strict_entry.py extract input.xlsx --format csv --output out.csv
python3 scripts/strict_entry.py verify source.xlsx target.csv
python3 scripts/strict_entry.py fill template.docx data.json output.docx --strict
python3 scripts/strict_entry.py fill-pdf inspect form.pdf
python3 scripts/strict_entry.py fill-pdf fill form.pdf data.json filled.pdf --strict
python3 scripts/strict_entry.py fill-flat-pdf blank.pdf overlays.json out.pdf
python3 scripts/strict_entry.py passport passport.png --json-report
python3 scripts/strict_entry.py passports-batch ./passports ./out.xlsx
python3 scripts/strict_entry.py ocr input.pdf --lang ara+eng --qr
python3 scripts/strict_entry.py ocr-preflight input.pdf --quality --compact
python3 scripts/strict_entry.py mrz-scan --file ocr.txt --scan
python3 scripts/strict_entry.py prep-manuscript ./pages ./out_pages --split-spreads
python3 scripts/strict_entry.py validate data.csv references/schema_example.json
python3 scripts/strict_entry.py validate-id kuwait-civil-id 290051200018
python3 scripts/strict_entry.py validate-id iban KW81CBKU0000000000001234560101
python3 scripts/strict_entry.py rename "إشعارات_خصم-نوفمبر2026.pdf"
python3 scripts/strict_entry.py gateway official-forms --local-only
python3 scripts/strict_entry.py audit source.csv target.csv --log-file audit.jsonl
python3 scripts/strict_entry.py local-ai status
python3 scripts/strict_entry.py local-ai --profile balanced pipeline form.pdf --fields civil_id,iban,expiry_date,notes --arabize --glossary kuwait --localize-keys notes --cross-check -o data.json
python3 scripts/strict_entry.py local-ai extract-and-fill form.pdf template.docx filled.docx --fields civil_id,iban,notes --arabize --glossary kuwait
python3 scripts/strict_entry.py local-ai batch ./incoming ./extracted --fields civil_id,iban,notes --resume --fallback-tesseract
python3 -B tests/test_suite.py
```

## لوحة البحث التفاعلية
افتح ملف [`dashboard.html`](./dashboard.html) مباشرة في أي متصفح للبحث في جميع الأوامر والقوالب الكويتية الـ 27 ونسخ أي أمر بنقرة واحدة.
