"""Arabic text integrity inspection, visual-order repair, and PDF page OCR quality gate.

Pure-Python (stdlib only) implementation grounded in open-source Arabic PDF/OCR patterns:
- Presentation Forms-B (U+FE70..U+FEFC) detection while preserving intentional
  Presentation Forms-A religious/formal ligatures (U+FDF2, U+FDFA, U+FDFB, U+FDFD).
- Detection/optional stripping of the 12 invisible Unicode BiDi control characters.
- Reorder-before-NFKC visual Arabic repair to preserve lam-alef ligatures (U+FEF5..U+FEFC).
- Per-page PDF OCR quality gate distinguishing blank, scanned/corrupted, presentation-form,
  and clean native text pages.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Arabic Presentation Forms-B (U+FE70..U+FEFC); excludes U+FEFF (BOM/ZWNBSP).
_PRES_B_START = 0xFE70
_PRES_B_END = 0xFEFC

# Lam-Alef presentation ligatures (U+FEF5..U+FEFC) that expand to 2 chars under NFKC.
_LAM_ALEF_LIGATURES = frozenset(range(0xFEF5, 0xFEFD))

# Intentional Presentation Forms-A formal/religious ligatures preserved intact.
INTENTIONAL_LIGATURES_A = frozenset({
    "\uFDF2",  # ﷲ Allah
    "\uFDFA",  # ﷺ Sallallahou Alayhe Wasallam
    "\uFDFB",  # ﷻ Jallajalalouhou
    "\uFDFD",  # ﷽ Basmala
})

# 12 invisible Unicode BiDi control characters.
BIDI_CONTROL_CHARS = frozenset({
    "\u061C",  # Arabic Letter Mark (ALM)
    "\u200E",  # Left-to-Right Mark (LRM)
    "\u200F",  # Right-to-Left Mark (RLM)
    "\u202A",  # Left-to-Right Embedding (LRE)
    "\u202B",  # Right-to-Left Embedding (RLE)
    "\u202C",  # Pop Directional Formatting (PDF)
    "\u202D",  # Left-to-Right Override (LRO)
    "\u202E",  # Right-to-Left Override (RLO)
    "\u2066",  # Left-to-Right Isolate (LRI)
    "\u2067",  # Right-to-Left Isolate (RLI)
    "\u2068",  # First Strong Isolate (FSI)
    "\u2069",  # Pop Directional Isolate (PDI)
})

# Invisible control characters including ZWSP (U+200B) and BOM (U+FEFF).
INVISIBLE_CONTROL_CHARS = BIDI_CONTROL_CHARS | frozenset({"\u200B", "\uFEFF"})

_PRES_B_RUN_RE = re.compile(r"[\uFE70-\uFEFC]+(?:[ \t]+[\uFE70-\uFEFC]+)*")


def _is_arabic_base(ch: str) -> bool:
    cp = ord(ch)
    return (0x0600 <= cp <= 0x06FF) or (0x0750 <= cp <= 0x077F) or (0x08A0 <= cp <= 0x08FF)


def _is_pres_b(ch: str) -> bool:
    cp = ord(ch)
    return _PRES_B_START <= cp <= _PRES_B_END


def _is_pua_or_replacement(ch: str) -> bool:
    cp = ord(ch)
    return cp == 0xFFFD or (0xE000 <= cp <= 0xF8FF)


def inspect_arabic_text_integrity(text: str) -> dict[str, Any]:
    """Inspect Arabic text for Presentation Forms-B corruption and invisible BiDi controls."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")

    arabic_base = 0
    pres_b = 0
    lam_alef_lig = 0
    intentional_a = 0
    bidi_controls = 0
    bidi_types: dict[str, int] = {}
    replacement_chars = 0
    pua_chars = 0

    for ch in text:
        if ch in INVISIBLE_CONTROL_CHARS:
            bidi_controls += 1
            key = f"U+{ord(ch):04X}"
            bidi_types[key] = bidi_types.get(key, 0) + 1
        elif ch in INTENTIONAL_LIGATURES_A:
            intentional_a += 1
        elif _is_pua_or_replacement(ch):
            if ord(ch) == 0xFFFD:
                replacement_chars += 1
            else:
                pua_chars += 1
        elif _is_pres_b(ch):
            pres_b += 1
            if ord(ch) in _LAM_ALEF_LIGATURES:
                lam_alef_lig += 1
        elif _is_arabic_base(ch):
            arabic_base += 1

    pua_or_replacement = replacement_chars + pua_chars
    total_arabic = arabic_base + pres_b
    contaminated_ratio = round(pres_b / total_arabic, 4) if total_arabic > 0 else 0.0

    if pres_b == 0:
        if pua_or_replacement > 0:
            contamination_type = "pua_or_replacement_chars"
        elif bidi_controls > 0:
            contamination_type = "bidi_controls_only"
        else:
            contamination_type = "clean"
    elif contaminated_ratio >= 0.85:
        contamination_type = "fully_baked"
    else:
        contamination_type = "partially_baked"

    needs_repair = pres_b > 0 or bidi_controls > 0 or pua_or_replacement > 0
    # Lam-alef ligatures, partially baked runs, or PUA/replacement chars are unsafe for blind NFKC.
    unsafe_to_autofix = (pres_b > 0 and (lam_alef_lig > 0 or contamination_type == "partially_baked")) or pua_or_replacement > 0

    return {
        "contamination_type": contamination_type,
        "arabic_base_count": arabic_base,
        "presentation_forms_b_count": pres_b,
        "lam_alef_ligature_count": lam_alef_lig,
        "intentional_ligatures_a_count": intentional_a,
        "bidi_control_count": bidi_controls,
        "bidi_control_breakdown": bidi_types,
        "replacement_char_count": replacement_chars,
        "pua_char_count": pua_chars,
        "pua_or_replacement_count": pua_or_replacement,
        "contaminated_ratio": contaminated_ratio,
        "needs_repair": needs_repair,
        "unsafe_to_autofix": unsafe_to_autofix,
        "review_required": needs_repair,
    }


def _normalize_preserving_intentional_a(text: str) -> str:
    """Apply NFKC while keeping intentional Presentation Forms-A religious ligatures intact."""
    out: list[str] = []
    for ch in text:
        if ch in INTENTIONAL_LIGATURES_A:
            out.append(ch)
        else:
            out.append(unicodedata.normalize("NFKC", ch))
    return "".join(out)


def repair_visual_arabic(
    text: str,
    *,
    reorder_visual_runs: bool = False,
    strip_bidi_controls: bool = True,
) -> dict[str, Any]:
    """Repair visually-baked Arabic text using reorder-before-NFKC to preserve lam-alef ligatures.

    - Reverses contiguous Presentation Forms-B runs *before* NFKC when reorder_visual_runs=True,
      so single-codepoint lam-alef ligatures (U+FEF5..U+FEFC) expand in logical order.
    - Preserves intentional Presentation Forms-A religious ligatures untouched.
    - Always marks output review_required=True and execution_authorized=False.
    """
    if not isinstance(text, str):
        raise ValueError("text must be a string")

    before = inspect_arabic_text_integrity(text)
    working = text

    bidi_removed = 0
    if strip_bidi_controls and before["bidi_control_count"] > 0:
        cleaned_chars = []
        for ch in working:
            if ch in INVISIBLE_CONTROL_CHARS:
                bidi_removed += 1
            else:
                cleaned_chars.append(ch)
        working = "".join(cleaned_chars)

    reorder_applied = False
    if reorder_visual_runs and before["presentation_forms_b_count"] > 0:
        def _reverse_run(match: re.Match[str]) -> str:
            return match.group(0)[::-1]

        working = _PRES_B_RUN_RE.sub(_reverse_run, working)
        reorder_applied = True

    if before["presentation_forms_b_count"] > 0:
        working = _normalize_preserving_intentional_a(working)

    after = inspect_arabic_text_integrity(working)
    return {
        "original_text": text,
        "repaired_text": working,
        "changed": working != text,
        "reorder_applied": reorder_applied,
        "bidi_controls_removed": bidi_removed,
        "integrity_before": before,
        "integrity_after": after,
        "review_required": True,
        "execution_authorized": False,
    }


def pdf_page_ocr_verdict(
    native_text: str,
    has_images: bool = False,
    *,
    min_clean_chars: int = 20,
) -> dict[str, Any]:
    """Classify a PDF page to decide whether native text is clean or OCR fallback is needed."""
    if not isinstance(native_text, str):
        raise ValueError("native_text must be a string")

    stripped = native_text.strip()
    if not stripped:
        verdict = "needs_ocr" if has_images else "blank"
        reason = "image_only_page" if has_images else "empty_page_without_images"
        return {
            "verdict": verdict,
            "reason": reason,
            "char_count": 0,
            "has_images": bool(has_images),
            "corrupted_glyph_ratio": 0.0,
            "arabic_integrity": inspect_arabic_text_integrity(""),
        }

    non_ws = [ch for ch in stripped if not ch.isspace()]
    corrupted = sum(
        1 for ch in non_ws
        if _is_pua_or_replacement(ch) or (ord(ch) < 32 and ch not in "\t\n\r")
    )
    corrupted_ratio = round(corrupted / len(non_ws), 4) if non_ws else 0.0
    integrity = inspect_arabic_text_integrity(stripped)

    if corrupted_ratio >= 0.05:
        verdict = "needs_ocr"
        reason = "broken_tounicode_or_pua_glyphs"
    elif has_images and len(non_ws) < min_clean_chars:
        verdict = "needs_ocr"
        reason = "stray_short_header_over_image"
    elif integrity["contamination_type"] in ("fully_baked", "partially_baked"):
        verdict = "presentation_forms_detected"
        reason = f"arabic_{integrity['contamination_type']}"
    else:
        verdict = "native_clean"
        reason = "clean_native_text"

    return {
        "verdict": verdict,
        "reason": reason,
        "char_count": len(non_ws),
        "has_images": bool(has_images),
        "corrupted_glyph_ratio": corrupted_ratio,
        "arabic_integrity": integrity,
    }
