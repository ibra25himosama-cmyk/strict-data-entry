# ocr-universal-core — المرجع التفصيلي للأوامر والوحدات

## المسار ج: الربط المباشر بين مخرجات OCR وأدوات التحليل والتنظيف (`scripts/ocr_to_analysis.py`)

يربط `scripts/ocr_to_analysis.py` مخرجات `ocr_core.py` و`batch_extract.py` (سواء بصيغة JSON أو CSV/XLSX المصدّرة) مباشرةً بأدوات التحليل والتنظيف مع حماية الأصفار البادئة ودقة KWD ووسوم `review_required: true` و`execution_authorized: false`:
```bash
# تحويل مخرجات OCR (والجداول المستخرجة) إلى CSV جاهز للتحليل
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action export-csv --out-csv ocr_fields.csv

# فحص إحصائي مباشر لمخرجات OCR
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action profile

# تنظيف مخرجات OCR وتوليد تقرير جودة عربي
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action clean --output-dir cleaned_ocr --lang ar

# استعلام DuckDB SQL للقراءة فقط مباشرةً فوق مخرجات OCR
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/ocr_to_analysis.py --input ocr_out.json --action query --sql "SELECT field_type, COUNT(*) AS cnt FROM ocr_out_fields GROUP BY field_type ORDER BY cnt DESC"
```

## الأدوات والملفات الرئيسية

| الملف | الوظيفة |
| :--- | :--- |
| `ocr_core.py` | نقطة الدخول الرئيسية لـ OCR (CLI وAPI)، تحديد الصفحات `--pages`، الحقول الكويتية والخليجية، تحليل QR (ZATCA TLV)، نسبة الخط `script_profile`، تشخيص الانتهاء، معاينة الحجب، ملخص الثقة والبصمات، والتصنيف والتصدير المباشر |
| `document_classifier.py` | مصنّف استشاري محلي لنوع المستند (`passport`, `kuwait_civil_id`, `residency_permit`, `commercial_license`, `invoice_receipt`, `bank_document`, `official_letter`, `general_document`) |
| `mrz_icao9303.py` | محلل ومدقق ICAO 9303 MRZ متعدد الصيغ (`TD1/TD2/TD3/MRV-A/MRV-B`) مع فحوصات منطقية ومرشحات إصلاح ضوضاء OCR استشارية |
| `document_intelligence.py` | استخراج `TD3 MRZ`، تصحيح الاتجاه، `QR`، والشبكات المسطرة |
| `advanced.py` | تصحيح الميلان (`deskew`)، إعادة إسقاط الإحداثيات، الحقول المعنونة (`labeled_fields`)، الجداول غير المسطرة، والباركود |
| `batch_extract.py` | المعالجة الدفعية لمجلد صور/PDF (`--recursive`، `--glob`، `--max-files`، `--fail-fast`، فحص مسبق، إحصاء أنواع المستندات وتنبيهات الانتهاء، كشف التكرار `duplicate_groups`، وتصدير مباشر) |
| `export_utils.py` | تصدير آمن إلى `JSON` و`CSV` (UTF-8-SIG) و`Markdown` و`HTML` (تقرير تدقيق RTL محمي ضد XSS) و`Excel (.xlsx)` RTL و`Word (.docx)` RTL |
| `scripts/ocr_to_analysis.py` | جسر الربط المباشر بين مخرجات OCR (`extract`/`intake`/`batch`) ومحرك DuckDB SQL وأدوات الفحص والتنظيف وتقارير الجودة |
| `scripts/analyze.py` | محرك DuckDB SQL محلي للقراءة فقط لفحص المخططات والاستعلامات متعددة الملفات والملخصات الإحصائية والتصدير الآمن |
| `scripts/profile.py` | أداة فحص وتوصيف الجداول عبر 14 صيغة آمنة (مع حظر pickle) |
| `scripts/clean.py` | مسار `DataPipelineCleaner` ذو المراحل السبع (`execute`، `run_on_directory`، `build_artifacts`، `save_artifacts`) |
| `scripts/quality_report.py` | محول ملف `audit.json` إلى تقرير جودة Markdown بثلاث لغات (`ar`, `en`, `zh`) |
| `deep_ocr.py` | استرداد الأسطر الاختياري (`--deep`) |
| `quality_round5.py` / `quality_round4.py` | فرز جودة الصورة (واضحة/ضبابية/تباين منخفض/ضوضاء/فارغة) |
| `handwriting_round6.py` / `handwriting_round10.py` | قراءة اختيارية محدودة للأرقام اللاتينية المعزولة بخط اليد |
| `portable_guard.py` | بوابة أمان المسارات والأرشيف الموحّدة (v8) مع التحقق من التسمية العربية وحماية Zip Slip/Symlinks/Zip Bombs |
| `arabic_text_integrity.py` | فحص أشكال العرض العربية-B ورموز BiDi الخفية وإصلاح الترتيب البصري قبل NFKC وبوابة جودة صفحات PDF |
| `ocr_preflight.py` | فحص مسبق للقراءة فقط (`100 MiB`، `20 MP`، `50` صفحة، DPI/جودة اختيارية) قبل تشغيل Tesseract (`execution_authorized: false`) |
| `scripts/mrz_payload_preflight.py` | فحص قراءة فقط لأبعاد أسطر ICAO 9303 (TD1/TD2/TD3) |
| `self_test.py` | اختبار ذاتي حتمي (39 فحصاً) لمحركات OCR وMRZ وQR والتصدير وبوابة الأمان وصندوق SQL والتنظيف وجسر الربط وسلامة `SHA256.json` |

## المراجع والقوالب والأصول الداخلية
- `references/WORKFLOW_QUICK_REFERENCE.md`: دليل سريع لأوامر OCR وMRZ وDuckDB SQL والتنظيف وجسر الربط.
- `references/cleaning_strategies.md`: دليل استراتيجيات التنظيف والترميز.
- `assets/clean_config.example.json`: مثال جاهز لإعدادات `DataPipelineCleaner`.
- `templates/intake_sample.json`: نموذج جاهز لصيغة `data-entry-master/intake/v1`.
- `templates/mrz_td1_td3_samples.json`: عينات مرجعية لصيغتي TD1 وTD3 للتحقق السريع.

## التكامل مع إدخال البيانات والمعالجة الدفعية
- استخدم `ocr_core.to_data_entry_intake(result)` أو الخيار `--to-data-entry` في سطر الأوامر لتحويل مخرجات الاستخراج متعددة الصفحات إلى صيغة `data-entry-master/intake/v1`.
- استخدم `batch_extract.py` للمعالجة الدفعية لمجلد كامل مع التصفية وكشف التكرار والتصدير الاختياري:
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 -B batch_extract.py INPUT_DIR --recursive --glob "*.pdf" --max-files 50 --export-html audit.html --export-xlsx out.xlsx --export-csv out.csv --export-md out.md --export-docx out.docx
  ```

## التحقق الذاتي وسجل التغييرات
- لتشغيل الاختبار الذاتي الحتمي من جذر المهارة:
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 -B self_test.py
  ```
- راجع `INTEGRATION.md` لأمثلة الدمج، و`RELEASE_NOTES.md` لتاريخ الإصدارات السابقة.

## التوافق مع سياسة المستخدم الدائمة (V6)
- النتيجة أولاً وبعربية فصحى واضحة ومباشرة دون حشو أو مقدمات غير مطلوبة، مع بدء أي تحذير بـ `تنبيه:`.
- الصدق التحققي الصارم: عدم ادّعاء تنفيذ فحوصات أو تعديلات لم تُنفّذ فعلياً، وتمرير `-B` دائماً عند تشغيل بايثون لمنع توليد `__pycache__`.
- الحفاظ على الملفات الأصلية، وطلب إذن صريح قبل أي حذف نهائي أو مشاركة خارجية.


---

## المسار ب: التحليل الجدولي السريع (DuckDB SQL) وتنظيف البيانات (DataPipelineCleaner)

> **ملاحظة اعتمادية اختيارية (`duckdb`):** يستخدم `scripts/analyze.py` وخيار `--action query` في `scripts/ocr_to_analysis.py` محرك `duckdb` عند توفره، مع **بديل SQLite مدمج للقراءة فقط** يعمل تلقائياً عند غياب `duckdb`؛ كما تعمل أوامر `profile` و`clean` و`quality_report` ومسار OCR بالكامل بدونها.

1. **التحليل عبر DuckDB SQL للقراءة فقط (`scripts/analyze.py`):**
   - فحص المخطط أولاً (مع `--all-varchar` لحفظ الأصفار البادئة):
     ```bash
     PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/analyze.py --files "<path/to/data.xlsx>" --action inspect --all-varchar
     ```
   - تشغيل استعلام SQL للقراءة فقط (يدعم `JOIN` بين عدة ملفات والتصدير عبر `--output-file out.csv|.json|.md`):
     ```bash
     PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/analyze.py --files "<path/to/data.xlsx>" --action query --sql "SELECT category, COUNT(*) AS cnt, AVG(amount) AS avg_amount FROM Sheet1 GROUP BY category ORDER BY cnt DESC"
     ```
   - ملخص إحصائي سريع:
     ```bash
     PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/analyze.py --files "<path/to/data.xlsx>" --action summary --table Sheet1
     ```

2. **الفحص المسبق والتنظيف ذو المراحل السبع وتقارير الجودة (`scripts/profile.py` و`scripts/clean.py` و`scripts/quality_report.py`):**
   - افحص الملف أولاً عبر `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/profile.py <file>` (يدعم 14 صيغة آمنة: `.csv`, `.tsv`, `.xlsx`, `.xls`, `.json`, `.parquet`, `.feather`, `.html`, `.htm`, `.xml`, `.yaml`, `.yml`, `.db`, `.sqlite`, `.sqlite3` ويحظر `.pkl`/`.pickle`).
   - اختر قواعد الأعمدة المناسبة: `"iqr"` للمقاييس الطبيعية، `"percentile"` أو `"none"` للمبالغ المالية طويلة الذيل، `"str"` للمعرّفات (الرقم المدني/الهاتف/الآيبان)، وافصل `semantic_rules` عن `missing_rules` (مثل `-999`).
   - نفّذ التنظيف عبر `DataPipelineCleaner`:
     ```python
     from scripts.clean import DataPipelineCleaner

     cleaner = DataPipelineCleaner()
     cleaned_df, audit = cleaner.execute(
         file_path="data.xlsx",
         schema_rules={"age": "int", "amount_kwd": "float", "civil_id": "str"},
         semantic_rules={"age": {"invalid": [-5, -1], "suspicious": [150]}},
         missing_rules={"amount_kwd": {"sentinel": [-999]}},
         outlier_rules={"age": {"method": "iqr"}, "amount_kwd": {"method": "none"}},
         round_decimals=None,
     )
     bundle = cleaner.build_artifacts(cleaned_df, audit, source_stem="data")
     cleaner.save_artifacts(bundle, output_dir="cleaned_data/", source_stem="data", overwrite=False)
     ```
   - راجع `audit["retention_rate_pct"]` (نبّه إذا كان `< 90%`) وأنشئ تقرير جودة Markdown عبر `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/quality_report.py <audit.json> --lang ar` (يدعم `ar` و`en` و`zh`).
