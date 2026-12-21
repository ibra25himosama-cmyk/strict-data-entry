# Kuwait Forms Master — مرجع الأوامر السريع (CLI Cheatsheet)

جميع الأوامر تُنفّذ من جذر مجلد المهارة مع `--compact` لإخراج JSON مضغوط.

## 1. خط التعبئة الموحّد (`scripts/pipeline_v8.py`)
- **تعبئة نموذج (PDF / Flat / DOCX / XLSX / Qayd / Batch):**
  `python3 scripts/pipeline_v8.py --compact run --mode auto|pdf|flat|docx|xlsx|qayd|batch --text "..." --template auto --output out.pdf [--stamp-image s.png] [--flatten-readonly] [--universal-compat] [--portal-bundle] [--redact-preview] [--auto-meta] [--company-key K --company-profiles-file co.json]`
- **حزم المعاملات متعددة النماذج (9 حزم مع قائمة تدقيق تسليم):**
  `python3 scripts/pipeline_v8.py --compact run-pack --pack employee_onboarding|employee_renewal|residency_transfer|residency_cancel_exit|employee_settlement|driving_renewal_pack|manager_change|moi_user_setup|visit_visa_pack --text "..." --output-zip pack.zip`
- **نقل البيانات من نموذج مُعبّأ إلى قالب جديد:**
  `python3 scripts/pipeline_v8.py --compact transfer --source-form old.pdf --template shahadat_ratib_ar --output new.docx [--overrides-text "..."]`
- **مقارنة نموذجين مُعبّأين (PDF/DOCX/XLSX):**
  `python3 scripts/pipeline_v8.py --compact diff --old v1.pdf --new v2.pdf`
- **توليد رسالة طلب النواقص الجاهزة (واتساب/بريد):**
  `python3 scripts/pipeline_v8.py --compact missing-request --fields civil_id iban --template jawazat`
- **فحص جودة صورة المستند والقص الذكي وتحسين الصورة:**
  `python3 scripts/pipeline_v8.py --compact scan-quality --input id.jpg [--auto-crop-out clean.jpg]`
  `python3 scripts/pipeline_v8.py --compact enhance-image --input raw.jpg --output enh.jpg`
- **بيان توثيق وتسليم المعاملة (SHA-256 + جاهزية البوابة):**
  `python3 scripts/pipeline_v8.py --compact manifest --files a.pdf b.docx [--portal sahel] [--out-json manifest.json]`
- **حفظ واستئناف مسودات المعاملات غير المكتملة:**
  `python3 scripts/pipeline_v8.py --compact save-draft --draft d.json --template jawazat --data-json partial.json --missing iban passport_no`
  `python3 scripts/pipeline_v8.py --compact resume-draft --draft d.json [--updates-json arrived.json]`
- **التشخيص السريع الشامل للبيئة والقوالب وبصمات SHA-256:**
  `python3 scripts/pipeline_v8.py --compact doctor`

## 2. محرك التعبئة والفحص (`scripts/fill_engine.py`)
- **فحص القالب وتوليد خريطة الحقول ومعايرة PDF المسطّح:**
  `inspect-form --template T --slim` | `calibrate-flat --template T` | `generate-field-map --template T` | `extract-filled --file F`
- **التعبئة المباشرة:**
  `fill-pdf` | `fill-flat-pdf` | `fill-docx` | `fill-xlsx`
- **تجهيز البوابات والختم والخصوصية والتدقيق:**
  `bundle-portal --portal sahel|ashal|moi|moci|pifss|municipality --grayscale` | `check-portal-ready --file F --portal sahel` | `flatten-pdf` | `compat-pdf --input IN.pdf --output OUT.pdf [--level 1.4|1.7] [--dpi 300]` | `clean-stamp` | `stamp-pdf [--all-pages|--placements-json P]` | `stamp-docx` | `redact-preview` | `diff-forms` | `check-visual-qa` | `verify-docx-legal` | `verify-filled --file F --expected-json E` | `before-after-proof --template T --filled F --output proof.png` | `audit-field-maps`

## 3. المدقّقات والمحلّلات الكويتية (`scripts/validate_kuwait.py`)
- **التحقق الحتمي:** `--civil-id` | `--uniform-number` | `--paci-address` | `--iban` | `--phone` | `--residency-article` | `--moci-cr` | `--moci-license` | `--pam-file` | `--pifss` | `--compliance-check` | `--cross-verify-json` | `--validate-wps-json` | `--check-signatory-json`
- **المحلّلات والمحوّلات:** `--qr` | `--civil-id-back` | `--hawyti-card` | `--company-auth` | `--work-permit` | `--family-doc` | `--tafqeet` | `--hijri-to-greg` | `--greg-to-hijri` | `--normalize-lookup area|nationality|job|bank VAL` | `--mask-pii` | `--clean-ocr` | `--vehicle-doc` | `--normalize-values-json` | `--leave-days` | `--residency-fees`

## 4. الدفعات الجماعية وقيد XBRL والاختبارات
- **التعبئة الجماعية (`scripts/batch_runner.py`):** `--mode pdf|docx|flat --workers 1..8 [--export-portal ashal|pifss] [--reconcile-payroll P] [--exception-report R.xlsx]`
- **قيد XBRL (`scripts/qayd_xbrl_patcher.py`):** `inspect` | `audit` (مع توازن الميزانية وصافي الربح) | `patch` | `diff-qayd` (**يُمنع `openpyxl`**)
- **المخزن والاختبارات:** `scripts/template_vault.py` | `scripts/self_test.py --compact` | `python3 -m unittest discover`

## 5. دليل النماذج الحكومية الرسمية والأوامر الموحّدة (`gateway.py` v65.0.0)
- **دليل النماذج والروابط الرسمية (`.gov.kw`):** `python3 -B gateway.py --compact official-forms [--authority moi|paci|pam|pifss|moj|moci|pahw|moh|baladia] [--query "إقامة"] [--portal sahel|ashal|kbc] [--local-only]`
- **فحص صلاحية الروابط الحكومية (SSRF-safe `https://*.gov.kw`):** `python3 -B gateway.py --compact check-links [--offline] [--authority moi] [--timeout 8]`
- **التوجيه الذكي المرتبط بدليل النماذج:** `python3 -B gateway.py --compact route "إقرار سكن المعلومات المدنية"` (يُرجع القالب الجاهز أو رابط `.gov.kw` والمنصة)
- **فحص حزمة الرفع ومطابقة المرفقات الناقصة:** `python3 -B gateway.py --compact validate-bundle BUNDLE.json --authority paci` (يُرجع `matched_attachments_ar` و`missing_attachments_ar` و`ready_arabic_request`)
- **تعبئة القوالب الحكومية الجديدة (JSON أو نص عربي حر بدون `--template`):**
  - `python3 -B gateway.py --compact fill-form --text "إقرار سكن الاسم: ... الرقم المدني ... المنطقة حولي قطعة 4" --out out.pdf`
  - `python3 -B gateway.py --compact fill-form --template pifss_form_102_bayanat_furu --data templates/pifss_102_sample.json --out out.pdf`
- **استكشاف حقول أي قالب محلي قبل التعبئة (`template-fields`):** `python3 -B gateway.py --compact template-fields paci_iqrar_sakan [--skeleton]` (يُرجع الحقول الدلالية، بيانات الجهة الرسمية والمرفقات، الحمولة النموذجية، وهيكل JSON فارغ جاهز للتعبئة عند تمرير `--skeleton`)
- **حزم المعاملات الحكومية الجديدة (`run-pack`):** `paci_address_declaration` | `pifss_branches_102` | `baladia_info_request_pack` | `moj_grievance_pack`
