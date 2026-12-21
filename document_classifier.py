"""Deterministic, offline advisory document-type classifier for OCR Universal Core 8.13.0.

Classifies raw OCR/PDF text + extracted signals into candidate document categories
(passport, kuwait_civil_id, residency_permit, commercial_license, invoice_receipt,
bank_document, official_letter, general_document) without mutating source text.
All classifications are advisory (`review_required: True`, `execution_authorized: False`).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

_RULES: Dict[str, Dict[str, Any]] = {
    "passport": {
        "mrz_formats": {"TD3"},
        "field_types": {"passport_candidate"},
        "keywords": (
            r"جواز\s+سفر",
            r"\bpassport\b",
            r"passeport",
            r"issuing\s+country",
            r"مكان\s+الإصدار",
        ),
    },
    "kuwait_civil_id": {
        "mrz_formats": {"TD1"},
        "field_types": {"civil_id_candidate"},
        "keywords": (
            r"البطاقة\s+المدنية",
            r"الهيئة\s+العامة\s+للمعلومات\s+المدنية",
            r"\bpaci\b",
            r"civil\s+id\s+card",
            r"state\s+of\s+kuwait",
            r"دولة\s+الكويت",
        ),
    },
    "residency_permit": {
        "mrz_formats": {"TD1", "TD2", "MRV-A", "MRV-B"},
        "field_types": {"residency_number_candidate", "unified_number_candidate"},
        "keywords": (
            r"إقامة|الإقامة",
            r"\bresiden(?:cy|ce)\b",
            r"\biqama\b",
            r"سمة\s+دخول|تأشيرة|\bvisa\b",
            r"اسم\s+الكفيل|\bsponsor\b",
        ),
    },
    "commercial_license": {
        "mrz_formats": set(),
        "field_types": {"license_number_candidate", "commercial_reg_candidate"},
        "keywords": (
            r"رخصة\s+تجارية|ترخيص\s+تجاري",
            r"السجل\s+التجاري",
            r"وزارة\s+التجارة\s+والصناعة",
            r"commercial\s+licen[cs]e",
            r"commercial\s+registration",
            r"\bmoci\b",
        ),
    },
    "invoice_receipt": {
        "mrz_formats": set(),
        "field_types": {"invoice_candidate", "amount_candidate", "tax_id_candidate"},
        "keywords": (
            r"فاتورة|إيصال|سند\s+قبض",
            r"\binvoice\b|\breceipt\b",
            r"ضريبة\s+القيمة\s+المضافة|\bvat\b",
            r"المبلغ\s+الإجمالي|grand\s+total|subtotal",
        ),
    },
    "bank_document": {
        "mrz_formats": set(),
        "field_types": {"iban_candidate", "amount_candidate"},
        "keywords": (
            r"كشف\s+حساب|شهادة\s+آيبان|تحويل\s+بنكي|حوالة",
            r"bank\s+statement|iban\s+certificate|swift|wire\s+transfer",
            r"رقم\s+الحساب\s+المصرفي",
        ),
    },
    "official_letter": {
        "mrz_formats": set(),
        "field_types": set(),
        "keywords": (
            r"إلى\s+من\s+يهمه\s+الأمر|لمن\s+يهمه\s+الأمر",
            r"شهادة\s+راتب|كتاب\s+رسمي|السيد\s*/|السادة\s*/",
            r"to\s+whom\s+it\s+may\s+concern|salary\s+certificate",
            r"وتفضلوا\s+بقبول\s+فائق\s+الاحترام",
        ),
    },
}


def classify_document(
    text: str,
    *,
    fields: List[Dict[str, Any]] | None = None,
    mrz_candidates: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    """Classify document type conservatively from text, fields, and MRZ formats."""
    src_text = text or ""
    field_types = {str(f.get("type", "")) for f in (fields or []) if isinstance(f, dict)}
    mrz_formats = {str(m.get("format", "")).upper() for m in (mrz_candidates or []) if isinstance(m, dict)}

    scores: Dict[str, int] = {}
    matched_signals: Dict[str, List[str]] = {}

    for doc_type, spec in _RULES.items():
        score = 0
        signals: List[str] = []
        for fmt in mrz_formats & spec["mrz_formats"]:
            score += 4
            signals.append(f"mrz:{fmt}")
        for ft in field_types & spec["field_types"]:
            score += 2
            signals.append(f"field:{ft}")
        for kw in spec["keywords"]:
            if re.search(kw, src_text, re.I):
                score += 2
                signals.append(f"keyword:{kw}")
        if score > 0:
            scores[doc_type] = score
            matched_signals[doc_type] = signals

    if not scores:
        return {
            "document_type_candidate": "general_document",
            "confidence_band": "low",
            "score": 0,
            "signals": [],
            "alternatives": [],
            "review_required": True,
            "execution_authorized": False,
        }

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    best_type, best_score = ranked[0]
    band = "high" if best_score >= 6 else "medium" if best_score >= 3 else "low"
    alternatives = [
        {"document_type": dt, "score": sc}
        for dt, sc in ranked[1:3]
    ]
    return {
        "document_type_candidate": best_type,
        "confidence_band": band,
        "score": best_score,
        "signals": matched_signals[best_type],
        "alternatives": alternatives,
        "review_required": True,
        "execution_authorized": False,
    }
