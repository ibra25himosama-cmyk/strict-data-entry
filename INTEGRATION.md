# دليل دمج OCR UNIVERSAL CORE 8.13.0
محرك مستقل؛ لا يحذف وظائف المهارات المستضيفة. ضع مجلد المحرك في مسار الاستيراد وثبّت المتطلبات.

```python
from ocr_core import extract
result = extract('input.png', lang='ara+eng', auto_orient=True, tables=True, qr=True)
if result['review_required']:
    pass  # اعرض للمراجعة البشرية؛ لا تكتب البيانات تلقائيا
```

CLI: `python ocr_core.py input.png --lang ara+eng --auto-orient --tables --qr`. JSON على stdout والأخطاء على stderr. الواجهة الأصلية واستخدام `extract(path, lang, threshold, force_ocr, adaptive)` يعملان كما في V2؛ الحقول الإضافية تتطلب قبول المفاتيح الجديدة في المخططات الصارمة.

| المهارة | البيانات المقدمة |
|---|---|
| Arabic Word Office | النص الخام، تنسيق RTL مسؤولية المستضيف |
| Arabic Excel Office / Data Entry Master | مرشحات الحقول والجداول، تخزين المعرفات كنص، منع تفسير القيم كصيغ |
| Arabic PDF Office | النص الأصلي أو OCR دون تعديل المصدر |
| Image Design / Photo Master | إحداثيات الكلمات وQR |
| Passport Data Extraction | حقول TD3 وأرقام الفحص، لا تحقق من أصالة الجواز |
| Personal AI Assistant / Unified Skill Intelligence | استدعاء مشروط بطلب المستخدم دون تخزين تلقائي |

## المتطلبات والتشغيل
Python 3.10+، Tesseract 5 وملفات ara وeng، ثم `pip install -r requirements.txt`. Linux Debian/Ubuntu: `sudo apt install tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng`. Windows: تثبيت Tesseract وإضافته إلى PATH. لم تختبر الحزمة على Windows أو Android أو Gemini أو كمهارة مثبتة في ChatGPT. نماذج Tesseract غير مضمنة؛ راجع ترخيص PyMuPDF (AGPL/تجاري) قبل التوزيع. الاختبارات تحتاج خط DejaVu Sans في المسار المبين في ملفاتها ودعم RAQM للنص العربي.

## الحقول الجديدة
- `mrz_candidates`: حقول TD3 من سطرين متتاليين بطول 44، مع فحص الأرقام الفردية والمركب. ليست إثباتا للهوية؛ تاريخ YYMMDD بلا استنتاج للقرن. لا تصحيح تلقائي للأحرف.
- `orientation_ccw_degrees`: دوران عكس عقارب الساعة لتصحيح الصورة؛ الإحداثيات تعود إلى الصورة الأصلية بعد EXIF. `orientation_total_passes` يحسب محاولات الاتجاه وOCR الأساسي دون محاولات خلايا الجداول.
- `tables`: جداول PDF المكتشفة أو شبكات مصورة ذات حدود؛ في الصور قراءة الخلايا الفارغة من قصاصات أصلية بحد 16 محاولة إضافية، مع مصدر كل خلية. ترتيب الأعمدة هندسي من اليسار إلى اليمين. الجداول المعقدة والمدمجة وغير المسطرة غير مضمونة.
- `qr_codes`: محتوى QR وإحداثياته؛ لا ينفذ أي أوامر أو روابط. قراءة 1D مستقلة عبر الخيار barcode.
- تحافظ الحقول القديمة على قواعد التحقق من التواريخ وIBAN الكويتي المتصل وغيرها. الثقة ليست دقة إحصائية. راجع القيم الحرجة قبل استخدامها.

تفعيل الميزات اختياري لتجنب تكلفة زمنية غير لازمة. لا يوجد تدريب عصبي جديد أو تثبيت فعلي في المهارات المستضيفة. الاختبارات الاصطناعية لا تكفي لاعتماد إنتاجي. لتشغيل الاختبارات `python -m unittest discover -s tests -v`؛ للمقارنة `python benchmark.py /path/to/v3/ocr_core.py`.

## خيارات V4
```python
result = extract("input.png", lang="ara+eng", auto_orient=True, deskew=True, tables=True, borderless=True, qr=True, barcode=True)
```
الميل ±12 درجة، الجداول غير المسطرة مرشحات هندسية من 3 صفوف متحاذية فأكثر، وحقول العناوين الصريحة باللغة العربية والإنجليزية. `barcode` يستخدم OpenCV ثم ZBar عند توفره (`pip install pyzbar`، وعلى Debian/Ubuntu `sudo apt install libzbar0`). غياب نتيجة لا ينفي وجود رمز. حفظ بيانات الهوية كمرشحات فقط، وعدم تنفيذ الروابط أو أوامر المستندات. تتطلب المعالجة الفعلية بيئة Python محلية. لا تتضمن الحزمة نماذج أو برامج Tesseract أو ZBar نفسها.

## V5 integration (additive)
```python
from ocr_core import extract
result = extract("document.png", lang="ara+eng", deskew=True, deep=True)
# Always review candidate data before committing to a host system.
```
CLI: `python ocr_core.py document.png --lang ara+eng --deskew --deep`. Schema 1.0 preserved; engine version 5.0. The `deep_ocr` page field records decisions, alternate text and line coordinates. Optional Arabic script traineddata must be installed externally; absence falls back to the requested language. No weights or fonts are bundled. Use prior default for speed or tables. Benchmark: `OMP_THREAD_LIMIT=1 python benchmark.py /path/to/v4/ocr_core.py`. Tests: `OMP_THREAD_LIMIT=1 python -m unittest discover -s tests -v`. Legacy benchmark script is retained for provenance, not a current benchmark.
