"""Offline ICAO 9303 Multi-Format MRZ Parser, Check-Digit Validator & Advisory OCR-Noise Diagnostics.

Supports TD1 (3x30 ID/residency cards), TD2 (2x36 travel documents), TD3 (2x44 passports),
MRV-A (2x44 visas), and MRV-B (2x36 visas).

Read-only and conservative: never silently mutates raw extracted IDs. All outputs carry
`review_required: True` and `execution_authorized: False`.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import itertools
import json
import re
import sys
from pathlib import Path
from typing import Any

_WEIGHTS = (7, 3, 1)

# Standard OCR confusion map for numeric / check-digit fields (advisory only)
_OCR_DIGIT_CONFUSIONS: dict[str, tuple[str, ...]] = {
    "O": ("0",),
    "Q": ("0",),
    "D": ("0",),
    "I": ("1",),
    "L": ("1",),
    "Z": ("2",),
    "S": ("5",),
    "G": ("6",),
    "B": ("8",),
    "0": ("0",),
    "1": ("1",),
    "2": ("2",),
    "5": ("5",),
    "6": ("6",),
    "8": ("8",),
}

_ISO3_RE = re.compile(r"^[A-Z<]{3}$")
_VALID_SEX = {"M", "F", "<", "X"}
_MRZ_LINE_RE = re.compile(r"^[A-Z0-9<]{30,44}$")


def _char_value(ch: str) -> int:
    if ch == "<":
        return 0
    if "0" <= ch <= "9":
        return ord(ch) - ord("0")
    if "A" <= ch <= "Z":
        return ord(ch) - ord("A") + 10
    raise ValueError(f"Invalid MRZ character: {ch!r}")


def icao9303_check_digit(value: str) -> str:
    """Compute ICAO 9303 Mod-10 (weights 7, 3, 1) check digit."""
    total = 0
    for idx, ch in enumerate(value.upper()):
        total += _char_value(ch) * _WEIGHTS[idx % 3]
    return str(total % 10)


def _verify_check(value: str, expected_cd: str) -> dict[str, Any]:
    try:
        computed = icao9303_check_digit(value)
        ok = (expected_cd == computed)
        return {"value": value, "expected_cd": expected_cd, "computed_cd": computed, "valid": ok}
    except ValueError as exc:
        return {"value": value, "expected_cd": expected_cd, "computed_cd": None, "valid": False, "error": str(exc)}


def _advisory_digit_repairs(
    raw_value: str,
    raw_cd: str,
    *,
    all_digits_required: bool = True,
    max_edits: int = 2,
    max_candidates: int = 5,
) -> list[dict[str, str]]:
    """Suggest conservative OCR-confusion repairs that satisfy the ICAO check digit.

    Never mutates raw values; returned strictly as advisory candidates for human review.
    """
    candidates: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    combined = raw_value + raw_cd
    n = len(combined)

    confused_positions: list[tuple[int, tuple[str, ...]]] = []
    for i, ch in enumerate(combined):
        is_cd = (i == n - 1)
        if ch in _OCR_DIGIT_CONFUSIONS and (ch not in "0123456789"):
            confused_positions.append((i, _OCR_DIGIT_CONFUSIONS[ch]))
        elif is_cd and ch not in "0123456789" and ch in _OCR_DIGIT_CONFUSIONS:
            confused_positions.append((i, _OCR_DIGIT_CONFUSIONS[ch]))

    # First try fixing all obvious non-digit OCR confusions simultaneously (if within limit)
    if confused_positions and len(confused_positions) <= max_edits + 2:
        chars = list(combined)
        for pos, repls in confused_positions:
            chars[pos] = repls[0]
        cand_val = "".join(chars[:-1])
        cand_cd = chars[-1]
        if (not all_digits_required or cand_val.isdigit()) and cand_cd.isdigit():
            try:
                if icao9303_check_digit(cand_val) == cand_cd:
                    key = (cand_val, cand_cd)
                    if key not in seen:
                        seen.add(key)
                        candidates.append({
                            "candidate_value": cand_val,
                            "candidate_check_digit": cand_cd,
                            "reason": "ocr_confusion_map",
                        })
            except ValueError:
                pass

    # Also test 1-edit substitutions on ambiguous positions (including 0<->8, 1<->7, 5<->6 etc. when needed)
    alt_map: dict[str, tuple[str, ...]] = {
        "O": ("0",), "Q": ("0",), "D": ("0",),
        "I": ("1",), "L": ("1",),
        "Z": ("2",), "S": ("5",), "G": ("6",), "B": ("8",),
    }
    positions = [i for i, ch in enumerate(combined) if ch in alt_map]
    for r in range(1, min(max_edits, len(positions)) + 1):
        for combo in itertools.combinations(positions, r):
            for repls in itertools.product(*(alt_map[combined[p]] for p in combo)):
                chars = list(combined)
                for p, rep in zip(combo, repls):
                    chars[p] = rep
                cand_val = "".join(chars[:-1])
                cand_cd = chars[-1]
                if (not all_digits_required or cand_val.isdigit()) and cand_cd.isdigit():
                    try:
                        if icao9303_check_digit(cand_val) == cand_cd:
                            key = (cand_val, cand_cd)
                            if key not in seen:
                                seen.add(key)
                                candidates.append({
                                    "candidate_value": cand_val,
                                    "candidate_check_digit": cand_cd,
                                    "reason": f"ocr_confusion_{r}_char",
                                })
                                if len(candidates) >= max_candidates:
                                    return candidates
                    except ValueError:
                        pass
    return candidates


def _parse_yymmdd(yymmdd: str, *, ref_date: _dt.date, is_dob: bool) -> dict[str, Any]:
    if not (len(yymmdd) == 6 and yymmdd.isdigit()):
        return {"raw": yymmdd, "valid_calendar": False, "iso_date": None}
    yy = int(yymmdd[0:2])
    mm = int(yymmdd[2:4])
    dd = int(yymmdd[4:6])
    ref_yy = ref_date.year % 100
    if is_dob:
        # DOB is typically <= ref_date (century pivot)
        year = (2000 + yy) if yy <= ref_yy else (1900 + yy)
    else:
        # Expiry dates: allow up to 30 years in the future, otherwise 1900s/2000s
        year = (2000 + yy) if yy <= (ref_yy + 30) % 100 else (1900 + yy)
        if yy >= 80 and ref_date.year < 2050:
            year = 1900 + yy
    try:
        parsed = _dt.date(year, mm, dd)
        return {"raw": yymmdd, "valid_calendar": True, "iso_date": parsed.isoformat(), "_date": parsed}
    except ValueError:
        return {"raw": yymmdd, "valid_calendar": False, "iso_date": None}


def _split_names(name_field: str) -> dict[str, str]:
    parts = name_field.split("<<", 1)
    surname = parts[0].replace("<", " ").strip()
    given = parts[1].replace("<", " ").strip() if len(parts) > 1 else ""
    given = re.sub(r"\s+", " ", given)
    surname = re.sub(r"\s+", " ", surname)
    return {"surname": surname, "given_names": given}


def _detect_format(lines: list[str]) -> str | None:
    if len(lines) == 3 and all(len(l) == 30 for l in lines):
        return "TD1"
    if len(lines) == 2 and all(len(l) == 36 for l in lines):
        return "MRV-B" if lines[0].startswith("V") else "TD2"
    if len(lines) == 2 and all(len(l) == 44 for l in lines):
        return "MRV-A" if lines[0].startswith("V") else "TD3"
    return None


def parse_and_validate_mrz(
    mrz_lines: list[str] | str,
    *,
    reference_date: str | None = None,
) -> dict[str, Any]:
    """Parse and validate TD1, TD2, TD3, MRV-A, or MRV-B MRZ lines.

    Returns structured fields, check-digit results, semantic/logical checks,
    and conservative advisory OCR-noise repair candidates without mutating raw values.
    """
    if isinstance(mrz_lines, str):
        lines = [ln.strip().upper().replace(" ", "") for ln in mrz_lines.splitlines() if ln.strip()]
    else:
        lines = [str(ln).strip().upper().replace(" ", "") for ln in mrz_lines if str(ln).strip()]

    if reference_date:
        try:
            ref_date = _dt.date.fromisoformat(reference_date)
        except (ValueError, TypeError) as exc:
            return {
                "ok": False,
                "format": "UNKNOWN",
                "line_lengths": [len(l) for l in lines],
                "errors": [f"Invalid reference_date {reference_date!r} (expected YYYY-MM-DD): {exc}"],
                "review_required": True,
                "execution_authorized": False,
            }
    else:
        ref_date = _dt.date.today()
    invalid_chars = [i + 1 for i, ln in enumerate(lines) if not re.fullmatch(r"[A-Z0-9<]+", ln)]
    if invalid_chars:
        return {
            "ok": False,
            "format": "UNKNOWN",
            "line_lengths": [len(l) for l in lines],
            "errors": [f"Invalid non-ICAO 9303 characters detected on MRZ line(s): {invalid_chars}"],
            "review_required": True,
            "execution_authorized": False,
        }
    fmt = _detect_format(lines)
    if fmt is None:
        return {
            "ok": False,
            "format": "UNKNOWN",
            "line_lengths": [len(l) for l in lines],
            "errors": ["Unrecognized MRZ geometry (expected TD1 3x30, TD2/MRV-B 2x36, or TD3/MRV-A 2x44)."],
            "review_required": True,
            "execution_authorized": False,
        }

    checks: dict[str, dict[str, Any]] = {}
    advisory_repairs: dict[str, list[dict[str, str]]] = {}
    semantic_issues: list[str] = []

    if fmt == "TD1":
        l1, l2, l3 = lines
        doc_code = l1[0:2].replace("<", "")
        issuer = l1[2:5]
        doc_num = l1[5:14]
        doc_cd = l1[14]
        opt1 = l1[15:30]
        dob_raw = l2[0:6]
        dob_cd = l2[6]
        sex = l2[7]
        exp_raw = l2[8:14]
        exp_cd = l2[14]
        nationality = l2[15:18]
        opt2 = l2[18:29]
        comp_cd = l2[29]
        comp_data = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
        names = _split_names(l3)
        checks["document_number"] = _verify_check(doc_num, doc_cd)
        checks["birth_date"] = _verify_check(dob_raw, dob_cd)
        checks["expiry_date"] = _verify_check(exp_raw, exp_cd)
        checks["composite"] = _verify_check(comp_data, comp_cd)
        optional_data = (opt1 + " " + opt2).replace("<", "").strip()

    elif fmt in ("TD2", "MRV-B"):
        l1, l2 = lines
        doc_code = l1[0:2].replace("<", "")
        issuer = l1[2:5]
        names = _split_names(l1[5:36])
        doc_num = l2[0:9]
        doc_cd = l2[9]
        nationality = l2[10:13]
        dob_raw = l2[13:19]
        dob_cd = l2[19]
        sex = l2[20]
        exp_raw = l2[21:27]
        exp_cd = l2[27]
        opt = l2[28:35] if fmt == "TD2" else l2[28:36]
        checks["document_number"] = _verify_check(doc_num, doc_cd)
        checks["birth_date"] = _verify_check(dob_raw, dob_cd)
        checks["expiry_date"] = _verify_check(exp_raw, exp_cd)
        if fmt == "TD2":
            comp_cd = l2[35]
            comp_data = l2[0:10] + l2[13:20] + l2[21:35]
            checks["composite"] = _verify_check(comp_data, comp_cd)
        optional_data = opt.replace("<", "").strip()

    else:  # TD3 or MRV-A (2x44)
        l1, l2 = lines
        doc_code = l1[0:2].replace("<", "")
        issuer = l1[2:5]
        names = _split_names(l1[5:44])
        doc_num = l2[0:9]
        doc_cd = l2[9]
        nationality = l2[10:13]
        dob_raw = l2[13:19]
        dob_cd = l2[19]
        sex = l2[20]
        exp_raw = l2[21:27]
        exp_cd = l2[27]
        checks["document_number"] = _verify_check(doc_num, doc_cd)
        checks["birth_date"] = _verify_check(dob_raw, dob_cd)
        checks["expiry_date"] = _verify_check(exp_raw, exp_cd)
        if fmt == "TD3":
            opt = l2[28:42]
            opt_cd = l2[42]
            comp_cd = l2[43]
            if opt.replace("<", "") != "" or opt_cd != "<":
                checks["optional_data"] = _verify_check(opt, opt_cd)
            comp_data = l2[0:10] + l2[13:20] + l2[21:43]
            checks["composite"] = _verify_check(comp_data, comp_cd)
            optional_data = opt.replace("<", "").strip()
        else:
            optional_data = l2[28:44].replace("<", "").strip()

    # Advisory OCR-noise repair diagnostics (never mutates extracted raw values)
    for field_key, all_digits in (("document_number", False), ("birth_date", True), ("expiry_date", True)):
        chk = checks[field_key]
        if not chk["valid"]:
            cands = _advisory_digit_repairs(
                chk["value"], chk["expected_cd"], all_digits_required=all_digits
            )
            if cands:
                advisory_repairs[field_key] = cands

    # Calendar & logical/semantic checks
    dob_info = _parse_yymmdd(dob_raw, ref_date=ref_date, is_dob=True)
    exp_info = _parse_yymmdd(exp_raw, ref_date=ref_date, is_dob=False)
    if not dob_info["valid_calendar"]:
        semantic_issues.append("invalid_birth_date_calendar")
    if not exp_info["valid_calendar"]:
        semantic_issues.append("invalid_expiry_date_calendar")
    if dob_info.get("_date") and dob_info["_date"] > ref_date:
        semantic_issues.append("future_birth_date")
    if dob_info.get("_date") and exp_info.get("_date") and dob_info["_date"] >= exp_info["_date"]:
        semantic_issues.append("birth_date_not_before_expiry")
    is_expired: bool | None = None
    if exp_info.get("_date"):
        is_expired = exp_info["_date"] < ref_date
        if is_expired:
            semantic_issues.append("document_expired")
    if sex not in _VALID_SEX:
        semantic_issues.append(f"invalid_sex_code:{sex}")
    if not _ISO3_RE.match(issuer):
        semantic_issues.append(f"invalid_issuer_code:{issuer}")
    if not _ISO3_RE.match(nationality):
        semantic_issues.append(f"invalid_nationality_code:{nationality}")

    all_checks_pass = all(c["valid"] for c in checks.values())
    calendar_pass = dob_info["valid_calendar"] and exp_info["valid_calendar"]
    semantic_pass = len(semantic_issues) == 0

    return {
        "ok": all_checks_pass and calendar_pass and semantic_pass,
        "checksum_ok": all_checks_pass and calendar_pass,
        "format": fmt,
        "reference_date": ref_date.isoformat(),
        "raw_lines": lines,
        "fields": {
            "document_code": doc_code,
            "issuer": issuer.replace("<", ""),
            "surname": names["surname"],
            "given_names": names["given_names"],
            "document_number": doc_num.replace("<", ""),
            "nationality": nationality.replace("<", ""),
            "birth_date_raw": dob_raw,
            "birth_date_iso": dob_info["iso_date"],
            "sex": "" if sex == "<" else sex,
            "expiry_date_raw": exp_raw,
            "expiry_date_iso": exp_info["iso_date"],
            "optional_data": optional_data,
        },
        "check_digits": checks,
        "all_check_digits_valid": all_checks_pass,
        "calendar_valid": calendar_pass,
        "is_expired": is_expired,
        "semantic_valid": semantic_pass,
        "semantic_issues": semantic_issues,
        "advisory_repair_candidates": advisory_repairs,
        "review_required": True,
        "execution_authorized": False,
    }


def extract_mrz_candidates_from_text(
    text: str,
    *,
    reference_date: str | None = None,
) -> list[dict[str, Any]]:
    """Scan raw OCR text for TD1 (3x30), TD2/MRV-B (2x36), or TD3/MRV-A (2x44) MRZ blocks."""
    cleaned = [re.sub(r"\s+", "", ln.strip().upper()) for ln in text.splitlines() if ln.strip()]
    results: list[dict[str, Any]] = []
    i = 0
    while i < len(cleaned):
        ln = cleaned[i]
        if len(ln) == 30 and _MRZ_LINE_RE.match(ln) and i + 2 < len(cleaned):
            if len(cleaned[i + 1]) == 30 and len(cleaned[i + 2]) == 30:
                if _MRZ_LINE_RE.match(cleaned[i + 1]) and _MRZ_LINE_RE.match(cleaned[i + 2]):
                    results.append(parse_and_validate_mrz(cleaned[i : i + 3], reference_date=reference_date))
                    i += 3
                    continue
        if len(ln) in (36, 44) and _MRZ_LINE_RE.match(ln) and i + 1 < len(cleaned):
            if len(cleaned[i + 1]) == len(ln) and _MRZ_LINE_RE.match(cleaned[i + 1]):
                results.append(parse_and_validate_mrz(cleaned[i : i + 2], reference_date=reference_date))
                i += 2
                continue
        i += 1
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline ICAO 9303 Multi-Format MRZ Validator (TD1/TD2/TD3/MRV-A/MRV-B)."
    )
    parser.add_argument("--text", help="Raw MRZ text (newline-separated lines).")
    parser.add_argument("--file", help="Path to UTF-8 text file containing OCR/MRZ lines.")
    parser.add_argument("--reference-date", help="Reference date YYYY-MM-DD for expiry/DOB checks.")
    parser.add_argument("--scan", action="store_true", help="Scan arbitrary OCR text for MRZ blocks.")
    parser.add_argument("--compact", action="store_true", help="Emit single-line compact JSON.")
    args = parser.parse_args(argv)
    dump_kw = {"ensure_ascii": False} if args.compact else {"ensure_ascii": False, "indent": 2}

    if args.file:
        import portable_guard
        in_path = Path(args.file)
        try:
            portable_guard.reject_symlink_path(in_path)
            raw = in_path.read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            print(json.dumps({"valid": False, "error": f"invalid_input_file:{exc}", "execution_authorized": False}, **dump_kw))
            return 1
    elif args.text is not None:
        raw = args.text
    else:
        raw = sys.stdin.read()

    if args.scan:
        out: Any = {
            "candidates": extract_mrz_candidates_from_text(raw, reference_date=args.reference_date),
            "review_required": True,
            "execution_authorized": False,
        }
    else:
        out = parse_and_validate_mrz(raw, reference_date=args.reference_date)

    print(json.dumps(out, **dump_kw))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
