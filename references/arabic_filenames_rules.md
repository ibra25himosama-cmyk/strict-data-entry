---
name: arabic-filenames
description: Enforce clean Arabic and user-facing filename formatting when creating, exporting, renaming, or zipping downloadable files (PDF, Word, Excel, PowerPoint, ZIP, CSV, or images) using natural spaces instead of underscores or hyphens. توحيد تسمية الملفات العربية والمخرجات باستخدام المسافات الطبيعية. Do NOT trigger for inline chat replies, internal temporary files, or code source files that require programmatic identifiers.
metadata:
    languages: ar,en
    version: 2.2.0
---
# تسمية الملفات العربية (v2.2.0)

Apply clean, human-readable filename formatting to every user-facing deliverable file, folder, and archive, using natural spaces instead of programming-style separators.

## Scope & Compatibility (قاعدة تسمية مساندة)

This is a lightweight cross-cutting formatting rule applied to final user-facing filenames, inner folders, and archives. It does not invoke external tools or override required programmatic filenames (such as Python scripts, JSON configs, or code modules).

## When to Use

- Creating, exporting, or saving any downloadable user-facing file (PDF, DOCX, XLSX, PPTX, ZIP, CSV, TXT, or image).
- Renaming, signing, filling, or compressing existing user-uploaded files.
- Naming individual files and subfolders inside a ZIP archive as well as the outer ZIP archive itself.

## Steps

1. Use natural spaces between words in all Arabic and bilingual user-facing filenames (for example: `إشعارات خصم شهر نوفمبر 2026 موقعة.zip` instead of `إشعارات_خصم_شهر_نوفمبر_2026_موقعة.zip`).
2. Never use underscores (`_`) or hyphens (`-`) as word separators in Arabic or bilingual output filenames.
3. Keep one natural space between Arabic text and English words or numbers (e.g., `تقرير Q4 2026.pdf` instead of `تقريرQ4 2026.pdf`).
4. Strip invalid OS characters (`/ \ : * ? " < > |`), hidden BiDi/zero-width characters (RLM, LRM, ZWJ), Arabic diacritics (تشكيل), and tatweel (`ـ`); collapse duplicate, leading, trailing, or pre-extension spaces (avoid `تقرير .pdf`).
5. Format dates with natural spaces instead of slashes or dashes (e.g., `20 ديسمبر 2026` or `نوفمبر 2026`) and keep numeral style consistent (`123`) within the same folder or archive.
6. Keep filenames concise (under 100 characters) to avoid Windows path-length errors when extracting ZIP archives.
7. Resolve duplicate filenames inside the same folder or archive with a natural Arabic label (such as `نسخة 2` or a short reference number) rather than `(1)` or `_dup`.
8. Preserve the user's requested or original naming pattern when processing uploaded files; use only the person's full name when asked to name files by person.
9. Omit internal or technical suffixes such as `_filled`, `_signed`, `_final`, or `_v2` from deliverable filenames unless explicitly requested; use natural Arabic version labels (such as `الإصدار 2`) when versioning is needed.
10. Verify the outer archive name, every subfolder name, and every inner filename before delivering via `google:show_file`.

## Gotchas

- Always write ZIP entry filenames with UTF-8 encoding so Arabic names display properly when extracted on Windows and macOS instead of garbled characters.
- Command-line scripts often default to underscores to avoid quoting spaces in bash; always quote paths properly in scripts so final output filenames keep their natural spaces.
- Checking only the inner PDF names while leaving underscores on the outer ZIP filename or inner subfolders still violates this rule.
