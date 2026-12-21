# strict-data-entry (Antigravity / Gemini CLI Skill)

مهارة متخصصة لإدخال البيانات واستخراجها من جميع المستندات وجوازات السفر بدقة حرفية متناهية وتنفيذ تعليمات المستخدم بدون أي تجاوز أو تخمين.

## المكونات
| المسار | الوظيفة |
| :--- | :--- |
| `SKILL.md` | ملف المهارة الرئيسي وتعليماتها الصارمة |
| `scripts/strict_entry.py` | واجهة أوامر موحّدة لجميع الأدوات |
| `scripts/extract_office_pdf.py` | استخراج البيانات من Office / OpenDocument / PDF / HTML / XML / RTF / EML / MD / TXT / صور (مع معالجة OCR) |
| `scripts/verify_data_entry.py` | مطابقة حرفية بين المصدر والهدف (`table` / `text`) |
| `scripts/parse_passport_mrz.py` | قراءة والتحقق من جوازات السفر (ICAO Doc 9303: `TD3`, `TD2`, `TD1`) |
| `scripts/batch_passports_to_excel.py` | تصدير مجلد جوازات سفر دفعة واحدة إلى `.xlsx` بتنسيق نصي `@` أو `.csv` |
| `scripts/validate_schema.py` | التحقق من الجداول وفق قواعد `JSON Schema` مخصصة |
| `scripts/validate_ids.py` | التحقق الرياضي من البطاقة المدنية الكويتية، `IBAN` (`MOD-97`)، الهواتف الخليجية، والبريد |
| `scripts/fill_template.py` | ملء قوالب Word (`.docx`) وExcel (`.xlsx`) مع حفظ التنسيق والأصفار البادئة |
| `scripts/audit_log.py` | إنشاء سجل تدقيق `JSONL` مؤرّخ مع بصمات `SHA-256` |
| `references/schema_example.json` | مثال لقواعد التحقق |
| `references/gemini_gem_prompt.md` | تعليمات جاهزة للنسخ في **Gemini Gems** |
| `tests/test_suite.py` | حزمة اختبارات `unittest` شاملة |

## التشغيل السريع
```bash
python3 scripts/strict_entry.py --help
python3 scripts/strict_entry.py extract input.xlsx --format csv --output out.csv
python3 scripts/strict_entry.py verify source.xlsx target.csv
python3 scripts/strict_entry.py passport passport.png --json-report
python3 scripts/strict_entry.py passports-batch ./passports ./out.xlsx
python3 scripts/strict_entry.py validate data.csv references/schema_example.json
python3 scripts/strict_entry.py validate-id iban KW81CBKU0000000000001234560101
python3 scripts/strict_entry.py fill template.docx data.json output.docx --strict
python3 scripts/strict_entry.py audit source.csv target.csv --log-file audit.jsonl
python3 tests/test_suite.py
```

## التثبيت في Antigravity / Gemini CLI
انسخ مجلد `strict-data-entry/` إلى:
- على مستوى المشروع: `.agents/skills/strict-data-entry/`
- على مستوى الجهاز: `~/.gemini/config/skills/strict-data-entry/`
