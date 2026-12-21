# أمثلة استخدام عملية — strict-data-entry v3.2.0

أمثلة مباشرة جاهزة للنسخ لأكثر سيناريوهات العمل شيوعاً:

## 1. قراءة والتحقق من جواز سفر (صورة / PDF / نص)
```bash
# قراءة جواز سفر واحد مع التحقق من أرقام التدقيق ICAO 7-3-1
python3 scripts/strict_entry.py passport passport.png --json-report

# قراءة مجلد جوازات كامل وتصديره إلى Excel بتنسيق نصي @ (يحفظ الأصفار البادئة)
python3 scripts/strict_entry.py passports-batch ./passports ./جوازات_موثقة.xlsx
```

## 2. استخراج البيانات من أي مستند والمطابقة الحرفية
```bash
# استخراج ورقة Excel إلى CSV
python3 scripts/strict_entry.py extract input.xlsx --sheet "Sheet1" --format csv --output out.csv

# استخراج شامل عبر محرك OCR (صور / PDF ممسوح / QR / ZATCA)
python3 scripts/strict_entry.py ocr invoice.pdf --lang ara+eng --qr

# مطابقة حرفية خلية بخلية بين المصدر والهدف
python3 scripts/strict_entry.py verify input.xlsx out.csv
```

## 3. تعبئة نموذج واحد (Word / Excel / AcroForm PDF / Flat PDF)
```bash
# تعبئة قالب Word أو Excel
python3 scripts/strict_entry.py fill template.docx data.json output.docx --strict

# استكشاف حقول أي PDF قابل للتعبئة ثم تعبئته والتحقق منه
python3 scripts/strict_entry.py fill-pdf inspect form.pdf
python3 scripts/strict_entry.py fill-pdf fill form.pdf data.json filled.pdf --strict --flatten

# كتابة نصوص عربية/إنجليزية على PDF مسطّح غير قابل للتعبئة
python3 scripts/strict_entry.py fill-flat-pdf blank.pdf overlays.json overlaid.pdf
```

## 4. التعبئة الجماعية والتحقق من الدفعة (`batch-fill` + `verify-batch`)
```bash
# توليد ملف منفصل لكل سجل بأسماء عربية نظيفة + سجل SHA-256 + ملف ZIP
python3 scripts/strict_entry.py batch-fill employees.csv template.docx ./out \
  --name-col name --prefix "شهادة راتب" --zip "شهادات راتب.zip"

# التحقق من بصمات SHA-256 ووجود كل قيمة حرفياً داخل الملفات المولّدة
python3 scripts/strict_entry.py verify-batch ./out
```

## 5. التحقق الرياضي من البطاقة المدنية الكويتية والآيبان والهواتف
```bash
python3 scripts/strict_entry.py validate-id kuwait-civil-id 290051200018
python3 scripts/strict_entry.py validate-id iban KW81CBKU0000000000001234560101
python3 scripts/strict_entry.py validate-id gcc-phone +96550123456
python3 scripts/strict_entry.py validate data.csv references/schema_example.json
```

## 6. القوالب الكويتية الرسمية (`27` قالباً + `10` جهات)
```bash
# عرض القوالب الرسمية المحلية المتاحة
python3 scripts/strict_entry.py gateway official-forms --local-only

# فحص حمولة تعبئة مسبقاً
python3 scripts/strict_entry.py preflight --file templates/fill_payload_sample.json

# فحص جاهزية حزمة مرفقات بوابة حكومية (سهل / أسهل / الداخلية / التجارة)
python3 scripts/strict_entry.py portal-bundle templates/portal_bundle_sample.json
```

## 7. تنظيف الأسماء العربية وسجل التدقيق (`SHA-256`)
```bash
# تحويل اسم ملف إلى مسافات طبيعية نظيفة
python3 scripts/strict_entry.py rename "إشعارات_خصم-نوفمبر2026_Q4.pdf"

# توثيق عملية مطابقة في سجل تدقيق JSONL مؤرّخ ببصمات SHA-256
python3 scripts/strict_entry.py audit source.csv target.csv --log-file audit.jsonl
```
