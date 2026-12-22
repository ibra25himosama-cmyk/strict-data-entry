# سجل الإصدارات (CHANGELOG)

## v3.8.1 — 2026-12-22
- تشديد القاعدة الأولى (**Rule 1**) في `SKILL.md` و`references/gemini_gem_prompt.md`: **عدم إدخال أي بيانات لم يتم ذكرها وتركها فارغة تماماً (`""`)**، ومنع وضع أي رموز افتراضية مثل `N/A` أو `-` أو `TBD` أو `غير متوفر` إلا إذا طلبها المستخدم صراحةً.

## v3.8.0 — 2026-12-22
- إضافة قاعدة إلزامية جديدة (**Rule 7**) في `SKILL.md` و`references/gemini_gem_prompt.md`: **عدم تعديل أو استبدال القالب الأصلي أبداً**، و**إنشاء ملف جديد نظيف تلقائياً** إذا كان النموذج المراد تعبئته غير موجود (بدون اختلاق أي قيمة).
- تفعيل الحماية البرمجية في `scripts/fill_template.py`:
  - رفض الكتابة فوق القالب الأصلي (`TEMPLATE_OVERWRITE_BLOCKED`).
  - إنشاء ملف `.docx` أو `.xlsx` جديد (`RTL` وتنسيق نصي `@` لحفظ الأصفار البادئة) تلقائياً عند عدم وجود ملف القالب.

## v3.7.0 — 2026-12-22
- إضافة أداة المقارنة حسب المفتاح `scripts/key_diff.py` (`key-diff` — مستوحاة من `simonw/csv-diff`) لمقارنة أي ملفين جدوليّين حتى عند تغيّر ترتيب الصفوف، مع رصد المضاف والمحذوف والمعدّل والمفاتيح المكررة.
- إضافة أداة كشف التشابه والتكرار الذكي `scripts/fuzzy_dedup.py` (`fuzzy-dedup` — تدعم `RapidFuzz` أو بديل `difflib` المدمج) لرصد الأسماء المتشابهة عربياً وإنجليزياً دون أي تعديل أو حذف صامت.
- إضافة `key-diff` و`fuzzy-dedup` إلى لوحة `dashboard.html` وتوسيع الاختبارات الآلية إلى `17` اختباراً ناجحاً.

## v3.6.0 — 2026-12-22
- إضافة مدقق ومولّد وفاحص رموز **ZATCA / Fatoora QR** (`scripts/zatca_qr.py` / `zatca-qr`) بدون اعتماديات خارجية: `encode`، `decode`، `lint` مع التحقق من طول البايتات للنص العربي (UTF-8)، رقم الضريبة (15 رقماً يبدأ وينتهي بـ 3)، صيغة ISO-8601، كشف الترميز المزدوج، ومطابقة ضريبة القيمة المضافة مع الإجمالي.
- إضافة بديل اختياري لـ **`camelot`** (`lattice` ثم `stream`) في `extract_office_pdf.py` لاستخراج جداول PDF الصعبة عند غياب جداول `pdfplumber`.
- إضافة `zatca-qr` إلى لوحة `dashboard.html` وتوسيع الاختبارات الآلية إلى `16` اختباراً ناجحاً.

## v3.5.0 — 2026-12-22
- إضافة أداة `scripts/gcc_pii.py` (`gcc-pii`) مستوحاة من `presidio-gulf` لتطبيع الأرقام العربية الهندية (`٠-٩` / `۰-۹`) ورصد وإخفاء البيانات الخليجية الحساسة (البطاقة المدنية الكويتية بـ `mod-11`، `IBAN` الخليجي بـ `MOD-97`، الهواتف الخليجية، والبريد الإلكتروني).
- إضافة دعم اختياري لـ `PassportEye` (`--use-passporteye`) في `parse_passport_mrz.py` لاكتشاف وقص منطقة MRZ من صور الجوازات المائلة.
- إضافة بديل اختياري لـ `markitdown` في `extract_office_pdf.py` لدعم امتدادات المستندات الإضافية.
- إضافة `gcc-pii` إلى لوحة `dashboard.html` وتوسيع الاختبارات الآلية إلى `15` اختباراً ناجحاً.

## v3.4.0 — 2026-12-21
- إضافة حقل `full_name` موحّد في `parse_passport_mrz.py` (`TD3` / `TD2` / `TD1`) وفي `batch_passports_to_excel.py`.
- إضافة كشف تلقائي لقصّ الاسم عند بلوغ حد ICAO في الـ MRZ (`POSSIBLE_NAME_TRUNCATION`).
- إضافة استخراج تلقائي للاسم من المنطقة المرئية (`extract_viz_name_from_text`) لسطور `Full Name / Name / Surname / Given Names / الاسم` ومقارنته مع اسم الـ MRZ مع تحذير `VIZ_MRZ_NAME_MISMATCH`.
- إضافة خيار `--full-name-viz` لإدخال ومطابقة الاسم الكامل من صفحة البيانات المرئية عند الحاجة.

## v3.3.0 — 2026-12-21
- إضافة أداة تعريب أسماء الجوازات اللاتينية الاستشاري `scripts/transliterate_ar.py` (`arabize-name`) مع تحذير مراجعة بشرية إلزامي (`review_required: true`).
- إضافة قاموس أسماء خارجي قابل للتعديل `references/arabic_names_dict.json` وخيار `--dict`.
- إضافة خيار `--arabize-name` في `parse_passport_mrz.py` و`batch_passports_to_excel.py` لإضافة عمودي `arabic_name_suggested` و`arabic_review_required`.
- إضافة دليل الأمثلة العملية `references/usage-examples.md` وأزرار التصفية حسب الفئة في `dashboard.html`.
- توسيع حزمة الاختبارات الآلية إلى `13` اختباراً ناجحاً (`152/152` بصمة `SHA-256`).

## v3.2.0 — 2026-12-21
- إضافة مدقق نتائج التعبئة الجماعية `scripts/verify_batch.py` (`verify-batch`) لفحص بصمات `SHA-256` ومطابقة القيم الحرفية داخل كل ملف مولّد (`.docx`, `.xlsx`, `AcroForm PDF`).
- إضافة مثبّت Windows PowerShell بسطر واحد `install.ps1`.
- إضافة ملف `CHANGELOG.md` لتوثيق جميع الإصدارات.

## v3.1.0 — 2026-12-21
- إضافة أداة التعبئة الجماعية `scripts/batch_fill.py` (`batch-fill`) لتوليد ملف مستقل لكل سجل بأسماء عربية نظيفة مع سجل `audit manifest.json` وخيار `--zip`.
- إضافة مثبّت Linux/macOS بسطر واحد `install.sh`.
- إضافة أداة تنظيف الأسماء العربية `scripts/rename_arabic.py` (`rename`) ولوحة البحث التفاعلية `dashboard.html`.
- تحديث `README.md` بشارة GitHub Actions CI وتوسيع الاختبارات إلى `12` اختباراً.

## v3.0.0 — 2026-12-21
- دمج كامل مهارات `ocr-universal-core` و`humanizer` و`arabic-filenames` داخل `strict-data-entry` (`42` ملفاً بدون أي تعارض).
- إضافة أوامر: `ocr`، `ocr-preflight`، `mrz-scan`، `prep-manuscript`، `analyze`، `profile`، `clean`، `quality-report`، `ocr-to-analysis`، و`humanize-lint`.

## v2.0.0 — 2026-12-21
- دمج كامل مهارة `smartforms` (`84` ملفاً: `27` قالباً كويتياً رسمياً، `10` جهات حكومية، بوابة `gateway.py` بـ 47 أداة، `fill_engine.py`، `pipeline_v8.py`، `validate_kuwait.py`).
- إضافة تعبئة **أي** ملف PDF قابل للتعبئة (`scripts/smart_fill_pdf.py`) وأي PDF مسطّح (`scripts/flat_pdf_overlay.py` بدعم تشكيل العربية و`RTL`).
- تفعيل `pymupdf` والوصول إلى `doctor: healthy=true`، وإضافة GitHub Actions CI (`.github/workflows/ci.yml`).

## v1.0.0 — 2026-12-21
- الإطلاق الأول لمهارة `strict-data-entry`: قواعد الدقة الحرفية ومنع التخمين والتجاوز.
- استخراج البيانات من جميع المستندات (`extract_office_pdf.py`) مع معالجة الصور عبر `Pillow` و`Tesseract ara+eng`.
- قراءة والتحقق من جوازات السفر ICAO Doc 9303 (`parse_passport_mrz.py` + `batch_passports_to_excel.py`).
- التحقق الحرفي (`verify_data_entry.py`)، قواعد Schema (`validate_schema.py`)، فاحصو البطاقة المدنية الكويتية و`IBAN` والهواتف الخليجية (`validate_ids.py`)، ملء قوالب Word/Excel (`fill_template.py`)، سجل `SHA-256` (`audit_log.py`)، والواجهة الموحّدة (`strict_entry.py`).
