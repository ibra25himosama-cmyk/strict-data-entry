#!/usr/bin/env python3
"""
Strict ICAO Doc 9303 MRZ parser and check-digit verifier for passports and travel documents.

Supports ALL standard ICAO Doc 9303 formats:
  - TD3 (Passports):            2 lines x 44 characters
  - TD2 (Travel docs / Visas):  2 lines x 36 characters
  - TD1 (ID / Passport cards):  3 lines x 30 characters

Accepts either:
  - A file path (.txt, .pdf, .docx, .png, .jpg, etc. via extract_office_pdf.py)
  - Raw MRZ text via --text

Strict guarantees:
  - Zero fabrication: never invent, guess, or silently fix unreadable MRZ characters.
  - Verifies ALL ICAO 7-3-1 check digits (document number, DOB, expiry, optional data, composite).
  - Returns exit code 0 only when MRZ is detected AND all check digits pass.
  - Flags every check-digit mismatch explicitly without mutating raw characters.

Usage:
    python3 parse_passport_mrz.py <file> [--json-report] [--current-year YYYY]
    python3 parse_passport_mrz.py --text "<MRZ lines>" [--json-report]
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any

# Reuse document extractor when reading from a file
sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_office_pdf import load_any  # noqa: E402

WEIGHTS = (7, 3, 1)
MRZ_LINE_RE = re.compile(r"^[A-Z0-9<]{28,46}$")


def icao_char_value(ch: str) -> int:
    if ch == "<":
        return 0
    if "0" <= ch <= "9":
        return ord(ch) - ord("0")
    if "A" <= ch <= "Z":
        return ord(ch) - ord("A") + 10
    raise ValueError(f"Invalid MRZ character: {ch!r}")


def icao_check_digit(field: str) -> str:
    total = sum(icao_char_value(ch) * WEIGHTS[i % 3] for i, ch in enumerate(field))
    return str(total % 10)


def check_field(name: str, value: str, check_char: str) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Z0-9<]+", value):
        return {
            "field": name,
            "expected": None,
            "actual": check_char,
            "valid": False,
            "reason": "invalid_character",
        }
    expected = icao_check_digit(value)
    valid = expected == check_char
    return {
        "field": name,
        "expected": expected,
        "actual": check_char,
        "valid": valid,
        "reason": None if valid else "check_digit_mismatch",
    }


def clean_text(raw: str) -> str:
    return re.sub(r"<+", " ", raw).strip()


def split_names(name_field: str) -> tuple[str, str]:
    parts = name_field.split("<<", 1)
    surname = clean_text(parts[0])
    given_names = clean_text(parts[1]) if len(parts) > 1 else ""
    return surname, given_names


def parse_yymmdd(yymmdd: str, *, is_expiry: bool, current_year: int) -> str | None:
    if not re.fullmatch(r"\d{6}", yymmdd):
        return None
    yy = int(yymmdd[0:2])
    mm = int(yymmdd[2:4])
    dd = int(yymmdd[4:6])
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        return None
    cur_century = (current_year // 100) * 100
    cur_yy = current_year % 100
    if is_expiry:
        # Passports are valid up to ~10-20 years ahead; treat > cur_yy - 30 as 20xx
        year = cur_century + yy if yy >= max(0, cur_yy - 50) else cur_century + 100 + yy
        # Keep simple reasonable pivot: expiry years within [current_year-50, current_year+49]
        if year - current_year > 50:
            year -= 100
    else:
        # Date of birth must not be in the future
        year = cur_century + yy
        if year > current_year:
            year -= 100
    return f"{year:04d}-{mm:02d}-{dd:02d}"


def extract_mrz_candidates(text: str) -> list[str]:
    candidates: list[str] = []
    for raw_line in text.splitlines():
        # Remove only whitespace inside OCR/copied MRZ lines; never substitute characters
        compact = re.sub(r"\s+", "", raw_line).upper()
        if MRZ_LINE_RE.match(compact):
            candidates.append(compact)
    return candidates


def detect_mrz(candidates: list[str]) -> tuple[str, list[str]]:
    # TD3: 2 consecutive lines of length 44
    for i in range(len(candidates) - 1):
        if len(candidates[i]) == 44 and len(candidates[i + 1]) == 44:
            return "TD3", [candidates[i], candidates[i + 1]]
    # TD2: 2 consecutive lines of length 36
    for i in range(len(candidates) - 1):
        if len(candidates[i]) == 36 and len(candidates[i + 1]) == 36:
            return "TD2", [candidates[i], candidates[i + 1]]
    # TD1: 3 consecutive lines of length 30
    for i in range(len(candidates) - 2):
        if len(candidates[i]) == 30 and len(candidates[i + 1]) == 30 and len(candidates[i + 2]) == 30:
            return "TD1", [candidates[i], candidates[i + 1], candidates[i + 2]]
    return "UNKNOWN", []


def parse_td3(lines: list[str], current_year: int) -> dict[str, Any]:
    l1, l2 = lines
    doc_type = l1[0:2].replace("<", "")
    issuing_state = l1[2:5].replace("<", "")
    surname, given_names = split_names(l1[5:44])

    doc_num_raw = l2[0:9]
    doc_num_cd = l2[9]
    nationality = l2[10:13].replace("<", "")
    dob_raw = l2[13:19]
    dob_cd = l2[19]
    sex_raw = l2[20]
    exp_raw = l2[21:27]
    exp_cd = l2[27]
    opt_raw = l2[28:42]
    opt_cd = l2[42]
    comp_cd = l2[43]

    checks = [
        check_field("document_number", doc_num_raw, doc_num_cd),
        check_field("date_of_birth", dob_raw, dob_cd),
        check_field("expiry_date", exp_raw, exp_cd),
    ]
    # Optional data check digit may be '<' if optional field is all '<'
    if opt_raw == "<" * 14 and opt_cd == "<":
        checks.append({"field": "optional_data", "expected": "<", "actual": "<", "valid": True, "reason": None})
    else:
        checks.append(check_field("optional_data", opt_raw, opt_cd))

    composite_input = doc_num_raw + doc_num_cd + dob_raw + dob_cd + exp_raw + exp_cd + opt_raw + opt_cd
    checks.append(check_field("composite", composite_input, comp_cd))

    return {
        "format": "TD3",
        "raw_mrz": lines,
        "fields": {
            "document_type": doc_type,
            "issuing_state": issuing_state,
            "surname": surname,
            "given_names": given_names,
            "full_name": " ".join(part for part in (given_names, surname) if part),
            "document_number": doc_num_raw.replace("<", ""),
            "document_number_raw": doc_num_raw,
            "nationality": nationality,
            "date_of_birth_raw": dob_raw,
            "date_of_birth": parse_yymmdd(dob_raw, is_expiry=False, current_year=current_year),
            "sex": "" if sex_raw == "<" else sex_raw,
            "expiry_date_raw": exp_raw,
            "expiry_date": parse_yymmdd(exp_raw, is_expiry=True, current_year=current_year),
            "optional_data": opt_raw.replace("<", ""),
            "optional_data_raw": opt_raw,
        },
        "checks": checks,
    }


def parse_td2(lines: list[str], current_year: int) -> dict[str, Any]:
    l1, l2 = lines
    doc_type = l1[0:2].replace("<", "")
    issuing_state = l1[2:5].replace("<", "")
    surname, given_names = split_names(l1[5:36])

    doc_num_raw = l2[0:9]
    doc_num_cd = l2[9]
    nationality = l2[10:13].replace("<", "")
    dob_raw = l2[13:19]
    dob_cd = l2[19]
    sex_raw = l2[20]
    exp_raw = l2[21:27]
    exp_cd = l2[27]
    opt_raw = l2[28:35]
    comp_cd = l2[35]

    composite_input = doc_num_raw + doc_num_cd + dob_raw + dob_cd + exp_raw + exp_cd + opt_raw
    checks = [
        check_field("document_number", doc_num_raw, doc_num_cd),
        check_field("date_of_birth", dob_raw, dob_cd),
        check_field("expiry_date", exp_raw, exp_cd),
        check_field("composite", composite_input, comp_cd),
    ]

    return {
        "format": "TD2",
        "raw_mrz": lines,
        "fields": {
            "document_type": doc_type,
            "issuing_state": issuing_state,
            "surname": surname,
            "given_names": given_names,
            "full_name": " ".join(part for part in (given_names, surname) if part),
            "document_number": doc_num_raw.replace("<", ""),
            "document_number_raw": doc_num_raw,
            "nationality": nationality,
            "date_of_birth_raw": dob_raw,
            "date_of_birth": parse_yymmdd(dob_raw, is_expiry=False, current_year=current_year),
            "sex": "" if sex_raw == "<" else sex_raw,
            "expiry_date_raw": exp_raw,
            "expiry_date": parse_yymmdd(exp_raw, is_expiry=True, current_year=current_year),
            "optional_data": opt_raw.replace("<", ""),
            "optional_data_raw": opt_raw,
        },
        "checks": checks,
    }


def parse_td1(lines: list[str], current_year: int) -> dict[str, Any]:
    l1, l2, l3 = lines
    doc_type = l1[0:2].replace("<", "")
    issuing_state = l1[2:5].replace("<", "")
    doc_num_raw = l1[5:14]
    doc_num_cd = l1[14]
    opt1_raw = l1[15:30]

    dob_raw = l2[0:6]
    dob_cd = l2[6]
    sex_raw = l2[7]
    exp_raw = l2[8:14]
    exp_cd = l2[14]
    nationality = l2[15:18].replace("<", "")
    opt2_raw = l2[18:29]
    comp_cd = l2[29]

    surname, given_names = split_names(l3[0:30])

    composite_input = doc_num_raw + doc_num_cd + opt1_raw + dob_raw + dob_cd + exp_raw + exp_cd + opt2_raw
    checks = [
        check_field("document_number", doc_num_raw, doc_num_cd),
        check_field("date_of_birth", dob_raw, dob_cd),
        check_field("expiry_date", exp_raw, exp_cd),
        check_field("composite", composite_input, comp_cd),
    ]

    return {
        "format": "TD1",
        "raw_mrz": lines,
        "fields": {
            "document_type": doc_type,
            "issuing_state": issuing_state,
            "surname": surname,
            "given_names": given_names,
            "full_name": " ".join(part for part in (given_names, surname) if part),
            "document_number": doc_num_raw.replace("<", ""),
            "document_number_raw": doc_num_raw,
            "nationality": nationality,
            "date_of_birth_raw": dob_raw,
            "date_of_birth": parse_yymmdd(dob_raw, is_expiry=False, current_year=current_year),
            "sex": "" if sex_raw == "<" else sex_raw,
            "expiry_date_raw": exp_raw,
            "expiry_date": parse_yymmdd(exp_raw, is_expiry=True, current_year=current_year),
            "optional_data": (opt1_raw + opt2_raw).replace("<", ""),
            "optional_data_raw": opt1_raw + opt2_raw,
        },
        "checks": checks,
    }


def validate_field_domains(fmt: str, lines: list[str], fields: dict[str, Any]) -> list[str]:
    """Flag suspicious characters in MRZ fields NOT protected by check digits (never mutates data)."""
    domain_flags: list[str] = []

    for alpha_field in ("issuing_state", "nationality"):
        val = fields.get(alpha_field, "")
        if val and not re.fullmatch(r"[A-Z]+", val):
            domain_flags.append(
                f"INVALID_FIELD_CHAR: {alpha_field}={val!r} (expected letters A-Z only; possible OCR confusion)"
            )

    for name_field in ("surname", "given_names"):
        val = fields.get(name_field, "")
        if val and not re.fullmatch(r"[A-Z ]+", val):
            domain_flags.append(
                f"INVALID_FIELD_CHAR: {name_field}={val!r} (expected letters A-Z only; possible OCR confusion)"
            )

    sex_val = fields.get("sex", "")
    if sex_val and sex_val not in ("M", "F", "X"):
        domain_flags.append(f"INVALID_FIELD_VALUE: sex={sex_val!r} (expected M, F, X, or blank)")

    for date_field in ("date_of_birth", "expiry_date"):
        if fields.get(date_field) is None:
            domain_flags.append(f"INVALID_DATE: {date_field}_raw={fields.get(date_field + '_raw')!r}")

    # Detect isolated 1-char noise inside trailing '<' filler runs (e.g., <<<<<C<<<)
    name_line = lines[0] if fmt in ("TD3", "TD2") else lines[2]
    if re.search(r"<{4,}[A-Z0-9]<{2,}$", name_line):
        domain_flags.append(
            f"SUSPICIOUS_FILLER_NOISE: isolated character inside trailing '<' fillers on name line {name_line!r}"
        )

    # Detect MRZ name truncation (ICAO limit reached with no trailing '<' filler)
    name_field_raw = lines[0][5:] if fmt in ("TD3", "TD2") else lines[2]
    if name_field_raw and not name_field_raw.endswith("<"):
        domain_flags.append(
            f"POSSIBLE_NAME_TRUNCATION: {fmt} name field filled all {len(name_field_raw)} chars with no trailing '<' filler; "
            "verify complete full name from passport Visual Zone (data page)."
        )

    return domain_flags


def extract_viz_name_from_text(text: str) -> str | None:
    """Best-effort extraction of labeled Visual Zone name lines from passport OCR/text."""
    full_m = re.search(
        r"^(?:full\s*name|holder(?:'s)?\s*name|name|الاسم\s*الكامل|الاسم)\s*[:\-]\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if full_m:
        candidate = re.sub(r"\s+", " ", full_m.group(1)).strip()
        if candidate and "<" not in candidate and len(candidate) >= 3:
            return candidate

    surname_m = re.search(
        r"^(?:surname|last\s*name|family\s*name|اللقب|اسم\s*العائلة)\s*[:\-]\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    given_m = re.search(
        r"^(?:given\s*names?|first\s*names?|forenames?|الاسم\s*الأول|الأسماء)\s*[:\-]\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if surname_m or given_m:
        given = re.sub(r"\s+", " ", given_m.group(1)).strip() if given_m else ""
        surname = re.sub(r"\s+", " ", surname_m.group(1)).strip() if surname_m else ""
        combined = " ".join(p for p in (given, surname) if p).strip()
        if combined and "<" not in combined:
            return combined
    return None


def parse_mrz_text(text: str, current_year: int | None = None, source_warnings: list[str] | None = None) -> dict[str, Any]:
    year = current_year if current_year is not None else datetime.date.today().year
    warnings = list(source_warnings or [])
    candidates = extract_mrz_candidates(text)
    fmt, lines = detect_mrz(candidates)

    if fmt == "UNKNOWN":
        warnings.append(
            "MRZ_NOT_FOUND: No valid ICAO Doc 9303 MRZ block (TD3 2x44, TD2 2x36, or TD1 3x30) detected. "
            "Do NOT guess passport fields; verify OCR/image quality or request manual confirmation."
        )
        return {
            "detected": False,
            "all_checks_valid": False,
            "format": "UNKNOWN",
            "raw_mrz": [],
            "fields": {},
            "checks": [],
            "warnings": warnings,
            "flags": ["MRZ_NOT_FOUND"],
        }

    if fmt == "TD3":
        parsed = parse_td3(lines, year)
    elif fmt == "TD2":
        parsed = parse_td2(lines, year)
    else:
        parsed = parse_td1(lines, year)

    check_flags = [
        f"CHECK_DIGIT_FAILED: {c['field']} (expected={c['expected']}, actual={c['actual']})"
        for c in parsed["checks"]
        if not c["valid"]
    ]
    domain_flags = validate_field_domains(parsed["format"], parsed["raw_mrz"], parsed["fields"])
    viz_flags: list[str] = []

    auto_viz = extract_viz_name_from_text(text)
    if auto_viz:
        parsed["fields"]["full_name_viz"] = auto_viz
        mrz_full = re.sub(r"\s+", " ", parsed["fields"].get("full_name", "")).strip()
        if auto_viz.upper() != mrz_full.upper():
            viz_flags.append(
                f"VIZ_MRZ_NAME_MISMATCH: viz={auto_viz!r} vs mrz={mrz_full!r} "
                "(auto-extracted from Visual Zone; verify visually before final submission)"
            )

    flags = check_flags + domain_flags + viz_flags
    all_valid = len(check_flags) == 0 and len(domain_flags) == 0 and len(viz_flags) == 0

    return {
        "detected": True,
        "all_checks_valid": all_valid,
        "format": parsed["format"],
        "raw_mrz": parsed["raw_mrz"],
        "fields": parsed["fields"],
        "checks": parsed["checks"],
        "warnings": warnings,
        "flags": flags,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse and verify ICAO Doc 9303 passport/travel document MRZ.")
    parser.add_argument("file", nargs="?", type=Path, help="Input document/image file containing passport MRZ.")
    parser.add_argument("--text", default=None, help="Raw MRZ text (2 or 3 lines).")
    parser.add_argument("--ocr-lang", default="eng", help="OCR language for image passports (default: eng for MRZ).")
    parser.add_argument("--current-year", type=int, default=None, help="Reference year for 2-digit YY pivot.")
    parser.add_argument("--full-name-viz", default=None, help="Full name from passport Visual Zone (data page) to verify against MRZ.")
    parser.add_argument("--arabize-name", action="store_true", help="Attach advisory Arabic transliteration (review required).")
    parser.add_argument("--use-passporteye", action="store_true", help="Use optional PassportEye ROI detector for tilted passport images.")
    parser.add_argument("--json-report", action="store_true", help="Output structured JSON report.")
    args = parser.parse_args()

    if args.text is not None:
        raw_text = args.text
        warnings: list[str] = []
    elif args.file is not None:
        is_img = args.file.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
        result = None
        if args.use_passporteye and is_img:
            try:
                from passporteye import read_mrz  # type: ignore

                pe = read_mrz(str(args.file))
                if pe is not None:
                    d_pe = pe.to_dict()
                    raw_pe = d_pe.get("raw_text", "")
                    if raw_pe:
                        result = parse_mrz_text(
                            raw_pe,
                            current_year=args.current_year,
                            source_warnings=["Extracted via optional PassportEye MRZ ROI detector."],
                        )
            except ImportError:
                pass

        if result is None:
            mrz_ocr_args = [
                "--psm", "6",
                "-c", "tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<",
            ]
            extracted = load_any(
                args.file,
                mode="text",
                ocr_lang=args.ocr_lang,
                tesseract_extra_args=mrz_ocr_args,
            )
            warnings = extracted.get("warnings", [])
            if args.use_passporteye and is_img:
                warnings.append("PassportEye not installed (pip install PassportEye); fell back to Tesseract OCR.")
            raw_text = extracted.get("text", "")
            result = parse_mrz_text(raw_text, current_year=args.current_year, source_warnings=warnings)
            if not result["detected"] and is_img:
                extracted_fb = load_any(args.file, mode="text", ocr_lang=args.ocr_lang)
                result_fb = parse_mrz_text(
                    extracted_fb.get("text", ""),
                    current_year=args.current_year,
                    source_warnings=extracted_fb.get("warnings", []),
                )
                if result_fb["detected"]:
                    result = result_fb
    else:
        raw_text = sys.stdin.read()
        warnings = []
        result = parse_mrz_text(raw_text, current_year=args.current_year, source_warnings=warnings)

    if args.text is not None:
        result = parse_mrz_text(raw_text, current_year=args.current_year, source_warnings=warnings)

    if args.full_name_viz and result.get("fields"):
        viz_clean = re.sub(r"\s+", " ", args.full_name_viz).strip()
        result["fields"]["full_name_viz"] = viz_clean
        mrz_full = re.sub(r"\s+", " ", result["fields"].get("full_name", "")).strip()
        if viz_clean.upper() != mrz_full.upper():
            result["flags"].append(
                f"VIZ_MRZ_NAME_MISMATCH: viz={viz_clean!r} vs mrz={mrz_full!r} "
                "(use Visual Zone for complete/non-truncated name after confirming visually)"
            )
            result["all_checks_valid"] = False

    if args.arabize_name and result.get("fields"):
        from transliterate_ar import transliterate_name  # noqa: E402

        full_latin = result["fields"].get("full_name_viz") or result["fields"].get("full_name", "")
        tr = transliterate_name(full_latin)
        result["arabic_name_suggested"] = tr["arabic_suggested"]
        result["arabic_name_review_required"] = True
        result["warnings"].append(tr["warning"])

    if args.json_report:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "PASS (all ICAO check digits valid)" if result["all_checks_valid"] else "FAIL (verification issues)"
        print(f"Status: {status}")
        print(f"Format: {result['format']}")
        if result["raw_mrz"]:
            print("Raw MRZ:")
            for line in result["raw_mrz"]:
                print(f"  {line}")
        if result["fields"]:
            print("Fields:")
            for k, v in result["fields"].items():
                if not k.endswith("_raw"):
                    print(f"  {k}: {v}")
        if result.get("arabic_name_suggested"):
            print(f"Suggested Arabic name (REVIEW REQUIRED): {result['arabic_name_suggested']}")
        if result["warnings"]:
            print("Warnings:")
            for w in result["warnings"]:
                print(f"  - {w}")
        if result["flags"]:
            print("Flags:")
            for f in result["flags"]:
                print(f"  - {f}")

    return 0 if result["all_checks_valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
