# Kuwait Forms Master — Quick Reference (v57.0.0)

| المرحلة | الأداة | الغرض |
|---|---|---|
| 1. التحقق المبدئي | `python3 -B scripts/payload_preflight.py --file <payload.json>` | فحص الرقم المدني والموحد والآيبان قبل التعبئة |
| 2. محرك التعبئة | `scripts/fill_engine.py` | تعبئة نماذج PDF/Word/XBRL القائمة |
| 3. فحص ما بعد التعبئة | `scripts/post_fill_qa.py` | مطابقة الحقول ومنع التداخل |
| 4. التعبئة الجماعية | `scripts/batch_runner.py` | معالجة دفعات السجلات |
