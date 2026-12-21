# إعدادات قاعدة بيانات ومخزن نماذج SmartForms الخاصة (`db_config.md`)

> **تنبيه خصوصية:** هذا الملف وفهرس المخزن `references/templates_vault_index.json` خاصان ببيئة المستخدم المحلية فقط — يُحذفان أو يُفرّغان قبل أي مشاركة خارجية للمهارة.

## 1. قاعدة بيانات Google Sheets
- **معرّف ملف Google Sheets الخاص بالمستخدم:** `<CONFIGURE_SHEET_ID>`
- **التبويبات المعتمدة:** `الشركات_والجهات` | `الموظفين_والعمال` | `سجل_المعاملات_والنماذج` | `القوالب_المرجعية`
- **السياسة (V6 — `blocked_apps: ["sheets"]`):** وفق سياسة `SKILL.md`، يُحظر تلقائياً قراءة أو استدعاء بيانات من Google Sheets، ولا يُستخدم هذا المعرّف إطلاقاً إلا عند صدور **تجاوز صريح ومباشر من المستخدم (`explicit user override`)** يطلب فيه صراحةً الوصول إلى Google Sheets.

## 2. مخزن النماذج والقوالب الرسمية الدائم (Google Drive — جلب سريع بدون تعديل / Read-Only)
- **اسم المجلد:** `04 Templates`
- **معرّف المجلد (`Folder ID`):** `<CONFIGURE_DRIVE_FOLDER_ID>`
- **الرابط المباشر:** `https://drive.google.com/drive/folders/<CONFIGURE_DRIVE_FOLDER_ID>`
- **الفهرس المحلي السريع (`O(1)`):** `references/templates_vault_index.json` (يضم 24 قالباً مفهرساً) + محرك الاسترجاع `scripts/template_vault.py`.
- **القاعدة الدائمة (`Permanent Read-Only Fast Fetch — بدون تعديل`):**
  1. **الاستعلام السريع (`< 1 ms`):** نفّذ `python3 scripts/template_vault.py --compact --slim resolve "<اسم القالب>"` قبل أي نداء لـ Drive (ولا تقرأ `templates_vault_index.json` كاملاً في السياق؛ ومع القوالب الخارجية استخدم `fill_engine.py --compact inspect-form --slim`):
     - إذا كان القالب مدمجاً محلياً في `references/` أو `references/vault_templates/` (23 قالباً رسمياً جاهزاً) أو محمّلاً مسبقاً في `downloads/`: **0 نداءات Drive** (جلب فوري < 35 ms).
     - إذا كان القالب غير مدمج محلياً (مثل قالب مضاف لاحقاً أو ملف المثال): استدعِ `drive:download_file_content(file_id=..., local_filename=...)` **مباشرةً دون الحاجة لـ `drive:search_files`**.
     - إذا أضاف المستخدم قالباً جديداً غير مفهرس: استخدم `drive:search_files` مع `parentId = '<CONFIGURE_DRIVE_FOLDER_ID>'` و`exclude_content_snippets: true`.
  2. **قراءة وجلب فقط (بدون أي تعديل على المخزن):** يُمنع منعاً باتاً تعديل، أو إعادة تسمية، أو استبدال، أو حذف، أو رفع أي ملفات داخل مجلد `04 Templates` على Google Drive.
  3. **عدم تعديل هيكل القالب (`Fill-Only`):** تُعبَّأ نسخة العمل المحلية فقط دون تعديل تصميم القالب أو تنسيقه أو قوائمه، ويُسلَّم الملف المعبّأ عبر `google:show_file` مباشرةً دون رفعه إلى Drive.
