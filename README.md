# strict-data-entry v2.0 (Universal Forms + Data Entry + Kuwait Official Suite)

البديل الكامل والأوسع مجالاً لمهارة `smartforms` لإدخال البيانات واستخراجها وتعبئة **جميع** النماذج (العالمية والكويتية) بدقة حرفية متناهية وبدون أي تخمين أو تجاوز لتعليمات المستخدم.

## ما الذي تقدّمه v2.0 فوق `smartforms`؟
- **الاحتفاظ بكامل قدرات `smartforms`:** جميع القوالب الكويتية الرسمية (`27` قالباً)، دليل الجهات الحكومية (`10` جهات)، `gateway.py` (47 أداة)، `fill_engine.py`، `pipeline_v8.py`، `validate_kuwait.py`، `kuwait_tafqeet.py`، `kuwait_fees.py`، `payload_preflight.py`، `post_fill_qa.py`، `portal_bundle_validator.py`، `portable_guard.py`، و`qayd_xbrl_patcher.py`.
- **توسيع نطاق التعبئة ليشمل أي نموذج عالمي:**
  - ملء أي قالب Word (`.docx`) أو Excel (`.xlsx/.xlsm`) عبر `fill_template.py`.
  - فحص وملء **أي** ملف PDF قابل للتعبئة (AcroForm) مع تحقق قراءة عكسية عبر `smart_fill_pdf.py`.
- **استخراج شامل من جميع المستندات:** Office، OpenDocument (`.odt/.ods/.odp`)، PDF، HTML، XML، RTF، EML، Markdown، TXT، وصور (`Pillow` + `Tesseract ara+eng`).
- **قراءة والتحقق من جميع جوازات السفر الدولية:** ICAO Doc 9303 (`TD3`/`TD2`/`TD1`) + تصدير دفعي إلى Excel بتنسيق نصي `@`.
- **فاحصو التحقق الرياضي الخليجية والدولية:** البطاقة المدنية الكويتية (`mod 11`)، `IBAN` (`MOD-97`)، الهواتف الخليجية، والبريد الإلكتروني.
- **سجل تدقيق موثق (`SHA-256 JSONL`)** + واجهة أوامر موحّدة `scripts/strict_entry.py` + حزمة اختبارات `tests/test_suite.py`.

## التشغيل السريع
```bash
python3 scripts/strict_entry.py --help
python3 scripts/strict_entry.py doctor
python3 scripts/strict_entry.py extract input.xlsx --format csv --output out.csv
python3 scripts/strict_entry.py verify source.xlsx target.csv
python3 scripts/strict_entry.py fill template.docx data.json output.docx --strict
python3 scripts/strict_entry.py fill-pdf inspect form.pdf
python3 scripts/strict_entry.py fill-pdf fill form.pdf data.json filled.pdf --strict
python3 scripts/strict_entry.py passport passport.png --json-report
python3 scripts/strict_entry.py passports-batch ./passports ./out.xlsx
python3 scripts/strict_entry.py gateway official-forms --local-only
python3 scripts/strict_entry.py preflight --file templates/fill_payload_sample.json
python3 scripts/strict_entry.py validate-id iban KW81CBKU0000000000001234560101
python3 scripts/strict_entry.py audit source.csv target.csv --log-file audit.jsonl
python3 -B tests/test_suite.py
```

## التثبيت في Antigravity / Gemini CLI
```bash
git clone https://github.com/ibra25himosama-cmyk/strict-data-entry.git ~/.gemini/config/skills/strict-data-entry
```
