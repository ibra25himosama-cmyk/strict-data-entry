#!/usr/bin/env python3
"""
Saudi ZATCA (Fatoora) e-invoice QR code encoder, decoder, and linter (TLV + Base64).

Pure Python stdlib — zero external dependencies.
Uses exact UTF-8 byte lengths per ZATCA Phase 1/2 TLV specification.

Tags:
  1: Seller's name (UTF-8)
  2: Seller's VAT registration number (15 digits, starts & ends with '3')
  3: Timestamp (ISO-8601, e.g. 2026-12-22T07:30:00Z)
  4: Invoice total (with VAT)
  5: VAT total
  6-9: Optional Phase 2 cryptographic tags

Usage:
    python3 zatca_qr.py encode --seller "..." --vat 300000000000003 --timestamp ... --total 115.00 --vat-total 15.00
    python3 zatca_qr.py decode <base64_qr> [--json-report]
    python3 zatca_qr.py lint <base64_qr> [--json-report]
"""

from __future__ import annotations

import argparse
import base64
import datetime
import json
import re
import sys
from typing import Any

TAG_NAMES = {
    1: "seller_name",
    2: "vat_number",
    3: "timestamp",
    4: "invoice_total",
    5: "vat_total",
    6: "invoice_hash",
    7: "ecdsa_signature",
    8: "ecdsa_public_key",
    9: "stamp_signature",
}


def encode_tlv(fields: list[tuple[int, str]]) -> str:
    buf = bytearray()
    for tag, value in fields:
        if not (1 <= tag <= 255):
            raise ValueError(f"Invalid TLV tag: {tag}")
        val_bytes = str(value).encode("utf-8")
        if len(val_bytes) > 255:
            raise ValueError(f"Tag {tag} UTF-8 byte length {len(val_bytes)} exceeds 255 bytes")
        buf.append(tag)
        buf.append(len(val_bytes))
        buf.extend(val_bytes)
    return base64.b64encode(bytes(buf)).decode("ascii")


def _try_b64decode(s: str) -> bytes:
    cleaned = re.sub(r"\s+", "", s)
    if not cleaned:
        raise ValueError("Empty Base64 input")
    return base64.b64decode(cleaned, validate=True)


def decode_tlv(b64_str: str) -> dict[str, Any]:
    raw = _try_b64decode(b64_str)
    pos = 0
    tags: dict[int, str] = {}
    items: list[dict[str, Any]] = []
    errors: list[str] = []

    while pos < len(raw):
        if pos + 2 > len(raw):
            errors.append(f"TRUNCATED_TLV_HEADER: offset={pos} (remaining={len(raw) - pos} byte(s))")
            break
        tag = raw[pos]
        length = raw[pos + 1]
        pos += 2
        if pos + length > len(raw):
            errors.append(
                f"LENGTH_OVERFLOW: tag={tag} claims {length} bytes at offset={pos}, "
                f"but only {len(raw) - pos} bytes remain (common Arabic UTF-8 vs char-length bug)"
            )
            break
        val_bytes = raw[pos : pos + length]
        pos += length
        try:
            val_text = val_bytes.decode("utf-8")
        except UnicodeDecodeError:
            val_text = val_bytes.hex()
            if tag in (1, 2, 3, 4, 5):
                errors.append(f"INVALID_UTF8: tag={tag} value is not valid UTF-8")
        if tag in tags:
            errors.append(f"DUPLICATE_TAG: tag={tag}")
        tags[tag] = val_text
        items.append({
            "tag": tag,
            "name": TAG_NAMES.get(tag, f"tag_{tag}"),
            "byte_length": length,
            "value": val_text,
        })

    return {
        "ok": len(errors) == 0,
        "fields": {TAG_NAMES.get(t, f"tag_{t}"): v for t, v in tags.items()},
        "items": items,
        "raw_byte_length": len(raw),
        "errors": errors,
    }


def lint_zatca_qr(b64_str: str) -> dict[str, Any]:
    flags: list[str] = []
    try:
        raw = _try_b64decode(b64_str)
    except Exception as exc:
        return {"valid": False, "flags": [f"INVALID_BASE64: {exc}"], "fields": {}}

    # Detect accidental double Base64 encoding
    try:
        as_ascii = raw.decode("ascii").strip()
        if len(as_ascii) >= 16 and re.fullmatch(r"[A-Za-z0-9+/=]+", as_ascii):
            inner = base64.b64decode(as_ascii, validate=True)
            if inner and inner[0] == 1:
                flags.append("DOUBLE_BASE64_ENCODING: payload appears to be Base64-encoded twice")
    except Exception:
        pass

    decoded = decode_tlv(b64_str)
    flags.extend(decoded["errors"])
    fields = decoded["fields"]

    for req_tag in (1, 2, 3, 4, 5):
        name = TAG_NAMES[req_tag]
        if not fields.get(name):
            flags.append(f"MISSING_REQUIRED_TAG: tag={req_tag} ({name})")

    vat = fields.get("vat_number", "")
    if vat and not re.fullmatch(r"3\d{13}3", vat):
        flags.append(f"INVALID_VAT_NUMBER: {vat!r} (ZATCA requires 15 digits starting and ending with '3')")

    ts = fields.get("timestamp", "")
    if ts:
        try:
            datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            flags.append(f"INVALID_TIMESTAMP: {ts!r} (expected ISO-8601)")

    total_val: float | None = None
    vat_val: float | None = None
    for fld in ("invoice_total", "vat_total"):
        raw_num = fields.get(fld, "")
        if raw_num:
            try:
                num = float(raw_num)
                if num < 0:
                    flags.append(f"NEGATIVE_AMOUNT: {fld}={raw_num!r}")
                if fld == "invoice_total":
                    total_val = num
                else:
                    vat_val = num
            except ValueError:
                flags.append(f"NON_NUMERIC_AMOUNT: {fld}={raw_num!r}")

    if total_val is not None and vat_val is not None and vat_val > total_val:
        flags.append(f"VAT_EXCEEDS_TOTAL: vat_total={vat_val} > invoice_total={total_val}")

    return {
        "valid": len(flags) == 0,
        "fields": fields,
        "raw_byte_length": decoded["raw_byte_length"],
        "flags": flags,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Encode, decode, and lint ZATCA e-invoice TLV Base64 QR codes.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_enc = sub.add_parser("encode", help="Encode ZATCA Phase 1 QR Base64 TLV.")
    p_enc.add_argument("--seller", required=True)
    p_enc.add_argument("--vat", required=True)
    p_enc.add_argument("--timestamp", required=True)
    p_enc.add_argument("--total", required=True)
    p_enc.add_argument("--vat-total", required=True)

    p_dec = sub.add_parser("decode", help="Decode ZATCA Base64 TLV QR.")
    p_dec.add_argument("b64")
    p_dec.add_argument("--json-report", action="store_true")

    p_lint = sub.add_parser("lint", help="Validate/lint ZATCA Base64 TLV QR.")
    p_lint.add_argument("b64")
    p_lint.add_argument("--json-report", action="store_true")

    args = parser.parse_args()

    if args.cmd == "encode":
        out = encode_tlv([
            (1, args.seller),
            (2, args.vat),
            (3, args.timestamp),
            (4, args.total),
            (5, args.vat_total),
        ])
        print(out)
        return 0

    if args.cmd == "decode":
        res = decode_tlv(args.b64)
        if args.json_report:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for it in res["items"]:
                print(f"  [{it['tag']}] {it['name']} ({it['byte_length']}B): {it['value']}")
            for e in res["errors"]:
                print(f"  ERROR: {e}")
        return 0 if res["ok"] else 1

    res = lint_zatca_qr(args.b64)
    if args.json_report:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS (valid ZATCA QR)" if res["valid"] else "FAIL (issues found)"
        print(f"Status: {status}")
        for f in res["flags"]:
            print(f"  - {f}")
    return 0 if res["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
