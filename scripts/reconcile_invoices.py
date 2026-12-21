#!/usr/bin/env python3
"""Invoice-to-Bank reconciliation & duplicate detection for data-entry-master v10.9.0.

Matches vendor invoices against bank statement transactions using exact Decimal
arithmetic (3 decimal places for KWD), normalizes Arabic/Persian digits and
thousands separators, computes exact financial totals, and flags duplicate
invoice numbers, amount discrepancies, and unmatched entries with
`execution_authorized: False`.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent
for _p in (str(_SKILL_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import portable_guard
from validate import DIGITS, strip_bidi_controls

_CURRENCY_TOKEN = r"(?:KWD|KD|USD|EUR|SAR|AED|BHD|OMR|QAR|GBP|د\.?ك\.?|دينار(?:كويتي)?|\$|€|£)"


def _dec(val: Any, places: int) -> Decimal:
    if isinstance(val, bool):
        raise ValueError(f"Boolean amount not allowed: {val!r}")
    q = Decimal("1." + "0" * places) if places > 0 else Decimal("1")
    raw = strip_bidi_controls(str(val or "")).translate(DIGITS).strip()
    raw = raw.replace(",", "").replace("،", "").replace("\u066c", "").replace("\u066b", ".").replace(" ", "")
    raw = re.sub(rf"^{_CURRENCY_TOKEN}+", "", raw, flags=re.IGNORECASE)
    raw = re.sub(rf"{_CURRENCY_TOKEN}+$", "", raw, flags=re.IGNORECASE).strip()
    try:
        d = Decimal(raw)
        if not d.is_finite():
            raise ValueError(f"Non-finite amount: {val!r}")
        return d.quantize(q, rounding=ROUND_HALF_UP)
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"Invalid amount: {val!r}") from exc


def reconcile_invoices_with_bank(
    invoices: List[Dict[str, Any]],
    bank_transactions: List[Dict[str, Any]],
    *,
    currency: str = "KWD",
) -> Dict[str, Any]:
    """Reconcile invoices against bank transactions and detect duplicates/discrepancies."""
    if not isinstance(invoices, list) or not isinstance(bank_transactions, list):
        raise ValueError("invoices and bank_transactions must be lists")
    cur = str(currency or "KWD").upper().strip()
    if cur in {"KWD", "BHD", "OMR", "JOD", "TND"}:
        places = 3
    elif cur in {"JPY", "KRW"}:
        places = 0
    else:
        places = 2
    zero = Decimal("0").quantize(Decimal("1." + "0" * places) if places > 0 else Decimal("1"))

    seen_ids = set()
    duplicates: List[Dict[str, Any]] = []
    negative_amounts: List[Dict[str, Any]] = []
    unique_invoices: List[Dict[str, Any]] = []

    explicit_ids = {
        strip_bidi_controls(str(i.get("invoice_no") or i.get("id") or "")).translate(DIGITS).strip()
        for i in invoices
        if str(i.get("invoice_no") or i.get("id") or "").strip()
    }
    for idx, inv in enumerate(invoices, start=1):
        raw_id = strip_bidi_controls(str(inv.get("invoice_no") or inv.get("id") or "")).translate(DIGITS).strip()
        if raw_id:
            inv_no = raw_id
        else:
            cand = f"AUTO-ROW-{idx}"
            seq = 1
            while cand in explicit_ids or cand in seen_ids:
                cand = f"AUTO-ROW-{idx}-{seq}"
                seq += 1
            inv_no = cand
        amt = _dec(inv.get("amount"), places)
        entry = {"invoice_no": inv_no, "vendor": strip_bidi_controls(str(inv.get("vendor") or "")).strip(), "amount": amt}
        if amt < zero:
            negative_amounts.append({"source": "invoice", "invoice_no": inv_no, "vendor": entry["vendor"], "amount": str(amt)})
            continue
        if inv_no in seen_ids:
            duplicates.append({"invoice_no": inv_no, "vendor": entry["vendor"], "amount": str(amt)})
        else:
            seen_ids.add(inv_no)
            unique_invoices.append(entry)

    bank_pool = []
    for idx, tx in enumerate(bank_transactions, start=1):
        _b_amt = _dec(tx.get("amount"), places)
        if _b_amt < zero:
            negative_amounts.append({"source": "bank", "ref": str(tx.get("ref") or idx), "amount": str(_b_amt)})
            continue
        bank_pool.append({
            "tx_id": strip_bidi_controls(str(tx.get("tx_id") or tx.get("ref") or f"TX-{idx}")).translate(DIGITS).strip(),
            "ref": strip_bidi_controls(str(tx.get("ref") or tx.get("invoice_no") or "")).translate(DIGITS).strip(),
            "amount": _dec(tx.get("amount"), places),
            "used": False,
        })

    matched: List[Dict[str, Any]] = []
    discrepancies: List[Dict[str, Any]] = []
    unmatched_invoices: List[Dict[str, Any]] = []

    total_invoiced = sum((i["amount"] for i in unique_invoices), zero)
    total_bank = sum((t["amount"] for t in bank_pool), zero)
    total_matched = zero
    total_discrepancy_diff = zero
    total_unmatched_invoices = zero

    # Pass 1: match all exact reference pairs first so amount-only fallback cannot steal a ref match
    remaining_invoices: List[Dict[str, Any]] = []
    for inv in unique_invoices:
        ref_hit = next((t for t in bank_pool if not t["used"] and t["ref"] == inv["invoice_no"]), None)
        if ref_hit is not None:
            ref_hit["used"] = True
            diff = inv["amount"] - ref_hit["amount"]
            if diff == zero:
                matched.append({"invoice_no": inv["invoice_no"], "tx_id": ref_hit["tx_id"], "amount": str(inv["amount"])})
                total_matched += inv["amount"]
            else:
                discrepancies.append({
                    "invoice_no": inv["invoice_no"],
                    "tx_id": ref_hit["tx_id"],
                    "invoice_amount": str(inv["amount"]),
                    "bank_amount": str(ref_hit["amount"]),
                    "difference": str(diff),
                })
                total_discrepancy_diff += diff
        else:
            remaining_invoices.append(inv)

    # Pass 2: fallback exact amount match on remaining unmatched invoices and bank records only
    for inv in remaining_invoices:
        amt_hit = next((t for t in bank_pool if not t["used"] and t["amount"] == inv["amount"]), None)
        if amt_hit is not None:
            amt_hit["used"] = True
            matched.append({"invoice_no": inv["invoice_no"], "tx_id": amt_hit["tx_id"], "amount": str(inv["amount"]), "match_mode": "amount_only"})
            total_matched += inv["amount"]
        else:
            unmatched_invoices.append({"invoice_no": inv["invoice_no"], "vendor": inv["vendor"], "amount": str(inv["amount"])})
            total_unmatched_invoices += inv["amount"]

    unmatched_bank = [
        {"tx_id": t["tx_id"], "ref": t["ref"], "amount": str(t["amount"])}
        for t in bank_pool if not t["used"]
    ]
    total_unmatched_bank = sum((t["amount"] for t in bank_pool if not t["used"]), zero)

    return {
        "negative_amounts": negative_amounts,
        "schema": "data-entry-master/reconciliation/v1",
        "currency": cur,
        "summary": {
            "matched_count": len(matched),
            "duplicate_invoices_count": len(duplicates),
            "discrepancies_count": len(discrepancies),
            "unmatched_invoices_count": len(unmatched_invoices),
            "unmatched_bank_count": len(unmatched_bank),
            "negative_amounts_count": len(negative_amounts),
            "total_invoiced": str(total_invoiced),
            "total_bank": str(total_bank),
            "total_matched": str(total_matched),
            "total_discrepancy_diff": str(total_discrepancy_diff),
            "total_unmatched_invoices": str(total_unmatched_invoices),
            "total_unmatched_bank": str(total_unmatched_bank),
        },
        "matched": matched,
        "duplicates": duplicates,
        "discrepancies": discrepancies,
        "unmatched_invoices": unmatched_invoices,
        "unmatched_bank": unmatched_bank,
        "review_required": True,
        "execution_authorized": False,
    }


def _load_table(path: Path) -> List[Dict[str, Any]]:
    portable_guard.reject_symlink_path(path)
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            return [dict(r) for r in csv.DictReader(fh)]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [dict(r) for r in data]
    raise ValueError(f"Expected JSON list or CSV file: {path}")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only invoice-to-bank reconciliation (3-decimal KWD).")
    ap.add_argument("bundle_json", nargs="?", help="JSON file with 'invoices' and 'bank_transactions' keys.")
    ap.add_argument("--invoices", help="Optional CSV/JSON path for invoices list.")
    ap.add_argument("--bank", help="Optional CSV/JSON path for bank transactions list.")
    ap.add_argument("--currency", default="KWD", help="Currency code (default: KWD).")
    ap.add_argument("--compact", action="store_true", help="Emit compact single-line JSON.")
    args = ap.parse_args(argv)

    if args.invoices and args.bank:
        invoices = _load_table(Path(args.invoices))
        bank_txs = _load_table(Path(args.bank))
    elif args.bundle_json:
        bp = Path(args.bundle_json)
        portable_guard.reject_symlink_path(bp)
        payload = json.loads(bp.read_text(encoding="utf-8"))
        invoices = payload.get("invoices") or []
        bank_txs = payload.get("bank_transactions") or []
    else:
        ap.error("Provide either bundle_json or both --invoices and --bank.")

    res = reconcile_invoices_with_bank(invoices, bank_txs, currency=args.currency)
    if args.compact:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
