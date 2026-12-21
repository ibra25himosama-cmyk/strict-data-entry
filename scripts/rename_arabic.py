#!/usr/bin/env python3
"""
Deterministic Arabic/bilingual user-facing filename normalizer (arabic-filenames v2.2.0).

Rules:
  - Replace '_' and '-' word separators with natural single spaces.
  - Ensure a single space between Arabic text and Latin letters or digits.
  - Strip OS-invalid chars (/ \\ : * ? " < > |), BiDi/zero-width marks, Arabic diacritics, and tatweel.
  - Collapse duplicate spaces and remove leading/trailing/pre-extension spaces.
  - Keep filename concise (< 100 chars by default, preserving extension).
  - Resolve collisions with natural Arabic suffix ('نسخة 2', 'نسخة 3', ...).

Usage:
    python3 rename_arabic.py <filename_or_path> [--apply] [--max-len 95] [--json-report]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BIDI_AND_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
ARABIC_DIACRITICS_TATWEEL = re.compile(r"[\u064b-\u065f\u0670\u0640]")
INVALID_OS_CHARS = re.compile(r'[\\/:*?"<>|]')
AR_RANGE = r"\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff"


def clean_filename(name: str, max_len: int = 95) -> str:
    # Split off extension cleanly if present
    p = Path(name)
    stem = p.stem if p.suffix else name
    suffix = p.suffix.lower() if p.suffix else ""

    stem = BIDI_AND_ZERO_WIDTH.sub("", stem)
    stem = ARABIC_DIACRITICS_TATWEEL.sub("", stem)
    stem = INVALID_OS_CHARS.sub(" ", stem)
    stem = stem.replace("_", " ").replace("-", " ")

    # Ensure single space between Arabic and Latin/digits
    stem = re.sub(rf"([{AR_RANGE}])([A-Za-z0-9])", r"\1 \2", stem)
    stem = re.sub(rf"([A-Za-z0-9])([{AR_RANGE}])", r"\1 \2", stem)

    # Collapse whitespace & trim
    stem = re.sub(r"\s+", " ", stem).strip()

    # Enforce max length while preserving extension
    allowed_stem = max(10, max_len - len(suffix))
    if len(stem) > allowed_stem:
        stem = stem[:allowed_stem].rstrip()

    return f"{stem}{suffix}" if stem else f"ملف{suffix}"


def unique_target(directory: Path, desired_name: str) -> Path:
    candidate = directory / desired_name
    if not candidate.exists():
        return candidate
    p = Path(desired_name)
    idx = 2
    while True:
        alt = directory / f"{p.stem} نسخة {idx}{p.suffix}"
        if not alt.exists():
            return alt
        idx += 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize Arabic/bilingual user-facing filenames.")
    parser.add_argument("target", help="Filename string or existing file path.")
    parser.add_argument("--apply", action="store_true", help="Actually rename the file on disk if it exists.")
    parser.add_argument("--max-len", type=int, default=95, help="Maximum total filename length (default: 95).")
    parser.add_argument("--json-report", action="store_true", help="Output JSON report.")
    args = parser.parse_args()

    path = Path(args.target)
    cleaned_name = clean_filename(path.name if path.parent != Path(".") else args.target, max_len=args.max_len)
    renamed = False
    final_path = str(path.parent / cleaned_name) if path.parent != Path(".") else cleaned_name

    if args.apply and path.exists():
        if path.name != cleaned_name:
            dest = unique_target(path.parent, cleaned_name)
            path.rename(dest)
            final_path = str(dest)
            cleaned_name = dest.name
            renamed = True

    res = {
        "original": args.target,
        "cleaned_name": cleaned_name,
        "final_path": final_path,
        "renamed": renamed,
    }
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(cleaned_name if not args.apply else f"{'RENAMED' if renamed else 'UNCHANGED'}: {final_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
