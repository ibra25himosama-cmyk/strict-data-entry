#!/usr/bin/env python3
"""
GCC PII detector, redactor, and Arabic-Indic digit normalizer (inspired by presidio-gulf).

Pure Python stdlib — zero external dependencies.
Supports:
  - Converting Arabic-Indic (٠-٩) & Extended Arabic-Indic (۰-۹) digits to ASCII (0-9).
  - Detecting GCC sensitive identifiers (Kuwait Civil ID w/ mod-11 check,
    GCC IBAN w/ MOD-97 check, GCC mobile phones, email addresses).
  - Redacting detected PII safely for logs, previews, and shared summaries.

Usage:
    python3 gcc_pii.py scan <file_or_--> [--text "..."] [--json-report]
    python3 gcc_pii.py redact <file_or_--> [--text "..."] [--mask "[REDACTED]"] [--output OUT]
    python3 gcc_pii.py normalize-digits "<text>"
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_ids import validate_iban, validate_kuwait_civil_id  # noqa: E402

ARABIC_DIGITS_TRANS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

CIVIL_ID_RE = re.compile(r"(?<!\d)[23]\d{11}(?!\d)")
GCC_IBAN_RE = re.compile(r"\b(?:KW|SA|AE|QA|BH|OM)\d{2}[A-Z0-9\s]{16,32}\b", re.IGNORECASE)
GCC_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+965|00965|\+966|00966|\+971|00971|\+974|00974|\+973|00973|\+968|00968)[\s\-]?\d{7,9}(?!\d)"
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")


def normalize_arabic_digits(text: str) -> str:
    return text.translate(ARABIC_DIGITS_TRANS)


def scan_pii(text: str, *, normalize_digits: bool = True) -> dict[str, Any]:
    working = normalize_arabic_digits(text) if normalize_digits else text
    findings: list[dict[str, Any]] = []

    for m in CIVIL_ID_RE.finditer(working):
        val = m.group(0)
        v = validate_kuwait_civil_id(val)
        findings.append({
            "type": "KUWAIT_CIVIL_ID",
            "value": val,
            "start": m.start(),
            "end": m.end(),
            "checksum_valid": v["valid"],
        })

    for m in GCC_IBAN_RE.finditer(working):
        raw = m.group(0).strip()
        compact = re.sub(r"\s+", "", raw).upper()
        if 22 <= len(compact) <= 30:
            v = validate_iban(compact)
            findings.append({
                "type": "GCC_IBAN",
                "value": raw,
                "start": m.start(),
                "end": m.end(),
                "checksum_valid": v["valid"],
            })

    for m in GCC_PHONE_RE.finditer(working):
        findings.append({
            "type": "GCC_PHONE",
            "value": m.group(0),
            "start": m.start(),
            "end": m.end(),
            "checksum_valid": True,
        })

    for m in EMAIL_RE.finditer(working):
        findings.append({
            "type": "EMAIL",
            "value": m.group(0),
            "start": m.start(),
            "end": m.end(),
            "checksum_valid": True,
        })

    findings.sort(key=lambda item: (item["start"], -(item["end"] - item["start"])))
    return {
        "count": len(findings),
        "normalized_digits": normalize_digits,
        "findings": findings,
    }


def redact_pii(text: str, *, normalize_digits: bool = True, mask: str | None = None) -> dict[str, Any]:
    scan = scan_pii(text, normalize_digits=normalize_digits)
    working = normalize_arabic_digits(text) if normalize_digits else text

    # Merge/skip overlapping spans, replacing from right to left
    non_overlapping: list[dict[str, Any]] = []
    last_end = -1
    for item in scan["findings"]:
        if item["start"] >= last_end:
            non_overlapping.append(item)
            last_end = item["end"]

    out = working
    for item in reversed(non_overlapping):
        token = mask if mask is not None else f"[REDACTED:{item['type']}]"
        out = out[: item["start"]] + token + out[item["end"] :]

    return {
        "redacted_count": len(non_overlapping),
        "redacted_text": out,
        "findings": non_overlapping,
    }


def _read_input(path_arg: str | None, text_arg: str | None) -> str:
    if text_arg is not None:
        return text_arg
    if path_arg and path_arg != "-":
        return Path(path_arg).read_text(encoding="utf-8-sig")
    return sys.stdin.read()


def main() -> int:
    parser = argparse.ArgumentParser(description="GCC PII scanner, redactor & Arabic-Indic digit normalizer.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Scan text/file for GCC PII (with Arabic-Indic digit support).")
    p_scan.add_argument("target", nargs="?", default="-", help="File path or '-' for stdin.")
    p_scan.add_argument("--text", default=None, help="Raw text to scan.")
    p_scan.add_argument("--no-normalize-digits", action="store_true")
    p_scan.add_argument("--json-report", action="store_true")

    p_red = sub.add_parser("redact", help="Redact detected GCC PII.")
    p_red.add_argument("target", nargs="?", default="-", help="File path or '-' for stdin.")
    p_red.add_argument("--text", default=None, help="Raw text to redact.")
    p_red.add_argument("--mask", default=None, help="Custom replacement mask (default: [REDACTED:TYPE]).")
    p_red.add_argument("--no-normalize-digits", action="store_true")
    p_red.add_argument("--output", type=Path, default=None)
    p_red.add_argument("--json-report", action="store_true")

    p_norm = sub.add_parser("normalize-digits", help="Convert Arabic-Indic digits (٠-٩) to ASCII (0-9).")
    p_norm.add_argument("text", help="Input text.")

    args = parser.parse_args()

    if args.cmd == "normalize-digits":
        print(normalize_arabic_digits(args.text))
        return 0

    raw = _read_input(args.target, args.text)
    norm = not args.no_normalize_digits

    if args.cmd == "scan":
        res = scan_pii(raw, normalize_digits=norm)
        if args.json_report:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Found {res['count']} GCC PII item(s):")
            for f in res["findings"]:
                print(f"  - [{f['type']}] {f['value']} (checksum_valid={f['checksum_valid']})")
        return 0

    res = redact_pii(raw, normalize_digits=norm, mask=args.mask)
    if args.output:
        args.output.write_text(res["redacted_text"], encoding="utf-8")
        print(f"Redacted {res['redacted_count']} item(s) -> {args.output}")
    elif args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(res["redacted_text"], end="" if res["redacted_text"].endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
