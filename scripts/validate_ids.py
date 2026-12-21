#!/usr/bin/env python3
"""
Deterministic checksum & format validators for GCC and international identifiers.

Supported types:
  - kuwait-civil-id : 12-digit Kuwait Civil ID with official weighted mod-11 check digit
  - iban            : ISO 13616 IBAN with MOD-97 check (+ GCC exact length checks)
  - gcc-phone       : GCC phone format validation (KW, SA, AE, QA, BH, OM)
  - email           : Strict email format validation

Usage:
    python3 validate_ids.py <type> <value> [--json-report]
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from typing import Any

KW_WEIGHTS = (2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)

GCC_IBAN_LENGTHS = {
    "KW": 30,
    "SA": 24,
    "AE": 23,
    "QA": 29,
    "BH": 22,
    "OM": 23,
}

GCC_PHONE_PATTERNS = {
    "KW": r"^(\+965|00965)?[24569]\d{7}$",
    "SA": r"^(\+966|00966|0)?5\d{8}$",
    "AE": r"^(\+971|00971|0)?5\d{8}$",
    "QA": r"^(\+974|00974)?[3567]\d{7}$",
    "BH": r"^(\+973|00973)?[36]\d{7}$",
    "OM": r"^(\+968|00968)?[79]\d{7}$",
}


def validate_kuwait_civil_id(raw: str) -> dict[str, Any]:
    flags: list[str] = []
    if not re.fullmatch(r"\d{12}", raw):
        return {
            "type": "kuwait-civil-id",
            "input": raw,
            "valid": False,
            "fields": {},
            "flags": ["INVALID_FORMAT: Kuwait Civil ID must be exactly 12 ASCII digits."],
        }

    century_digit = raw[0]
    century_map = {"2": 1900, "3": 2000}
    dob_iso: str | None = None
    if century_digit not in century_map:
        flags.append(f"INVALID_CENTURY_DIGIT: {century_digit!r} (expected '2' for 1900s or '3' for 2000s)")
    else:
        year = century_map[century_digit] + int(raw[1:3])
        month = int(raw[3:5])
        day = int(raw[5:7])
        try:
            dob_iso = datetime.date(year, month, day).isoformat()
        except ValueError:
            flags.append(f"INVALID_DOB: {year:04d}-{month:02d}-{day:02d}")

    total = sum(int(raw[i]) * KW_WEIGHTS[i] for i in range(11))
    expected_cd = 11 - (total % 11)
    actual_cd = int(raw[11])
    if expected_cd >= 10:
        flags.append(f"CHECK_DIGIT_INVALID: computed check digit {expected_cd} is not a single digit (0-9)")
    elif expected_cd != actual_cd:
        flags.append(f"CHECK_DIGIT_FAILED: expected={expected_cd}, actual={actual_cd}")

    return {
        "type": "kuwait-civil-id",
        "input": raw,
        "valid": len(flags) == 0,
        "fields": {
            "date_of_birth": dob_iso,
            "check_digit_expected": expected_cd if expected_cd < 10 else None,
            "check_digit_actual": actual_cd,
        },
        "flags": flags,
    }


def validate_iban(raw: str) -> dict[str, Any]:
    compact = re.sub(r"\s+", "", raw).upper()
    flags: list[str] = []
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return {
            "type": "iban",
            "input": raw,
            "valid": False,
            "fields": {"normalized": compact},
            "flags": ["INVALID_FORMAT: IBAN must start with 2 letters + 2 check digits + 11..30 alphanumeric chars."],
        }

    country = compact[:2]
    expected_len = GCC_IBAN_LENGTHS.get(country)
    if expected_len is not None and len(compact) != expected_len:
        flags.append(f"INVALID_LENGTH: country={country} expects {expected_len} chars, got {len(compact)}")

    rearranged = compact[4:] + compact[:4]
    numeric = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    remainder = int(numeric) % 97
    if remainder != 1:
        flags.append(f"MOD97_CHECK_FAILED: remainder={remainder} (expected 1)")

    return {
        "type": "iban",
        "input": raw,
        "valid": len(flags) == 0,
        "fields": {"country": country, "length": len(compact), "mod97_remainder": remainder},
        "flags": flags,
    }


def validate_gcc_phone(raw: str) -> dict[str, Any]:
    compact = re.sub(r"[\s\-()]", "", raw)
    matched = [code for code, pat in GCC_PHONE_PATTERNS.items() if re.fullmatch(pat, compact)]
    return {
        "type": "gcc-phone",
        "input": raw,
        "valid": len(matched) > 0,
        "fields": {"matched_countries": matched, "compact": compact},
        "flags": [] if matched else ["INVALID_GCC_PHONE: did not match KW, SA, AE, QA, BH, or OM patterns."],
    }


def validate_email(raw: str) -> dict[str, Any]:
    ok = bool(re.fullmatch(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", raw))
    return {
        "type": "email",
        "input": raw,
        "valid": ok,
        "fields": {},
        "flags": [] if ok else ["INVALID_EMAIL_FORMAT"],
    }


VALIDATORS = {
    "kuwait-civil-id": validate_kuwait_civil_id,
    "iban": validate_iban,
    "gcc-phone": validate_gcc_phone,
    "email": validate_email,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Kuwait Civil ID, IBAN, GCC phone, or email.")
    parser.add_argument("id_type", choices=sorted(VALIDATORS.keys()), help="Identifier type to validate.")
    parser.add_argument("value", help="Exact raw identifier value.")
    parser.add_argument("--json-report", action="store_true", help="Output JSON report.")
    args = parser.parse_args()

    result = VALIDATORS[args.id_type](args.value)
    if args.json_report:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if result["valid"] else "FAIL"
        print(f"Status: {status} ({result['type']})")
        for k, v in result["fields"].items():
            print(f"  {k}: {v}")
        for f in result["flags"]:
            print(f"  - FLAG: {f}")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
